import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from threading import Lock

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


def match_source(
    sources: tuple[Source, ...], method: str, headers: Headers, logger: logging.Logger
) -> Source | None:
    name = headers.get("X-VoxRelay-Source")
    if name is not None:
        match = next((s for s in sources if s.name == name), None)
        logger.debug(
            "按 X-VoxRelay-Source=%s %s",
            name,
            "命中 " + match.name if match else "未命中",
        )
        return match
    origin = headers.get("Origin", "")
    product = ua_product(headers.get("User-Agent", ""))
    best = None
    score = 0
    for source in sources:
        conditions: list[tuple[str | None, str | None]] = [
            (source.method, method),
            (source.origin, origin),
            (source.product, product),
        ]
        conditions.extend((value, headers.get(key)) for key, value in source.headers)
        active = [
            (expected, actual)
            for expected, actual in conditions
            if expected is not None
        ]
        matches = bool(active) and all(
            expected == actual for expected, actual in active
        )
        logger.debug(
            "匹配 %s · %d 项条件 · %s",
            source.name,
            len(active),
            "符合" if matches else "不符",
        )
        if matches and len(active) > score:
            best, score = source, len(active)
    logger.debug("按条件数量及来源顺序 %s", "命中 " + best.name if best else "未命中")
    return best


READ_ALOUD_ORIGIN = "chrome-extension://hdhinadidafjejdhmfkjgnolgimiaplp"


@dataclass(frozen=True)
class RecentClient:
    source: Source
    method: str
    seen: datetime


class RecentClients:
    def __init__(self) -> None:
        self._entries: deque[RecentClient] = deque(maxlen=20)
        self._lock = Lock()
        self._number = 0

    def record(self, method: str, headers: Headers) -> str:
        origin = headers.get("Origin")
        product = ua_product(headers.get("User-Agent", ""))
        with self._lock:
            self._number += 1
            name = headers.get("X-VoxRelay-Source")
            if name:
                entry = Source(name)
            else:
                if origin == READ_ALOUD_ORIGIN:
                    name = "Read Aloud"
                elif product.lower() == "danmaku":
                    name = "弹幕机"
                elif origin and origin.startswith(
                    ("chrome-extension://", "moz-extension://")
                ):
                    name = "浏览器扩展 " + origin.split("://")[1][:8]
                else:
                    name = product or f"客户端 {self._number}"
                entry = Source(
                    name, method=method, origin=origin, product=product or None
                )
            self._entries.appendleft(RecentClient(entry, method, datetime.now()))
            if origin == READ_ALOUD_ORIGIN:
                return name
            return (
                headers.get("X-VoxRelay-Source")
                or origin
                or headers.get("User-Agent")
                or name
            )

    def snapshot(self) -> tuple[RecentClient, ...]:
        with self._lock:
            return tuple(self._entries)
