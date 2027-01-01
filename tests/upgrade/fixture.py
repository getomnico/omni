"""Everything a test install talks to, in one container that needs only Python:

- port 8000: a fake model and embedding server
- port 8001: a small website for the web connector
- port 8002: a self-built connector, "testdocs", which syncs documents with their permissions

The documents and pages come from docs.json next to this file, read again at each sync.
"""

import hashlib
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONNECTOR_MANAGER = os.environ["CONNECTOR_MANAGER_URL"]
CONNECTOR_SECRET = os.environ["CONNECTOR_SECRET"]
HOST = "fixture"
DATA_FILE = Path(__file__).with_name("docs.json")
DIMENSIONS = 256

MANIFEST = {
    "name": "testdocs",
    "display_name": "Test docs",
    "version": "1.0.0",
    "sync_modes": ["full"],
    "connector_id": "testdocs",
    "connector_url": f"http://{HOST}:8002",
    "source_types": ["testdocs"],
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def body(self):
        return json.loads(
            self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}"
        )

    def answer(self, content, status=200, kind="application/json"):
        data = (
            content.encode()
            if isinstance(content, str)
            else json.dumps(content).encode()
        )
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def embed(text):
    """Counts words into buckets, so texts that share words end up close together."""
    vector = [0.0] * DIMENSIONS
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIMENSIONS] += 1
    length = math.sqrt(sum(x * x for x in vector)) or 1
    return [x / length for x in vector]


def message_text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    return " ".join(part.get("text", "") for part in content or [])


class Model(Handler):
    """Answers "FIND: words" by calling the search tool and repeating what it returned.

    Any other message gets a fixed reply.
    """

    def do_GET(self):
        self.answer(
            {"object": "list", "data": [{"id": "fake-model", "object": "model"}]}
        )

    def do_POST(self):
        request = self.body()
        if self.path.endswith("/embeddings"):
            self.embeddings(request)
        else:
            self.chat(request)

    def embeddings(self, request):
        texts = (
            request["input"]
            if isinstance(request["input"], list)
            else [request["input"]]
        )
        data = [
            {"object": "embedding", "index": i, "embedding": embed(text)}
            for i, text in enumerate(texts)
        ]
        usage = {"prompt_tokens": 1, "total_tokens": 1}
        self.answer(
            {"object": "list", "model": request["model"], "usage": usage, "data": data}
        )

    def chat(self, request):
        query, reply = self.decide(request)
        finish = "tool_calls" if query else "stop"
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        base = {"id": "c1", "created": 1, "model": "fake-model"}
        message = {"role": "assistant", "content": reply}
        if query:
            call = {"name": "search", "arguments": json.dumps({"query": query})}
            call_id = f"call_{time.time_ns()}"
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"index": 0, "id": call_id, "type": "function", "function": call}
                ],
            }
        if not request.get("stream"):
            choice = {"index": 0, "finish_reason": finish, "message": message}
            self.answer(
                {
                    **base,
                    "object": "chat.completion",
                    "usage": usage,
                    "choices": [choice],
                }
            )
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("connection", "close")
        self.end_headers()
        first = {"choices": [{"index": 0, "delta": message, "finish_reason": None}]}
        last = {
            "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
            "usage": usage,
        }
        for chunk in (first, last):
            event = {**base, "object": "chat.completion.chunk", **chunk}
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")
        self.close_connection = True

    def decide(self, request):
        """Returns the words to search for, or else the reply."""
        messages = [m for m in request["messages"] if m["role"] != "system"]
        tools = {tool["function"]["name"] for tool in request.get("tools") or []}
        asked = [
            i
            for i, m in enumerate(messages)
            if m["role"] == "user" and "FIND:" in message_text(m)
        ]
        if not asked or not tools:
            return None, "Hello from the fake model"
        results = [
            message_text(m) for m in messages[asked[-1] + 1 :] if m["role"] == "tool"
        ]
        if results:
            return None, "TOOL RESULT: " + " ".join(results)[:6000]
        if "search" not in tools:
            return None, "NO SEARCH TOOL: " + ",".join(sorted(tools))
        question = message_text(messages[asked[-1]])
        return question.split("FIND:")[1].split("\n")[0].strip(), None


class Site(Handler):
    def do_GET(self):
        pages = json.loads(DATA_FILE.read_text())["site"]
        page = pages.get(self.path)
        if page is None:
            self.answer("not found", 404, "text/plain")
            return
        links = "".join(f'<p><a href="{path}">{path}</a></p>' for path in pages)
        main = f"<h1>{page['title']}</h1><p>{page['text']}</p>{links}"
        html = f"<html><head><title>{page['title']}</title></head><body><main>{main}</main></body></html>"
        self.answer(html, kind="text/html")


def post(path, body):
    headers = {
        "content-type": "application/json",
        "omni-caller-secret": CONNECTOR_SECRET,
    }
    request = urllib.request.Request(
        CONNECTOR_MANAGER + path, json.dumps(body).encode(), headers
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{path} {error.code} {error.read()[:300]}") from error


def sync(run_id, source_id):
    ids = {"sync_run_id": run_id, "source_id": source_id}

    def emit(kind, **fields):
        post("/sdk/events", {**ids, "event": {"type": kind, **ids, **fields}})

    try:
        data = json.loads(DATA_FILE.read_text())
        for group, members in data["groups"].items():
            emit(
                "group_membership_sync",
                group_email=group,
                group_name=group,
                member_emails=members,
            )
        for doc in data["docs"]:
            content = {
                "sync_run_id": run_id,
                "content": doc["text"],
                "content_type": "text/plain",
            }
            emit(
                "document_created",
                document_id=doc["id"],
                content_id=post("/sdk/content", content)["content_id"],
                permissions={
                    "public": False,
                    "users": [],
                    "groups": [],
                    **doc["permissions"],
                },
                metadata={
                    "title": doc["title"],
                    "author": "Test",
                    "content_type": "document",
                    "mime_type": "text/plain",
                    "url": f"http://{HOST}/{doc['id']}",
                },
            )
            post(f"/sdk/sync/{run_id}/scanned", {"count": 1})
        post(f"/sdk/sync/{run_id}/complete", {})
        print("synced", len(data["docs"]), flush=True)
    except Exception as error:
        print("sync failed:", error, flush=True)
        post(f"/sdk/sync/{run_id}/fail", {"error": str(error)})


class Connector(Handler):
    def do_GET(self):
        answers = {
            "/health": {"status": "healthy", "service": "testdocs"},
            "/manifest": MANIFEST,
        }
        self.answer(answers.get(self.path, {"running": False}))

    def do_POST(self):
        request = self.body()
        if self.path == "/sync":
            ids = (request["sync_run_id"], request["source_id"])
            threading.Thread(target=sync, args=ids).start()
            self.answer({"status": "started"})
        else:
            self.answer({"status": "ok"})


def keep_registered():
    while True:
        try:
            post("/sdk/register", MANIFEST)
            time.sleep(30)
        except Exception as error:
            print("register:", error, flush=True)
            time.sleep(5)


def serve(port, handler):
    ThreadingHTTPServer(("", port), handler).serve_forever()


threading.Thread(target=keep_registered, daemon=True).start()
threading.Thread(target=serve, args=(8001, Site), daemon=True).start()
threading.Thread(target=serve, args=(8002, Connector), daemon=True).start()
serve(8000, Model)
