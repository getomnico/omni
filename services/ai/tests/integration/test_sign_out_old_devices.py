"""The migration that signs out desktop devices allowed before the user's second factor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from ulid import ULID

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

MIGRATION = (
    Path(__file__).resolve().parents[4]
    / "services/migrations/149_sign_out_devices_older_than_second_factor.sql"
)


def days_ago(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


async def add_user(conn) -> str:
    user_id = str(ULID())
    await conn.execute(
        "INSERT INTO users (id, email, password_hash) VALUES ($1, $2, 'placeholder')",
        user_id,
        f"{user_id}@example.com",
    )
    return user_id


async def add_device(conn, user_id: str, age: int) -> str:
    device_id = str(ULID())
    await conn.execute(
        """
        INSERT INTO devices (id, user_id, name, platform, token_hash, created_at)
        VALUES ($1, $2, 'Laptop', 'linux', $3, $4)
        """,
        device_id,
        user_id,
        device_id.ljust(64, "0"),
        days_ago(age),
    )
    return device_id


async def test_only_devices_older_than_the_first_factor_are_signed_out(
    admin_transaction,
):
    conn = admin_transaction
    protected, unprotected = await add_user(conn), await add_user(conn)
    await conn.execute(
        "INSERT INTO user_totp (user_id, secret, created_at) VALUES ($1, '{}', $2)",
        protected,
        days_ago(2),
    )
    await conn.execute(
        """
        INSERT INTO user_passkeys (id, user_id, name, public_key, created_at)
        VALUES ($1, $2, 'Key', 'k', $3)
        """,
        str(ULID()),
        protected,
        days_ago(5),
    )
    old = await add_device(conn, protected, 6)
    await add_device(conn, protected, 4)
    await add_device(conn, protected, 1)
    await add_device(conn, unprotected, 6)

    await conn.execute(MIGRATION.read_text())

    revoked = await conn.fetch(
        "SELECT id FROM devices WHERE user_id = ANY($1) AND revoked_at IS NOT NULL",
        [protected, unprotected],
    )
    assert [row["id"] for row in revoked] == [old]
