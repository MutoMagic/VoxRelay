import asyncio
import re

from flask.testing import FlaskClient
from rich.cells import cell_len
from terminal_helpers import visible
from textual.events import MouseScrollDown
from textual.widgets import DataTable, Input

from app import app
from speech.terminal import VoxRelay


def test_recent_requests_are_bounded_and_filterable(client: FlaskClient, edge_requests):
    for i in range(21):
        client.get(
            "/v1/audio/speech?input=test", headers={"User-Agent": f"Studio{i:02}/1.0"}
        )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(100, 36)) as pilot:
            await pilot.press("f3")
            listing = visible(terminal)
            assert "最近请求 20" in listing
            assert re.search(r"Studio20.*test.*\d\d:\d\d:\d\d", listing)
            assert "Studio00" not in listing
            await pilot.press("pagedown", "pagedown")
            await pilot.pause()
            assert all(
                f"Studio{i:02}" in listing + visible(terminal) for i in range(1, 21)
            )
            await pilot.press("pageup", "pageup")
            await pilot.resize_terminal(80, 24)
            await pilot.press("pagedown")
            await pilot.pause()
            assert "Studio20" not in visible(terminal) or "Studio06" in visible(
                terminal
            )
            await pilot.press("pageup", "down", "enter")
            assert "Studio19" in visible(terminal)
            await pilot.press("escape")
            await pilot.press(*"studio17")
            assert "最近请求 1 " in visible(terminal)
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
    from speech.sources import RecentRequests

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
            assert "Danmaku [默认] " + text in visible(terminal)
            await pilot.press("f3")
            assert "浏览器扩展 hdhinadi" in visible(terminal)
            await pilot.press("enter")
            assert "Danmaku" in visible(terminal)
            assert "登记为来源" in visible(terminal)
            assert "Ctrl+S 保存  Esc 返回" in visible(terminal)
            assert "F9 取消登记" not in visible(terminal)
            assert not terminal.screen.query("PageHelp")
            await pilot.press(
                "home", "ctrl+k", *"Studio", "tab", "enter", "end", "enter", "ctrl+s"
            )
            assert "Studio" in visible(terminal)
            assert "取消登记" not in visible(terminal)
            await pilot.press("f9")
            assert "来源设置" in visible(terminal)
            await pilot.press("escape", "escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Studio [弹幕] " + live in visible(terminal)
            assert visible(terminal).count("浏览器扩展 hdhinadi [默认] " + text) == 2

        monkeypatch.setitem(app.extensions, "recent_requests", RecentRequests())
        monkeypatch.setitem(
            app.config, "CONFIG_STORE", ConfigStore(tmp_path / "voxrelay.toml")
        )
        terminal = VoxRelay(app, debug=True)
        async with terminal.run_test(size=(110, 24)) as pilot:
            await pilot.press("f3")
            assert "Studio" in visible(terminal)
            assert "浏览器扩展 hdhinadi" not in visible(terminal)
            await pilot.press("escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Studio [弹幕] " + live in visible(terminal)
            assert "命中 Studio" in visible(terminal)
            await pilot.press("f3", "f9", "down", "enter", "escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Danmaku [默认] " + text in visible(terminal)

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
            await pilot.press("f3", *"reader", "enter")
            await pilot.press(
                *(["tab"] * 6), *'{ X-Device = "A" }', "ctrl+s", "escape", "escape"
            )

    asyncio.run(run())
    for device, expected in [("B", "Reader"), ("A", "Reader")]:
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


def test_f9_only_unregisters_from_source_list(client, tmp_path):
    path = tmp_path / "voxrelay.toml"
    original = '[[sources]]\nname = "old"\n'
    path.write_text(original, encoding="utf8")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f3", "enter", "f9")
            assert "来源设置" in visible(terminal)
            assert "取消登记" not in visible(terminal)
            assert path.read_text("utf8") == original
            await pilot.press("end", "x", "f9")
            assert "未保存" in visible(terminal)
            assert not terminal.screen.is_modal
            await pilot.press("escape")
            assert "放弃修改" in visible(terminal)
            await pilot.press("down", "enter", "f9")
            assert "确认取消「old」的来源登记" in visible(terminal)
            assert path.read_text("utf8") == original
            await pilot.press("down", "enter")
            assert "sources" not in path.read_text("utf8")

    asyncio.run(run())


def test_manage_source_with_mouse(client, tmp_path):
    path = tmp_path / "voxrelay.toml"

    async def run(size):
        path.write_text(
            '[[sources]]\nname = "Reader"\nmethod = "GET"\n', encoding="utf8"
        )
        terminal = VoxRelay(app)
        async with terminal.run_test(size=size) as pilot:

            async def click(text, times=1):
                for y, row in enumerate(visible(terminal).splitlines()):
                    if text in row:
                        await pilot.click(
                            offset=(cell_len(row.split(text)[0]), y), times=times
                        )
                        await pilot.pause()
                        return
                raise AssertionError(visible(terminal))

            await pilot.press("f3")
            assert "跟随默认" in visible(terminal)
            await click("Reader")
            assert isinstance(terminal.focused, DataTable)
            await click("Reader")
            assert "来源管理" in visible(terminal)
            await click("Reader", times=2)
            form = visible(terminal)
            assert "跟随默认（当前为「默认」）" in form
            assert not terminal.screen.query("PageHelp")
            assert "Ctrl+S 保存  Esc 返回" in form
            assert "取消登记" not in form
            assert (
                form.index("来源名称")
                < form.index("使用的规则集")
                < form.index("匹配条件")
            )
            await pilot.press("end", "x")
            assert "未保存" in visible(terminal)
            await click(" 保存 ")
            assert "Readerx" in path.read_text("utf8")
            await click("返回")
            assert "来源管理" in visible(terminal)
            await click("取消登记")
            assert "确认取消「Readerx」的来源登记" in visible(terminal)
            await pilot.press("escape")
            assert "Readerx" in path.read_text("utf8")

    asyncio.run(run((80, 24)))
    asyncio.run(run((120, 30)))


def test_source_columns_and_context_actions(client, tmp_path, edge_requests):
    path = tmp_path / "voxrelay.toml"
    original = '[[sources]]\nname="朗读"\nmethod="POST"\norigin="' + "a" * 100 + '"\n'
    path.write_text(original, encoding="utf8")
    client.get(
        "/v1/audio/speech",
        query_string={"input": "test\n第二行" + "很长" * 50 + "needle"},
        headers={"User-Agent": "Studio/1"},
    )

    def columns(output, *labels):
        rows = output.splitlines()[5:]
        return {
            cell_len(next(line for line in rows if label in line).split(label)[0])
            for label in labels
        }

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f3")
            for width, height in ((80, 24), (120, 30)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                output = visible(terminal)
                lines = output.splitlines()
                assert not lines[0].strip() and lines[1].strip() == "来源管理"
                assert "来源名称" not in output
                for title, labels, first_row in (
                    ("已登记来源", ["使用的规则集"], "朗读"),
                    ("最近请求", ["登记状态", "请求内容", "请求时间"], "Studio"),
                ):
                    header = next(i for i, line in enumerate(lines) if title in line)
                    assert not lines[header - 1].strip()
                    assert lines[header].split() == [title, "1", *labels]
                    assert first_row in lines[header + 1]
                assert (
                    "匹配条件" not in output
                    and "POST" not in output
                    and "aaa" not in output
                )
                assert len(columns(output, "使用的规则集", "跟随默认")) == 1
                assert len(columns(output, "登记状态", "未登记")) == 1
                assert len(columns(output, "请求内容", "test 第二行")) == 1
                assert "…" in output and "needle" not in output
                assert "GET" not in output and "Studio/1" not in output
                stamp = re.search(r"\d\d:\d\d:\d\d", output)
                assert stamp and len(columns(output, "请求时间", stamp.group())) == 1
                assert " · " not in output and "登记为来源" not in output
                assert "F9 取消登记" in output
            await pilot.press(*"needle")
            assert "Studio" in visible(terminal) and "朗读" not in visible(terminal)
            assert "已登记来源 0" in visible(terminal)
            await pilot.press("home", "ctrl+k", *"aaa")
            assert "朗读" in visible(terminal) and "Studio" not in visible(terminal)
            await pilot.press("home", "ctrl+k", "down")
            assert "Enter 登记  F5 刷新  Esc 返回" in visible(terminal)
            assert "取消登记" not in visible(terminal)
            await pilot.press("ctrl+up", "f9")
            assert not terminal.screen.is_modal
            assert path.read_text("utf8") == original
            await pilot.press("tab", "down")
            assert "Enter 登记" in visible(terminal)
            await pilot.press("up")
            assert "Enter 打开" in visible(terminal)
            await pilot.press("down")
            assert "Enter 登记" in visible(terminal)
            await pilot.click("#open-source")
            await pilot.pause()
            assert "登记为来源" in visible(terminal)

    asyncio.run(run())


def test_reorder_and_unregister_selected_source(client, tmp_path):
    path = tmp_path / "voxrelay.toml"
    path.write_text(
        '[[sources]]\nname="Demo1"\n[[sources]]\nname="Other"\n[[sources]]\nname="Demo2"\n',
        encoding="utf8",
    )

    def names():
        return [source.name for source in app.config["CONFIG_STORE"].load().sources]

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f3", *"Demo")
            assert "Ctrl+↑↓ 调整顺序" in visible(terminal)
            await pilot.click("#reorder-hint")
            assert names() == ["Demo1", "Other", "Demo2"]
            await pilot.press("ctrl+down", "ctrl+down")
            assert names() == ["Demo2", "Other", "Demo1"]
            await pilot.press("ctrl+up", "ctrl+up")
            assert names() == ["Demo1", "Other", "Demo2"]
            await pilot.press("down", "f9")
            assert "确认取消「Demo2」的来源登记" in visible(terminal)
            await pilot.press("enter")
            assert names() == ["Demo1", "Other", "Demo2"]
            await pilot.click("#unregister-selected", offset=(4, 0))
            await pilot.pause()
            assert "确认取消「Demo2」的来源登记" in visible(terminal)
            await pilot.press("down", "enter")
            assert names() == ["Demo1", "Other"]
            assert "Demo2" not in visible(terminal)

    asyncio.run(run())


def test_source_actions_do_not_overwrite_external_changes(client, tmp_path):
    path = tmp_path / "voxrelay.toml"
    original = '[[sources]]\nname="First"\n[[sources]]\nname="Second"\n'
    path.write_text(original, encoding="utf8")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f3")
            changed = original.replace("First", "Updated")
            path.write_text(changed, encoding="utf8")
            await pilot.press("ctrl+down")
            assert path.read_text("utf8") == changed
            await pilot.press("f5", "f9")
            path.write_text(original, encoding="utf8")
            await pilot.press("down", "enter")
            assert path.read_text("utf8") == original

    asyncio.run(run())


def test_empty_sources_and_unmatched_filter(client, edge_requests):
    async def run(size):
        terminal = VoxRelay(app)
        async with terminal.run_test(size=size) as pilot:
            await pilot.press("f3")
            rows = visible(terminal).splitlines()

            def line(label):
                return next(i for i, row in enumerate(rows) if label in row)

            assert (
                line("已登记来源 0")
                < line("暂无已登记来源")
                < line("最近请求 0")
                < line("暂无请求记录")
            )
            assert line("最近请求") >= size[1] // 2 - 1
            assert "请求时间" in visible(terminal)
            open_source = terminal.screen.query_one("#open-source")
            assert open_source.disabled
            await pilot.click(open_source)
            assert terminal.focused is terminal.screen.query_one("Input")
            await pilot.press("enter")
            await asyncio.to_thread(
                client.get,
                "/v1/audio/speech?input=test",
                headers={"User-Agent": "Sample/1"},
            )
            await pilot.press("f5")
            await pilot.pause()
            assert "Sample" in visible(terminal) and "最近请求 1" in visible(terminal)
            assert not open_source.disabled
            await pilot.press("x")
            assert "最近请求 0" in visible(terminal)
            assert "没有匹配的请求" in visible(terminal)
            assert "暂无已登记来源" in visible(terminal)
            assert open_source.disabled

    asyncio.run(run((80, 24)))


def test_recent_requests_follow_current_matches(client, tmp_path, edge_requests):
    path = tmp_path / "voxrelay.toml"
    path.write_text(
        '[[sources]]\nname="Reader"\nheaders={X-Device="A"}\nruleset="弹幕"\n',
        encoding="utf8",
    )
    for device in ("A", "B", "B"):
        client.get(
            "/v1/audio/speech",
            query_string={"input": "弹幕：  原文"},
            headers={"User-Agent": "Reader/2.0", "X-Device": device},
        )
    assert edge_requests[0][0] != "弹幕：  原文"

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f3", "down")
            output = visible(terminal)
            assert output.count("弹幕：  原文") == 3
            assert output.count("未登记") == 2
            assert re.search(r"Reader +已登记 +弹幕", output)
            assert "Enter 登记" in output
            await pilot.press("down", "down")
            assert "Enter 打开" in visible(terminal)
            assert "F9 取消登记" not in visible(terminal)
            await pilot.press("up")
            assert "Enter 登记" in visible(terminal)
            await pilot.press("down", "enter")
            assert "来源设置" in visible(terminal)
            await pilot.press("end", "X", "ctrl+s", "escape")
            assert visible(terminal).count("ReaderX") == 2
            assert "Enter 打开" in visible(terminal)
            await pilot.press("up", "up", "up", "f9", "down", "enter")
            assert "ReaderX" not in visible(terminal)
            assert visible(terminal).count("未登记") == 3
            assert "Enter 登记" in visible(terminal)
            await pilot.press("enter")
            assert "登记为来源" in visible(terminal)
            await pilot.press("ctrl+s", "escape")
            assert "Enter 打开" in visible(terminal)
            assert visible(terminal).count("弹幕：  原文") == 3
            assert "未登记" not in visible(terminal)
            await pilot.press("enter")
            assert "来源设置" in visible(terminal)

    asyncio.run(run())


def test_request_status_after_removing_overlapping_sources(
    client, tmp_path, edge_requests, monkeypatch
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    (tmp_path / "voxrelay.toml").write_text(
        '[[sources]]\nname="直播间"\nmethod="GET"\nproduct="Reader"\n'
        '[[sources]]\nname="通用"\nmethod="GET"\n',
        encoding="utf8",
    )
    client.get("/v1/audio/speech?input=sample", headers={"User-Agent": "Reader/1"})

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 30)) as pilot:
            await pilot.press("f3")
            for name, status, color in [
                ("直播间", "已登记", "#63d98b"),
                ("通用", "已登记", "#63d98b"),
                ("Reader", "未登记", "#a6a6a6"),
            ]:
                line = next(
                    strip
                    for strip in terminal.screen._compositor.render_strips()
                    if "sample" in strip.text
                )
                assert line.text.split()[1:4] == [name, status, "sample"]
                segment = next(part for part in line if status in part.text)
                assert segment.style and segment.style.color
                assert segment.style.color.name == color
                if status == "已登记":
                    await pilot.press("f9", "down", "enter")
            assert "Enter 登记" in visible(terminal)

    asyncio.run(run())


def test_source_tables_scroll_and_select_independently(client, tmp_path, edge_requests):
    (tmp_path / "voxrelay.toml").write_text(
        "".join(f'[[sources]]\nname="Source{i}"\n' for i in range(16)), encoding="utf8"
    )
    for i in range(16):
        client.get(
            "/v1/audio/speech?input=sample", headers={"User-Agent": f"Reader{i}/1"}
        )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f3")
            upper, lower = terminal.screen.query(DataTable)
            for width, height, count in ((120, 30, 9), (80, 24, 6)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                lines = visible(terminal).splitlines()
                assert sum("Source" in line for line in lines) == count
                assert sum("Reader" in line for line in lines) == count
                assert not lines[lower.region.y - 1].strip()
                assert (
                    upper.region.x
                    == lower.region.x
                    == terminal.screen.query_one(Input).region.x
                )
            lower.post_message(
                MouseScrollDown(lower, 4, 1, 0, 1, 0, False, False, False)
            )
            await pilot.pause()
            assert lower.scroll_y > 0
            await pilot.press("tab", "ctrl+end", "down")
            assert terminal.focused is lower
            assert lower.scroll_y == 0
            assert "Reader15" in lower.render_line(1).text
            await pilot.press("up", "ctrl+home")
            for table in (upper, lower):
                table.post_message(
                    MouseScrollDown(table, 4, 1, 0, 1, 0, False, False, False)
                )
                await pilot.pause()
                assert table.scroll_y > 0
                heading = "已登记来源 16" if table is upper else "最近请求 16"
                assert heading in table.render_line(0).text
                if table is upper:
                    assert lower.scroll_y == 0
            upper_offset = upper.scroll_y
            name = lower.render_line(2).text.split()[1]
            await pilot.click(lower, offset=(36, 2))
            await pilot.pause()
            assert terminal.focused is lower
            assert upper.scroll_y == upper_offset
            assert lower.get_row_at(lower.cursor_row)[0].plain.split()[1] == name
            assert "Enter 登记" in visible(terminal)
            assert "取消登记" not in visible(terminal)
            await pilot.click(lower, offset=(36, 2))
            assert "来源管理" in visible(terminal)
            await pilot.click(upper, offset=(30, 2))
            await pilot.pause()
            assert terminal.focused is upper
            assert "F9 取消登记" in visible(terminal)
            assert "Enter 打开" in visible(terminal)
            await pilot.double_click(lower, offset=(36, 2))
            await pilot.pause()
            assert "登记为来源" in visible(terminal)
            assert terminal.screen.query_one(Input).value == name

    asyncio.run(run())
