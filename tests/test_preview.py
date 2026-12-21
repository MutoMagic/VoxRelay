import asyncio

import pytest
from flask.testing import FlaskClient
from textual.events import Paste

from app import app
from speech.config import Settings
from speech.terminal import VoxRelay

TEXT = "弹幕：  欢迎来到 C++ 直播间！"
FINAL = "旦幕 欢迎来到 C++ 直播间！"


def visible(terminal: VoxRelay) -> str:
    return "\n".join(
        strip.text for strip in terminal.screen._compositor.render_strips()
    )


def test_try_traces_saved_steps_silently(
    client: FlaskClient, edge_requests: list
) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(110, 22)) as pilot:
            await pilot.press(*"/tr", "tab", *" 弹", "tab")
            terminal.post_message(Paste(TEXT))
            await pilot.press("enter")
            await pilot.pause()
            output = visible(terminal)
            assert "旦幕：  欢迎来到 C++ 直播间！" in output
            assert "旦幕  欢迎来到 C++ 直播间！" in output
            assert FINAL in output
            assert "zh-CN-XiaoxiaoNeural +20%" in output
            await pilot.press("up")
            assert "/try 弹幕 " + TEXT in visible(terminal)
            assert not edge_requests

    asyncio.run(run())


@pytest.fixture
def played(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    audio: list[bytes] = []
    monkeypatch.setattr("speech.preview.play_mp3", audio.append)
    return audio


def test_try_plays_only_on_request(
    client: FlaskClient, edge_requests: list, played: list[bytes]
) -> None:
    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(*"/try --p", "tab", "弹", "tab")
            terminal.post_message(Paste(TEXT))
            await pilot.press("enter")
            await terminal.workers.wait_for_complete()
            assert played == [b"ID3test audio"]
            assert edge_requests == [(FINAL, "zh-CN-XiaoxiaoNeural", "+20%")]

    asyncio.run(run())


def test_draft_preview_is_isolated_until_saved(
    client: FlaskClient, edge_requests: list, played: list[bytes]
) -> None:
    app.config["CONFIG_STORE"].save(Settings(default="弹幕"))

    async def run() -> None:
        terminal = VoxRelay(app, debug=True)
        async with terminal.run_test(size=(112, 32)) as pilot:
            terminal.post_message(Paste("/try 弹幕 " + TEXT))
            await pilot.press(
                "enter",
                "f4",
                "弹",
                "enter",
                "ctrl+a",
                "ctrl+k",
                *"+35%",
                "f5",
                "旦",
                "enter",
                "蛋",
                "enter",
                "f9",
            )
            terminal.post_message(Paste(TEXT))
            await pilot.press("enter")
            draft = "蛋幕 欢迎来到 C++ 直播间！"
            assert draft in visible(terminal)
            assert "zh-CN-XiaoxiaoNeural +35%" in visible(terminal)
            assert played == edge_requests == []
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": TEXT}
            )
            assert edge_requests == [(FINAL, "zh-CN-XiaoxiaoNeural", "+20%")]
            await pilot.press("f10")
            await terminal.workers.wait_for_complete()
            assert edge_requests[-1] == (draft, "zh-CN-XiaoxiaoNeural", "+35%")
            assert played == [b"ID3test audio"]
            await pilot.press("escape", "ctrl+s", "escape", "escape", "up", "enter")
            await asyncio.to_thread(
                client.get, "/v1/audio/speech", query_string={"input": TEXT}
            )
            await pilot.pause()
            output = visible(terminal)
            assert "最终文本 · " + FINAL in output
            assert "最终文本 · " + draft in output
            assert "[弹幕] " + draft in output
            assert output.count("zh-CN-XiaoxiaoNeural +35%") == 2
            assert played == [b"ID3test audio"]

    asyncio.run(run())


def test_try_completes_names_with_spaces_and_preserves_input(
    client: FlaskClient, edge_requests: list
) -> None:
    from speech.rules import RuleSet

    settings = Settings()
    settings.rulesets["夜间 朗读"] = RuleSet("夜间 朗读")
    app.config["CONFIG_STORE"].save(settings)

    async def run() -> None:
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(*"/try 夜", "tab")
            terminal.post_message(Paste("  " + TEXT))
            await pilot.press("enter")
            await pilot.pause()
            assert "最终文本 ·   " + TEXT in visible(terminal)
            assert not edge_requests

    asyncio.run(run())
