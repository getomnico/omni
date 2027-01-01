"""A small client for the web API, signed in as one person."""

import json
import time
from typing import Any

import requests
import urllib3

from common import wait_for

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PASSWORD = "Upgrade-test-4471!"
ACTION_HEADERS = {"x-sveltekit-action": "true", "accept": "application/json"}


class Omni:
    def __init__(self, base: str):
        self.base = base
        self.session = requests.Session()
        # The Compose install has a certificate that its own Caddy signed.
        self.session.verify = False
        self.session.headers["Origin"] = base

    def request(
        self, method: str, path: str, ok: tuple[int, ...] = (200,), **options: Any
    ) -> requests.Response:
        response = self.session.request(method, self.base + path, timeout=60, **options)
        if response.status_code not in ok:
            raise RuntimeError(
                f"{method} {path} {response.status_code} {response.text[:400]}"
            )
        return response

    def get(self, path: str) -> requests.Response:
        return self.request("GET", path)

    def post(self, path: str, body: object, ok: tuple[int, ...] = (200, 201)) -> Any:
        return self.request("POST", path, ok, json=body).json()

    def status(self, path: str, method: str = "GET", **options: Any) -> int:
        """The status code alone, for checks on what a person may not do."""
        response = self.session.request(
            method, self.base + path, timeout=60, allow_redirects=False, **options
        )
        return response.status_code

    def try_action(self, path: str, **form: str) -> dict[str, Any]:
        """Submits a SvelteKit form and returns its answer, which holds the outcome in `type`."""
        response = self.session.post(
            self.base + path,
            data=form,
            headers=ACTION_HEADERS,
            timeout=60,
            allow_redirects=False,
        )
        return response.json()

    def action(self, path: str, **form: str) -> dict[str, Any]:
        answer = self.try_action(path, **form)
        if answer["type"] not in ("success", "redirect"):
            raise RuntimeError(f"{path} {json.dumps(answer)[:400]}")
        return answer

    def sign_in(self, email: str, password: str = PASSWORD) -> None:
        self.action("/login", email=email, password=password)
        self.get("/api/chat/history")

    def provider_id(self, page: str, provider_type: str) -> str:
        """Finds a provider on an admin page.

        SvelteKit flattens page data: an object holds the positions of its values in one list.
        """
        first_line = self.get(f"{page}/__data.json").text.split("\n")[0]
        for node in json.loads(first_line)["nodes"]:
            data = (node or {}).get("data") or []
            for item in data:
                if (
                    isinstance(item, dict)
                    and {"id", "providerType"} <= item.keys()
                    and data[item["providerType"]] == provider_type
                ):
                    return data[item["id"]]
        raise RuntimeError(f"no {provider_type} provider on {page}")

    def search(self, query: str, mode: str = "fulltext") -> dict[str, str]:
        """Returns the title and id of every result."""
        # Results are cached for each person and query, so every search gets a word of its own.
        body = {"query": f"{query} zq{time.time_ns()}", "mode": mode, "limit": 50}
        results = self.post("/api/search", body)["results"]
        return {r["document"]["title"]: r["document"]["id"] for r in results}

    def source(self, source_id: str) -> dict[str, Any]:
        return next(s for s in self.get("/api/sources").json() if s["id"] == source_id)

    def sync(self, source_id: str) -> None:
        def started() -> bool:
            # Omni answers 404 until the connector has registered.
            path, body = f"/api/sources/{source_id}/sync", {"sync_mode": "full"}
            return (
                self.request("POST", path, (200, 202, 404), json=body).status_code
                != 404
            )

        wait_for("the connector to register", started, 90)
        time.sleep(3)

        def finished() -> bool:
            status = self.source(source_id)["syncStatus"]
            if status in ("failed", "cancelled"):
                raise RuntimeError(f"sync {status}: {self.source(source_id)}")
            return status == "completed"

        wait_for("a sync", finished, 180)

    def messages(self, chat_id: str) -> list[dict[str, Any]]:
        return self.get(f"/api/chat/{chat_id}/messages").json()

    def chat(
        self,
        text: str,
        chat_id: str | None = None,
        attachments: list[str] | None = None,
    ) -> tuple[str, str]:
        """Sends a message, waits for the answer, and returns the chat's id and all its text."""
        chat: str = chat_id or self.post("/api/chat", {})["chatId"]
        body: dict[str, object] = {"content": text}
        if attachments:
            body["attachmentIds"] = attachments
        self.post(f"/api/chat/{chat}/messages", body, ok=(200, 202))
        self.follow_stream(chat)

        def answered() -> list[dict[str, Any]] | None:
            messages = self.messages(chat)
            last = messages[-1]["message"]
            done = last["role"] == "assistant" and "tool_use" not in json.dumps(last)
            return messages if done else None

        messages = wait_for("a chat answer", answered, 60)
        return chat, json.dumps([m["message"] for m in messages])

    def follow_stream(self, chat_id: str) -> None:
        url = f"{self.base}/api/chat/{chat_id}/stream"
        try:
            with self.session.get(url, stream=True, timeout=90) as response:
                for line in response.iter_lines():
                    if line.startswith(b"event: end_of_stream"):
                        return
        except requests.exceptions.ReadTimeout:
            # The caller waits for the saved answer, which is what counts.
            return
