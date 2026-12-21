import logging
from datetime import datetime
from typing import ClassVar

from flask import Flask
from flask.logging import default_handler
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.message import Message
from textual.widgets import Input, RichLog

LOG_COLORS = {"DEBUG": "cyan", "INFO": "green", "WARN": "yellow", "ERROR": "red"}


class LogEntry(Message):
    def __init__(self, record: logging.LogRecord) -> None:
        super().__init__()
        self.record = record


class TerminalHandler(logging.Handler):
    def __init__(self, terminal: "VoxRelay") -> None:
        super().__init__()
        self.terminal = terminal

    def emit(self, record: logging.LogRecord) -> None:
        self.terminal.post_message(LogEntry(record))


COMMANDS = {
    "/help": "查看命令",
    "/status": "查看服务状态",
    "/quit": "退出 VoxRelay",
}


class CommandLine(Input):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("up", "recall(-1)", "上一条"),
        ("down", "recall(1)", "下一条"),
        ("tab", "complete", "补全"),
    ]

    def __init__(self) -> None:
        super().__init__(placeholder="/help 查看命令 · Tab 补全 · ↑↓ 历史")
        self.history: list[str] = []
        self.position = 0
        self.draft = ""

    def remember(self, command: str) -> None:
        if not self.history or self.history[-1] != command:
            self.history.append(command)
            self.history = self.history[-100:]
        self.position = len(self.history)
        self.value = ""

    def action_recall(self, offset: int) -> None:
        if self.position == len(self.history):
            self.draft = self.value
        self.position = min(len(self.history), max(0, self.position + offset))
        self.value = (
            self.history[self.position]
            if self.position < len(self.history)
            else self.draft
        )
        self.cursor_position = len(self.value)

    def action_complete(self) -> None:
        matches = [name for name in COMMANDS if name.startswith(self.value)]
        if len(matches) == 1:
            self.value = matches[0]
            self.cursor_position = len(self.value)


class VoxRelay(App[None]):
    AUTO_FOCUS = "CommandLine"
    CSS = "RichLog { height: 1fr; } CommandLine { dock: bottom; }"

    def __init__(self, api: Flask, *, debug: bool = False, color: bool = True) -> None:
        super().__init__()
        self.api = api
        self.log_color = color
        self.log_level = logging.DEBUG if debug else logging.INFO
        self.handler = TerminalHandler(self)

    def compose(self) -> ComposeResult:
        self.records = RichLog(wrap=True, min_width=1, max_lines=5000)
        yield self.records
        yield CommandLine()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not isinstance(event.input, CommandLine):
            return
        command = event.value.strip()
        if not command:
            return
        event.input.remember(command)
        if command == "/quit":
            self.exit()
        elif command == "/status":
            self.api.logger.info("VoxRelay 正在运行")
        elif command == "/help":
            for name, description in COMMANDS.items():
                self.api.logger.info("%s  %s", name, description)
        else:
            self.api.logger.warning("未知命令，请输入 /help 查看命令。")

    def on_mount(self) -> None:
        logger = self.api.logger
        self.previous_level = logger.level
        self.restore_default = default_handler in logger.handlers
        logger.removeHandler(default_handler)
        logger.setLevel(self.log_level)
        logger.addHandler(self.handler)

    def on_unmount(self) -> None:
        logger = self.api.logger
        logger.removeHandler(self.handler)
        logger.setLevel(self.previous_level)
        if self.restore_default:
            logger.addHandler(default_handler)

    def on_log_entry(self, event: LogEntry) -> None:
        record = event.record
        time = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        message = record.getMessage().replace("\r", r"\r").replace("\n", r"\n")
        level = "WARN" if record.levelno == logging.WARNING else record.levelname
        self.records.write(
            Text(
                f"{time} {level} {message}",
                style=LOG_COLORS.get(level, "") if self.log_color else "",
            )
        )
