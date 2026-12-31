import asyncio
import re
from itertools import pairwise

from flask.testing import FlaskClient
from rich.cells import cell_len
from terminal_helpers import visible
from textual.events import MouseScrollDown
from textual.widgets import Button, DataTable, Input

from app import app
from speech.terminal import VoxRelay


def test_recent_requests_are_bounded_and_filterable(client: FlaskClient, edge_requests):
    for i in range(21):
        client.get(
            f"/v1/audio/speech?input=test{i:02}",
            headers={"User-Agent": f"Studio{i:02}/1.0"},
        )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(100, 36)) as pilot:
            await pilot.press("f3")
            listing = visible(terminal)
            assert "最近请求 20" in listing
            assert re.search(r"未登记.*test20.*\d\d:\d\d:\d\d", listing)
            assert "test00" not in listing
            await pilot.press("pagedown", "pagedown")
            await pilot.pause()
            assert all(
                f"test{i:02}" in listing + visible(terminal) for i in range(1, 21)
            )
            await pilot.press("pageup", "pageup")
            await pilot.resize_terminal(80, 24)
            await pilot.press("pagedown")
            await pilot.pause()
            assert "test20" not in visible(terminal) or "test06" in visible(terminal)
            await pilot.press("pageup", "down", "enter")
            await pilot.press("tab", "tab", "tab", "tab")
            assert "Studio19" in visible(terminal)
            await pilot.press("escape")
            await pilot.press(*"studio17")
            assert "最近请求 1 " in visible(terminal)
            assert "test17" in visible(terminal)
            assert "test18" not in visible(terminal)
            await pilot.press("escape", *"/sources studio17", "enter")
            assert "test17" in visible(terminal)
            assert "test18" not in visible(terminal)

    asyncio.run(run())


def test_register_rename_restart_and_unregister(
    client: FlaskClient, edge_requests, config_path, monkeypatch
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
            assert "未登记 [通用] " + text in visible(terminal)
            await pilot.press("f3")
            assert "浏览器扩展 hdhinadi" not in visible(terminal)
            await pilot.press("enter")
            assert "Danmaku" in visible(terminal)
            assert re.search(r"来源设置 +未登记", visible(terminal))
            assert "Ctrl+S 保存  Esc 返回" in visible(terminal)
            assert "未保存" not in visible(terminal)
            await pilot.press("escape")
            assert "来源管理" in visible(terminal)
            await pilot.press("enter", "end", "x", "escape")
            assert "离开前要保存修改吗？" in visible(terminal)
            assert terminal.focused is terminal.screen.query_one("#cancel")
            buttons = terminal.screen.query(Button)
            assert [str(button.label) for button in buttons] == [
                "[ 保存 ]",
                "[ 不保存 ]",
                "[ 取消 ]",
            ]
            assert buttons[0].region.y == buttons[1].region.y == buttons[2].region.y
            assert "[ 保存 ]  [ 不保存 ]  [ 取消 ]" in visible(terminal)
            assert "来源设置" in visible(terminal)
            await pilot.press("enter")
            assert re.search(r"来源设置 +未保存", visible(terminal))
            await pilot.press("escape", "right", "escape")
            assert re.search(r"来源设置 +未保存", visible(terminal))
            await pilot.press("escape")
            await pilot.click(offset=(0, 0))
            await pilot.pause()
            assert re.search(r"来源设置 +未保存", visible(terminal))
            await pilot.press("backspace")
            assert re.search(r"来源设置 +未登记", visible(terminal))
            assert "F9 取消登记" not in visible(terminal)
            assert not terminal.screen.query("PageHelp")
            await pilot.press("home", "ctrl+k", *"Studio", "tab", "enter")
            assert "固定" not in visible(terminal)
            assert "通用" in visible(terminal) and "弹幕" in visible(terminal)
            await pilot.press("end", "enter", "ctrl+s")
            assert "Ctrl+S 保存" in visible(terminal)
            assert "未登记" not in visible(terminal)
            assert "Studio" in visible(terminal)
            assert "取消登记" not in visible(terminal)
            await pilot.press("f9")
            assert "来源设置" in visible(terminal)
            await pilot.press("escape", "escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "Studio [弹幕] " + live in visible(terminal)
            assert visible(terminal).count("未登记 [通用] " + text) == 3

        monkeypatch.setitem(app.extensions, "recent_requests", RecentRequests())
        monkeypatch.setitem(app.config, "CONFIG_STORE", ConfigStore(config_path))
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
            await pilot.press("f3", "f9", "left", "enter", "escape")
            await asyncio.to_thread(speak)
            await pilot.pause()
            assert "未登记 [通用] " + text in visible(terminal)

    asyncio.run(run())
    assert edge_requests == [
        (text, "zh-CN-XiaoxiaoNeural", "+0%"),
        (live, "zh-CN-XiaoxiaoNeural", "+20%"),
    ]


def test_edit_conditions_preserves_priority_and_guards_real_changes(
    client, config_path, edge_requests, caplog, monkeypatch
):
    config_path.write_text(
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
            await pilot.press("enter", "home", "enter", "escape")
            assert "不保存" in visible(terminal)
            await pilot.press("escape", "escape", "right", "enter")
            assert "来源管理" in visible(terminal)
            await pilot.press("enter", "end", "x", "backspace", "escape")
            assert "来源管理" in visible(terminal)
            await pilot.press("enter", "end", "x", "escape", "left", "enter")
            assert "secondx" not in visible(terminal)

    asyncio.run(run())

    from speech.config import ConfigStore

    store = ConfigStore(config_path)
    assert [(s.name, s.method) for s in store.load().sources] == [
        ("first", "GET"),
        ("second", "GET"),
    ]
    monkeypatch.setitem(app.config, "CONFIG_STORE", store)
    client.get("/v1/audio/speech?input=test")
    assert "first [通用]" in caplog.text


def test_query_names_and_add_custom_header(client, edge_requests, caplog, config_path):
    from speech.config import ConfigStore

    config_path.write_text('[[sources]]\nname = "Existing"\n', encoding="utf8")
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
            assert "客户端 1" not in output
            assert "浏览器扩展 12345678" not in output
            assert "Reader " not in output and "Reader/2.3" not in output
            assert "INFO" not in output
            await pilot.press("f3", "f6", *"reader", "enter")
            await pilot.press(
                *"Reader",
                *(["tab"] * 4),
                "home",
                "ctrl+k",
                *"Reader",
                "tab",
                "tab",
                *"X-Device:A",
                "ctrl+s",
                "ctrl+s",
                "escape",
                "escape",
            )

    asyncio.run(run())
    sources = ConfigStore(config_path).load().sources
    assert [s.name for s in sources] == ["Existing", "Reader"]
    assert dict(sources[-1].headers) == {"X-Device": "A"}
    for device, expected in [("B", "未登记"), ("A", "Reader")]:
        caplog.clear()
        client.get(
            "/v1/audio/speech?input=test",
            headers={"User-Agent": "Reader/3.0", "X-Device": device},
        )
        assert expected + " [通用]" in caplog.text


def test_rename_preserves_source_table(client, config_path):
    original = '[[sources]]\nmethod = "GET" # keep\n# origin = "https://example.org"\nname = "old" # label\n'
    config_path.write_text(original, encoding="utf8")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press(
                "f3", "enter", "home", "ctrl+k", *"new", "ctrl+s", "ctrl+s"
            )
            assert config_path.read_text("utf8") == original.replace("old", "new")
            config_path.write_text(original, encoding="utf8")
            await pilot.press("end", "x", "ctrl+s")
            assert config_path.read_text("utf8") == original
            assert "未保存" in visible(terminal)

    asyncio.run(run())


def test_f9_only_unregisters_from_source_list(client, config_path):
    original = '[[sources]]\nname = "old"\n'
    config_path.write_text(original, encoding="utf8")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f3", "enter", "f9")
            assert "来源设置" in visible(terminal)
            assert "取消登记" not in visible(terminal)
            assert config_path.read_text("utf8") == original
            await pilot.press("end", "x", "f9")
            assert "未保存" in visible(terminal)
            assert not terminal.screen.is_modal
            await pilot.press("escape")
            assert "不保存" in visible(terminal)
            await pilot.press("left", "enter", "tab", "f9")
            assert "来源「old」的配置将被删除。" in visible(terminal)
            assert config_path.read_text("utf8") == original
            await pilot.press("left", "enter")
            await pilot.pause()
            assert "sources" not in config_path.read_text("utf8")
            assert "暂无已登记来源" in visible(terminal)
            assert isinstance(terminal.focused, Input)

    asyncio.run(run())


def test_manage_source_with_mouse(client, config_path):
    from speech.config import ConfigStore

    async def run(size):
        config_path.write_text(
            '[[sources]]\nname = "Reader"\nmethod = "GET"\n[[sources]]\nname = "Other"\n',
            encoding="utf8",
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
            assert "跟随默认（当前为「通用」）" in form
            assert not terminal.screen.query("PageHelp")
            assert "Ctrl+S 保存  Esc 返回" in form
            assert "取消登记" not in form
            assert "顺序" not in form
            assert "请求方式" in form and "Origin" in form
            assert "来源名称" not in form and "使用的规则集" not in form
            assert form.index("名称") < form.index("规则集") < form.index("匹配条件")
            await pilot.press("end", "x")
            assert "未保存" in visible(terminal)
            await click(" 保存 ")
            await pilot.press("ctrl+s")
            assert [s.name for s in ConfigStore(config_path).load().sources] == [
                "Readerx",
                "Other",
            ]
            await click("返回")
            assert "来源管理" in visible(terminal)
            await click("取消登记")
            dialog = visible(terminal)
            assert "来源「Readerx」的配置将被删除。" in dialog
            assert "[ 删除 ]  [ 保留 ]" in dialog
            keep = terminal.screen.query_one("#keep").region
            confirm = terminal.screen.query_one("#confirm").region
            panel = terminal.screen.query_one(".dialog")
            assert abs(panel.region.x + panel.region.right - size[0]) <= 1
            assert (
                abs((confirm.x - panel.region.x) - (panel.region.right - keep.right))
                <= 1
            )
            assert terminal.focused is terminal.screen.query_one("#keep")
            assert panel.border_title == "取消登记"
            assert "↑↓ 选择" not in dialog and "Enter 确认" not in dialog
            await click("来源「Readerx」")
            assert terminal.screen.is_modal
            await pilot.press("left")
            assert terminal.focused is terminal.screen.query_one("#confirm")
            await pilot.click(offset=(1, 1))
            await pilot.pause()
            assert not terminal.screen.is_modal
            assert "来源管理" in visible(terminal)
            assert "Readerx" in config_path.read_text("utf8")
            await click("取消登记")
            await pilot.press("escape")
            assert "Readerx" in config_path.read_text("utf8")
            await click("取消登记")
            await click("[ 删除 ]")
            assert "Readerx" not in config_path.read_text("utf8")

    asyncio.run(run((80, 24)))
    asyncio.run(run((120, 30)))


def test_source_columns_and_context_actions(client, config_path, edge_requests):
    original = """
[[sources]]
name = "朗读"
method = "POST"
origin = "https://live.example.com"
product = "ReadApp"
headers = { X-Device = "A" }

[[sources]]
name = "manual"
ruleset = "通用"
"""
    config_path.write_text(original, encoding="utf8")
    client.get(
        "/v1/audio/speech",
        query_string={"input": "test\n第二行" + "很长" * 50 + "needle"},
        headers={"User-Agent": "Studio/1"},
    )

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
                tabs = next(line for line in lines if "切换标签" in line)
                assert tabs.split() == [
                    "已登记",
                    "2",
                    "最近请求",
                    "1",
                    "F6",
                    "切换标签",
                ]
                assert "来源名称" not in output and "Studio" not in output
                assert "跟随默认（当前为「通用」）" in output
                starts = []
                for label, value in (
                    ("请求方式", "POST"),
                    ("Origin", "https://live.example.com"),
                    ("User-Agent", "ReadApp"),
                    ("X-Device", "A"),
                ):
                    line = next(line for line in lines if label in line)
                    assert line.split(label)[1].strip().startswith(value)
                    starts.append(cell_len(line.rsplit(value, 1)[0]))
                assert len(set(starts)) == 1
                actions = next(line for line in lines if "F9 取消登记" in line)
                assert tabs.endswith("F6 切换标签  ")
                assert actions.endswith("F9 取消登记  ")
                await pilot.click("#switch-source-tab")
                await pilot.pause()
                assert "F9 取消登记" in visible(terminal)
                await pilot.press("down")
                await pilot.pause()
                assert "使用的规则集  通用" in visible(terminal)
                assert "无匹配条件" in visible(terminal)
                assert "Origin" not in visible(terminal)
                await pilot.press("up", "f6")
                await pilot.pause()
                output = visible(terminal)
                assert "匹配条件" not in output and "F9 取消登记" not in output
                lines = output.splitlines()
                header = next(i for i, line in enumerate(lines) if "来源名称" in line)
                assert lines[header].split() == [
                    "来源名称",
                    "登记状态",
                    "请求内容",
                    "请求时间",
                ]
                row = lines[header + 1]
                stamp = re.search(r"\d\d:\d\d:\d\d", row)
                assert stamp and "Studio" not in row
                for label, value in (
                    ("登记状态", "未登记"),
                    ("请求内容", "test 第二行"),
                    ("请求时间", stamp.group()),
                ):
                    assert value in row
                    assert cell_len(lines[header].split(label)[0]) == cell_len(
                        row.split(value)[0]
                    )
                assert "…" in output and "needle" not in output
                assert "GET" not in output and "Studio/1" not in output
                assert "Enter 登记  F5 刷新  Esc 返回" in output
                await pilot.press("f6")
                await pilot.pause()
            await pilot.press(*"readapp")
            assert "已登记 1" in visible(terminal) and "manual" not in visible(terminal)
            await pilot.click("#recent-tab")
            await pilot.pause()
            await pilot.press(*"needle")
            assert "未登记" in visible(terminal) and "朗读" not in visible(terminal)
            await pilot.press("ctrl+up", "f9")
            assert not terminal.screen.is_modal
            assert config_path.read_text("utf8") == original
            await pilot.click("#registered-tab")
            await pilot.pause()
            assert (
                isinstance(terminal.focused, Input)
                and terminal.focused.value == "readapp"
            )
            await pilot.press("ctrl+tab")
            await pilot.pause()
            assert (
                isinstance(terminal.focused, Input)
                and terminal.focused.value == "needle"
            )
            await pilot.click("#open-source")
            await pilot.pause()
            assert re.search(r"来源设置 +未登记", visible(terminal))

    asyncio.run(run())


def test_reorder_and_unregister_selected_source(client, config_path):
    config_path.write_text(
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
            assert "来源「Demo2」的配置将被删除。" in visible(terminal)
            await pilot.press("enter")
            assert names() == ["Demo1", "Other", "Demo2"]
            await pilot.click("#unregister-selected", offset=(4, 0))
            await pilot.pause()
            assert "来源「Demo2」的配置将被删除。" in visible(terminal)
            await pilot.press("left", "right", "tab", "enter")
            assert names() == ["Demo1", "Other"]
            assert "Demo2" not in visible(terminal)

    asyncio.run(run())


def test_source_actions_do_not_overwrite_external_changes(client, config_path):
    original = '[[sources]]\nname="First"\n[[sources]]\nname="Second"\n'
    config_path.write_text(original, encoding="utf8")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f3")
            changed = original.replace("First", "Updated")
            config_path.write_text(changed, encoding="utf8")
            await pilot.press("ctrl+down")
            assert config_path.read_text("utf8") == changed
            await pilot.press("f5", "f9")
            config_path.write_text(original, encoding="utf8")
            await pilot.press("left", "enter")
            assert config_path.read_text("utf8") == original

    asyncio.run(run())


def test_empty_sources_and_unmatched_filter(client, edge_requests):
    async def run(size):
        terminal = VoxRelay(app)
        async with terminal.run_test(size=size) as pilot:
            await pilot.press("f3")
            assert "已登记 0" in visible(terminal)
            assert "最近请求 0" in visible(terminal)
            assert "暂无已登记来源" in visible(terminal)
            assert "请求时间" not in visible(terminal)
            open_source = terminal.screen.query_one("#open-source")
            assert open_source.disabled
            await pilot.click(open_source)
            assert terminal.focused is terminal.screen.query_one("Input")
            await pilot.press("enter", "f6")
            await pilot.pause()
            assert "暂无请求记录" in visible(terminal)
            assert "请求时间" in visible(terminal)
            assert open_source.disabled
            await asyncio.to_thread(
                client.get,
                "/v1/audio/speech?input=test",
                headers={"User-Agent": "Sample/1"},
            )
            await pilot.press("f5")
            await pilot.pause()
            assert "Sample" not in visible(terminal) and "最近请求 1" in visible(
                terminal
            )
            assert not open_source.disabled
            await pilot.press("x")
            await pilot.pause()
            assert "最近请求 0" in visible(terminal)
            assert "没有匹配的请求" in visible(terminal)
            await pilot.press("f6")
            await pilot.pause()
            assert "暂无已登记来源" in visible(terminal)
            assert open_source.disabled

    asyncio.run(run((80, 24)))


def test_recent_requests_follow_current_matches(client, config_path, edge_requests):
    config_path.write_text(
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
            await pilot.press("f3", "f6")
            await pilot.pause()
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
            assert "ReaderX" in visible(terminal)
            assert "Enter 打开" in visible(terminal)
            await pilot.press("f6")
            await pilot.pause()
            assert "ReaderX" in visible(terminal) and "使用的规则集  弹幕" in visible(
                terminal
            )
            await pilot.press("f9", "left", "enter", "f6")
            await pilot.pause()
            assert "ReaderX" not in visible(terminal)
            assert visible(terminal).count("未登记") == 3
            assert "Enter 登记" in visible(terminal)
            await pilot.press("enter")
            assert re.search(r"来源设置 +未登记", visible(terminal))
            await pilot.press(*"Reader", "ctrl+s", "escape")
            assert "Enter 打开" in visible(terminal)
            assert visible(terminal).count("弹幕：  原文") == 3
            assert "未登记" not in visible(terminal)
            await pilot.press("f6")
            await pilot.pause()
            assert "已登记 1" in visible(terminal) and "Reader" in visible(terminal)
            await pilot.press("enter")
            assert "来源设置" in visible(terminal)

    asyncio.run(run())


def test_request_status_after_removing_overlapping_sources(
    client, config_path, edge_requests, monkeypatch
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    config_path.write_text(
        '[[sources]]\nname="直播间"\nmethod="GET"\nproduct="Reader"\n'
        '[[sources]]\nname="通用"\nmethod="GET"\n',
        encoding="utf8",
    )
    client.get("/v1/audio/speech?input=sample", headers={"User-Agent": "Reader/1"})

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 30)) as pilot:
            await pilot.press("f3", "f6")
            await pilot.pause()
            for name, status, color in [
                ("直播间", "已登记", "#63d98b"),
                ("通用", "已登记", "#63d98b"),
                ("", "未登记", "#a6a6a6"),
            ]:
                await pilot.pause()
                line = next(
                    strip
                    for strip in terminal.screen._compositor.render_strips()
                    if "sample" in strip.text
                )
                assert line.text.split()[1:-1] == [
                    x for x in (name, status, "sample") if x
                ]
                segment = next(part for part in line if status in part.text)
                assert segment.style and segment.style.color
                assert segment.style.color.name == color
                if status == "已登记":
                    await pilot.press("f6", "f9", "left", "enter", "f6")
            assert "Enter 登记" in visible(terminal)

    asyncio.run(run())


def test_source_tabs_preserve_cursor_scroll_and_filters(
    client, config_path, edge_requests
):
    config_path.write_text(
        "".join(f'[[sources]]\nname="Source{i}"\n' for i in range(20)), encoding="utf8"
    )
    for i in range(20):
        client.get(
            "/v1/audio/speech?input=sample", headers={"User-Agent": f"Reader{i}/1"}
        )

    async def run(size):
        terminal = VoxRelay(app)
        async with terminal.run_test(size=size) as pilot:
            await pilot.press("f3", *"source")
            names, history = terminal.screen.query(DataTable)
            await pilot.press("tab", "ctrl+end")
            await pilot.pause()
            assert names.cursor_row == 19 and names.scroll_y > 0
            offset = names.scroll_y
            await pilot.click("#recent-tab")
            await pilot.pause()
            await pilot.press(*"sample", "down")
            history.post_message(
                MouseScrollDown(history, 4, 1, 0, 1, 0, False, False, False)
            )
            await pilot.pause()
            assert history.cursor_row == 1 and history.scroll_y > 0
            assert "来源名称" in history.render_line(0).text
            history_offset = history.scroll_y
            await pilot.press("f6")
            await pilot.pause()
            assert (
                isinstance(terminal.focused, Input)
                and terminal.focused.value == "source"
            )
            assert names.cursor_row == 19 and names.scroll_y == offset
            assert "F9 取消登记" in visible(terminal)
            await pilot.click(names, offset=(5, 2))
            await pilot.pause()
            assert terminal.focused is names
            selected_name = names.get_row_at(names.cursor_row)[0].plain.split()[1]
            assert visible(terminal).count(selected_name) == 2
            await pilot.press("f6")
            await pilot.pause()
            assert (
                isinstance(terminal.focused, Input)
                and terminal.focused.value == "sample"
            )
            assert history.cursor_row == 1 and history.scroll_y == history_offset
            number = history.render_line(2).text.split()[0]
            await pilot.click(history, offset=(36, 2))
            await pilot.pause()
            assert terminal.focused is history
            assert history.get_row_at(history.cursor_row)[0].plain.split() == [number]
            assert "Enter 登记" in visible(terminal)
            assert "取消登记" not in visible(terminal)
            await pilot.click(history, offset=(36, 2))
            assert "来源管理" in visible(terminal)
            await pilot.double_click(history, offset=(36, 2))
            await pilot.pause()
            assert re.search(r"来源设置 +未登记", visible(terminal))
            assert terminal.screen.query_one("#source-name", Input).value == ""

    for size in ((80, 24), (120, 30)):
        asyncio.run(run(size))


def test_header_picker_and_registration(client, config_path, caplog):
    from unittest.mock import patch

    from textual.events import Paste
    from werkzeug.datastructures import Headers

    from speech.config import ConfigStore
    from speech.source_screen import SourceEditor

    recent = app.extensions["recent_requests"]
    recent.record(
        "POST",
        Headers(
            {
                "Authorization": "Bearer chosen",
                "Cookie": "session=abc",
                "X-Secret": "do-not-save",
                "User-Agent": "Chat/2.0",
                "Origin": "https://reader.example",
            }
        ),
        "test",
        "my-room",
    )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(80, 24)) as pilot:
            await pilot.press("f3", "enter")
            editor = terminal.screen
            assert isinstance(editor, SourceEditor)
            assert editor.title_input.value == ""
            assert editor.method.value == "POST"
            assert editor.origin.value == "https://reader.example"
            assert editor.user_agent.value == "Chat/2.0"
            assert editor.query_source.value == "my-room"
            assert editor.headers_input.text == ""

            with patch.object(editor, "notify") as notify:
                await pilot.press("ctrl+s")
                notify.assert_called_once_with("请输入来源名称", severity="error")
            await pilot.press("f1")
            assert "=Chat" in visible(terminal) and "包含 Chat" in visible(terminal)
            await pilot.press(
                "escape", *"Studio", "tab", "tab", "enter", "end", "enter"
            )
            assert editor.method.value == ""
            editor.headers_input.focus()
            terminal.post_message(Paste("X-Test:abc:123\nCookie:    old"))
            await pilot.pause()
            await pilot.press("f2")
            assert "Bearer chosen" in visible(terminal)
            await pilot.press("space", "down")
            output = visible(terminal)
            assert "  [*] Authorization: Bearer chosen" in output
            assert "❯ [ ] Cookie: session=abc" in output
            await pilot.press("space")
            assert "❯ [*] Cookie: session=abc" in visible(terminal)
            await pilot.press("enter")
            await pilot.pause()
            assert (
                editor.headers_input.text
                == "X-Test:abc:123\nCookie: session=abc\nAuthorization: Bearer chosen"
            )
            assert not config_path.exists()
            await pilot.press("down", "down", "end", "1", "ctrl+s")
            assert "未保存" not in visible(terminal)
            await pilot.press("escape", "enter")
            await pilot.press(*(["tab"] * 6))
            await pilot.pause()
            assert "从本次请求中选取" in visible(terminal)
            await pilot.click("#pick-headers")
            await pilot.pause()
            assert terminal.screen.is_modal
            await pilot.press("escape")

    asyncio.run(run())
    saved = ConfigStore(config_path).load().sources[0]
    assert (
        saved.name == "Studio" and saved.method is None and saved._source == "my-room"
    )
    assert dict(saved.headers) == {
        "X-Test": "abc:123",
        "Authorization": "Bearer chosen1",
        "Cookie": "session=abc",
    }
    assert "do-not-save" not in config_path.read_text("utf8")
    assert "Bearer chosen" not in caplog.text and "session=abc" not in caplog.text


def test_multiline_header_validation():
    import pytest

    from speech.source_screen import parse_headers

    assert parse_headers("A:1\r\n\r\nB:   http://host:42") == (
        ("A", "1"),
        ("B", "http://host:42"),
    )
    for raw in ("X", "Bad Name: a", ": value", "X: one\nx: two"):
        with pytest.raises(ValueError):
            parse_headers(raw)


def test_registration_requires_unique_name_and_condition(client, config_path):
    from unittest.mock import patch

    from werkzeug.datastructures import Headers

    from speech.source_screen import SourceEditor

    config_path.write_text(
        '[[sources]]\nname="Existing"\nmethod="POST"\n', encoding="utf8"
    )
    app.extensions["recent_requests"].record("GET", Headers(), "test")

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test() as pilot:
            await pilot.press("f3", "f6", "enter")
            editor = terminal.screen
            assert isinstance(editor, SourceEditor)
            assert editor.method.value == "GET"
            with patch.object(editor, "notify") as notify:
                editor.title_input.value = "Existing"
                await pilot.press("ctrl+s")
                notify.assert_called_with("来源名称不能重复。", severity="error")
                editor.title_input.value = "New"
                editor.method.value = ""
                await pilot.press("ctrl+s")
                notify.assert_called_with("请至少填写一个匹配条件。", severity="error")
            assert len(editor.store.load().sources) == 1

    asyncio.run(run())


def test_source_form_layout_and_dialog_controls(client):
    from werkzeug.datastructures import Headers

    from speech.source_screen import SourceEditor, SourceField

    app.extensions["recent_requests"].record(
        "GET", Headers({"X-One": "first", "X-Two": "second"}), "sample"
    )

    async def run(size):
        terminal = VoxRelay(app)
        async with terminal.run_test(size=size) as pilot:
            await pilot.press("f3", "enter")
            editor = terminal.screen
            assert isinstance(editor, SourceEditor)
            fields = list(editor.query(SourceField))
            assert len(fields) == 6 and all(row.region.height == 3 for row in fields)
            for field in fields:
                assert field.label.region.width == 12
                assert field.control.region.x - field.region.x == 14
            assert editor.headers_input.region.height == 7
            assert editor.headers_input.region.width == fields[4].region.width
            scrollbar = editor.query_one("VerticalScroll").vertical_scrollbar
            assert scrollbar.region.x - editor.headers_input.region.right == 2
            assert scrollbar.region.x - fields[-1].region.right == 2
            if size[0] == 120:
                assert fields[0].region.y == fields[1].region.y
                assert fields[2].region.y == fields[3].region.y
                assert fields[0].region.right < fields[1].region.x
                assert fields[4].region.bottom < fields[5].region.y
            else:
                assert all(a.region.bottom < b.region.y for a, b in pairwise(fields))
            title_region = editor.query_one(".page-title").region
            footer_region = editor.query_one(".actions").region
            scroll_region = editor.query_one("VerticalScroll").region
            assert title_region.height == 3
            assert title_region.bottom + 1 == scroll_region.y
            assert scroll_region.bottom + 1 == footer_region.y
            lines = visible(terminal).splitlines()
            assert lines[title_region.bottom - 1] == lines[footer_region.y]
            assert "─" in lines[footer_region.y]
            assert editor.query_one("#save-source").region.x == fields[0].region.x
            assert (
                editor.query_one("#source-help").region.right
                == editor.query_one("#pick-headers").region.right
                == editor.headers_input.region.right
            )
            matching, headers = editor.query(".group-label")
            assert (
                matching.region.y - fields[1].region.bottom
                == headers.region.y - fields[-1].region.bottom
                == 1
            )
            footer = next(
                line for line in visible(terminal).splitlines() if "Ctrl+S 保存" in line
            )
            assert footer.rstrip().endswith("F1 帮助") and "F2" not in footer
            await pilot.click("#source-help")
            await pilot.pause()
            dialog = terminal.screen.query_one(".dialog")
            assert dialog.border_title == "帮助"
            lines = visible(terminal).splitlines()
            body = dialog.content_region
            assert [
                line.split("│")[1].rstrip() for line in lines[body.y : body.bottom]
            ] == [
                "  User-Agent",
                "    Chat     包含 Chat",
                "    =Chat    完全等于 Chat",
                "    不支持通配符或正则表达式。",
                "",
                "  Esc 返回",
            ]
            await pilot.click("#close-help")
            await pilot.pause()
            assert isinstance(terminal.screen, SourceEditor)
            await pilot.press(*(["tab"] * 6))
            await pilot.pause()
            assert editor.headers_input.has_focus
            assert editor.query_one(".actions").region == footer_region
            assert editor.headers_input.region.bottom + 1 == footer_region.y
            assert any(
                "自定义请求头" in line and "F2 从本次请求中选取" in line
                for line in visible(terminal).splitlines()
            )
            await pilot.click("#pick-headers")
            await pilot.pause()
            assert (
                terminal.screen.query_one(".dialog").border_title == "从本次请求中选取"
            )
            assert "Space 选择    Enter 填入    Esc 返回" in visible(terminal)
            await pilot.click("SelectionList", offset=(5, 0))
            await pilot.click("#accept-headers")
            await pilot.pause()
            assert editor.headers_input.text == "X-One: first"
            assert editor.query_one(".page-title").region == title_region
            lines = visible(terminal).splitlines()
            title = next(line for line in lines if "来源设置" in line)
            assert title.rstrip().endswith("未保存")
            assert cell_len(title.rstrip()) == cell_len(footer.rstrip())
            await pilot.press(*(["shift+tab"] * 6))
            await pilot.pause()
            assert terminal.focused is editor.title_input
            assert "名称" in visible(terminal)

    for size in ((80, 24), (120, 30)):
        asyncio.run(run(size))


def test_source_field_clicks_and_responsive_dropdown(client):
    from werkzeug.datastructures import Headers

    from speech.source_screen import SourceEditor, SourceField

    app.extensions["recent_requests"].record(
        "POST", Headers({"Origin": "https://example.com"}), "sample"
    )

    async def run():
        terminal = VoxRelay(app)
        async with terminal.run_test(size=(120, 30)) as pilot:
            await pilot.press("f3", "enter", *"abcdef")
            editor = terminal.screen
            assert isinstance(editor, SourceEditor)
            name, rules, method, origin, *_ = editor.query(SourceField)
            await pilot.click(origin, offset=(1, 2))
            assert editor.origin.has_focus
            await pilot.click(name.label)
            assert editor.title_input.has_focus
            await pilot.click(editor.title_input, offset=(2, 0))
            assert editor.title_input.cursor_position == 2
            await pilot.click(rules, offset=(1, 0))
            await pilot.pause()
            assert editor.binding.expanded
            rules_menu = editor.binding.query_one("SelectOverlay")
            assert rules_menu.region.height == 11
            # The upper blank row of the second option selects it.
            await pilot.click(rules_menu, offset=(4, 4))
            await pilot.pause()
            assert editor.binding.value == "通用"
            await pilot.click(method.label)
            await pilot.pause()
            assert editor.method.expanded
            menu = editor.method.query_one("SelectOverlay")
            assert menu.styles.background.hex == "#FFFFFF"
            assert tuple(menu.styles.padding) == (1, 1, 1, 1)
            assert menu.region.height == 11
            # The lower blank row of the first option selects it.
            await pilot.click(menu, offset=(3, 3))
            await pilot.pause()
            assert editor.method.value == "GET"
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            assert method.region.bottom < origin.region.y
            await pilot.press("enter")
            await pilot.pause()
            assert menu.region.height == 11
            assert menu.region.bottom <= editor.query_one(".actions").region.y
            await pilot.press("end", "enter")
            assert editor.method.value == ""
            await pilot.press("tab", "tab", "tab", "tab")
            await pilot.pause()
            assert editor.headers_input.has_focus
            await pilot.resize_terminal(120, 42)
            await pilot.pause()
            assert editor.headers_input.region.height > 7
            assert (
                editor.headers_input.region.bottom + 1
                == editor.query_one(".actions").region.y
            )
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            assert (
                editor.headers_input.region.bottom
                <= editor.query_one(".actions").region.y
            )
            await pilot.click(editor.headers_input, offset=(0, 0))
            assert editor.headers_input.has_focus
            await pilot.resize_terminal(48, 12)
            await pilot.press(*(["shift+tab"] * 4), "enter")
            await pilot.pause()
            assert menu.region.bottom <= editor.query_one(".actions").region.y

    asyncio.run(run())
