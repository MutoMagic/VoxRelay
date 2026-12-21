import json
import logging
from datetime import datetime
from typing import ClassVar

from flask import Flask
from flask.logging import default_handler
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widgets import Input, RichLog, Static

from speech.config import ConfigStore
from speech.editor import RuleEditor, RuleList, rule_summaries
from speech.preview import Preview, preview
from speech.source_screen import SourceEditor, SourceScreen, source_summaries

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
    "/rules": "[关键词] 查询规则集 · /rules --edit 管理",
    "/try": "预览 /try [--play] <规则集> <文本> · 加 --play 试听",
    "/sources": "[关键词] 查询来源 · /sources --edit [关键词] 管理",
    "/quit": "退出 VoxRelay",
}


class CommandLine(Input):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("up", "recall(-1)", "上一条"),
        ("down", "recall(1)", "下一条"),
        ("tab", "complete", "补全"),
    ]

    def __init__(self, store: ConfigStore) -> None:
        self.store = store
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
        if self.value.startswith("/try "):
            play = "/try --play "
            prefix = play if self.value.startswith(play) else "/try "
            matches = [play] if play.startswith(self.value) and prefix != play else []
            for name in self.store.load().rulesets:
                quoted = json.dumps(name, ensure_ascii=False)
                if (prefix + name).startswith(self.value) or (
                    prefix + quoted
                ).startswith(self.value):
                    token = (
                        quoted
                        if " " in name or name.startswith('"') or name == "--play"
                        else name
                    )
                    matches.append(prefix + token + " ")
            if len(matches) != 1:
                return
        if matches:
            self.value = matches[0]
            self.cursor_position = len(self.value)


class VoxRelay(App[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f3", "sources", "来源管理", key_display="F3", priority=True),
        Binding("f4", "rules", "规则集管理", key_display="F4", priority=True),
    ]

    async def action_quit(self) -> None:
        if isinstance(self.screen, (RuleEditor, SourceEditor)):
            self.screen.action_leave(quit_app=True)
        elif not self.screen.is_modal:
            await super().action_quit()

    def action_sources(self, keyword: str = "") -> None:
        if self.screen is self.screen_stack[0]:
            self.push_screen(SourceScreen(self.api, keyword))

    def action_rules(self) -> None:
        if self.screen is self.screen_stack[0]:
            self.push_screen(RuleList(self.api.config["CONFIG_STORE"]))

    AUTO_FOCUS = "CommandLine"
    CSS = "RichLog { height: 1fr; } #shortcuts { height: 1; background: $panel; }"

    def __init__(self, api: Flask, *, debug: bool = False, color: bool = True) -> None:
        super().__init__()
        self.api = api
        self.log_color = color
        self.log_level = logging.DEBUG if debug else logging.INFO
        self.handler = TerminalHandler(self)

    def compose(self) -> ComposeResult:
        self.records = RichLog(wrap=True, min_width=1, max_lines=5000)
        yield self.records
        yield CommandLine(self.api.config["CONFIG_STORE"])
        yield Static(
            "  [@click=app.sources]F3 来源管理[/]    [@click=app.rules]F4 规则集管理[/]",
            id="shortcuts",
        )

    def output(self, line: str) -> None:
        self.records.write(Text(line.replace("\r", r"\r").replace("\n", r"\n")))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not isinstance(event.input, CommandLine):
            return
        command = event.value.lstrip()
        if not command.startswith("/try "):
            command = command.rstrip()
        if not command:
            event.input.value = ""
            self.output("")
            return
        self.output(f"> {command}")
        event.input.remember(command)
        if command == "/quit":
            self.exit()
        elif command.split()[0] == "/sources":
            query = command.removeprefix("/sources").strip()
            if query.split(maxsplit=1)[:1] == ["--edit"]:
                self.action_sources(query.removeprefix("--edit").strip())
            else:
                rows_found = source_summaries(self.api, query)
                for label, _, registered in rows_found:
                    self.output(f"{'已登记' if registered else '最近'} {label}")
                if not rows_found:
                    self.output("没有匹配的来源或最近见过的客户端")
        elif command == "/status":
            self.output("VoxRelay 正在运行")
        elif command.split(maxsplit=1)[0] == "/rules":
            if command.split() == ["/rules", "--edit"]:
                self.action_rules()
                return
            rows = rule_summaries(
                self.api.config["CONFIG_STORE"].load(), command.removeprefix("/rules")
            )
            for row in rows.values() or ["没有匹配的规则集"]:
                self.output(row)
        elif command.split(maxsplit=1)[0] == "/try":
            settings = self.api.config["CONFIG_STORE"].load()
            args = command.removeprefix("/try").lstrip()
            play = args.startswith("--play ")
            if play:
                args = args.removeprefix("--play ").lstrip()
            if args.startswith('"'):
                try:
                    name, end = json.JSONDecoder().raw_decode(args)
                except ValueError:
                    self.output("规则集名称的双引号或转义不正确。")
                    return
                rest = args[end:]
                text = rest[1:] if rest.startswith(" ") else ""
            else:
                name, _, text = args.partition(" ")
            if not text:
                self.output("用法 /try [--play] <规则集> <文本>")
                return
            if name not in settings.rulesets:
                self.output(f"找不到规则集「{name}」。")
                return
            try:
                result = preview(settings, settings.rulesets[name], text)
            except ValueError as exc:
                self.output(str(exc))
                return
            for line in result.lines:
                self.output(line)
            if play:
                self.run_worker(lambda: self.play_preview(result), thread=True)
        elif command == "/help":
            for name, description in COMMANDS.items():
                self.output(f"{name}  {description}")
        else:
            self.output("未知命令，请输入 /help 查看命令。")

    def play_preview(self, result: Preview) -> None:
        try:
            result.play()
        except (OSError, ValueError, RuntimeError) as exc:
            self.call_from_thread(self.output, f"试听失败，{exc}")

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
