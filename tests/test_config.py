from dataclasses import replace
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from speech.config import ConfigStore

MESSAGE = "弹幕：  欢迎来到 C++ 直播间！"


def test_app_uses_project_config_directory() -> None:
    from app import app

    root = Path(__file__).resolve().parents[1]
    assert app.config["CONFIG_STORE"].path == root / "config" / "settings.toml"


def test_first_change_creates_config_directory(tmp_path: Path) -> None:
    path = tmp_path / "config" / "settings.toml"
    store = ConfigStore(path)
    initial = store.load()
    store.save(initial)
    assert not path.parent.exists()

    changed = replace(initial, default="弹幕")
    store.save(changed)
    assert ConfigStore(path).load() == changed


def speak(client: FlaskClient) -> None:
    assert (
        client.get("/v1/audio/speech", query_string={"input": MESSAGE}).status_code
        == 200
    )


def test_custom_default_after_restart(
    config_path: Path,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    edge_requests: list[tuple[str, str, str]],
) -> None:
    config_path.write_text(
        """voice = "zh-CN-YunxiNeural"
rate = "-5%"
default = "直播"

[rulesets."直播"]
steps = [
    { collapse = true },
    { old = "弹幕： ", new = "旦幕 " },
]
""",
        encoding="utf8",
    )
    monkeypatch.setitem(
        client.application.config, "CONFIG_STORE", ConfigStore(config_path)
    )
    speak(client)
    assert edge_requests == [("旦幕 欢迎来到 C++ 直播间！", "zh-CN-YunxiNeural", "-5%")]


def test_sparse_save_preserves_order_and_comments(
    config_path: Path,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    edge_requests: list[tuple[str, str, str]],
) -> None:
    original = """# 直播
default = "通用" # 当前
# voice = "zh-CN-YunxiNeural"

[rulesets."弹幕"]
steps = [
    { old = "弹幕", new = "旦幕" },
    # { collapse = true },
]
strict = true
"""
    config_path.write_text(original, encoding="utf8")
    store = ConfigStore(config_path)
    settings = store.load()
    store.save(replace(settings, default="弹幕"))
    assert config_path.read_text(encoding="utf8") == original.replace("通用", "弹幕")
    restart = ConfigStore(config_path)
    monkeypatch.setitem(client.application.config, "CONFIG_STORE", restart)
    speak(client)
    assert edge_requests == [
        ("旦幕：  欢迎来到 C++ 直播间！", "zh-CN-XiaoxiaoNeural", "+20%")
    ]
    before = config_path.stat().st_mtime_ns
    restart.save(restart.load())
    assert config_path.stat().st_mtime_ns == before


@pytest.mark.parametrize(
    "bad",
    [
        'default = "不存在"',
        "rate = 1",
        '[[sources]]\nname = "a"\nruleset = "未知"',
        '[[sources]]\nname = "a"\nheaders = []',
        '[[sources]]\nname = "a"\n[[sources]]\nname = "a"',
        '[[sources]]\nname = "a"\nmethod = 1',
        "sources = [1]",
        'voice = "晓晓"',
        "rulesets = [",
        '[rulesets."弹幕"]\nstrict = 1',
        '[rulesets."弹幕"]\nsteps = {}',
    ],
)
def test_reload_recovers_after_invalid_edit(
    bad: str,
    config_path: Path,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    edge_requests: list[tuple[str, str, str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    config_path.write_text('default = "弹幕"', encoding="utf8")
    store = ConfigStore(config_path)
    monkeypatch.setitem(client.application.config, "CONFIG_STORE", store)
    assert store.load().default == "弹幕"
    config_path.write_text(bad, encoding="utf8")
    speak(client)
    assert "settings.toml" in caplog.text
    config_path.write_text('rate = "+10%"', encoding="utf8")
    speak(client)
    assert edge_requests == [
        ("旦幕 欢迎来到 C++ 直播间！", "zh-CN-XiaoxiaoNeural", "+20%"),
        (MESSAGE, "zh-CN-XiaoxiaoNeural", "+10%"),
    ]


@pytest.mark.parametrize("gap", ["", "\n", "\n\n"])
def test_source_edits_preserve_table_spacing(config_path: Path, gap: str) -> None:
    original = (
        '[[sources]]\nname = "first" # keep\n' + gap + '[[sources]]\nname = "second"\n'
    )
    config_path.write_text(original, encoding="utf8")
    for name in ("A", "B", "C"):
        store = ConfigStore(config_path)
        settings = store.load()
        first, second = settings.sources
        updated = replace(settings, sources=(replace(first, name=name), second))
        store.save(updated, source_rename=(first.name, name))
        assert config_path.read_text("utf8") == original.replace("first", name)


def test_reorder_sources_without_final_newline(config_path: Path) -> None:
    config_path.write_text('[[sources]]\nname="A"\n[[sources]]\nname="B"', "utf8")
    store = ConfigStore(config_path)
    for _ in range(4):
        settings = store.load()
        updated = replace(settings, sources=settings.sources[::-1])
        store.save(updated)
        assert ConfigStore(config_path).load() == updated
        assert "\n\n" not in config_path.read_text("utf8")


def test_save_rules_and_clear_builtin_rate(config_path: Path) -> None:
    from speech.rules import CollapseWhitespace, Replace, RuleSet

    store = ConfigStore(config_path)
    initial = store.load()
    store.save(initial)
    assert not config_path.exists()
    rules = initial.rulesets.copy()
    rules["弹幕"] = replace(rules["弹幕"], rate=None)
    rules["朗读"] = RuleSet(
        "朗读", (Replace("甲", "乙"), CollapseWhitespace()), strict=True
    )
    updated = replace(initial, default="朗读", rulesets=rules)
    store.save(updated)
    assert ConfigStore(config_path).load() == updated
    assert "voice" not in config_path.read_text(encoding="utf8")
    store.save(initial)
    assert ConfigStore(config_path).load() == initial


def test_builtin_can_be_removed_after_switching_default(config_path: Path) -> None:
    store = ConfigStore(config_path)
    settings = store.load()
    new = replace(
        settings, default="弹幕", rulesets={"弹幕": settings.rulesets["弹幕"]}
    )
    store.save(new)
    assert ConfigStore(config_path).load() == new


def test_unknown_step_cannot_be_saved_as_collapse(config_path: Path) -> None:
    from typing import cast

    from speech.rules import Step

    store = ConfigStore(config_path)
    settings = store.load()
    rule = settings.rulesets[settings.default]
    settings.rulesets[rule.name] = replace(rule, steps=(cast(Step, object()),))
    with pytest.raises(TypeError, match="未知预处理规则"):
        store.save(settings)
    assert not config_path.exists()
