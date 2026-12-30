"""Reads of the documents table on behalf of a user."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from asyncpg import Connection, Pool


@dataclass(frozen=True)
class DocumentRead:
    connection: Connection
    # Every query on documents must include this condition.
    filter: str


@asynccontextmanager
async def document_read(pool: Pool, user_email: str) -> AsyncIterator[DocumentRead]:
    """A transaction that can only read the documents that the user can read.

    The begin_document_read database function works out what those are. It also switches the
    transaction to a role for which Postgres hides all other documents, on installs where that
    role could be created. The searcher and the web app use the same function.

    Select documents by id with `id @@@ pdb.term_set($1::text[])`. With `id = ANY($1)`, Postgres
    goes through every document the user can read.
    """
    async with pool.acquire() as connection, connection.transaction():
        condition: str = await connection.fetchval(
            "SELECT begin_document_read($1)", user_email
        )
        yield DocumentRead(connection, condition)
