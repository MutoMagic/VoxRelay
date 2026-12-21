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


@pytest.mark.parametrize("keep", [True, False])
def test_copy_only_follows_retained_internal_references(
    client: FlaskClient, tmp_path: Path, edge_requests: list, keep: bool
) -> None:
    path = tmp_path / "voxrelay.toml"
    path.write_text(
        CHAIN.replace('steps = [{ref = "通用"}]', "steps = []"), encoding="utf8"
    )

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press(
                "f4", "弹", "enter", "f2", "down", "enter", "down", "enter"
            )
            assert "保留内部引用" in visible(terminal)
            if not keep:
                await pilot.press("space")
                assert "展开" in visible(terminal)
            await pilot.press("enter", "ctrl+s")
            assert "已保存" in visible(terminal), visible(terminal)
            await pilot.press("escape", "escape")
            for name, old, new in [("通", "乙", "丁"), ("读", "乙", "丙")]:
                await pilot.press(
                    "f4",
                    name,
                    "enter",
                    "f5",
                    old,
                    "enter",
                    new,
                    "enter",
                    "ctrl+s",
                    "escape",
                    "escape",
                )
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": "甲"}
            )
            assert edge_requests == [
                ("甲丙" if keep else "甲乙", "zh-CN-XiaoxiaoNeural", "+20%")
            ]

    asyncio.run(run())


def test_copy_cycle_requires_expansion(client: FlaskClient, tmp_path: Path) -> None:
    (tmp_path / "voxrelay.toml").write_text(CHAIN, encoding="utf8")

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(
                "f4", "读", "enter", "f2", "down", "enter", "down", "enter"
            )
            assert "循环引用" in visible(terminal)
            await pilot.press("space", "enter")
            assert visible(terminal).count("字面替换 '甲'") == 2

    asyncio.run(run())


def test_copy_reference_without_internal_references(
    client: FlaskClient, tmp_path: Path
) -> None:
    (tmp_path / "voxrelay.toml").write_text(CHAIN, encoding="utf8")

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f4", "通", "enter", "shift+tab", "enter")
            assert "当前规则集没有内部引用。" in visible(terminal)
            await pilot.press("space")
            assert "展开" in visible(terminal)
            assert "当前规则集没有内部引用。" in visible(terminal)
            await pilot.press("escape")
            assert "引用「读音」" in visible(terminal)
            await pilot.press("enter", "enter")
            assert "字面替换 '甲'" in visible(terminal)

    asyncio.run(run())


@pytest.mark.parametrize("action", [("delete",), ("enter", "enter")])
def test_delete_after_rebinding_and_resolving_reference(
    client: FlaskClient, tmp_path: Path, action: tuple[str, ...]
) -> None:
    (tmp_path / "voxrelay.toml").write_text(
        CHAIN.replace(
            'steps = [{ref = "通用"}]', 'steps = [{collapse=true},{ref = "通用"}]'
        )
        + """
[[sources]]
name="离线"
ruleset="通用"
""",
        encoding="utf8",
    )

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f4", "弹", "tab", "delete")
            assert "先更换默认" in visible(terminal)
            await pilot.press("escape", "escape", "f4", "tab", "down", "down", "delete")
            output = visible(terminal)
            assert "离线 · 前往设置" in output
            assert "弹幕 第 2 步 · 前往编辑" in output
            await pilot.press("enter")
            assert "来源设置" in visible(terminal) and "离线" in visible(terminal)
            await pilot.press(
                "tab", "enter", "home", "enter", "ctrl+s", "escape", "delete"
            )
            assert "离线" not in visible(terminal) and "前往编辑" in visible(terminal)
            await pilot.press("enter", *action)
            assert "合并空白（例如" in visible(terminal)
            assert "引用「通用」" not in visible(terminal)
            await pilot.press("ctrl+s", "escape", "delete", "down", "enter")
            await pilot.pause()
            assert "通用 ·" not in visible(terminal) and "弹幕 ·" in visible(terminal)

    asyncio.run(run())
