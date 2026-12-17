"""Temporary, single-use local page for a physically unloaded Opta relay.

Run only under the lab's verified actuator isolation procedure. This is a real
write to R4. An interrupted test may leave R4 ON indefinitely. Maintain physical
isolation after the test until the circuit is independently checked. Never use
this tool to move a stopper. No changes to the deployed app or its permissions.
"""
import asyncio
import html
import inspect
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 14004
WARNING = "Keep both loads isolated. Have the lab operator verify R4 is off before any reconnection."


async def check_r4(client):
    """Run once, on the same session. Never retry activation or reconnect."""
    async with client:
        conveyor = client.get_node("ns=0;i=50078")
        relay = client.get_node("ns=0;i=50080")
        for node, number in ((conveyor, 2), (relay, 4)):
            name = (await node.read_display_name()).Text or ""
            if "".join(name.lower().split()) != f"relay{number}":
                return f"Blocked before writing. Check node {node.nodeid} labelled {name!r}."
            if await node.read_value() is not False:
                return f"Blocked before writing. R{number} did not report OFF."

        # OFF runs on the same session even if the ON acknowledgement is lost.
        # This is best effort. A PC timer cannot bound the physical ON time.
        try:
            await relay.write_value(True)
            await asyncio.sleep(0.5)
            on = await relay.read_value()
        finally:
            await relay.write_value(False)
        off = await relay.read_value()
        if off is not False:
            return "R4 OFF unconfirmed. Do not repeat."
        if on is not True:
            return "R4 ON was not observed. Last readback was OFF."
        return "R4 reported OFF, ON, OFF. Verify the R4 indicator independently."


def run_once():
    states = subprocess.check_output(
        ["docker", "container", "inspect", "--format", "{{.State.Status}}",
         "opcua-gateway-1", "opcua-gateway-2"], text=True,
    ).splitlines()
    if states != ["exited", "exited"]:
        return "Blocked before writing. Both physical gateways must be stopped."
    source = "import asyncio\nfrom asyncua import Client\n" + inspect.getsource(check_r4)
    source += '\nprint(asyncio.run(check_r4(Client("opc.tcp://192.168.0.50:4840", timeout=3))))\n'
    # Avoid interrupting a release attempt if the terminal is closed.
    result = subprocess.run(
        ["docker", "run", "--rm", "-i", "--pull=never", "--network", "factory-net",
         "--name", "opta-unloaded-r4-check", "--entrypoint", "python",
         "opcua-gateway:latest", "-B", "-u", "-"],
        input=source, text=True, capture_output=True, start_new_session=True,
    )
    if result.stderr:
        print(result.stderr[-1000:], flush=True)
    if result.returncode or not result.stdout.strip():
        return "Test interrupted. R4 state unknown. Do not retry."
    return result.stdout.strip().splitlines()[-1]


class Page(BaseHTTPRequestHandler):
    def reply(self, status, content):
        page = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Opta | Unloaded R4 check</title>
<style>body{{font:17px/1.5 system-ui;color:#132a44;max-width:34em;margin:8vh auto;padding:1.4em}}
small{{color:#174da8;font-weight:bold}}h1{{line-height:1.12}}button{{font:inherit;padding:.7em 1em;
border:0;border-radius:.45em;background:#143d90;color:white;cursor:pointer}}
aside{{border-left:4px solid #c45e00;padding:.8em;background:#fff4e4}}</style>
<small>OPTA-LAB-001 / BENCH TEST</small><h1>Unloaded Relay 4</h1>
{content}<aside>{WARNING}</aside></html>"""
        data = page.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        return self.headers.get("Host") in (f"localhost:{PORT}", f"127.0.0.1:{PORT}")

    def do_GET(self):
        if not self.valid_host() or self.path != "/":
            return self.reply(404, "Page unavailable.")
        if self.server.used or time.monotonic() >= self.server.expires:
            return self.reply(410, "Test closed.")
        self.reply(200, f"""<p>One real OPC UA test, directly on the Opta.
Watch the R4 indicator. The client requests ON, checks the value after half
a second, then requests OFF. A lost connection can leave R4 on.</p>
<form action="/test" method="post">
<label><input type="checkbox" required name="isolated" value="{self.server.token}">
The lab operator has verified physical isolation of both loads, including the
stopper disconnected from R4.</label>
<p><button>Test unloaded R4 once</button></p></form>""")

    def do_POST(self):
        if (not self.valid_host() or self.path != "/test" or
                self.headers.get("Origin") != "http://" + self.headers["Host"]):
            return self.reply(403, "Request refused.")
        expected = ("isolated=" + self.server.token).encode()
        if (self.headers.get("Content-Length") != str(len(expected)) or
                not secrets.compare_digest(self.rfile.read(len(expected)), expected)):
            return self.reply(403, "Request refused.")
        with self.server.guard:
            if self.server.used or time.monotonic() >= self.server.expires:
                return self.reply(410, "Test closed.")
            self.server.used = True
        try:
            message = self.server.test()
        except Exception as error:
            message = f"R4 state unknown. Do not retry. {error}"
        print(message, WARNING, flush=True)
        try:
            self.reply(200, "<p>" + html.escape(message) + "</p>")
        finally:
            self.server.shutdown()


def serve(test):
    with ThreadingHTTPServer(("127.0.0.1", PORT), Page) as server:
        server.token = secrets.token_hex(24)
        server.used = False
        server.guard = threading.Lock()
        server.test = test
        server.expires = time.monotonic() + 300

        def expire():
            with server.guard:
                if server.used:
                    return
                server.used = True
            server.shutdown()

        timer = threading.Timer(300, expire)
        timer.daemon = True
        timer.start()
        print(f"Open http://localhost:{PORT}/ within five minutes. No action until submitted.", flush=True)
        try:
            server.serve_forever()
        finally:
            timer.cancel()


if __name__ == "__main__":
    serve(run_once)
