import asyncio

from flask.testing import FlaskClient
from terminal_helpers import visible

from app import app
from speech.terminal import VoxRelay


def test_recent_clients_are_bounded_and_filterable(client: FlaskClient, edge_requests):
    for i in range(21):
        client.get(
            "/v1/audio/speech?input=test", headers={"User-Agent": f"Studio{i:02}/1.0"}
        )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(100, 36)) as pilot:
            await pilot.press("f3")
            listing = visible(terminal)
            assert "最近见过的客户端" in listing
            assert "Studio00" not in listing
            assert all(f"Studio{i:02}" in listing for i in range(1, 21))
            await pilot.press(*"studio17")
            assert "Studio17" in visible(terminal)
            assert "Studio18" not in visible(terminal)
            await pilot.press("escape", *"/sources studio17", "enter")
            assert "Studio17" in visible(terminal)
            assert "Studio18" not in visible(terminal)

    asyncio.run(run())


def test_register_rename_restart_and_unregister(
    client: FlaskClient, edge_requests, tmp_path, monkeypatch
):
    from speech.config import ConfigStore
    from speech.sources import RecentClients

    text = "弹幕：  欢迎来到 C++ 直播间！"
    live = "旦幕 欢迎来到 C++ 直播间！"

    def speak():
        assert (
            client.post(
                "/v1/audio/speech",
                json={"model": "tts-1", "input": text},
                headers={
                    "Origin": "chrome-extension://hdhinadidafjejdhmfkjgnolgimiaplp",
                    "Authorization": "Bearer test",
                },
            ).data
            == b"ID3test audio"
        )
        assert (
            client.get(
                "/v1/audio/speech",
                query_string={"input": text},
                headers={"User-Agent": "Danmaku/1.0"},
            ).data
            == b"ID3test audio"
        )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(110, 24)) as pilot:
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Danmaku/1.0 [默认] " + text in visible(terminal)
            await pilot.press("f3")
            assert "Read Aloud" in visible(terminal)
            await pilot.press("enter")
            assert "弹幕机" in visible(terminal)
            await pilot.press(
                "home", "ctrl+k", *"Studio", "tab", "enter", "end", "enter", "ctrl+s"
            )
            assert "Studio" in visible(terminal)
            await pilot.press("escape", "escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Studio [弹幕] " + live in visible(terminal)
            assert visible(terminal).count("Read Aloud [默认] " + text) == 2

        monkeypatch.setitem(app.extensions, "recent_clients", RecentClients())
        monkeypatch.setitem(
            app.config, "CONFIG_STORE", ConfigStore(tmp_path / "voxrelay.toml")
        )
        terminal = VoxRelay(app, debug=True)
        async with terminal.run_test(size=(110, 24)) as pilot:
            await pilot.press("f3")
            assert "Studio" in visible(terminal)
            assert "Read Aloud" not in visible(terminal)
            await pilot.press("escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Studio [弹幕] " + live in visible(terminal)
            assert "命中 Studio" in visible(terminal)
            await pilot.press("f3", "enter", "f9", "escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Danmaku/1.0 [默认] " + text in visible(terminal)

    asyncio.run(run())
    assert edge_requests == [
        (text, "zh-CN-XiaoxiaoNeural", "+0%"),
        (live, "zh-CN-XiaoxiaoNeural", "+20%"),
    ]


def test_edit_conditions_and_priority_guard_real_changes(
    client, tmp_path, edge_requests, caplog, monkeypatch
):
    path = tmp_path / "voxrelay.toml"
    path.write_text(
        """
[[sources]]
name = "first"
method = "GET"
[[sources]]
name = "second"
method = "POST"
ruleset = "弹幕"
""",
        encoding="utf8",
    )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 20)) as pilot:
            await pilot.press("f3", *"second", "enter", "tab", "tab")
            await pilot.press(
                "home", "ctrl+k", "1", "tab", "home", "ctrl+k", *"GET", "escape"
            )
            assert "放弃修改" in visible(terminal)
            await pilot.press("enter", "escape", "down", "down", "enter")
            assert "来源管理" in visible(terminal)
            await pilot.press("enter", "end", "x", "backspace", "escape")
            assert "来源管理" in visible(terminal)
            await pilot.press("enter", "end", "x", "escape", "down", "enter")
            assert "secondx" not in visible(terminal)

    asyncio.run(run())

    from speech.config import ConfigStore

    monkeypatch.setitem(app.config, "CONFIG_STORE", ConfigStore(path))
    client.get("/v1/audio/speech?input=test")
    assert "second [弹幕]" in caplog.text


def test_query_names_and_add_custom_header(client, edge_requests, caplog):
    for headers in [
        {"User-Agent": ""},
        {"Origin": "moz-extension://12345678-abcdef", "User-Agent": "Mozilla/5.0"},
        {"User-Agent": "Reader/2.3 (test)"},
    ]:
        client.get("/v1/audio/speech?input=test", headers=headers)

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(*"/sources", "enter")
            await pilot.pause()
            output = visible(terminal)
            assert "客户端 1" in output
            assert "浏览器扩展 12345678" in output
            assert "Reader " in output and "Reader/2.3" not in output
            assert "INFO" not in output
            await pilot.press(*"/sources --edit reader", "enter", "enter")
            await pilot.press(
                *(["tab"] * 6), *'{ X-Device = "A" }', "ctrl+s", "escape", "escape"
            )

    asyncio.run(run())
    for device, expected in [("B", "Reader/3.0"), ("A", "Reader")]:
        caplog.clear()
        client.get(
            "/v1/audio/speech?input=test",
            headers={"User-Agent": "Reader/3.0", "X-Device": device},
        )
        assert expected + " [默认]" in caplog.text


def test_rename_preserves_source_table(client, tmp_path):
    path = tmp_path / "voxrelay.toml"
    original = '[[sources]]\nmethod = "GET" # keep\n# origin = "https://example.org"\nname = "old" # label\n'
    path.write_text(original, encoding="utf8")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f3", "enter", "home", "ctrl+k", *"new", "ctrl+s")
            assert path.read_text("utf8") == original.replace("old", "new")

    asyncio.run(run())


def test_unregister_checks_unsaved_changes(client, tmp_path):
    path = tmp_path / "voxrelay.toml"
    original = '[[sources]]\nname = "old"\n'
    path.write_text(original, encoding="utf8")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f3", "enter", "home", "ctrl+k", "f9")
            assert "放弃修改" in visible(terminal)
            await pilot.press("enter")
            assert path.read_text("utf8") == original
            await pilot.press("f9", "down", "down", "enter")
            assert path.read_text("utf8") == original
            await pilot.press(*"new", "f9", "down", "down", "enter")
            assert "sources" not in path.read_text("utf8")

    asyncio.run(run())
