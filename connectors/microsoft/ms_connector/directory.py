"""Publishes the Entra ID user directory as person events."""

import hashlib
import logging
import re
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from omni_connector import DirectoryTier, PersonSyncRecord, SyncContext, SyncMode

from .graph_client import GraphAPIError, GraphClient

logger = logging.getLogger(__name__)

PEOPLE_STATE_KEY = "directory_people"

# Guest UPNs (`jane_example.com#EXT#@tenant.onmicrosoft.com`) are not mailboxes.
_EMAIL_PATTERN = re.compile(r"[^@\s#]+@[^@\s#]+\.[^@\s#]+")


def _blank_to_none(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        return None
    return value


OptionalText = Annotated[str | None, BeforeValidator(_blank_to_none)]


class EmployeeOrgData(BaseModel):
    division: OptionalText = None
    cost_center: OptionalText = Field(default=None, alias="costCenter")


class ManagerRef(BaseModel):
    id: str


class DirectoryUser(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    account_enabled: bool = Field(alias="accountEnabled")
    mail: OptionalText = None
    user_principal_name: OptionalText = Field(default=None, alias="userPrincipalName")
    display_name: OptionalText = Field(default=None, alias="displayName")
    given_name: OptionalText = Field(default=None, alias="givenName")
    surname: OptionalText = None
    job_title: OptionalText = Field(default=None, alias="jobTitle")
    department: OptionalText = None
    company_name: OptionalText = Field(default=None, alias="companyName")
    office_location: OptionalText = Field(default=None, alias="officeLocation")
    employee_id: OptionalText = Field(default=None, alias="employeeId")
    employee_type: OptionalText = Field(default=None, alias="employeeType")
    employee_org_data: EmployeeOrgData | None = Field(
        default=None, alias="employeeOrgData"
    )
    manager: ManagerRef | None = None

    @property
    def email(self) -> str | None:
        if self.mail:
            return self.mail.strip().lower()
        upn = self.user_principal_name
        if upn and _EMAIL_PATTERN.fullmatch(upn):
            return upn.lower()
        return None

    def to_person(self, email: str) -> PersonSyncRecord:
        org = self.employee_org_data
        return PersonSyncRecord(
            external_id=self.id,
            email=email,
            display_name=self.display_name,
            given_name=self.given_name,
            surname=self.surname,
            job_title=self.job_title,
            department=self.department,
            division=org.division if org else None,
            company_name=self.company_name,
            office_location=self.office_location,
            employee_id=self.employee_id,
            employee_type=self.employee_type,
            cost_center=org.cost_center if org else None,
            manager_external_id=self.manager.id if self.manager else None,
            directory_tier=DirectoryTier.IDENTITY_PROVIDER,
        )


class SentPerson(BaseModel):
    email: str
    fingerprint: str


class PeopleState(BaseModel):
    """What the last run published, keyed by Graph user ID."""

    users: dict[str, SentPerson]


def _fingerprint(person: PersonSyncRecord) -> str:
    return hashlib.sha256(person.model_dump_json().encode()).hexdigest()


async def sync_people(client: GraphClient, ctx: SyncContext) -> None:
    """Emit person events for the tenant's users.

    A full sync resends everyone; other runs only send what changed. A failure
    to read the directory is logged and does not fail the document sync.
    """
    try:
        users = [
            DirectoryUser.model_validate(raw)
            for raw in await client.list_directory_users()
        ]
    except (GraphAPIError, ValidationError) as e:
        logger.warning("Failed to read the user directory, skipping people sync: %s", e)
        return

    raw_state = ctx.connector_state.get(PEOPLE_STATE_KEY)
    previous = PeopleState.model_validate(raw_state) if raw_state is not None else None
    resend_all = previous is None or ctx.sync_mode == SyncMode.FULL

    active: dict[str, PersonSyncRecord] = {}
    disabled_emails: set[str] = set()
    without_email = 0
    for user in users:
        email = user.email
        if email is None:
            without_email += 1
        elif user.account_enabled:
            active[user.id] = user.to_person(email)
        else:
            disabled_emails.add(email)

    current = PeopleState(
        users={
            user_id: SentPerson(email=person.email, fingerprint=_fingerprint(person))
            for user_id, person in active.items()
        }
    )

    gone = {sent.email for sent in previous.users.values()} if previous else set()
    if resend_all:
        gone |= disabled_emails
    gone -= {person.email for person in active.values()}
    for email in sorted(gone):
        await ctx.emit_person_deleted(email)

    sent_count = 0
    for user_id, person in active.items():
        if not resend_all and previous.users.get(user_id) == current.users[user_id]:
            continue
        await ctx.emit_person_sync(person)
        sent_count += 1

    # The state must never get ahead of the events it describes.
    await ctx.flush()
    await ctx.save_connector_state(
        {**ctx.connector_state, PEOPLE_STATE_KEY: current.model_dump()}
    )

    logger.info(
        "People sync complete: %d users, %d sent, %d removed, %d skipped without email",
        len(users),
        sent_count,
        len(gone),
        without_email,
    )
