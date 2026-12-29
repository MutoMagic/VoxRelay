import asyncio
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from terminal_helpers import visible

from app import create_app
from speech.config import Settings
from speech.sources import Source
from speech.terminal import VoxRelay
from tools.dev.terminal import DevVoxRelay, development_app


def test_dev_is_empty_then_persists_only_config(tmp_path: Path):
    real = create_app(tmp_path)
    settings = Settings(sources=(Source("正式来源"),))
    real.config["CONFIG_STORE"].save(settings)
    terminal = DevVoxRelay(development_app(tmp_path))
    assert (
        terminal.store.path == tmp_path.resolve() / ".dev" / "config" / "settings.toml"
    )
    assert not terminal.store.path.parent.exists()
    assert terminal.store.load() == Settings()
    assert not terminal.recent.snapshot()
    assert terminal.api.url_map.bind("localhost").match(
        "/v1/audio/speech", method="POST"
    )

    async def run():
        async with terminal.run_test():
            for _ in range(2):
                terminal.apply_command("sources")
                terminal.apply_command("rules")
            terminal.apply_command("one")

        restarted = DevVoxRelay(development_app(tmp_path))
        assert not restarted.recent.snapshot()
        stored = restarted.store.load()
        assert stored == terminal.store.load()
        assert {"RC", "RC 2"} <= {s.name for s in stored.sources}
        assert stored.rulesets["英文缩写 2"].references == {"朗读清理 2"}
        async with restarted.run_test():
            restarted.store.save(replace(stored, sources=(Source("RC", "英文缩写"),)))
            restarted.apply_command("clear_rules")
            assert restarted.store.load() == Settings(sources=(Source("RC"),))
            restarted.apply_command("clear_sources")
            assert restarted.store.load() == Settings()
            restarted.apply_command("sources")
            restarted.apply_command("five")
            other = restarted.store.path.with_name("other.toml")
            other.write_text("untouched")
            restarted.apply_command("reset")
            assert restarted.store.load() == Settings()
            assert not restarted.recent.snapshot()
            assert not restarted.store.path.exists()
            assert other.read_text() == "untouched"
            assert real.config["CONFIG_STORE"].load() == settings

    asyncio.run(run())


def test_dev_footer_and_global_devtools(tmp_path: Path):
    async def run():
        terminal = DevVoxRelay(development_app(tmp_path))
        async with terminal.run_test(size=(80, 24)) as pilot:
            footer = visible(terminal).splitlines()[-1]
            assert footer.endswith("[DEV] 127.0.0.1:1234")
            assert "F12" not in footer and "开发工具" not in footer
            terminal.records.unread = 2
            terminal.records.show_status()
            await pilot.pause()
            assert "[DEV] ↓ 2 条新日志" in visible(terminal)
            await pilot.press("slash")
            assert "[DEV] ↓ 2 条新日志" in visible(terminal)
            await pilot.press("ctrl+end", "escape")
            assert visible(terminal).splitlines()[-1] == footer
            with patch.object(terminal, "open_devtools") as open_tools:
                await pilot.press("ctrl+p")
                panel = visible(terminal)
                assert (
                    panel.index("程序")
                    < panel.index("开发工具")
                    < panel.index("退出程序")
                )
                assert "F12" in panel
                await pilot.press("f", "1", "2", "enter")
                open_tools.assert_called_once()
                assert not terminal.screen.is_modal
                await pilot.press("f3", "f12")
                assert open_tools.call_count == 2
                await pilot.press("ctrl+p", "f12")
                assert open_tools.call_count == 3
                assert "来源管理" in visible(terminal) and not terminal.screen.is_modal

        normal = VoxRelay(create_app(tmp_path))
        async with normal.run_test() as pilot:
            assert "[DEV]" not in visible(normal)
            await pilot.press("ctrl+p")
            assert "开发工具" not in visible(normal) and "F12" not in visible(normal)

    asyncio.run(run())


def test_controls_update_current_screen_and_protect_drafts(tmp_path: Path):
    async def run():
        terminal = DevVoxRelay(development_app(tmp_path))
        async with terminal.run_test(size=(100, 32)) as pilot:
            await pilot.press("f3", "f6")
            page = terminal.screen
            terminal.apply_command("five")
            await pilot.pause()
            assert "最近请求 5" in visible(terminal)
            assert not terminal.store.path.exists()
            first = terminal.recent.snapshot()[-1]
            terminal.apply_command("sources")
            await pilot.pause()
            assert "已登记 4" in visible(terminal)
            assert "未登记" in visible(terminal)
            assert "欢迎来到直播间" in visible(terminal)
            terminal.apply_command("fill")
            assert len(terminal.recent.snapshot()) == 20
            assert first is terminal.recent.snapshot()[-1]
            terminal.apply_command("one")
            assert first not in terminal.recent.snapshot()
            terminal.apply_command("clear_requests")
            await pilot.pause()
            assert "暂无请求记录" in visible(terminal)
            assert terminal.screen is page
            await pilot.press("f6", "enter", "end", "x")
            with pytest.raises(ValueError, match="退出编辑"):
                terminal.apply_command("reset")
            terminal.apply_command("one")
            assert "未保存" in visible(terminal)
            await pilot.press("escape", "right", "enter", "f4")
            terminal.apply_command("rules")
            await pilot.pause()
            assert "英文缩写" in visible(terminal)
            terminal.apply_command("clear_rules")
            await pilot.pause()
            assert "英文缩写" not in visible(terminal)

    asyncio.run(run())


def test_dev_refuses_misdirected_reset(tmp_path: Path):
    api = development_app(tmp_path)
    api.config["CONFIG_STORE"] = create_app(tmp_path).config["CONFIG_STORE"]
    terminal = DevVoxRelay(api)
    terminal.store.save(Settings(sources=(Source("RC"),)))

    async def run():
        async with terminal.run_test():
            with pytest.raises(ValueError, match="开发配置路径"):
                terminal.apply_command("reset")
            assert terminal.store.path.exists()

    asyncio.run(run())
