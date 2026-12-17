"""Fake tree exposes only Browse and DataType, no signal or command API."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from scripts.inspect_conveyor import discover


def tree():
    nodes = {}
    ua = NS(NodeClass=NS(Object=1, Variable=2), NodeId=int, ObjectIds=NS(UInt32=7))

    class Node:
        def __init__(self, name, parent=None, kind=1):
            self.nodeid = len(nodes)
            nodes[self.nodeid] = self
            self.children = []
            self.dtype = 7
            if parent:
                parent.children.append(NS(BrowseName=NS(Name=name), NodeId=self.nodeid, NodeClass=kind))

        async def get_children_descriptions(self):
            return self.children

        async def read_data_type(self):
            return self.dtype

    root = Node("Objects")
    client = NS(nodes=NS(objects=root, server=Node("Server", root)), get_node=nodes.__getitem__)
    group = Node("PwmOutputs", Node("Analog", Node("Expansions", Node("Opta", root))))
    for name in ("PWM3", "PWM4"):
        channel = Node(name, group)
        Node("pwm_period_us", channel, 2)
        Node("pwm_pulse_width_us", channel, 2)
    return client, ua, group, channel, Node


def test_metadata_only():
    client, ua, *_ = tree()
    assert asyncio.run(discover(client, ua)) == {
        "PWM3/pwm_period_us": 7, "PWM3/pwm_pulse_width_us": 8,
        "PWM4/pwm_period_us": 10, "PWM4/pwm_pulse_width_us": 11,
    }


@pytest.mark.parametrize("issue", ["multiple", "duplicate", "absent", "incomplete", "wrong_type", "alias"])
def test_rejects_ambiguous_or_missing_outputs(issue):
    client, ua, group, channel, node = tree()
    if issue == "multiple":
        node("PWM3", node("Other expansion", client.nodes.objects))
    if issue == "duplicate":
        node("PWM3", group)
    if issue == "absent":
        group.children.clear()
    if issue == "incomplete":
        channel.children.pop()
    if issue == "wrong_type":
        client.get_node(channel.children[0].NodeId).dtype = 1
    if issue == "alias":
        channel.children[0].NodeId = channel.children[1].NodeId
    with pytest.raises(ValueError):
        asyncio.run(discover(client, ua))
