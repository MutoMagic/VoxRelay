import asyncio
from unittest.mock import patch

import pytest
from terminal_helpers import visible
from textual.app import App, ComposeResult
from textual.widgets import Input, OptionList

from app import app
from speech.controls import ActionButton
from speech.terminal import VoxRelay


def test_action_button_click_keeps_input_focus() -> None:
    class Demo(App[None]):
        def compose(self) -> ComposeResult:
            yield Input()
            yield ActionButton("执行", "app.finish(42)")

        def action_finish(self, n: int) -> None:
            self.query_one(Input).value = str(n)

    async def run() -> None:
        demo = Demo()
        async with demo.run_test() as pilot:
            await pilot.click(ActionButton)
            assert demo.focused is demo.query_one(Input)
            assert demo.query_one(Input).value == "42"

    asyncio.run(run())


def test_search_click_and_rule_list_footer(client) -> None:

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("a", "b", "left")
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert "来源管理" in visible(terminal)
            assert "规则集管理" in visible(terminal)
            assert "↑↓ 选择  Enter 执行" in visible(terminal)
            assert "Esc 关闭" in visible(terminal)
            assert "PgUp/PgDn 翻页" not in visible(terminal)
            assert "关闭 ×" not in visible(terminal)
            assert "返回最新" not in visible(terminal)
            await pilot.press("规", "enter")
            await pilot.pause()
            assert "当前默认" in visible(terminal)
            assert not terminal.screen.query("PageHelp")
            assert "Enter 编辑  Ctrl+N 新建  Esc 返回" in visible(terminal)
            assert "Delete 删除" in visible(terminal)
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert "来源管理" in visible(terminal) and "操作面板" in visible(terminal)
            await pilot.click("#close-panel", offset=(6, 0))
            await pilot.click("#leave-rules", offset=(1, 0))
            await pilot.pause()
            await pilot.press("z")
            assert terminal.query_one(Input).value == "azb"
            await pilot.press("ctrl+p")
            await pilot.pause()
            await pilot.click(OptionList, offset=(28, 1))
            await pilot.pause()
            assert "最近请求" in visible(terminal)

    asyncio.run(run())


def test_panel_arrows_and_shortcuts_keep_typed_question_mark(client) -> None:

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 30)) as pilot:
            await pilot.press("question_mark")
            await pilot.pause()
            assert terminal.query_one(Input).value == "?"
            await pilot.press("backspace", "a", "question_mark")
            assert terminal.query_one(Input).value == "a?"
            await pilot.press("ctrl+p", "down", "enter")
            await pilot.pause()
            assert "当前默认" in visible(terminal)
            await pilot.press("ctrl+p", "n", "o", "n", "e")
            await pilot.pause()
            assert "没有匹配项" in visible(terminal)
            await pilot.press("escape", "escape")
            assert terminal.query_one(Input).value == "a?"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("key", "title"),
    [("f3", "最近请求"), ("f4", "当前默认"), ("ctrl+q", None)],
)
def test_global_panel_shortcuts(client, key, title):
    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            with patch.object(terminal, "exit") as exit_app:
                await pilot.press("ctrl+p", key)
                await pilot.pause()
                assert not terminal.screen.is_modal
                if title is None:
                    exit_app.assert_called_once()
                else:
                    exit_app.assert_not_called()
                    assert title in visible(terminal)

    asyncio.run(run())


def test_question_mark_is_local_to_steps(client):
    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            for key in ("f3", "f4"):
                await pilot.press(key, "question_mark")
                assert (
                    isinstance(terminal.focused, Input)
                    and terminal.focused.value == "?"
                )
                await pilot.press("backspace", "escape")
            await pilot.press("f4", "enter", "f6", "question_mark")
            await pilot.pause()
            assert "步骤操作" in visible(terminal)
            assert "Ctrl+↑" in visible(terminal)
            await pilot.click("#close-help")
            await pilot.pause()
            assert "Ctrl+↑" not in visible(terminal)
            assert "未保存" in visible(terminal)
            assert "预处理步骤  ? 步骤操作" in visible(terminal)
            await pilot.click("#steps-title Shortcut", offset=(5, 0))
            await pilot.pause()
            assert "Ctrl+↑" in visible(terminal)
            await pilot.click("#close-help", offset=(6, 0))
            await pilot.pause()
            assert "Ctrl+↑" not in visible(terminal)

    asyncio.run(run())


def test_global_navigation_protects_draft_from_preview(client):
    async def run(size):
        terminal = VoxRelay(app)
        async with terminal.run_test(size=size) as pilot:
            await pilot.press("f4", "enter", "f6", "f9", "甲")
            assert "草稿预览 · 通用" in visible(terminal)
            assert "常用音色" not in visible(terminal)
            await pilot.press("ctrl+p", "来", "enter")
            await pilot.pause()
            assert "离开前要保存修改吗？" in visible(terminal)
            panel = terminal.screen.query_one(".dialog")
            assert abs(panel.region.y * 2 + panel.region.height - size[1]) <= 1
            assert terminal.screen.styles.background.a >= 0.9
            assert panel.styles.background.a == 1
            await pilot.press("escape")
            assert terminal.screen.query_one(Input).value == "甲"
            await pilot.press("escape", "f9")
            assert terminal.screen.query_one(Input).value == "甲"
            await pilot.press("ctrl+p", "退", "ctrl+q")
            await pilot.pause()
            assert "离开前要保存修改吗？" in visible(terminal)
            await pilot.press("f3")
            assert "离开前要保存修改吗？" in visible(terminal)
            await pilot.press("escape")
            assert terminal.screen.query_one(Input).value == "甲"
            await pilot.press("ctrl+p", "规", "f3", "left", "enter")
            await pilot.pause()
            assert "最近请求" in visible(terminal)
            assert "Ctrl+P" not in visible(terminal)
            await pilot.press("ctrl+p", "控", "enter")
            await pilot.pause()
            assert terminal.focused is terminal.command

    for size in ((80, 24), (120, 30)):
        asyncio.run(run(size))


def test_source_footer_opens_selected_source(client, config_path):
    config_path.write_text(
        '[[sources]]\nname="First"\n[[sources]]\nname="Second"\n', encoding="utf8"
    )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f3", "down")
            assert not terminal.screen.query("PageHelp")
            assert "Enter 打开  F5 刷新  Esc 返回" in visible(terminal)
            await pilot.click("#refresh-sources", offset=(3, 0))
            await pilot.pause()
            await pilot.click("#open-source", offset=(6, 0))
            await pilot.pause()
            assert terminal.screen.query_one("#source-name", Input).value == "Second"
            await pilot.press("escape")
            await pilot.click("#leave-sources", offset=(1, 0))
            await pilot.pause()
            assert terminal.focused is terminal.command

    asyncio.run(run())
