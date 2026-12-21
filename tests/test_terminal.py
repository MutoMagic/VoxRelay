import asyncio
import re

from flask.testing import FlaskClient
from terminal_helpers import visible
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
            for key, title in [("f3", "最近见过的客户端"), ("f4", "规则集 · Tab")]:
                await pilot.press(key)
                await pilot.pause()
                assert title in visible(terminal)
                await pilot.press("escape")
            assert "INFO" not in visible_log(terminal)
            assert "F3" not in visible_log(terminal)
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
                "> /status",
                "VoxRelay 正在运行",
                "",
                "",
                "> /status",
                "VoxRelay 正在运行",
            ]

    asyncio.run(run())


def test_management_without_function_keys(client: FlaskClient) -> None:

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            assert "F3" in visible(terminal) and "F4" in visible(terminal)
            for command, title in [
                ("/rules --edit", "规则集 · Tab"),
                ("/sources --edit", "最近见过的客户端"),
            ]:
                await pilot.press(*command, "enter")
                await pilot.pause()
                assert title in visible(terminal)
                await pilot.press("escape")
            for column, title in [(3, "最近见过的客户端"), (18, "规则集 · Tab")]:
                await pilot.click("#shortcuts", offset=(column, 0))
                await pilot.pause()
                assert title in visible(terminal)
                await pilot.press("escape")

    asyncio.run(run())
