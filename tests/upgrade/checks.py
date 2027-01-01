"""Checks a seeded install through the web API, the way its users would notice a problem."""

import json
import time
from pathlib import Path
from typing import Any

import requests

from common import Database, Report, wait_for
from omni import Omni
from seed import PEOPLE, Seeded, wait_for_embeddings

ADMIN_PAGES = ("llm", "embeddings", "user-management", "integrations", "memory")
REFUSED = (403, 404)


class Checks:
    def __init__(
        self, seeded: Seeded, database: Database, docs_file: Path, report: Report
    ):
        self.seeded = seeded
        self.database = database
        self.docs_file = docs_file
        self.report = report
        self.people: dict[str, Omni] = {}

    def before_upgrade(self) -> None:
        """Proves that the old install works, so that a later failure comes from the upgrade."""
        self.report.group(self.sign_in)
        self.report.group(self.document_access)
        self.report.group(self.chats)
        self.report.group(self.saved_things)

    def after_upgrade(self) -> None:
        self.before_upgrade()
        self.report.group(self.scheduled_tasks)
        self.report.group(self.new_sync)
        self.report.step("checking access again, now with synced changes")
        self.report.group(self.document_access)
        self.report.group(self.chats)

    def data(self) -> dict[str, Any]:
        return json.loads(self.docs_file.read_text())

    def readable(self, name: str) -> set[str]:
        """The titles of the test documents that someone should be able to read."""
        data, email = self.data(), PEOPLE[name]

        def may_read(permissions: dict[str, Any]) -> bool:
            groups = permissions.get("groups", [])
            return (
                permissions.get("public", False)
                or email in permissions.get("users", [])
                or any(email in data["groups"][group] for group in groups)
            )

        return {doc["title"] for doc in data["docs"] if may_read(doc["permissions"])}

    def sign_in(self) -> None:
        for name, email in PEOPLE.items():
            self.people[name] = Omni(self.seeded.base)
            self.people[name].sign_in(email)
        self.report.check("everyone can sign in with their password", True)
        answer = Omni(self.seeded.base).try_action(
            "/login", email=PEOPLE["alice"], password="wrong-pass-1"
        )
        self.report.check(
            "a wrong password is refused", answer["type"] == "failure", answer
        )

    def document_access(self) -> None:
        data = self.data()
        site = {page["title"] for page in data["site"].values()}
        rows = self.database.query(
            "select external_id, id from documents where external_id like 'd-%'"
        )
        ids = dict(row.split("|") for row in rows.splitlines())
        wrong: list[str] = []
        for name, person in self.people.items():
            readable = self.readable(name)
            for mode in ("fulltext", "semantic", "hybrid"):
                found, expected = (
                    set(person.search("upgradecheck", mode)),
                    readable | site,
                )
                self.report.check(
                    f"{mode} search finds what {name} may read, and nothing else",
                    found == expected,
                    {"missing": expected - found, "leaked": found - expected},
                )
            for doc in data["docs"]:
                allowed = doc["title"] in readable
                status = person.status(f"/api/documents/{ids[doc['id']]}")
                if (status == 200) != allowed:
                    wrong.append(f"{name} opening {doc['title']}: {status}")
                own_word = doc["text"].split()[1]
                if (
                    doc["title"] in person.search(f"upgradecheck {own_word}")
                ) != allowed:
                    wrong.append(f"{name} searching for {doc['title']}")
        self.report.check(
            "each document opens only for the people who may read it", not wrong, wrong
        )

    def chats(self) -> None:
        every_title = {doc["title"] for doc in self.data()["docs"]}
        for name, person in self.people.items():
            _, text = person.chat(f"FIND: upgradecheck zq{time.time_ns()}")
            found = {title for title in every_title if title in text}
            self.report.check(
                f"chat search uses what {name} may read, and nothing else",
                "TOOL RESULT" in text and found == self.readable(name),
                {"found": found, "answer": text[-600:]},
            )
        alice, chat = self.people["alice"], self.seeded.alice_chat
        history = json.dumps(alice.messages(chat))
        self.report.check(
            "an old chat is still there", "salary review" in history, history[-400:]
        )
        _, text = alice.chat("FIND: cardamom", chat_id=chat)
        self.report.check(
            "an old chat can go on", "Finance forecast" in text, text[-400:]
        )
        status = self.people["bob"].status(f"/api/chat/{chat}/messages")
        self.report.check("nobody else can open that chat", status in REFUSED, status)

    def saved_things(self) -> None:
        admin, alice, bob = (self.people[name] for name in ("admin", "alice", "bob"))
        upload = f"/api/uploads/{self.seeded.upload}"
        self.report.check(
            "an uploaded file is kept", "note.txt" in alice.get(upload).text
        )
        status = bob.status(upload)
        self.report.check("nobody else can open that file", status in REFUSED, status)
        self.report.check(
            "a skill is kept", self.seeded.skill in alice.get("/api/skills").text
        )

        response = requests.post(
            f"{self.seeded.base}/api/v1/search",
            json={"query": f"upgradecheck zq{time.time_ns()}"},
            headers={"Authorization": f"Bearer {self.seeded.api_key}"},
            verify=False,
            timeout=60,
        )
        self.report.check(
            "an API key finds what its owner may read, and nothing else",
            "Alice salary" in response.text and "Bob travel" not in response.text,
            f"{response.status_code} {response.text[:400]}",
        )
        sources = (self.seeded.testdocs_source, self.seeded.web_source)
        active = [admin.source(source)["isActive"] for source in sources]
        self.report.check("the sources are kept and active", all(active), active)
        statuses = {
            page: admin.status(f"/admin/settings/{page}") for page in ADMIN_PAGES
        }
        self.report.check(
            "the admin pages open", set(statuses.values()) == {200}, statuses
        )
        status = alice.status("/admin/settings/llm")
        self.report.check("a member can't open them", status in (302, 303, 403), status)

    def scheduled_tasks(self) -> None:
        rows = self.database.query(
            "select id, name, cron, status, next_run_at is not null from scheduled_tasks"
        )
        found = set(rows.splitlines())
        for task in self.seeded.tasks:
            waiting = "t" if task.status == "active" else "f"
            expected = f"{task.id}|{task.name}|{task.cron}|{task.status}|{waiting}"
            self.report.check(f"the task {task.name} is kept", expected in found, found)

        alice, bob = self.people["alice"], self.people["bob"]
        own = next(task for task in self.seeded.tasks if task.owner == "alice")
        run = f"/api/scheduled-tasks/{own.id}/run"
        status = bob.status(run, "POST", json={})
        self.report.check("nobody else can run a task", status in REFUSED, status)
        alice.request("POST", run, (200, 201, 202, 204), json={})
        messages = (
            "select string_agg(m.message::text, ' ') from chat_messages m"
            " join chats c on c.id = m.chat_id"
            " join scheduled_task_runs r on r.id = c.scheduled_run_id"
            f" where r.task_id = '{own.id}'"
        )

        def result() -> str | None:
            text = self.database.query(messages)
            return text if "TOOL RESULT" in text else None

        text = wait_for("the task's run", result, 120)
        every_title = {doc["title"] for doc in self.data()["docs"]}
        found_titles = {title for title in every_title if title in text}
        self.report.check(
            "a task finds what its owner may read, and nothing else",
            found_titles == self.readable("alice"),
            found_titles,
        )

    def new_sync(self) -> None:
        """Changes the test content: one new document, one new page, and bob leaves a group."""
        data = self.data()
        data["docs"].append(
            {
                "id": "d-new",
                "title": "Written after",
                "text": "upgradecheck sumac note written later for alice",
                "permissions": {"users": [PEOPLE["alice"]]},
            }
        )
        data["groups"]["everyone@example.com"] = [PEOPLE["alice"]]
        data["site"]["/new"] = {
            "title": "New page",
            "text": "upgradecheck page about fennel",
        }
        self.docs_file.write_text(json.dumps(data))
        admin, alice = self.people["admin"], self.people["alice"]
        admin.sync(self.seeded.testdocs_source)
        admin.sync(self.seeded.web_source)
        new = {"Written after", "New page"}
        wait_for(
            "new documents", lambda: new <= alice.search("upgradecheck").keys(), 120
        )
        wait_for_embeddings(self.database)
        self.report.check("a sync works and its documents are indexed", True)
