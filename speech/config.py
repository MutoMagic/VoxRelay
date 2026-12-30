import logging
import re
from dataclasses import dataclass, field, replace
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Any

import tomlkit
from tomlkit.items import AoT, Table

from speech.rules import (
    DANMAKU,
    DEFAULT,
    DEFAULT_VOICE,
    EDGE_VOICE_NAME,
    CollapseWhitespace,
    PreprocessingError,
    Reference,
    Replace,
    RuleSet,
    Step,
)
from speech.sources import Source

BUILTINS = {rule.name: rule for rule in (DEFAULT, DANMAKU)}


@dataclass(frozen=True)
class Settings:
    default: str = DEFAULT.name
    rulesets: dict[str, RuleSet] = field(default_factory=BUILTINS.copy)
    voice: str = DEFAULT_VOICE
    rate: str = "+0%"
    sources: tuple[Source, ...] = ()

    def referrers(self, name: str) -> tuple[set[str], set[str]]:
        users: dict[str, set[str]] = {}
        for rule in self.rulesets.values():
            for target in rule.references:
                users.setdefault(target, set()).add(rule.name)
        direct = users.get(name, set())
        pending = direct.copy()
        ancestors: set[str] = set()
        while pending:
            current = pending.pop()
            ancestors.add(current)
            pending.update(users.get(current, set()) - ancestors)
        return direct, ancestors - direct

    def expanded_steps(self, name: str) -> list[Step]:
        result: list[Step] = []
        for step in self.rulesets[name].steps:
            if isinstance(step, Reference):
                result.extend(self.expanded_steps(step.target))
            else:
                result.append(step)
        return result

    def prepare(
        self,
        ruleset: RuleSet,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        *,
        trace: list[tuple[str, str]] | None = None,
    ) -> tuple[str, str, str]:
        if self.rulesets.get(ruleset.name) != ruleset:
            validate_references({**self.rulesets, ruleset.name: ruleset})

        def apply(rule: RuleSet, value: str, path: str) -> str:
            for index, step in enumerate(rule.steps, 1):
                if isinstance(step, Reference):
                    nested = f"{path} → {step.target}"
                    if trace is not None:
                        trace.append((f"引用 {nested}", value))
                    value = apply(self.rulesets[step.target], value, nested)
                    continue
                try:
                    value = step.apply(value)
                except PreprocessingError as exc:
                    if ruleset.strict:
                        raise PreprocessingError(
                            f"「{path}」第 {index} 步预处理失败，{exc}"
                        ) from exc
                if trace is not None:
                    trace.append((f"{path} 第 {index} 步", value))
            return value

        return (
            apply(ruleset, text, ruleset.name),
            voice or ruleset.voice or self.voice,
            rate or ruleset.rate or self.rate,
        )


def validate_references(rulesets: dict[str, RuleSet]) -> None:
    graph = {name: rule.references for name, rule in rulesets.items()}
    for name, targets in graph.items():
        for target in targets - rulesets.keys():
            raise ValueError(f"「{name}」引用的规则集「{target}」不存在。")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise ValueError("循环引用 " + " → ".join(exc.args[1][::-1])) from exc


def _step(data: Any) -> Step:
    match data:
        case {"ref": str(target)} if len(data) == 1:
            return Reference(target)
        case {"collapse": True} if len(data) == 1:
            return CollapseWhitespace()
        case {"old": str(old), "new": str(new)} if len(data) == 2:
            return Replace(old, new)
    raise ValueError(f"无效的预处理规则 {data!r}")


def _source(item: dict[str, Any]) -> Source:
    if not isinstance(item, dict):
        raise TypeError("每个来源应为表。")
    headers = item.pop("headers", {})
    if not isinstance(headers, dict) or not all(
        isinstance(v, str) for v in (*item.values(), *headers.values())
    ):
        raise ValueError("来源字段和请求头值应为字符串。")
    if not item.get("name", "").strip():
        raise ValueError("请输入来源名称")
    if item.get("method", "GET") not in (
        "GET",
        "POST",
    ):
        raise ValueError("请求方式应为 GET 或 POST。")
    keys = {key.lower() for key in headers}
    if len(keys) != len(headers) or "" in keys:
        raise ValueError("自定义请求头名称不能重复或留空。")
    if "product" in item:
        item.setdefault("user_agent", item.pop("product"))
    return Source(**item, headers=tuple(headers.items()))


def _read(data: dict[str, Any]) -> Settings:
    rulesets = BUILTINS.copy()
    tables = data.pop("rulesets", {})
    if not isinstance(tables, dict):
        raise TypeError("rulesets 应为表。")
    for name, fields in tables.items():
        if not name.strip() or not isinstance(fields, dict) or "name" in fields:
            raise ValueError(f"规则集「{name}」格式不正确。")
        if name in BUILTINS and fields.get("removed") is True and len(fields) == 1:
            del rulesets[name]
            continue
        base = BUILTINS.get(name, RuleSet(name))
        for key in ("voice", "rate"):
            if fields.get(key) == "":
                fields[key] = None
        if "steps" in fields:
            if not isinstance(fields["steps"], list):
                raise ValueError(f"「{name}」的 steps 应为数组。")
            fields["steps"] = tuple(_step(item) for item in fields["steps"])
        rulesets[name] = replace(base, **fields)
    validate_references(rulesets)
    entries = data.pop("sources", [])
    if not isinstance(entries, list):
        raise TypeError("sources 应为数组。")
    sources = tuple(_source(item) for item in entries)
    if len({s.name for s in sources}) != len(sources):
        raise ValueError("来源名称不能重复。")
    for source in sources:
        if source.ruleset is not None and source.ruleset not in rulesets:
            raise ValueError(
                f"来源「{source.name}」绑定的规则集「{source.ruleset}」不存在。"
            )
    settings = Settings(rulesets=rulesets, sources=sources, **data)
    if settings.default not in rulesets:
        raise ValueError(f"默认规则集「{settings.default}」不存在。")
    for rule in [
        RuleSet("全局", voice=settings.voice, rate=settings.rate),
        *rulesets.values(),
    ]:
        if rule.voice is not None and not EDGE_VOICE_NAME.fullmatch(rule.voice):
            raise ValueError(f"「{rule.name}」需使用完整的 Edge 音色名。")
        if rule.rate is not None and not re.fullmatch(r"[+-][0-9]+%", rule.rate):
            raise ValueError(f"「{rule.name}」的语速需为带正负号的百分比。")
        if not isinstance(rule.strict, bool):
            raise TypeError(f"「{rule.name}」的 strict 应为布尔值。")
    return settings


class ConfigStore:
    def __init__(self, path: Path, logger: logging.Logger | None = None):
        self.logger = logger or logging.getLogger(__name__)
        self.path = path
        self._lock = Lock()
        self._last = Settings()
        self._content = b""

    def _read_bytes(self) -> bytes:
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return b""

    def load(self) -> Settings:
        with self._lock:
            try:
                content = self._read_bytes()
                if content != self._content:
                    self._last = _read(
                        tomlkit.parse(content.decode("utf-8-sig")).unwrap()
                    )
                    self._content = content
            except (
                ValueError,
                TypeError,
                OSError,
                tomlkit.exceptions.TOMLKitError,
            ) as exc:
                self.logger.error("读取 %s 失败，沿用上次有效配置。%s", self.path, exc)
            return replace(self._last, rulesets=self._last.rulesets.copy())

    def save(
        self, settings: Settings, *, source_rename: tuple[str, str] | None = None
    ) -> None:
        with self._lock:
            doc = tomlkit.parse(self._read_bytes().decode("utf-8-sig"))
            original = _read(doc.unwrap())
            if original == settings:
                return
            for key in ("default", "voice", "rate"):
                value = getattr(settings, key)
                if value != getattr(original, key):
                    doc[key] = value
            if settings.rulesets != original.rulesets:
                _write_rules(
                    doc.setdefault("rulesets", tomlkit.table()), original, settings
                )
            if settings.sources != original.sources:
                _write_sources(doc, settings.sources, source_rename)
            content = doc.as_string().encode("utf8")
            validated = _read(tomlkit.parse(content).unwrap())
            if validated != settings:
                raise ValueError("保存的配置与当前设置不一致。")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
                temp = Path(file.name)
                try:
                    file.write(content)
                    file.close()
                    temp.replace(self.path)
                finally:
                    temp.unlink(missing_ok=True)
            self._last = validated
            self._content = content


def _write_sources(
    doc: Any, sources: tuple[Source, ...], rename: tuple[str, str] | None
) -> None:
    if not sources:
        del doc["sources"]
        return
    existing = {table["name"]: table for table in doc.get("sources", [])}
    if rename:
        old, new = rename
        if new in existing or old not in existing:
            raise ValueError("来源名称已存在或原来源已删除。")
        existing[new] = existing.pop(old)
    tables: list[Table] = []
    for source in sources:
        table = existing.get(source.name, tomlkit.table())
        table.pop("product", None)
        for key in (
            "name",
            "ruleset",
            "method",
            "origin",
            "user_agent",
            "_source",
            "headers",
        ):
            value = (
                dict(source.headers) or None
                if key == "headers"
                else getattr(source, key)
            )
            if value is None:
                table.pop(key, None)
            elif value != table.get(key):
                table[key] = value
        if tables and not tables[-1].as_string().endswith("\n"):
            tables[-1].add(tomlkit.nl())
        tables.append(table)
    # Parsed tables already contain their spacing. A fresh AoT adds blank lines.
    doc["sources"] = AoT(tables, parsed=True)


def _write_rules(tables: Any, original: Settings, settings: Settings) -> None:
    for name in original.rulesets.keys() - settings.rulesets.keys():
        if name in BUILTINS:
            tables[name] = {"removed": True}
        else:
            del tables[name]
    for name, rule in settings.rulesets.items():
        previous = original.rulesets.get(name)
        if rule == previous:
            continue
        fields = tables.setdefault(name, tomlkit.table())
        if "removed" in fields:
            del fields["removed"]
        base = previous or BUILTINS.get(name, RuleSet(name))
        for key in ("voice", "rate", "strict"):
            value = getattr(rule, key)
            if value != getattr(base, key):
                fields[key] = "" if value is None else value
        if rule.steps != base.steps:
            steps = fields.setdefault("steps", tomlkit.array())
            for i, step in enumerate(rule.steps):
                item = tomlkit.inline_table()
                if isinstance(step, Reference):
                    item["ref"] = step.target
                elif isinstance(step, Replace):
                    item.update(old=step.old, new=step.new)
                elif isinstance(step, CollapseWhitespace):
                    item["collapse"] = True
                else:
                    raise TypeError(f"未知预处理规则 {type(step).__name__}")
                if i >= len(steps):
                    steps.append(item)
                elif steps[i] != item:
                    steps[i] = item
            while len(steps) > len(rule.steps):
                steps.pop()
