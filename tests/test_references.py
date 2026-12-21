import asyncio
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from app import app
from speech.terminal import VoxRelay


def visible(terminal: VoxRelay) -> str:
    return "\n".join(
        strip.text for strip in terminal.screen._compositor.render_strips()
    )


CHAIN = """
default = "弹幕"

[rulesets."弹幕"]
steps = [{ref = "通用"}]

[rulesets."通用"]
steps = [{ref = "读音"}]

[rulesets."读音"]
rate = "-10%"
voice = "zh-CN-YunxiNeural"
steps = [{old = "甲", new = "甲乙"}]
"""


def test_only_outer_ruleset_controls_strictness_and_voice(
    client: FlaskClient, tmp_path: Path, edge_requests: list
) -> None:
    path = tmp_path / "voxrelay.toml"
    broken = CHAIN.replace(
        "steps = [{old", 'strict = true\nsteps = [{old="", new=""}, {old'
    )
    path.write_text(broken, encoding="utf8")
    url = "/v1/audio/speech"
    assert client.get(url, query_string={"input": "甲"}).status_code == 200
    assert edge_requests == [("甲乙", "zh-CN-XiaoxiaoNeural", "+20%")]
    path.write_text(
        broken.replace("strict = true", "").replace(
            '[rulesets."弹幕"]', '[rulesets."弹幕"]\nstrict = true'
        ),
        encoding="utf8",
    )
    edge_requests.clear()
    error = client.get(url, query_string={"input": "甲甲"})
    assert error.status_code == 500
    assert "读音" in error.get_json()["error"]["message"]
    assert not edge_requests


@pytest.mark.parametrize("target", ["弹幕", "通用", "不存在"])
def test_invalid_reference_keeps_last_good_settings(
    client: FlaskClient, tmp_path: Path, edge_requests: list, target: str
) -> None:
    path = tmp_path / "voxrelay.toml"
    path.write_text(CHAIN, encoding="utf8")
    url = "/v1/audio/speech"
    client.get(url, query_string={"input": "甲"})
    path.write_text(CHAIN.replace('ref = "读音"', f'ref = "{target}"'), encoding="utf8")
    assert client.get(url, query_string={"input": "甲2"}).status_code == 200
    assert edge_requests[-1] == ("甲乙2", "zh-CN-XiaoxiaoNeural", "+20%")


def test_repeated_reference_in_draft_command_and_request(
    client: FlaskClient, tmp_path: Path, edge_requests: list
) -> None:
    (tmp_path / "voxrelay.toml").write_text(CHAIN, encoding="utf8")

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f4", "弹", "enter", "f2")
            assert "引用" in visible(terminal)
            await pilot.press("enter")
            assert "不能引用自身" in visible(terminal)
            await pilot.press("down", "enter", "f9", "甲", "enter")
            output = visible(terminal)
            assert "弹幕 → 通用 → 读音" in output
            assert "最终文本 · 甲乙乙" in output
            assert not edge_requests
            await pilot.press(
                "escape", "ctrl+s", "escape", "escape", *"/try 弹幕 甲", "enter"
            )
            await pilot.pause()
            assert "最终文本 · 甲乙乙" in visible(terminal)
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": "甲"}
            )
            assert edge_requests == [("甲乙乙", "zh-CN-XiaoxiaoNeural", "+20%")]

    asyncio.run(run())


def test_edit_shared_rule_shows_impact_and_propagates_on_save(
    client: FlaskClient, tmp_path: Path, edge_requests: list
) -> None:
    (tmp_path / "voxrelay.toml").write_text(
        CHAIN
        + """
[[sources]]
name = "跟随者"
[[sources]]
name = "直播间"
ruleset = "弹幕"
[[sources]]
name = "无关"
ruleset = "默认"
""",
        encoding="utf8",
    )

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f4", "读", "enter", "f2", "enter")
            output = visible(terminal)
            assert "弹幕 · 会造成循环引用" in output
            assert "通用 · 会造成循环引用" in output
            await pilot.press("escape", "f5", "乙", "enter", "丙", "enter", "ctrl+g")
            impact = visible(terminal)
            assert "直接引用者 · 通用" in impact
            assert "间接引用者 · 弹幕" in impact
            assert "跟随者" in impact and "直播间" in impact and "无关" not in impact
            await pilot.press("escape", "ctrl+s")
            assert "已保存" in visible(terminal)
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": "甲"}
            )
            assert edge_requests == [("甲丙", "zh-CN-XiaoxiaoNeural", "+20%")]

    asyncio.run(run())
