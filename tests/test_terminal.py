import asyncio
import re

import pytest
from flask.testing import FlaskClient
from textual.widgets import RichLog

from app import app
from speech.rules import DANMAKU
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
    client: FlaskClient, edge_requests: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(app.config, "RULESET", DANMAKU)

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
