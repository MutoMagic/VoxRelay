from dataclasses import dataclass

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
    sources: tuple[Source, ...], method: str, headers: Headers
) -> Source | None:
    name = headers.get("X-VoxRelay-Source")
    if name is not None:
        return next((s for s in sources if s.name == name), None)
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
        if len(active) > score and all(
            expected == actual for expected, actual in active
        ):
            best, score = source, len(active)
    return best
