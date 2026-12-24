import asyncio
import re

from flask.testing import FlaskClient
from terminal_helpers import visible
from textual.events import MouseScrollDown, MouseScrollUp
from textual.widgets import RichLog

from app import app
from speech.config import Settings
from speech.terminal import VoxRelay


def visible_log(terminal: VoxRelay) -> str:
    log = terminal.query_one(RichLog)
    return "\n".join(
        log.render_line(row).text.rstrip() for row in range(log.size.height)
    )


def test_one_plain_record_per_speech_even_on_cache_hit(
    client: FlaskClient, edge_requests: list
) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 18)) as pilot:
            for _ in range(2):
                response = await asyncio.to_thread(
                    client.get,
                    "/v1/audio/speech",
                    query_string={"input": "[red]弹幕：  C++"},
                    headers={"User-Agent": "Danmaku/1.0"},
                )
                assert response.status_code == 200
            await pilot.pause()
            lines = visible_log(terminal).strip().splitlines()
            assert len(lines) == 2
            for line in lines:
                assert re.search(
                    r"\d\d:\d\d:\d\d INFO .*Danmaku.*默认.*\[red\]弹幕：  C\+\+", line
                )

    asyncio.run(run())


def test_log_uses_applied_rules_and_final_text(
    client: FlaskClient,
    edge_requests: list,
) -> None:
    app.config["CONFIG_STORE"].save(Settings(default="弹幕"))

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": "彈幕：  你好"}
            )
            await pilot.pause()
            assert "[弹幕] 旦幕 你好" in visible_log(terminal)

    asyncio.run(run())


def test_debug_shows_original_get_even_on_error_and_effective_settings(
    client: FlaskClient, edge_requests: list
) -> None:
    async def run() -> None:
        terminal = VoxRelay(app, debug=True)
        async with terminal.run_test(size=(120, 18)) as pilot:
            uri = "/v1/audio/speech?input=C%2B%2B&speed="
            await asyncio.to_thread(client.get, uri + "fast")
            await asyncio.to_thread(client.get, uri + "1.2")
            await asyncio.to_thread(
                client.post,
                "/v1/audio/speech",
                json={"model": "tts-1", "input": "朗读"},
            )
            await pilot.pause()
            output = visible_log(terminal)
            assert output.count("DEBUG GET " + uri) == 2
            assert "DEBUG GET " + uri + "fast" in output
            assert "WARN" in output
            assert "DEBUG POST /v1/audio/speech" in output
            assert "zh-CN-XiaoxiaoNeural +20%" in output
            assert "zh-CN-XiaoxiaoNeural +0%" in output
            assert output.count(" INFO ") == 2
            assert output.count("DEBUG GET ") == 2
            assert "请求参数=" not in output

    asyncio.run(run())


def test_color_switch_applies_to_every_severity() -> None:
    async def run(color: bool) -> None:
        terminal = VoxRelay(app, debug=True, color=color)
        async with terminal.run_test() as pilot:
            app.logger.debug("调试")
            app.logger.info("播报")
            app.logger.warning("警告")
            app.logger.error("错误")
            await pilot.pause()
            log = terminal.query_one(RichLog)
            assert "ERROR 错误" in visible_log(terminal)
            colors = {
                segment.style.color
                for row in range(4)
                for segment in log.render_line(row)
                if segment.style and segment.text.strip()
            }
            assert len(colors) == (4 if color else 1)

    asyncio.run(run(True))
    asyncio.run(run(False))


def test_terminal_completes_and_recalls_only_voxrelay_commands() -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("slash", "s", "tab", "enter")
            await pilot.pause()
            assert "VoxRelay 正在运行" in visible_log(terminal)
            await pilot.press("up", "enter", "x", "up", "down", "enter")
            await pilot.pause()
            output = visible_log(terminal)
            assert output.count("VoxRelay 正在运行") == 2
            assert "未知命令" in output

    asyncio.run(run())


def test_management_keys_after_help(client: FlaskClient) -> None:

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(*"/help", "enter")
            for key, title in [("f3", "最近请求"), ("f4", "未设置")]:
                await pilot.press(key)
                await pilot.pause()
                assert title in visible(terminal)
                await pilot.press("escape")
            assert "INFO" not in visible_log(terminal)
            assert "F3" not in visible_log(terminal)
            assert "--edit" not in visible_log(terminal)
            assert "F4" not in visible_log(terminal)

    asyncio.run(run())


def test_blank_lines_and_command_echo() -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(
                *"/status", "enter", "enter", "space", "enter", "up", "enter"
            )
            await pilot.pause()
            assert visible_log(terminal).splitlines()[:6] == [
                "❯ /status",
                "VoxRelay 正在运行",
                "❯",
                "❯",
                "❯ /status",
                "VoxRelay 正在运行",
            ]

    asyncio.run(run())


def test_scrolling_preserves_draft_and_counts_only_new_records() -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            for index in range(70):
                app.logger.info("消息 %02d", index)
            await pilot.pause()
            assert "消息 69" in visible_log(terminal)
            await pilot.press(*"abc", "left", "pageup")
            await pilot.pause()
            earlier = visible_log(terminal)
            assert "消息 69" not in earlier
            await pilot.click(RichLog, offset=(5, 2))
            await pilot.press("x")
            app.logger.info("第一条")
            app.logger.info("第二条")
            await pilot.pause()
            assert visible_log(terminal) == earlier
            assert "2 条新日志" in visible(terminal)
            assert "abxc" in visible(terminal)
            await pilot.press("ctrl+home")
            assert "消息 00" in visible_log(terminal)
            await pilot.press("ctrl+end")
            await pilot.pause()
            assert "第二条" in visible_log(terminal)
            assert "条新日志" not in visible(terminal)
            await pilot.press("home", "z", "end", "y")
            assert "zabxcy" in visible(terminal)

    asyncio.run(run())


def test_completion_picker_and_history(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 30)) as pilot:
            await pilot.press("slash")
            assert "查看服务状态" in visible(terminal)
            await pilot.press("down", "enter")
            assert "❯ /status" not in visible_log(terminal)
            await pilot.press("enter", "slash", "t", "tab", "弹")
            assert "弹幕" in visible(terminal) and terminal.command.value == "/try 弹"
            await pilot.press("enter", "a", "question_mark", "enter")
            assert "❯ /try 弹幕 a?" in visible_log(terminal)
            await pilot.press("slash", "escape")
            assert "查看服务状态" not in visible(terminal)
            await pilot.press("up", "down", "h", "tab", "enter")
            assert "❯ /help" in visible_log(terminal)

    asyncio.run(run())


def test_management_resize_preserves_drafts_and_service(
    client: FlaskClient, edge_requests: list
) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 30)) as pilot:
            await pilot.press("a", "b", "left", "f4", "enter", *"+16%")
            await pilot.resize_terminal(48, 12)
            await pilot.pause()
            assert "48×12" in visible(terminal)
            response = await asyncio.to_thread(
                client.get, "/v1/audio/speech?input=test"
            )
            assert response.status_code == 200
            assert edge_requests[-1][-1] == "+0%"
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            assert "+16%" in visible(terminal) and "48×12" not in visible(terminal)
            await pilot.press("escape", "down", "enter", "escape", "z")
            await pilot.pause()
            assert "❯ azb" in visible(terminal)
            assert "INFO" in visible_log(terminal)

    asyncio.run(run())


def test_wheel_and_click_return_to_live_log() -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            for i in range(50):
                app.logger.info("记录 %02d", i)
            await pilot.pause()
            log = terminal.query_one(RichLog)
            for method in ("click", "wheel", "pagedown"):
                log.post_message(
                    MouseScrollUp(log, 4, 1, 0, -1, 0, False, False, False)
                )
                await pilot.pause()
                before = visible_log(terminal)
                app.logger.info("收到 %s", method)
                await pilot.pause()
                assert visible_log(terminal) == before
                assert "↓ 1 条新日志" in visible(terminal)
                if method == "click":
                    await pilot.click("#status", offset=(40, 0))
                elif method == "wheel":
                    for _ in range(3):
                        log.post_message(
                            MouseScrollDown(log, 4, 1, 0, 1, 0, False, False, False)
                        )
                else:
                    await pilot.press("pagedown")
                await pilot.pause()
                assert f"收到 {method}" in visible_log(terminal)
                assert "127.0.0.1:1234" in visible(terminal)
            await pilot.press("a")
            assert "❯ a" in visible(terminal)

    asyncio.run(run())


def test_mouse_completion_and_footer_panel(client: FlaskClient) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            prompt, footer = visible(terminal).splitlines()[-2:]
            assert prompt.strip() == "❯ 输入 / 查看命令"
            assert footer.startswith("Ctrl+P 操作面板  Tab 补全  ↑↓ 历史")
            assert "Esc 收起" not in footer
            assert footer.endswith("127.0.0.1:1234")
            await pilot.click("#command-hints", offset=(1, 0))
            assert terminal.focused is terminal.command and not terminal.command.value
            await pilot.press("slash")
            expanded = visible(terminal).splitlines()[-1]
            assert expanded.startswith("Ctrl+P 操作面板  Tab 补全  ↑↓ 选择  Esc 收起")
            assert expanded.endswith("127.0.0.1:1234")
            await pilot.press("escape")
            assert visible(terminal).splitlines()[-1] == footer
            await pilot.press("tab")
            assert visible(terminal).splitlines()[-1] == expanded
            await pilot.hover("Suggestions", offset=(6, 1))
            await pilot.click("Suggestions", offset=(6, 1))
            assert visible(terminal).splitlines()[-1] == footer
            await pilot.press("enter")
            assert "VoxRelay 正在运行" in visible_log(terminal)
            await pilot.click("#shortcuts", offset=(4, 0))
            await pilot.pause()
            assert "来源管理" in visible(terminal)
            await pilot.press("enter")
            await pilot.pause()
            assert "最近请求" in visible(terminal)
            await pilot.press("escape")
            await pilot.press("question_mark")
            assert "❯ ?" in visible(terminal)

    asyncio.run(run())


def test_transcript_rewraps_when_window_narrows() -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 30)) as pilot:
            message = "0123456789" * 11
            app.logger.info(message)
            await pilot.pause()
            for width in (60, 80, 120):
                await pilot.resize_terminal(width, 24)
                await pilot.pause()
                assert message in "".join(visible_log(terminal).splitlines())

    asyncio.run(run())


def test_completion_overlays_logs_without_moving_them():
    async def run(size):
        terminal = VoxRelay(app)
        async with terminal.run_test(size=size) as pilot:
            for n in range(50):
                app.logger.info("记录 %02d", n)
            await pilot.pause()
            for key in ("end", "pageup"):
                await pilot.press(key)
                await pilot.pause()
                page = visible_log(terminal)
                for char in ("slash", "s"):
                    await pilot.press(char)
                    await pilot.pause()
                    assert "查看服务状态" in visible(terminal)
                    assert visible_log(terminal) == page
                    assert (
                        visible(terminal).splitlines()[0].strip()
                        == page.splitlines()[0]
                    )
                await pilot.click(RichLog, offset=(3, 1))
                await pilot.pause()
                assert "查看服务状态" not in visible(terminal)
                assert "❯ /s" in visible(terminal)
                await pilot.press("home", "ctrl+k")
            await pilot.press("slash")
            app.logger.info("新日志")
            await pilot.pause()
            assert "1 条新日志" in visible(terminal)
            await pilot.press("escape", "ctrl+end")
            assert "新日志" in visible_log(terminal)

    for size in [(80, 24), (120, 30)]:
        asyncio.run(run(size))


def test_try_summary_options_and_detailed_help(client):
    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("slash")
            assert "--play" not in visible(terminal)
            await pilot.press("t", "r")
            await pilot.pause()
            usage = "/try [--play] <规则集> <文本>"
            assert usage in visible(terminal)
            assert "预览规则集处理效果" in visible(terminal)
            assert "合成并播放语音" not in visible(terminal)
            await pilot.press("tab")
            assert terminal.command.value == "/try "
            assert "弹幕" in visible(terminal) and "--play" not in visible(terminal)
            await pilot.press("minus")
            assert "合成并播放语音" in visible(terminal) and "弹幕" not in visible(
                terminal
            )
            await pilot.press("tab")
            assert terminal.command.value == "/try --play "
            assert "弹幕" in visible(terminal)
            await pilot.press("弹", "tab")
            assert not terminal.command.menu.display
            await pilot.press("home", "ctrl+k", *"/help try", "enter")
            await pilot.pause()
            assert usage in visible_log(terminal)
            assert "合成并播放语音" in visible_log(terminal)

    asyncio.run(run())
