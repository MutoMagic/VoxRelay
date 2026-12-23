import asyncio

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


def test_search_click_and_context_help(client) -> None:

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("a", "b", "left")
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert "来源管理" in visible(terminal)
            assert "规则集管理" in visible(terminal)
            assert "PgUp/PgDn 翻页" not in visible(terminal)
            assert "关闭 ×" not in visible(terminal)
            assert "返回最新" in visible(terminal)
            await pilot.press("规", "enter")
            await pilot.pause()
            assert "当前默认" in visible(terminal)
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert "新建" in visible(terminal) and "Ctrl+N" in visible(terminal)
            assert "来源管理" not in visible(terminal)
            await pilot.press("escape", "escape", "z")
            assert terminal.query_one(Input).value == "azb"
            await pilot.press("ctrl+p")
            await pilot.pause()
            await pilot.click(OptionList, offset=(28, 0))
            await pilot.pause()
            assert "最近见过的客户端" in visible(terminal)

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

    asyncio.run(run())
