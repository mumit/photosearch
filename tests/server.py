"""Runs `photosearch serve` in this process, so it sees the made-up library and the fake model, and talks to it over HTTP."""
import http.client, json, socket, threading, time
from argparse import Namespace
from unittest.mock import patch

from photosearch import server


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


class Server:
    def __init__(self, monkeypatch=None, lan=False, host="127.0.0.1", demo=False, *, local_only=False, wait=True, on_ready=None, publish=False, **options):
        self.port, self.host = free_port(), host
        args = Namespace(port=self.port, lan=lan, new_passcode=False, demo=demo, local_only=local_only, **options)
        # HTTPServer resolves the bind address to fill its unused server_name. A wildcard bind
        # can wait on the runner's DNS resolver even though these tests use numeric endpoints.
        with patch.object(socket, "getfqdn", new=lambda address: address):
            self.httpd = server.make_server(args, on_ready=on_ready, publish=publish)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        if wait:
            self.wait_for_startup("ready")

    def wait_for_startup(self, stage):
        until = time.monotonic() + 5
        while True:
            state = self.json("/api/startup")
            if state["stage"] == stage:
                return state
            if time.monotonic() >= until:
                raise AssertionError(f"expected {stage}, got {state}")
            time.sleep(.01)

    def request(self, method, path, body=None, host=None, headers=None, via=None, timeout=20):
        """(status, headers, body). via: the address to connect to (default this Mac's loopback)."""
        c = http.client.HTTPConnection(via or self.host, self.port, timeout=timeout)
        h = {"Host": host or f"localhost:{self.port}"}
        if body is not None:
            h["Content-Type"] = "application/json"
            body = body if isinstance(body, (bytes, str)) else json.dumps(body)
        h.update(headers or {})
        c.request(method, path, body=body, headers={k: v for k, v in h.items() if v is not None})
        r = c.getresponse()
        out = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        c.close()
        return out

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body, **kw):
        return self.request("POST", path, body, **kw)

    def json(self, path, body=None, **kw):
        status, _, data = self.request("GET" if body is None else "POST", path, body, **kw)
        assert status == 200, (status, data[:300])
        return json.loads(data)["results"]

    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()
