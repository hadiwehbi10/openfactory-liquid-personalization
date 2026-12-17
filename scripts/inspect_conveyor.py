"""Discover the OPTA expansion's PWM metadata. Never read or write signal values.

From the dev container run python scripts/inspect_conveyor.py. Uses the
existing gateway image as a short-lived OPC UA client, not a second gateway.
"""
import asyncio
from pathlib import Path
import subprocess
import sys

ENDPOINT = "opc.tcp://192.168.0.50:4840"
CHANNELS = ("PWM3", "PWM4")
FIELDS = ("pwm_period_us", "pwm_pulse_width_us")


async def discover(client, ua):
    """Identify both channels on a single expansion, without guessing numeric IDs."""
    queue = [(client.nodes.objects, ())]
    seen = set()
    managers = {}
    while queue:
        node, path = queue.pop()
        if node.nodeid in seen:
            continue
        seen.add(node.nodeid)
        if len(seen) > 150 or len(path) > 10:
            raise ValueError("Unexpected address space. Check the OPTA endpoint.")
        for ref in await node.get_children_descriptions():
            name = ref.BrowseName.Name
            if ref.NodeClass == ua.NodeClass.Object:
                if not path and ref.NodeId == client.nodes.server.nodeid:
                    continue
                if name in CHANNELS:
                    channels = managers.setdefault(node.nodeid, {})
                    if name in channels:
                        raise ValueError(f"Duplicate {name} under {path}.")
                    channels[name] = client.get_node(ref.NodeId)
                else:
                    queue.append((client.get_node(ref.NodeId), path + (name,)))
    if not managers:
        raise ValueError("No PWM3 or PWM4. Check the expansion count in the Arduino startup log.")
    if len(managers) != 1:
        raise ValueError("Multiple PWM groups. Identify the expansion before selecting nodes.")
    channels = next(iter(managers.values()))
    found = {}
    for channel in CHANNELS:
        if channel not in channels:
            raise ValueError(f"Missing {channel} on this expansion.")
        for ref in await channels[channel].get_children_descriptions():
            field = ref.BrowseName.Name
            if ref.NodeClass != ua.NodeClass.Variable or field not in FIELDS:
                continue
            key = f"{channel}/{field}"
            if key in found or ref.NodeId in found.values():
                raise ValueError(f"Ambiguous PWM mapping at {key}.")
            # Only the DataType attribute. Value callbacks can access physical I/O.
            if await client.get_node(ref.NodeId).read_data_type() != ua.NodeId(ua.ObjectIds.UInt32):
                raise ValueError(f"Unexpected data type at {key}. Expected UInt32.")
            found[key] = ref.NodeId
        for field in FIELDS:
            if f"{channel}/{field}" not in found:
                raise ValueError(f"Missing {channel}/{field}.")
    return found


async def inspect():
    from asyncua import Client, ua

    async with asyncio.timeout(25):
        async with Client(ENDPOINT, timeout=4) as client:
            mapping = await discover(client, ua)
    for key, node_id in sorted(mapping.items()):
        print(key, node_id.to_string(), "UInt32")
    print("PWM metadata found. Driver wiring, signal levels and motion are unverified.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        try:
            asyncio.run(inspect())
        except Exception as exc:
            sys.exit(f"PWM discovery incomplete. {type(exc).__name__} {exc}")
    else:
        result = subprocess.run(
            ["docker", "run", "--rm", "-i", "--pull=never", "--network", "factory-net",
             "--entrypoint", "python", "opcua-gateway:latest", "-B", "-u", "-", "--inside"],
            input=Path(__file__).read_bytes(),
        )
        sys.exit(result.returncode)
