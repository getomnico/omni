"""Read-only DB access for email provider configuration."""

import json
import logging
import os
from dataclasses import dataclass
from typing import Literal, Optional, Union

from asyncpg import Pool

from crypto import decrypt_config
from db.connection import get_db_pool

logger = logging.getLogger(__name__)


@dataclass
class ACSConfig:
    type: Literal["acs"]
    connection_string: str
    sender_address: str


@dataclass
class ResendConfig:
    type: Literal["resend"]
    api_key: str
    from_email: str


@dataclass
class SMTPConfig:
    type: Literal["smtp"]
    host: str
    from_email: str
    port: int = 587
    user: Optional[str] = None
    password: Optional[str] = None
    secure: bool = False
    # Set when the config comes from EMAIL_SMTP_* instead of a connected provider.
    from_env: bool = False


EmailProviderConfig = Union[ACSConfig, ResendConfig, SMTPConfig]


def _parse_config(provider_type: str, config: dict) -> EmailProviderConfig:
    if provider_type == "acs":
        return ACSConfig(
            type="acs",
            connection_string=config["connectionString"],
            sender_address=config["senderAddress"],
        )
    elif provider_type == "resend":
        return ResendConfig(
            type="resend",
            api_key=config["apiKey"],
            from_email=config["fromEmail"],
        )
    elif provider_type == "smtp":
        return SMTPConfig(
            type="smtp",
            host=config["host"],
            from_email=config["fromEmail"],
            port=config.get("port", 587),
            user=config.get("user"),
            password=config.get("password"),
            secure=config.get("secure", False),
        )
    else:
        raise ValueError(f"Unknown email provider type: {provider_type}")


def get_env_email_config() -> Optional[SMTPConfig]:
    """The bootstrap default sender from EMAIL_SMTP_* and EMAIL_FROM.

    Not the main way to configure email: admins connect providers in the UI, and a connected
    provider always wins. This only applies when none is connected, so a deployment
    can send email before any admin has set anything up. See AGENTS.md, "Email".
    """
    host = os.environ.get("EMAIL_SMTP_HOST")
    from_email = os.environ.get("EMAIL_FROM")
    if not host or not from_email:
        return None
    try:
        port = int(os.environ.get("EMAIL_SMTP_PORT") or 587)
    except ValueError:
        port = 587
    return SMTPConfig(
        type="smtp",
        host=host,
        from_email=from_email,
        port=port,
        user=os.environ.get("EMAIL_SMTP_USER") or None,
        password=os.environ.get("EMAIL_SMTP_PASSWORD") or None,
        secure=os.environ.get("EMAIL_SMTP_SECURE") == "true",
        from_env=True,
    )


async def can_send_email(pool: Optional[Pool] = None) -> bool:
    """Whether there is a provider, connected or from the environment."""
    pool = pool or await get_db_pool()
    connected = await pool.fetchval(
        "SELECT EXISTS (SELECT 1 FROM email_providers WHERE is_current AND NOT is_deleted)"
    )
    return connected or get_env_email_config() is not None


async def get_current_email_provider(
    pool: Optional[Pool] = None,
) -> Optional[EmailProviderConfig]:
    if not pool:
        pool = await get_db_pool()

    row = await pool.fetchrow(
        """
        SELECT provider_type, config
        FROM email_providers
        WHERE is_current = true AND is_deleted = false
        LIMIT 1
        """
    )

    if not row:
        # No provider connected in the admin UI: use the bootstrap default, if one is set.
        return get_env_email_config()

    config = row["config"]
    if isinstance(config, str):
        config = json.loads(config)
    config = decrypt_config(config)

    return _parse_config(row["provider_type"], config)
