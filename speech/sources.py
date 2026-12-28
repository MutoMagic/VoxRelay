import logging
import secrets
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from hashlib import blake2b
from threading import Lock
from urllib.parse import urlsplit

from werkzeug.datastructures import Headers


@dataclass(frozen=True)
class Source:
    name: str
    ruleset: str | None = None
    method: str | None = None
    origin: str | None = None
    product: str | None = None
    headers: tuple[tuple[str, str], ...] = ()


def ua_product(user_agent: str) -> str:
    return user_agent.strip().partition(" ")[0].partition("/")[0]


# Recheck custom conditions after edits without retaining cookies or credentials.
_HEADER_KEY = secrets.token_bytes(32)


def _fingerprint(value: str) -> bytes:
    return blake2b(value.encode(), key=_HEADER_KEY).digest()


@dataclass(frozen=True)
class RecentRequest:
    method: str
    name: str | None
    origin: str | None
    product: str | None
    headers: dict[str, bytes]
    content: str
    seen: datetime
    candidate: Source


def match_source(
    sources: tuple[Source, ...],
    entry: RecentRequest,
    logger: logging.Logger | None = None,
) -> Source | None:
    if entry.name is not None:
        match = next((s for s in sources if s.name == entry.name), None)
        if logger:
            logger.debug(
                "按 X-VoxRelay-Source=%s %s",
                entry.name,
                "命中 " + match.name if match else "未命中",
            )
        return match
    best = None
    score = 0
    for source in sources:
        conditions = [
            (source.method, entry.method),
            (source.origin, entry.origin or ""),
            (source.product, entry.product or ""),
        ]
        active = [
            (expected, actual)
            for expected, actual in conditions
            if expected is not None
        ]
        count = len(active) + len(source.headers)
        matches = (
            count > 0
            and all(expected == actual for expected, actual in active)
            and all(
                entry.headers.get(key.lower()) == _fingerprint(value)
                for key, value in source.headers
            )
        )
        if logger:
            logger.debug(
                "匹配 %s · %d 项条件 · %s",
                source.name,
                count,
                "符合" if matches else "不符",
            )
        if matches and count > score:
            best, score = source, count
    if logger:
        logger.debug(
            "按条件数量及来源顺序 %s", "命中 " + best.name if best else "未命中"
        )
    return best


def client_name(origin: str | None, product: str | None, number: int) -> str:
    if origin:
        try:
            url = urlsplit(origin)
            if url.hostname:
                if url.scheme.endswith("-extension"):
                    return "浏览器扩展 " + url.hostname[:8]
                return url.hostname
        except ValueError:
            pass
    return product or f"客户端 {number}"


class RecentRequests:
    LIMIT = 20

    def __init__(self) -> None:
        self._entries: deque[RecentRequest] = deque(maxlen=self.LIMIT)
        self._lock = Lock()
        self._number = 0

    def record(self, method: str, headers: Headers, text: str) -> RecentRequest:
        origin = headers.get("Origin")
        product = ua_product(headers.get("User-Agent", "")) or None
        name = headers.get("X-VoxRelay-Source")
        fingerprints = {
            key.lower(): _fingerprint(value) for key, value in headers.items()
        }
        content = " ".join(text.splitlines()).replace("\t", " ")
        with self._lock:
            self._number += 1
            candidate = (
                Source(name)
                if name
                else Source(
                    client_name(origin, product, self._number),
                    method=method,
                    origin=origin,
                    product=product,
                )
            )
            entry = RecentRequest(
                method,
                name,
                origin,
                product,
                fingerprints,
                content,
                datetime.now(),
                candidate,
            )
            self._entries.appendleft(entry)
            return entry

    def snapshot(self) -> tuple[RecentRequest, ...]:
        with self._lock:
            return tuple(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._number = 0
