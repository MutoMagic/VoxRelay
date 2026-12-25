from dataclasses import replace
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from speech.config import ConfigStore

MESSAGE = "弹幕：  欢迎来到 C++ 直播间！"


@pytest.mark.parametrize("customized", [False, True])
def test_legacy_builtin_keeps_bindings_and_references(tmp_path: Path, customized: bool):
    path = tmp_path / "voxrelay.toml"
    original = """default = "默认" # 当前
[[sources]]
name = "默认"
ruleset = "默认" # 绑定
[rulesets."直播"]
steps = [{ref = "默认"}, {old = "默认", new = "原样"}]
"""
    if customized:
        original += '[rulesets."默认"]\nrate = "+5%" # 语速\n'
    path.write_text(original, encoding="utf8")
    store = ConfigStore(path)
    settings = store.load()
    assert settings.default == settings.sources[0].ruleset == "通用"
    assert settings.sources[0].name == "默认"
    assert settings.rulesets["直播"].references == {"通用"}
    assert settings.prepare(settings.rulesets["直播"], "默认")[0] == "原样"
    store.save(settings)
    assert path.read_text("utf8") == original
    settings.rulesets["通用"] = replace(settings.rulesets["通用"], strict=True)
    store.save(settings)
    assert ConfigStore(path).load() == settings
    assert "# 绑定" in path.read_text("utf8")
    if customized:
        assert "# 语速" in path.read_text("utf8")


def test_custom_general_does_not_take_over_implicit_default(tmp_path: Path):
    path = tmp_path / "voxrelay.toml"
    path.write_text('[rulesets."通用"]\nrate = "+30%" # 自定义\n', encoding="utf8")
    store = ConfigStore(path)
    settings = store.load()
    assert settings.rulesets[settings.default].rate is None
    assert settings.rulesets["通用"].rate == "+30%"
    updated = replace(settings, default="弹幕")
    store.save(updated)
    assert ConfigStore(path).load() == updated
    assert "# 自定义" in path.read_text("utf8")


def test_new_rule_named_like_old_builtin_is_independent(tmp_path: Path):
    from speech.rules import RuleSet

    path = tmp_path / "voxrelay.toml"
    path.write_text(
        '[[sources]]\nname="Reader"\nruleset="默认"\n[rulesets."默认"]\nstrict=true # 保留\n',
        encoding="utf8",
    )
    store = ConfigStore(path)
    settings = store.load()
    settings.rulesets["默认"] = RuleSet("默认", rate="+30%")
    store.save(settings)
    assert ConfigStore(path).load() == settings
    assert settings.sources[0].ruleset == settings.default == "通用"
    assert "# 保留" in path.read_text("utf8")


def speak(client: FlaskClient) -> None:
    assert (
        client.get("/v1/audio/speech", query_string={"input": MESSAGE}).status_code
        == 200
    )


def test_custom_default_after_restart(
    tmp_path: Path,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    edge_requests: list[tuple[str, str, str]],
) -> None:
    path = tmp_path / "voxrelay.toml"
    path.write_text(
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
    monkeypatch.setitem(client.application.config, "CONFIG_STORE", ConfigStore(path))
    speak(client)
    assert edge_requests == [("旦幕 欢迎来到 C++ 直播间！", "zh-CN-YunxiNeural", "-5%")]


def test_sparse_save_preserves_order_and_comments(
    tmp_path: Path,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    edge_requests: list[tuple[str, str, str]],
) -> None:
    path = tmp_path / "voxrelay.toml"
    original = """# 直播
default = "默认" # 当前
# voice = "zh-CN-YunxiNeural"

[rulesets."弹幕"]
steps = [
    { old = "弹幕", new = "旦幕" },
    # { collapse = true },
]
strict = true
"""
    path.write_text(original, encoding="utf8")
    store = ConfigStore(path)
    settings = store.load()
    store.save(replace(settings, default="弹幕"))
    assert path.read_text(encoding="utf8") == original.replace("默认", "弹幕")
    restart = ConfigStore(path)
    monkeypatch.setitem(client.application.config, "CONFIG_STORE", restart)
    speak(client)
    assert edge_requests == [
        ("旦幕：  欢迎来到 C++ 直播间！", "zh-CN-XiaoxiaoNeural", "+20%")
    ]
    before = path.stat().st_mtime_ns
    restart.save(restart.load())
    assert path.stat().st_mtime_ns == before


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
    tmp_path: Path,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    edge_requests: list[tuple[str, str, str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    path = tmp_path / "voxrelay.toml"
    path.write_text('default = "弹幕"', encoding="utf8")
    store = ConfigStore(path)
    monkeypatch.setitem(client.application.config, "CONFIG_STORE", store)
    assert store.load().default == "弹幕"
    path.write_text(bad, encoding="utf8")
    speak(client)
    assert "voxrelay.toml" in caplog.text
    path.write_text('rate = "+10%"', encoding="utf8")
    speak(client)
    assert edge_requests == [
        ("旦幕 欢迎来到 C++ 直播间！", "zh-CN-XiaoxiaoNeural", "+20%"),
        (MESSAGE, "zh-CN-XiaoxiaoNeural", "+10%"),
    ]


def test_save_rules_and_clear_builtin_rate(tmp_path: Path) -> None:
    from speech.rules import CollapseWhitespace, Replace, RuleSet

    path = tmp_path / "voxrelay.toml"
    store = ConfigStore(path)
    initial = store.load()
    store.save(initial)
    assert not path.exists()
    rules = initial.rulesets.copy()
    rules["弹幕"] = replace(rules["弹幕"], rate=None)
    rules["朗读"] = RuleSet(
        "朗读", (Replace("甲", "乙"), CollapseWhitespace()), strict=True
    )
    updated = replace(initial, default="朗读", rulesets=rules)
    store.save(updated)
    assert ConfigStore(path).load() == updated
    assert "voice" not in path.read_text(encoding="utf8")
    store.save(initial)
    assert ConfigStore(path).load() == initial


def test_builtin_can_be_removed_after_switching_default(tmp_path: Path) -> None:
    path = tmp_path / "voxrelay.toml"
    store = ConfigStore(path)
    settings = store.load()
    new = replace(
        settings, default="弹幕", rulesets={"弹幕": settings.rulesets["弹幕"]}
    )
    store.save(new)
    assert ConfigStore(path).load() == new


def test_unknown_step_cannot_be_saved_as_collapse(tmp_path: Path) -> None:
    from typing import cast

    from speech.rules import Step

    path = tmp_path / "voxrelay.toml"
    store = ConfigStore(path)
    settings = store.load()
    rule = settings.rulesets[settings.default]
    settings.rulesets[rule.name] = replace(rule, steps=(cast(Step, object()),))
    with pytest.raises(TypeError, match="未知预处理规则"):
        store.save(settings)
    assert not path.exists()
