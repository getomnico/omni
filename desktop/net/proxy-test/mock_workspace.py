"""A stand-in for the workspace's device channel endpoints, served over TLS."""

import json
import os
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "omnid_probe"
results = threading.Condition()
posted = []
UPDATE = os.urandom(5 * 1024 * 1024)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def authorized(self):
        if self.headers.get("authorization") != f"Bearer {TOKEN}":
            self.send_response(401)
            self.send_header("content-length", "0")
            self.end_headers()
            return False
        return True

    def do_GET(self):
        if self.path == "/update.bin":
            self.send_response(200)
            self.send_header("content-type", "application/octet-stream")
            self.send_header("content-length", str(len(UPDATE)))
            self.end_headers()
            self.wfile.write(UPDATE)
            return
        if self.path != "/api/desktop/channel" or not self.authorized():
            if self.path != "/api/desktop/channel":
                self.send_response(404)
                self.send_header("content-length", "0")
                self.end_headers()
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-store")
        self.end_headers()
        request_id = f"req-{time.time_ns()}"

        def send(text):
            self.wfile.write(text.encode())
            self.wfile.flush()

        send("event: ready\ndata: {}\n\n")
        time.sleep(0.5)
        send(": ping\n\n")
        send(
            "event: tool_request\ndata: "
            + json.dumps({"id": request_id, "tool": "local_list_dir"})
            + "\n\n"
        )
        with results:
            ok = results.wait_for(lambda: request_id in posted, timeout=20)
        send(": ping\n\n")
        send("event: done\ndata: " + json.dumps({"ok": ok}) + "\n\n")
        time.sleep(0.5)

    def do_POST(self):
        if self.path != "/api/desktop/channel/results" or not self.authorized():
            return
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        with results:
            posted.append(body["id"])
            results.notify_all()
        self.send_response(200)
        self.send_header("content-length", "0")
        self.end_headers()


server = ThreadingHTTPServer(("0.0.0.0", 443), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("/pki/workspace.pem", "/pki/workspace.key")
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
