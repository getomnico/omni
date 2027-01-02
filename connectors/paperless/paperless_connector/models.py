"""Data models for paperless-ngx API responses."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class PaperlessCustomField:
    name: str
    value: str | None


@dataclass
class PaperlessNote:
    note: str
    created: datetime | None
    user: str | None


@dataclass(frozen=True)
class PaperlessUser:
    id: int
    email: str | None
    is_superuser: bool
    can_view_documents: bool
    group_ids: frozenset[int]


@dataclass(frozen=True)
class PaperlessDocumentAccess:
    """Who a document belongs to and who it is shared with. An unowned document
    is open to all paperless-ngx users."""

    owner_id: int | None
    view_user_ids: frozenset[int]
    view_group_ids: frozenset[int]


@dataclass
class PaperlessDocument:
    id: int
    title: str
    content: str
    created: datetime | None
    added: datetime | None
    modified: datetime | None
    original_file_name: str | None
    custom_fields: list[PaperlessCustomField] = field(default_factory=list)
    notes: list[PaperlessNote] = field(default_factory=list)
    correspondent_name: str | None = None
    document_type_name: str | None = None
    storage_path_name: str | None = None
    archive_serial_number: int | None = None
    tag_names: list[str] = field(default_factory=list)
