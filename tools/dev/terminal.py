import multiprocessing as mp
from dataclasses import replace
from itertools import cycle
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import ClassVar

import tomlkit
from flask import Flask
from textual.binding import Binding, BindingType
from textual.timer import Timer
from textual.widgets import Static
from werkzeug.datastructures import Headers

from app import create_app
from speech.config import ConfigStore
from speech.controls import ActionPanel, show_panel
from speech.editor import RuleList
from speech.source_screen import SourceScreen
from speech.sources import RecentRequests
from speech.terminal import VoxRelay
from tools.dev import Channel, samples


def development_app(project: Path) -> Flask:
    root = project.resolve() / ".dev"
    api = create_app(root)
    api.config["DEV_ROOT"] = root
    check_path(api)
    return api


def check_path(api: Flask) -> None:
    # A linked .dev or config directory must never redirect a reset to real data.
    path = api.config["CONFIG_STORE"].path
    expected = api.config["DEV_ROOT"] / "config" / "settings.toml"
    if path != expected or path.resolve() != expected:
        raise ValueError("开发配置路径不属于独立的 .dev 目录。")


class DevVoxRelay(VoxRelay):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f12", "devtools", "开发工具", priority=True)
    ]
    CSS = (
        VoxRelay.CSS
        + """
    #command-hints { width: 1fr; text-wrap: nowrap; text-overflow: ellipsis; }
    #dev-mode { width: auto; margin: 0 1 0 2; color: #56bafa; text-style: bold; }
    #status { width: auto; }
    """
    )

    def __init__(self, api: Flask, **kwargs: bool):
        super().__init__(api, **kwargs)
        self.store: ConfigStore = api.config["CONFIG_STORE"]
        self.recent: RecentRequests = api.extensions["recent_requests"]
        self.examples = cycle(samples.REQUESTS)
        self.channel: Channel
        self.panel: BaseProcess | None = None
        self.poll_timer: Timer | None = None

    def on_mount(self) -> None:
        marker = Static("[DEV]", markup=False, id="dev-mode")
        self.query_one("#footer").mount(marker, before="#status")

    def action_command_palette(self) -> None:
        show_panel(self, ("开发工具", "F12", "devtools"))

    def action_devtools(self) -> None:
        if isinstance(self.screen, ActionPanel) and not self.screen.local:
            self.screen.dismiss("devtools")
            return
        self.open_devtools()

    def open_devtools(self) -> None:
        if self.panel is not None:
            if self.panel.is_alive():
                try:
                    self.channel.send("show")
                    return
                except OSError:
                    pass
            self.close_panel()

        from tools.dev.panel import run_panel

        context = mp.get_context("spawn")
        self.channel, child = context.Pipe()
        self.panel = context.Process(
            target=run_panel,
            args=(child, self.store.path.parent, self.recent.LIMIT),
            daemon=True,
        )
        self.panel.start()
        child.close()
        self.poll_timer = self.set_interval(0.08, self.poll_panel)

    def close_panel(self) -> None:
        if self.poll_timer:
            self.poll_timer.stop()
            self.poll_timer = None
        if self.panel is not None:
            self.channel.close()
            self.panel.join(timeout=0.4)
            if self.panel.is_alive():
                self.panel.terminate()
                self.panel.join(timeout=0.4)
            self.panel = None

    def on_unmount(self) -> None:
        self.close_panel()

    def poll_panel(self) -> None:
        try:
            while self.channel.poll():
                command = self.channel.recv()
                if command.startswith("error:"):
                    self.notify(command[6:], severity="error")
                    continue
                try:
                    if command != "counts":
                        self.apply_command(command)
                    settings = self.store.load()
                    self.channel.send(
                        (
                            len(self.recent.snapshot()),
                            len(settings.sources),
                            len(settings.rulesets),
                        )
                    )
                except (
                    ValueError,
                    TypeError,
                    OSError,
                    tomlkit.exceptions.TOMLKitError,
                ) as exc:
                    self.channel.send(str(exc))
        except (EOFError, OSError):
            self.close_panel()

    def apply_command(self, command: str) -> None:
        requests = command in ("one", "five", "fill", "clear_requests")
        if requests:
            if command == "clear_requests":
                self.clear_requests()
            else:
                amount = {
                    "one": 1,
                    "five": 5,
                    "fill": self.recent.LIMIT - len(self.recent.snapshot()),
                }[command]
                for _ in range(amount):
                    method, headers, text = next(self.examples)
                    self.recent.record(method, Headers(headers), text)
        else:
            if len(self.screen_stack) > 1 and not isinstance(
                self.screen, (SourceScreen, RuleList)
            ):
                raise ValueError("请先退出编辑页面或对话框，再修改开发配置。")
            check_path(self.api)
            if command == "reset":
                self.store.path.unlink(missing_ok=True)
                self.clear_requests()
            else:
                current = self.store.load()
                match command:
                    case "sources":
                        updated = samples.add_sources(current)
                    case "rules":
                        updated = samples.add_rules(current)
                    case "clear_sources":
                        updated = replace(current, sources=())
                    case "clear_rules":
                        updated = samples.clear_rules(current)
                    case _:
                        raise ValueError("未知的开发工具操作。")
                self.store.save(updated)

        if isinstance(self.screen, SourceScreen):
            self.screen.refresh_list()
        elif not requests and isinstance(self.screen, RuleList):
            self.screen.on_screen_resume()

    def clear_requests(self) -> None:
        self.recent.clear()
        self.examples = cycle(samples.REQUESTS)
