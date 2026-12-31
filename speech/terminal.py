import json
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar

from flask import Flask
from flask.logging import default_handler
from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Input, OptionList, RichLog, Static

from speech.config import ConfigStore
from speech.controls import MANAGEMENT_CSS, ActionPanel, Shortcut, key_hints, show_panel
from speech.editor import LeaveDialog, RuleEditor, RuleList, rule_summaries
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


@dataclass(frozen=True)
class Command:
    summary: str
    arguments: tuple[tuple[str, str], ...] = ()
    options: tuple[tuple[str, str], ...] = ()

    def usage(self, name: str, width: int | None = None) -> str:
        flags = [f"[{flag}]" for flag, _ in self.options]
        args = [arg for arg, _ in self.arguments]
        line = " ".join([name, *flags, *args])
        if flags and width is not None and cell_len(line) > width:
            return " ".join([name, "[选项]", *args])
        return line

    def help_lines(self, name: str) -> list[str]:
        lines = [self.usage(name), "  " + self.summary]
        for title, items in (("参数", self.arguments), ("选项", self.options)):
            if items:
                lines.extend(["", title])
                lines.extend(f"  {key}    {description}" for key, description in items)
        return lines


COMMANDS = {
    "/help": Command(
        "查看命令", (("[命令]", "查看指定命令的详细帮助，例如 /help try"),)
    ),
    "/status": Command("查看服务状态"),
    "/rules": Command("查询规则集", (("[关键词]", "按规则集名称筛选"),)),
    "/try": Command(
        "预览规则集处理效果",
        (
            ("<规则集>", "已保存的规则集名称，含空格时用双引号括起"),
            ("<文本>", "要预览的文本"),
        ),
        (("--play", "合成并播放语音"),),
    ),
    "/sources": Command(
        "查询来源", (("[关键词]", "按名称、规则集、请求内容或请求特征筛选"),)
    ),
    "/quit": Command("退出 VoxRelay"),
}


class Transcript(RichLog, can_focus=False):
    """Keep the visible page anchored while the user reads older entries."""

    def __init__(self, status: Static):
        super().__init__(wrap=True, min_width=1, max_lines=5000, auto_scroll=False)
        self.entries: deque[Text] = deque(maxlen=self.max_lines)
        self.render_width = 0
        self.status = status
        self.follow = True
        self.unread = 0

    def show_status(self) -> None:
        self.status.set_class(bool(self.unread), "unread")
        self.status.update(
            f"[@click=app.latest]↓ {self.unread} 条新日志   Ctrl+End 返回最新[/]"
            if self.unread
            else "127.0.0.1:1234"
        )

    def append_line(self, text: Text, *, log: bool = False) -> None:
        self.entries.append(text)
        self.write(text, width=self.render_width or None)
        if self.follow:
            self.navigate(self.max_scroll_y)
        elif log:
            self.unread += 1
            self.show_status()

    def navigate(self, y: float) -> None:
        self.scroll_to(y=y, animate=False, immediate=True, force=True)
        self.follow = self.scroll_y >= self.max_scroll_y
        if self.follow and self.unread:
            self.unread = 0
            self.show_status()

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        event.prevent_default()
        self.navigate(self.scroll_y - 3)

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        event.prevent_default()
        self.navigate(self.scroll_y + 3)

    def on_resize(self, event: events.Resize) -> None:
        # RichLog caches rendered lines at their original width.
        if event.size.width and self.render_width != event.size.width:
            position = self.scroll_y
            self.render_width = event.size.width
            self.clear()
            for text in self.entries:
                self.write(text, width=self.render_width)
            if not self.follow:
                self.navigate(position)
        if self.follow or self.scroll_y >= self.max_scroll_y:
            self.navigate(self.max_scroll_y)


class Suggestions(OptionList, can_focus=False):
    DEFAULT_CSS = """
    Suggestions {
        layer: completions; height: auto; max-height: 7; max-width: 100%;
        border: none; padding: 0 1; background: $surface; scrollbar-size-vertical: 1;
    }
    Suggestions > .option-list--option-highlighted { background: $primary 35%; text-style: bold; }
    """


class CommandLine(Input):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("up", "recall(-1)", "上一条"),
        ("down", "recall(1)", "下一条"),
        ("escape", "hide_matches", "收起"),
        ("tab", "complete", "补全"),
        ("pageup", "app.page(-1)", "上一页"),
        ("pagedown", "app.page(1)", "下一页"),
        ("ctrl+home", "app.earliest", "最早"),
        ("ctrl+end", "app.latest", "最新"),
    ]

    def __init__(self, store: ConfigStore) -> None:
        self.store = store
        super().__init__(placeholder="输入 / 查看命令", select_on_focus=False)
        self.menu = Suggestions()
        self.hints = Static(id="command-hints")
        self.set_menu_visible(False)
        self.matches: list[str] = []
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
        if self.menu.display:
            if offset < 0:
                self.menu.action_cursor_up()
            else:
                self.menu.action_cursor_down()
            return
        if self.position == len(self.history):
            self.draft = self.value
        self.position = min(len(self.history), max(0, self.position + offset))
        self.insert_choice(
            self.history[self.position]
            if self.position < len(self.history)
            else self.draft
        )

    def insert_choice(self, value: str) -> None:
        self.action_hide_matches()
        with self.prevent(Input.Changed):
            self.value = value
        self.cursor_position = len(value)

    def set_menu_visible(self, visible: bool) -> None:
        self.menu.display = visible
        self.hints.update(
            key_hints("Tab 补全", "↑↓ 选择", "Esc 收起")
            if visible
            else key_hints("Tab 补全", "↑↓ 历史")
        )

    def action_hide_matches(self) -> None:
        self.set_menu_visible(False)

    def candidates(self) -> list[tuple[str, Text]]:
        value = self.value
        if not value.startswith("/"):
            return []
        if value.startswith("/help "):
            query = value[6:].lstrip("/")
            return [
                ("/help " + name[1:], Text(f"{name[1:]:12} {cmd.summary}"))
                for name, cmd in COMMANDS.items()
                if name[1:].startswith(query) and name[1:] != query
            ]
        if not value.startswith("/try "):
            names = [name for name in COMMANDS if name.startswith(value)]
            if len(names) == 1:
                name = names[0]
                cmd = COMMANDS[name]
                usage = cmd.usage(name, min(68, self.app.size.width - 4))
                return [(name, Text(f"{usage}\n  {cmd.summary}"))]
            return [
                (name, Text(f"{name:12} {COMMANDS[name].summary}")) for name in names
            ]

        prefix = "/try --play " if value.startswith("/try --play ") else "/try "
        query = value[len(prefix) :].lstrip()
        if query.startswith("-") and prefix == "/try ":
            return [
                (prefix + flag + " ", Text(f"{flag:12} {desc}"))
                for flag, desc in COMMANDS["/try"].options
                if flag.startswith(query)
            ]
        matches = []
        for name in self.store.load().rulesets:
            quoted = json.dumps(name, ensure_ascii=False)
            if name.startswith(query) or quoted.startswith(query):
                token = quoted if " " in name or name.startswith(('"', "-")) else name
                matches.append((prefix + token + " ", Text(token)))
        return matches

    def on_input_changed(self) -> None:
        choices = self.candidates()
        self.matches = [choice for choice, _ in choices]
        self.set_menu_visible(bool(choices))
        if choices:
            labels = [label for _, label in choices]
            self.menu.styles.width = min(
                72,
                max(
                    cell_len(line)
                    for label in labels
                    for line in label.plain.splitlines()
                )
                + 4,
            )
            self.menu.set_options(labels)
            self.menu.highlighted = 0

    def action_complete(self) -> None:
        if self.menu.display:
            choice = self.matches[self.menu.highlighted or 0]
            self.choose(choice)
        else:
            self.on_input_changed()

    def choose(self, choice: str) -> None:
        if choice == "/try":
            choice += " "
        self.insert_choice(choice)
        if choice.endswith(" "):
            self.on_input_changed()

    async def action_submit(self) -> None:
        if self.menu.display and self.value not in COMMANDS:
            self.action_complete()
        else:
            await super().action_submit()


class VoxRelay(App[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f3", "sources", "来源管理", key_display="F3", priority=True),
        Binding("f4", "rules", "规则集管理", key_display="F4", priority=True),
    ]

    def on_click(self, event: events.Click) -> None:
        if self.command.menu.display and not self.command.menu.region.contains(
            event.screen_x, event.screen_y
        ):
            self.command.action_hide_matches()

    def action_command_palette(self) -> None:
        show_panel(self)

    def action_page(self, direction: int) -> None:
        self.records.navigate(
            self.records.scroll_y + direction * self.records.size.height
        )

    def action_earliest(self) -> None:
        self.records.navigate(0)

    def action_latest(self) -> None:
        self.records.navigate(self.records.max_scroll_y)

    def navigate(self, destination: str) -> None:
        if isinstance(self.screen, ActionPanel) and not self.screen.local:
            self.screen.dismiss(destination)
            return
        if self.screen.is_modal:
            return
        editor = next(
            (
                page
                for page in reversed(self.screen_stack)
                if isinstance(page, (RuleEditor, SourceEditor))
            ),
            None,
        )

        def finish(choice: str | None) -> None:
            if choice == "save" and editor:
                saved = (
                    editor.action_save()
                    if isinstance(editor, RuleEditor)
                    else editor.persist()
                )
                if not saved:
                    while self.screen is not editor:
                        self.pop_screen()
                    return
            elif choice != "discard":
                return
            if destination == "quit":
                self.exit()
                return
            while len(self.screen_stack) > 1:
                if destination == "sources" and isinstance(self.screen, SourceScreen):
                    return
                if destination == "rules" and isinstance(self.screen, RuleList):
                    return
                self.pop_screen()
            if destination == "sources":
                self.push_screen(SourceScreen(self.api))
            elif destination == "rules":
                self.push_screen(RuleList(self.api.config["CONFIG_STORE"]))

        if editor and editor.has_changes():
            title = "来源设置" if isinstance(editor, SourceEditor) else "规则集设置"
            self.push_screen(LeaveDialog(title), finish)
        else:
            finish("discard")

    async def action_quit(self) -> None:
        self.navigate("quit")

    def action_console(self) -> None:
        self.navigate("console")

    def action_sources(self) -> None:
        self.navigate("sources")

    def action_rules(self) -> None:
        self.navigate("rules")

    AUTO_FOCUS = "CommandLine"
    CSS = (
        MANAGEMENT_CSS
        + """
    #history { layers: logs completions; align: left bottom; height: 1fr; }
    Transcript { layer: logs; height: 1fr; scrollbar-size: 0 0; background: $background; overflow-x: hidden; }
    #prompt { height: 2; border-top: solid $surface-lighten-2; }
    #prompt Static { width: 2; }
    CommandLine, CommandLine:focus {
        height: 1; width: 1fr; background: $background; border: none;
        padding: 0; margin: 0; background-tint: transparent;
    }
    #footer { height: 1; color: $text-muted; }
    #command-hints { width: auto; margin-left: 2; }
    #status.unread:hover { text-style: underline; }
    #status.unread { link-color: $warning; pointer: pointer; }
    #status { width: 1fr; text-align: right; color: #94ADBD; }
    """
    )

    def __init__(self, api: Flask, *, debug: bool = False, color: bool = True) -> None:
        super().__init__()
        self.api = api
        self.log_color = color
        self.log_level = logging.DEBUG if debug else logging.INFO
        self.handler = TerminalHandler(self)

    def compose(self) -> ComposeResult:
        status = Static("127.0.0.1:1234", id="status")
        self.records = Transcript(status)
        self.command = CommandLine(self.api.config["CONFIG_STORE"])
        with Vertical(id="history"):
            yield self.records
            yield self.command.menu
        with Horizontal(id="prompt"):
            yield Static("❯")
            yield self.command
        with Horizontal(id="footer"):
            yield Shortcut("Ctrl+P", "操作面板", "app.command_palette", id="shortcuts")
            yield self.command.hints
            yield status

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list is self.command.menu:
            self.command.choose(self.command.matches[event.option_index])

    def output(self, line: str) -> None:
        self.records.append_line(Text(line.replace("\r", r"\r").replace("\n", r"\n")))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not isinstance(event.input, CommandLine):
            return
        command = event.value.lstrip()
        if not command.startswith("/try "):
            command = command.rstrip()
        if not command:
            event.input.value = ""
            self.output("❯")
            return
        self.output(f"❯ {command}")
        event.input.remember(command)
        if command == "/quit":
            self.exit()
        elif command.split()[0] == "/sources":
            query = command.removeprefix("/sources").strip()
            rows_found = source_summaries(
                self.api.config["CONFIG_STORE"].load(),
                self.api.extensions["recent_requests"].snapshot(),
                query,
                self.records.size.width,
            )
            for label in rows_found:
                self.output(label)
            if not rows_found:
                self.output("没有匹配的来源或最近请求")
        elif command == "/status":
            self.output("VoxRelay 正在运行")
        elif command.split(maxsplit=1)[0] == "/rules":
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
                self.output("用法 " + COMMANDS["/try"].usage("/try"))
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
                self.output(f"{name}  {description.summary}")
        elif command.startswith("/help "):
            name = "/" + command[6:].strip().lstrip("/")
            if name in COMMANDS:
                for line in COMMANDS[name].help_lines(name):
                    self.output(line)
            else:
                self.output("未知命令，请输入 /help 查看命令。")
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
        self.records.append_line(
            Text(
                f"{time} {level} {message}",
                style=LOG_COLORS.get(level, "") if self.log_color else "",
            ),
            log=True,
        )
