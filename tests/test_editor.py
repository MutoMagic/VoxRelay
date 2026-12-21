import asyncio

from flask.testing import FlaskClient
from terminal_helpers import visible

from app import app
from speech.terminal import VoxRelay


def test_list_and_command_share_filter(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(*"/rules 弹", "enter")
            await pilot.pause()
            summary = "弹幕 · 5 步 · +20%"
            assert summary in visible(terminal)
            assert "默认 ·" not in visible(terminal)
            await pilot.press("f4", "弹")
            await pilot.pause()
            assert summary in visible(terminal)
            assert "默认 ·" not in visible(terminal)
            await pilot.press("escape")
            assert summary in visible(terminal)

    asyncio.run(run())


def test_draft_and_save_in_place(client: FlaskClient, edge_requests: list) -> None:
    from speech.config import ConfigStore

    def speak() -> None:
        assert (
            client.get(
                "/v1/audio/speech",
                query_string={"input": "弹幕：  欢迎来到 C++ 直播间！"},
            ).status_code
            == 200
        )

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 18)) as pilot:
            await pilot.press(
                "f4", *"直播", "ctrl+n", "f8", *"+30%", "tab", "space", "f7"
            )
            assert "晓晓（女，zh-CN-XiaoxiaoNeural）" in visible(terminal)
            await pilot.press("down", "enter")
            await asyncio.to_thread(speak)
            assert edge_requests[-1][1:] == ("zh-CN-XiaoxiaoNeural", "+0%")
            await pilot.press("ctrl+s")
            assert "已保存" in visible(terminal)
            await asyncio.to_thread(speak)
            assert edge_requests[-1][1:] == ("zh-CN-YunxiNeural", "+30%")
            await pilot.press("escape")
            await pilot.pause()
            assert "直播 · 0 步 · +30% · 当前默认" in visible(terminal)

    asyncio.run(run())
    restarted = ConfigStore(app.config["CONFIG_STORE"].path).load()
    assert restarted.rulesets[restarted.default].strict


def test_order_and_edit_steps(client: FlaskClient, edge_requests: list) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 18)) as pilot:
            await pilot.press("f4", "enter", "f5", *"A B", "enter", "X", "enter", "f6")
            assert "合并空白" in visible(terminal)
            await pilot.press(
                "ctrl+up", "down", "enter", "enter", "Y", "enter", "ctrl+s"
            )
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": "A   B"}
            )
            assert edge_requests[-1][0] == "Y"
            await pilot.press("delete", "ctrl+s")
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": "A   B"}
            )
            assert edge_requests[-1][0] == "A B"

    asyncio.run(run())


def test_leave_with_changes(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f4", "enter", "f6", "delete", "escape")
            assert "按输入名称新建" in visible(terminal)
            await pilot.press("enter", "f6", "escape")
            assert "放弃修改" in visible(terminal)
            await pilot.press("enter")
            assert "编辑「默认」" in visible(terminal)
            await pilot.press("escape", "down", "enter")
            assert "默认 · 0 步" in visible(terminal)
            await pilot.press("enter", "f6", "escape", "down", "down", "enter")
            assert "默认 · 1 步" in visible(terminal)

    asyncio.run(run())


def test_quit_guards_edits_after_save(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f4", "enter", "ctrl+s", "f6")
            assert "未保存" in visible(terminal)
            await pilot.press("ctrl+q")
            assert "放弃修改" in visible(terminal)
            await pilot.press("escape", "escape", "down", "enter")
            assert "默认 · 0 步" in visible(terminal)

    asyncio.run(run())


def test_save_guard_external_rule_and_default_changes(client, tmp_path):
    path = tmp_path / "voxrelay.toml"

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f4", "enter")
            for external in ('default = "弹幕"', '[rulesets."默认"]\nstrict = true'):
                path.write_text(external, encoding="utf8")
                await pilot.press("ctrl+s")
                assert path.read_text("utf8") == external
                assert "重新打开" in visible(terminal)
            path.write_text('rate = "+10%"', encoding="utf8")
            await pilot.press("f6", "ctrl+s")
            assert 'rate = "+10%"' in path.read_text("utf8")
            assert "已保存" in visible(terminal)

    asyncio.run(run())
