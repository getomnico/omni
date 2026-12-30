"""OmniTestHarness — manages testcontainers for integration tests."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import pathlib
import socket
import subprocess
import threading
import time

import asyncpg
import uvicorn
from fastapi import FastAPI, Request
from testcontainers.core.container import DockerContainer
from testcontainers.redis import RedisContainer

from .seed import SeedHelper

logger = logging.getLogger(__name__)

PARADEDB_IMAGE = "paradedb/paradedb:0.24.0-pg17"
POSTGRES_USER = "omni"
POSTGRES_PASSWORD = "omni_password"
POSTGRES_DB = "omni_test"

ENCRYPTION_KEY = "test_master_key_that_is_long_enough_32_chars"
ENCRYPTION_SALT = "test_salt_16_chars"
WEB_SERVICE_SECRET = "test-web-secret-0123456789abcdef0123"
# For tests that call the connector manager the way the web app does.
WEB_CALLER_HEADERS = {"Omni-Caller-Secret": WEB_SERVICE_SECRET}
CONNECTOR_SECRETS_KEY = "test-connector-secrets-key-0123456789"


def connector_secret(connector_id: str) -> str:
    """The CONNECTOR_SECRET that the harness's connector manager accepts for a connector."""

    def digest(value: str) -> str:
        return hashlib.sha256(f"{CONNECTOR_SECRETS_KEY}:{value}".encode()).hexdigest()

    return f"{connector_id}.{digest(digest(connector_id))}"


def _find_project_root() -> pathlib.Path:
    """Walk up from this file to find the repo root (contains Cargo.toml)."""
    current = pathlib.Path(__file__).resolve()
    for parent in [current] + list(current.parents):
        if (parent / "Cargo.toml").exists():
            return parent
    raise RuntimeError("Cannot find project root (no Cargo.toml found)")


class _StandInAIService:
    """Answers the connector manager's text extraction calls without a real AI service.

    Text files come back as they are, and other files come back without text.
    """

    def __init__(self) -> None:
        app = FastAPI()

        @app.post("/extract")
        async def extract(request: Request) -> dict[str, str]:
            async with request.form() as form:
                data = await form["file"].read()
                is_text = str(form["mime_type"]).startswith("text/")
            return {"text": data.decode() if is_text else ""}

        self._socket = socket.socket()
        self._socket.bind(("0.0.0.0", 0))
        self.port: int = self._socket.getsockname()[1]
        self._server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._socket]}, daemon=True
        )

    def start(self) -> None:
        self._thread.start()
        while not self._server.started:
            if not self._thread.is_alive():
                raise RuntimeError("The stand-in AI service did not start")
            time.sleep(0.05)

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


class OmniTestHarness:
    """Manages ParadeDB, Redis, and connector-manager containers for integration tests.

    Two-phase startup:
      1. start_infra() — ParadeDB + Redis, runs SQL migrations
      2. start_connector_manager(connector_env_vars) — connector-manager container
    """

    def __init__(self) -> None:
        self._project_root = _find_project_root()
        self._pg_container: DockerContainer | None = None
        self._redis_container: RedisContainer | None = None
        self._cm_container: DockerContainer | None = None
        self._ai_service: _StandInAIService | None = None
        self._db_pool: asyncpg.Pool | None = None
        self._pg_port: int = 0
        self._redis_port: int = 0
        self._cm_port: int = 0

    @property
    def db_pool(self) -> asyncpg.Pool:
        assert self._db_pool is not None, "Call start_infra() first"
        return self._db_pool

    @property
    def connector_manager_url(self) -> str:
        assert self._cm_port, "Call start_connector_manager() first"
        return f"http://localhost:{self._cm_port}"

    @property
    def redis_url(self) -> str:
        assert self._redis_port, "Call start_infra() first"
        return f"redis://localhost:{self._redis_port}"

    def seed(self) -> SeedHelper:
        return SeedHelper(self.db_pool)

    async def start_infra(self) -> None:
        """Start ParadeDB + Redis, run migrations."""
        self._pg_container = (
            DockerContainer(PARADEDB_IMAGE)
            .with_exposed_ports(5432)
            .with_env("POSTGRES_DB", POSTGRES_DB)
            .with_env("POSTGRES_USER", POSTGRES_USER)
            .with_env("POSTGRES_PASSWORD", POSTGRES_PASSWORD)
        )
        self._pg_container.start()
        self._pg_port = int(self._pg_container.get_exposed_port(5432))

        self._redis_container = RedisContainer()
        self._redis_container.start()
        self._redis_port = int(self._redis_container.get_exposed_port(6379))

        dsn = (
            f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}"
            f"@localhost:{self._pg_port}/{POSTGRES_DB}"
        )
        self._db_pool = await self._connect_when_ready(dsn)

        await self._run_migrations()
        await self._drop_encryption_constraint()

    async def _connect_when_ready(self, dsn: str, timeout: float = 60) -> asyncpg.Pool:
        """Connect once the database has started.

        ParadeDB restarts during its first start, and only listens on the network
        after that, so a connection that works means it is ready.
        """
        deadline = time.monotonic() + timeout
        while True:
            try:
                return await asyncpg.create_pool(
                    dsn, min_size=2, max_size=10, ssl="disable"
                )
            except (
                OSError,
                asyncpg.ConnectionDoesNotExistError,
                asyncpg.CannotConnectNowError,
            ):
                if time.monotonic() > deadline:
                    raise
                await asyncio.sleep(0.5)

    async def start_connector_manager(
        self,
        connector_env_vars: dict[str, str] | None = None,
        *,
        wait_for_connector: bool = True,
    ) -> None:
        """Build and start the connector-manager Docker container.

        Pass wait_for_connector=False if the connector starts after the manager.
        """
        pg_host = self._host_accessible_address()
        self._ai_service = _StandInAIService()
        self._ai_service.start()

        env = {
            "DATABASE_HOST": pg_host,
            "DATABASE_PORT": str(self._pg_port),
            "DATABASE_USERNAME": POSTGRES_USER,
            "DATABASE_PASSWORD": POSTGRES_PASSWORD,
            "DATABASE_NAME": POSTGRES_DB,
            "REDIS_URL": f"redis://{pg_host}:{self._redis_port}",
            "PORT": "8090",
            "AI_SERVICE_URL": f"http://{pg_host}:{self._ai_service.port}",
            "WEB_SERVICE_SECRET": WEB_SERVICE_SECRET,
            "AI_SERVICE_SECRET": "test-ai-secret-0123456789abcdef01234",
            "CONNECTOR_MANAGER_SERVICE_SECRET": "test-manager-secret-0123456789abcdef",
            "CONNECTOR_SECRETS_KEY": CONNECTOR_SECRETS_KEY,
            "ENCRYPTION_KEY": ENCRYPTION_KEY,
            "ENCRYPTION_SALT": ENCRYPTION_SALT,
            "SCHEDULER_INTERVAL_SECONDS": "3600",
            "STALE_SYNC_TIMEOUT_MINUTES": "60",
            "MAX_CONCURRENT_SYNCS": "10",
            "MAX_CONCURRENT_SYNCS_PER_TYPE": "5",
        }
        if connector_env_vars:
            env.update(connector_env_vars)

        image_tag = self._build_connector_manager_image()

        self._cm_container = DockerContainer(image_tag).with_exposed_ports(8090)
        for k, v in env.items():
            self._cm_container = self._cm_container.with_env(k, v)

        # Allow container to reach host services (ParadeDB, Redis, connector)
        self._cm_container.with_kwargs(
            extra_hosts={"host.docker.internal": "host-gateway"}
        )

        self._cm_container.start()
        self._cm_port = int(self._cm_container.get_exposed_port(8090))

        self._wait_for_cm_healthy()
        os.environ["CONNECTOR_MANAGER_URL"] = self.connector_manager_url
        if wait_for_connector:
            # The manager health-checks connectors during registration, so it
            # may briefly serve requests before the connector is registered;
            # sync-triggering tests must not race that window.
            await self._wait_for_connector_registration()

    async def _wait_for_connector_registration(self, timeout: float = 60) -> None:
        """Wait until at least one connector is registered with the manager.

        The test harness runs exactly one connector, so a non-empty connector
        list means that connector's manifest has been accepted.
        """
        import httpx

        url = f"{self.connector_manager_url}/connectors"
        deadline = time.monotonic() + timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                async with httpx.AsyncClient(timeout=2) as client:
                    response = await client.get(url, headers=WEB_CALLER_HEADERS)
                if response.status_code == 200 and isinstance(response.json(), list):
                    if response.json():
                        logger.info("Connector registered with connector-manager")
                        return
            except Exception as e:
                last_error = e
            await asyncio.sleep(0.5)
        raise TimeoutError(
            f"Connector did not register with connector-manager within {timeout}s: "
            f"{last_error}"
        )

    def _build_connector_manager_image(self) -> str:
        """Build the connector-manager Docker image and return the tag."""
        tag = "omni-connector-manager:test"
        logger.info(
            "Building connector-manager image (this may take a while on first run)..."
        )
        # The CLI, unlike the Docker SDK, builds with BuildKit and only asks for
        # registry credentials when it needs them.
        build = subprocess.run(
            [
                "docker",
                "build",
                "--file",
                "services/connector-manager/Dockerfile",
                "--build-arg",
                "BUILD_MODE=debug",
                "--tag",
                tag,
                ".",
            ],
            cwd=self._project_root,
            capture_output=True,
            text=True,
        )
        if build.returncode != 0:
            raise RuntimeError(
                f"Could not build the connector-manager image:\n{build.stderr[-4000:]}"
            )
        return tag

    def _wait_for_cm_healthy(self, timeout: float = 60) -> None:
        """Poll the connector-manager /health endpoint until it responds."""
        import httpx

        url = f"{self.connector_manager_url}/health"
        deadline = time.monotonic() + timeout
        last_err = None
        while time.monotonic() < deadline:
            try:
                resp = httpx.get(url, timeout=2)
                if resp.status_code == 200:
                    logger.info("Connector-manager is healthy")
                    return
            except Exception as e:
                last_err = e
            time.sleep(0.5)
        raise TimeoutError(
            f"Connector-manager did not become healthy within {timeout}s: {last_err}"
        )

    def _host_accessible_address(self) -> str:
        """Return the hostname containers can use to reach host services."""
        return "host.docker.internal"

    async def _run_migrations(self) -> None:
        """Execute all SQL migration files in sorted order."""
        migration_dir = self._project_root / "services" / "migrations"
        if not migration_dir.exists():
            raise RuntimeError(f"Migration directory not found: {migration_dir}")

        sql_files = sorted(migration_dir.glob("*.sql"))
        logger.info("Running %d migrations...", len(sql_files))

        for sql_file in sql_files:
            sql = sql_file.read_text()
            try:
                await self._db_pool.execute(sql)
            except Exception as e:
                logger.warning("Migration %s had an issue: %s", sql_file.name, e)

    async def _drop_encryption_constraint(self) -> None:
        """Drop the encryption CHECK constraint so we can store plain credentials in tests."""
        await self._db_pool.execute(
            "ALTER TABLE service_credentials "
            "DROP CONSTRAINT IF EXISTS service_credentials_encrypted_check"
        )

    async def teardown(self) -> None:
        """Stop all containers and close connections."""
        if self._db_pool:
            await self._db_pool.close()
        if self._cm_container:
            self._cm_container.stop()
        if self._ai_service:
            self._ai_service.stop()
        if self._redis_container:
            self._redis_container.stop()
        if self._pg_container:
            self._pg_container.stop()
