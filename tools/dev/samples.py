"""Fixed examples. Requests go through the same recorder as HTTP traffic."""

from dataclasses import replace

from speech.config import Settings
from speech.rules import DANMAKU, CollapseWhitespace, Reference, Replace, RuleSet
from speech.sources import Source

SOURCES = (
    Source("RC", headers=(("X-VoxRelay-Source", "RC"),)),
    Source("直播弹幕机", DANMAKU.name, method="GET", user_agent="LiveChat"),
    Source("浏览器扩展（网页朗读与选中文本播报）", origin="https://reader.example"),
    Source("OBS Studio", method="POST", headers=(("X-Scene", "Live"),)),
)

REQUESTS: tuple[tuple[str, dict[str, str], str], ...] = (
    ("GET", {"X-VoxRelay-Source": "RC"}, "欢迎来到直播间！"),
    ("POST", {"User-Agent": "Reader/1.0"}, "今天的天气不错。"),
    ("GET", {"User-Agent": "LiveChat/2.1"}, "弹幕：  谢谢你的关注！"),
    ("POST", {"X-Scene": "Live"}, "Hello，正在测试第 123 条消息。"),
    ("GET", {"X-VoxRelay-Source": "RC"}, "这次试试连续发送。"),
    ("GET", {"X-VoxRelay-Source": "RC"}, "同一个来源，不同的内容。"),
    (
        "POST",
        {"Origin": "https://reader.example"},
        "这是一段比较长的网页正文，用来检查终端变窄时，内容是否会被正确截断，右侧的请求时间是否仍然可见。",
    ),
    ("POST", {"X-Scene": "Preview"}, "切换到预览场景。"),
    ("GET", {"User-Agent": "LiveChat/2.1"}, "弹幕：C++ 和 C# 有什么区别？"),
    ("POST", {}, "第一行\n第二行 🎧"),
)


def available(name: str, existing: set[str]) -> str:
    label = name
    number = 1
    while label in existing:
        number += 1
        label = f"{name} {number}"
    return label


def add_sources(settings: Settings) -> Settings:
    names = {s.name for s in settings.sources}
    samples = tuple(
        replace(
            source,
            name=available(source.name, names),
            ruleset=source.ruleset if source.ruleset in settings.rulesets else None,
        )
        for source in SOURCES
    )
    return replace(settings, sources=settings.sources + samples)


def add_rules(settings: Settings) -> Settings:
    names = set(settings.rulesets)
    basic = RuleSet(
        available("朗读清理", names), (Replace("🎧", "耳机"), CollapseWhitespace())
    )
    reader = RuleSet(
        available("英文缩写", names),
        (Reference(basic.name), Replace("RC", "R C")),
        rate="-10%",
        strict=True,
    )
    return replace(
        settings, rulesets={**settings.rulesets, basic.name: basic, reader.name: reader}
    )


def clear_rules(settings: Settings) -> Settings:
    defaults = Settings()
    sources = tuple(
        replace(s, ruleset=None)
        if s.ruleset and s.ruleset not in defaults.rulesets
        else s
        for s in settings.sources
    )
    return replace(
        settings, sources=sources, default=defaults.default, rulesets=defaults.rulesets
    )
