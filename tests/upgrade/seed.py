"""Fills a fresh install with people, sources, documents, chats and settings, through the web API."""

import json
from dataclasses import dataclass

from common import Database, wait_for
from omni import PASSWORD, Omni

FIXTURE = "http://fixture"
PEOPLE = {name: f"{name}@example.com" for name in ("admin", "alice", "bob")}


@dataclass
class Task:
    """A scheduled task that the install should have after the upgrade."""

    id: str
    owner: str
    name: str
    cron: str
    status: str


@dataclass
class Seeded:
    base: str
    testdocs_source: str
    web_source: str
    alice_chat: str
    upload: str
    skill: str
    api_key: str
    tasks: list[Task]


def seed(base: str, database: Database) -> Seeded:
    admin = Omni(base)
    admin.action(
        "/signup", email=PEOPLE["admin"], password=PASSWORD, confirmPassword=PASSWORD
    )
    admin.sign_in(PEOPLE["admin"])
    alice, bob = add_person(admin, "alice"), add_person(admin, "bob")
    add_models(admin)
    testdocs = add_source(admin, "Test docs", "testdocs", {})
    web_config = {
        "root_url": f"{FIXTURE}:8001/",
        "max_depth": 2,
        "max_pages": 5,
        "private_network": True,
    }
    web = add_source(admin, "Test site", "web", web_config)
    admin.sync(testdocs)
    admin.sync(web)
    wait_for("the documents", lambda: len(alice.search("upgradecheck")) >= 5, 120)

    alice_chat, text = alice.chat("FIND: saffron")
    if "salary review" not in text:
        raise RuntimeError(f"chat search didn't work on the old release: {text[:500]}")
    bob.chat("Hello")
    upload = alice.request(
        "POST",
        "/api/uploads",
        (200, 201),
        files={"file": ("note.txt", b"upgradecheck attachment nutmeg", "text/plain")},
    ).json()["id"]
    alice.chat("Please read the file", attachments=[upload])
    skill = alice.post(
        "/api/skills",
        {
            "name": "Weekly note",
            "description": "Writes the weekly note",
            "instructions": "Write three lines.",
            "visibility": "private",
        },
    )["id"]
    alice.post(
        "/api/memories",
        {
            "kind": "note",
            "subject": "Desk",
            "content": "Alice's desk is next to the walnut tree",
            "projectId": None,
        },
    )
    api_key = alice.post("/api/v1/api-keys", {"name": "upgrade"})
    seeded = Seeded(
        base=base,
        testdocs_source=testdocs,
        web_source=web,
        alice_chat=alice_chat,
        upload=upload,
        skill=skill,
        api_key=api_key["key"],
        tasks=add_tasks(admin, alice, bob),
    )
    wait_for_embeddings(database)
    return seeded


def add_person(admin: Omni, name: str) -> Omni:
    answer = admin.action(
        "/admin/settings/user-management?/createUser", email=PEOPLE[name], role="user"
    )
    data = json.loads(answer["data"])
    fields = next(
        item for item in data if isinstance(item, dict) and "password" in item
    )
    first_password = data[fields["password"]]
    person = Omni(admin.base)
    person.sign_in(PEOPLE[name], first_password)
    person.action(
        "/change-password",
        currentPassword=first_password,
        newPassword=PASSWORD,
        confirmPassword=PASSWORD,
    )
    person = Omni(admin.base)
    person.sign_in(PEOPLE[name])
    return person


def add_models(admin: Omni) -> None:
    llm, embeddings = "/admin/settings/llm", "/admin/settings/embeddings"
    admin.action(
        f"{llm}?/add",
        name="Fake",
        providerType="openai_compatible",
        apiUrl=f"{FIXTURE}:8000/v1",
        apiKey="sk-test-not-real",
    )
    provider = admin.provider_id(llm, "openai_compatible")
    for model, role in (("fake-model-2", "default"), ("fake-model-3", "secondary")):
        admin.action(
            f"{llm}?/addModel",
            providerId=provider,
            modelId=model,
            displayName=model,
            role=role,
        )
    admin.action(
        f"{embeddings}?/add",
        **{
            "providerType": "openai",
            "config.model": "fake-embed",
            "config.apiKey": "sk-test-not-real",
            "config.apiUrl": f"{FIXTURE}:8000/v1",
            "config.dimensions": "256",
        },
    )
    admin.action(
        f"{embeddings}?/setCurrent", id=admin.provider_id(embeddings, "openai")
    )


def add_source(
    admin: Omni, name: str, source_type: str, config: dict[str, object]
) -> str:
    body = {
        "scope": "org",
        "name": name,
        "sourceType": source_type,
        "config": config,
        "isActive": True,
    }

    def create() -> str | None:
        # A connector's source type is unknown until the connector has registered.
        response = admin.request("POST", "/api/sources", (200, 201, 400), json=body)
        return None if response.status_code == 400 else response.json()["id"]

    return wait_for(f"the {source_type} connector to register", create, 90)


def add_tasks(admin: Omni, alice: Omni, bob: Omni) -> list[Task]:
    """Schedules tasks. Omni 0.2.5 had agents instead, which 0.2.6 turned into tasks."""
    instructions = "FIND: upgradecheck"
    if alice.status("/api/scheduled-tasks", "POST", json={}) == 404:
        daily = {"scheduleType": "cron", "scheduleValue": "0 9 * * 1-5"}
        two_hours = {"scheduleType": "interval", "scheduleValue": "7200"}

        def agent(person: Omni, name: str, **fields: str) -> str:
            body = {"name": name, "instructions": instructions, **fields}
            return person.post("/api/agents", body)["id"]

        org = agent(admin, "Org report", agentType="org", **daily)
        return [
            Task(
                agent(alice, "Daily digest", **daily),
                "alice",
                "Daily digest",
                "0 9 * * 1-5",
                "active",
            ),
            Task(
                agent(bob, "Site check", **two_hours),
                "bob",
                "Site check",
                "0 */2 * * *",
                "active",
            ),
            Task(org, "admin", "Org report", "0 9 * * 1-5", "paused"),
        ]

    def task(person: Omni, owner: str, name: str, cron: str) -> Task:
        body = {
            "name": name,
            "instructions": instructions,
            "schedule": {"cron": cron, "timezone": "Europe/Berlin"},
        }
        return Task(
            person.post("/api/scheduled-tasks", body)["id"], owner, name, cron, "active"
        )

    return [
        task(alice, "alice", "Daily digest", "0 9 * * 1-5"),
        task(bob, "bob", "Site check", "0 */2 * * *"),
    ]


def wait_for_embeddings(database: Database) -> None:
    missing = (
        "select count(*) from documents d"
        " where not exists (select 1 from embeddings e where e.document_id = d.id)"
    )
    wait_for("embeddings", lambda: database.query(missing) == "0", 180)
