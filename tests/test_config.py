from dataclasses import replace
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from speech.config import ConfigStore

MESSAGE = "弹幕：  欢迎来到 C++ 直播间！"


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
