import asyncio

from flask.testing import FlaskClient
from terminal_helpers import visible

from app import app
from speech.terminal import VoxRelay


def test_rule_footer_selection_and_delete_in_filter(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f4", "弹", "x")
            edit = terminal.screen.query_one("#edit-rule")
            delete = terminal.screen.query_one("#delete-rule")
            assert edit.disabled and delete.disabled
            await pilot.press("left", "delete")
            assert not terminal.screen.is_modal
            assert not edit.disabled and not delete.disabled
            await pilot.press("delete")
            assert "确认删除「弹幕」" in visible(terminal)
            await pilot.press("escape")
            await pilot.click(delete)
            await pilot.pause()
            assert "确认删除「弹幕」" in visible(terminal)
            await pilot.press("escape")
            await pilot.click(edit)
            await pilot.pause()
            assert "编辑「弹幕」" in visible(terminal)
            await pilot.press("escape", "end", "幕", "机")
            await pilot.click("#new-rule", offset=(7, 0))
            await pilot.pause()
            assert "编辑「弹幕机」" in visible(terminal)

    asyncio.run(run())


def test_list_and_command_share_filter(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(*"/rules 弹", "enter")
            await pilot.pause()
            summary = "弹幕 · 5 步 · +20%"
            assert summary in visible(terminal)
            assert "通用 ·" not in visible(terminal)
            await pilot.press("f4", "弹")
            await pilot.pause()
            output = visible(terminal)
            assert summary not in output
            assert "弹幕 → 旦幕" in output and "： → 删除" in output
            assert "当前默认" not in output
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
        async with terminal.run_test(size=(80, 24)) as pilot:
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
            assert "直播 · 当前默认" in visible(terminal) and "+30%" in visible(
                terminal
            )

    asyncio.run(run())
    restarted = ConfigStore(app.config["CONFIG_STORE"].path).load()
    assert restarted.rulesets[restarted.default].strict


def test_order_and_edit_steps(client: FlaskClient, edge_requests: list) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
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
            assert "当前默认" in visible(terminal) and "未设置" in visible(terminal)
            await pilot.press("enter", "f6", "escape")
            assert "不保存" in visible(terminal)
            await pilot.press("escape")
            assert "编辑「通用」" in visible(terminal)
            await pilot.press("escape", "left", "enter")
            assert "未设置" in visible(terminal)
            await pilot.press("enter", "f6", "escape")
            assert terminal.focused is terminal.screen.query_one("#cancel")
            await pilot.press("enter")
            assert "编辑「通用」" in visible(terminal) and "未保存" in visible(terminal)
            await pilot.press("escape", "right", "enter")
            assert "合并空白" in visible(terminal)

    asyncio.run(run())


def test_quit_guards_edits_after_save(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f4", "enter", "ctrl+s", "f6")
            assert "未保存" in visible(terminal)
            await pilot.press("ctrl+q")
            assert "不保存" in visible(terminal)
            await pilot.press("escape", "escape", "left", "enter")
            assert "未设置" in visible(terminal)

    asyncio.run(run())


def test_save_guard_external_rule_and_default_changes(client, config_path):

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f4", "enter")
            for external in ('default = "弹幕"', '[rulesets."通用"]\nstrict = true'):
                config_path.write_text(external, encoding="utf8")
                await pilot.press("ctrl+s")
                assert config_path.read_text("utf8") == external
                assert "重新打开" in visible(terminal)
            config_path.write_text('rate = "+10%"', encoding="utf8")
            await pilot.press("f6", "ctrl+s")
            assert 'rate = "+10%"' in config_path.read_text("utf8")
            assert "已保存" in visible(terminal)

    asyncio.run(run())


def test_rule_preview_tracks_selection_and_clips_steps(client, edge_requests):
    from speech.config import Settings
    from speech.rules import Reference, Replace, RuleSet

    store = app.config["CONFIG_STORE"]
    saved = store.load()
    many = RuleSet(
        "长步骤", steps=(Reference("弹幕"), Replace("甲" * 60, "乙" * 60)) * 20
    )
    store.save(Settings(rulesets={**saved.rulesets, many.name: many}))

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f4")
            output = visible(terminal)
            assert "未设置" in output and "zh-CN-XiaoxiaoNeural" in output
            await pilot.press("down", "down")
            await pilot.pause()
            output = visible(terminal)
            assert "引用「弹幕」" in output and "旦幕" not in output
            assert "… → 乙" in output and "… 另有" in output
            await pilot.resize_terminal(120, 30)
            await pilot.pause()
            assert visible(terminal).count("引用「弹幕」") > output.count(
                "引用「弹幕」"
            )
            assert not edge_requests
            await pilot.press("pageup")
            await pilot.pause()
            assert "未设置" in visible(terminal)
            await pilot.press("pagedown")
            await pilot.pause()
            assert "… 另有" in visible(terminal)

    asyncio.run(run())


def test_rule_actions_by_mouse(client, edge_requests):
    from textual.widgets import OptionList

    from speech.controls import ActionButton

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:

            async def click(action):
                button = next(
                    item
                    for item in terminal.screen.query(ActionButton)
                    if item.action == action
                )
                await pilot.click(button)
                await pilot.pause()

            await pilot.press("f4")
            await pilot.click(OptionList, offset=(3, 1))
            await pilot.pause()
            assert "编辑「通用」" in visible(terminal)
            assert not terminal.screen.query("PageHelp")
            assert "Ctrl+S 保存  Esc 返回" in visible(terminal)
            await click("append_space")
            assert "未保存" in visible(terminal)
            await pilot.click("#save-rule")
            await pilot.pause()
            assert "已保存" in visible(terminal)
            await click("preview")
            await pilot.press("甲")
            await click("preview(False)")
            assert "最终文本 · 甲" in visible(terminal)
            assert not edge_requests
            await click("back")
            await pilot.click("#leave-rule")
            await pilot.pause()
            assert "合并空白" in visible(terminal)

    asyncio.run(run())
