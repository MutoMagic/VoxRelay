import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock

from werkzeug.datastructures import Headers


@dataclass(frozen=True)
class Source:
    name: str
    ruleset: str | None = None
    method: str | None = None
    origin: str | None = None
    user_agent: str | None = None
    headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    _source: str | None = None

    def has_conditions(self) -> bool:
        return any(
            (self.method, self.origin, self.user_agent, self._source, self.headers)
        )


@dataclass(frozen=True)
class RecentRequest:
    method: str
    headers: Headers = field(repr=False)
    content: str
    seen: datetime
    query_source: str | None

    def registration(self) -> Source:
        return Source(
            "",
            method=self.method,
            origin=self.headers.get("Origin") or None,
            user_agent=self.headers.get("User-Agent") or None,
            _source=self.query_source,
        )


def matches_user_agent(pattern: str, value: str | None) -> bool:
    if value is None:
        return False
    if pattern.startswith("="):
        return value == pattern[1:]
    return pattern in value


def match_source(
    sources: tuple[Source, ...],
    entry: RecentRequest,
    logger: logging.Logger | None = None,
) -> Source | None:
    for source in sources:
        if not source.has_conditions():
            continue
        if source.method and source.method != entry.method:
            continue
        if source.origin and source.origin != entry.headers.get("Origin"):
            continue
        if source._source and source._source != entry.query_source:
            continue
        if source.user_agent and not matches_user_agent(
            source.user_agent, entry.headers.get("User-Agent")
        ):
            continue
        if any(entry.headers.get(key) != value for key, value in source.headers):
            continue
        if logger:
            logger.debug("命中 %s", source.name)
        return source
    if logger:
        logger.debug("未命中已登记来源")
    return None


class RecentRequests:
    LIMIT = 20

    def __init__(self) -> None:
        self._entries: deque[RecentRequest] = deque(maxlen=self.LIMIT)
        self._lock = Lock()

    def record(
        self, method: str, headers: Headers, text: str, query_source: str | None = None
    ) -> RecentRequest:
        # Detach the headers from Flask's request environment.
        entry = RecentRequest(
            method,
            Headers(list(headers)),
            " ".join(text.splitlines()).replace("\t", " "),
            datetime.now(),
            query_source or None,
        )
        with self._lock:
            self._entries.appendleft(entry)
        return entry

    def snapshot(self) -> tuple[RecentRequest, ...]:
        with self._lock:
            return tuple(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
