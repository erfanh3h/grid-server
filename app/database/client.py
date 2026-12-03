"""MongoDB async connection manager using PyMongo AsyncMongoClient."""

import logging
from dataclasses import dataclass

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from app.config.settings import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DatabaseTopologyStatus:
    """Snapshot of MongoDB connectivity and replica-set readiness."""

    connected: bool
    is_replica_set: bool
    replica_set_name: str | None
    primary: bool
    error: str | None = None


class MongoDatabaseManager:
    """Owns the AsyncMongoClient lifecycle and exposes health/readiness probes."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: AsyncMongoClient | None = None

    @property
    def client(self) -> AsyncMongoClient:
        if self._client is None:
            raise RuntimeError("MongoDatabaseManager is not connected.")
        return self._client

    @property
    def database(self) -> AsyncDatabase:
        return self.client[self._settings.mongodb_db_name]

    async def connect(self) -> None:
        """Create AsyncMongoClient and verify initial connectivity."""
        self._client = AsyncMongoClient(
            self._settings.mongodb_uri,
            serverSelectionTimeoutMS=self._settings.mongodb_server_selection_timeout_ms,
        )
        status = await self.check_topology()
        if not status.connected:
            logger.warning(
                "MongoDB unreachable during startup",
                extra={"error": status.error, "db_name": self._settings.mongodb_db_name},
            )
        else:
            logger.info(
                "Connected to MongoDB",
                extra={
                    "db_name": self._settings.mongodb_db_name,
                    "is_replica_set": status.is_replica_set,
                    "replica_set_name": status.replica_set_name,
                },
            )
            if self._settings.mongodb_require_replica_set and not status.is_replica_set:
                raise RuntimeError(
                    "MONGODB_REQUIRE_REPLICA_SET=true, but connected MongoDB is standalone."
                )

    async def close(self) -> None:
        """Close the AsyncMongoClient cleanly on shutdown."""
        if self._client is not None:
            await self._client.close()
            self._client = None
            logger.info("MongoDB connection closed")

    async def check_topology(self) -> DatabaseTopologyStatus:
        """Ping MongoDB and inspect `hello` output for replica-set readiness."""
        if self._client is None:
            return DatabaseTopologyStatus(
                connected=False,
                is_replica_set=False,
                replica_set_name=None,
                primary=False,
                error="Client not initialized",
            )
        try:
            await self._client.admin.command("ping")
            hello = await self._client.admin.command("hello")
            set_name = hello.get("setName")
            return DatabaseTopologyStatus(
                connected=True,
                is_replica_set=bool(set_name),
                replica_set_name=set_name,
                primary=bool(hello.get("isWritablePrimary", False)),
            )
        except PyMongoError as exc:
            return DatabaseTopologyStatus(
                connected=False,
                is_replica_set=False,
                replica_set_name=None,
                primary=False,
                error=str(exc),
            )
