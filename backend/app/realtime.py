"""Real-time push to logged-in clients over WebSocket."""

import asyncio
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket

from app.models import CITIZEN, LANGUAGES, OPERATOR
from app.services import language, push
from app.services.witnesses import LocationStore


class PerLanguage(dict):
    """One payload per language ("bg", "en"): each connection gets the one of its user's language."""

    @classmethod
    def build(cls, make) -> "PerLanguage":
        return cls({lang: make(lang) for lang in LANGUAGES})


@dataclass(eq=False)
class Connection:
    """One open WebSocket and the user behind it. Compared by identity, so it can be removed safely."""

    websocket: WebSocket
    user_id: int
    role: str
    team_id: int | None


class ConnectionManager:
    """Keeps the open connections and sends events to groups of them."""

    def __init__(self) -> None:
        self.connections: list[Connection] = []
        self.locations = LocationStore()

    async def connect(self, conn: Connection) -> None:
        await conn.websocket.accept()
        self.connections.append(conn)

    def disconnect(self, conn: Connection) -> None:
        if conn in self.connections:
            self.connections.remove(conn)
        # A citizen's location is only kept while they have at least one open connection,
        # unless they allowed notifications: then they can still be asked as a witness until the
        # location expires (LOCATION_MAX_AGE_MIN).
        if conn.role == CITIZEN and not self.is_connected(conn.user_id):
            if not push.keeps_location_after_close(conn.user_id):
                self.locations.remove(conn.user_id)

    def is_connected(self, user_id: int) -> bool:
        """Whether the user has at least one open connection."""
        return any(c.user_id == user_id for c in self.connections)

    async def _send(self, targets: Iterable[Connection], event: str, data: Any) -> None:
        """Send one event to all targets at once. Connections that fail are dropped."""
        targets = list(targets)
        if not targets:
            return
        sent_at = time.time() * 1000

        def message(conn: Connection) -> dict:
            payload = data[language.of(conn.user_id)] if isinstance(data, PerLanguage) else data
            return {"event": event, "data": payload, "sent_at": sent_at}

        results = await asyncio.gather(
            *(conn.websocket.send_json(message(conn)) for conn in targets),
            return_exceptions=True,
        )
        for conn, result in zip(targets, results):
            if isinstance(result, Exception):
                self.disconnect(conn)

    async def to_operators(self, event: str, data: Any) -> None:
        await self._send([c for c in self.connections if c.role == OPERATOR], event, data)

    async def to_user(self, user_id: int, event: str, data: Any) -> None:
        await self._send([c for c in self.connections if c.user_id == user_id], event, data)

    async def to_users(self, user_ids: set[int], event: str, data: Any) -> None:
        await self._send([c for c in self.connections if c.user_id in user_ids], event, data)

    async def to_team(self, team_id: int, event: str, data: Any) -> None:
        await self._send([c for c in self.connections if c.team_id == team_id], event, data)

    def online_count(self) -> dict[str, int]:
        """Number of open connections per role."""
        return dict(Counter(c.role for c in self.connections))


manager = ConnectionManager()
