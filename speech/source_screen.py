import re
from dataclasses import dataclass, replace
from typing import ClassVar

import tomlkit
from flask import Flask
from rich.cells import cell_len
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widgets import (
    Button,
    DataTable,
    Input,
    OptionList,
    Select,
    SelectionList,
    Static,
    Tab,
    Tabs,
    TextArea,
)

from speech.config import ConfigStore, Settings
from speech.controls import (
    LIST_NAVIGATION,
    ManagementScreen,
    Shortcut,
    confirmation_panel,
)
from speech.editor import LeaveDialog
from speech.sources import RecentRequest, Source, match_source


@dataclass(frozen=True)
class SourceRow:
    number: int
    source: Source
    recent: RecentRequest | None = None
    new: bool = False

    def same_item(self, other: "SourceRow") -> bool:
        # Requests may look identical or acquire a new source after an edit.
        if self.recent is not None:
            return self.recent is other.recent
        return self.source.name == other.source.name


def registered_rows(settings: Settings, keyword: str) -> list[SourceRow]:
    rows: list[SourceRow] = []
    query = keyword.strip().casefold()

    for index, source in enumerate(settings.sources, 1):
        binding = source.ruleset or f"跟随默认（当前为「{settings.default}」）"
        features = [
            value
            for value in (
                source.method,
                source.user_agent,
                source.origin,
                source._source,
            )
            if value
        ]
        features.extend(key for key, _ in source.headers)
        if not features:
            features.append("无匹配条件")
        if query in "  ".join([source.name, *features, binding]).casefold():
            rows.append(SourceRow(index, source))
    return rows


def recent_rows(
    settings: Settings, recent: tuple[RecentRequest, ...], keyword: str
) -> list[SourceRow]:
    rows: list[SourceRow] = []
    query = keyword.strip().casefold()
    for index, entry in enumerate(recent, 1):
        match = match_source(settings.sources, entry)
        source = match or entry.registration()
        fields = [
            source.name,
            entry.query_source or "",
            entry.method,
            entry.headers.get("User-Agent", ""),
            entry.headers.get("Origin", ""),
            entry.content,
            f"{entry.seen:%H:%M:%S}",
            *(key for key, _ in source.headers),
        ]
        if query in "  ".join(fields).casefold():
            rows.append(SourceRow(index, source, entry, new=match is None))
    return rows


def source_summaries(
    settings: Settings, recent: tuple[RecentRequest, ...], keyword: str, width: int
) -> list[str]:
    summaries = []
    for row in registered_rows(settings, keyword) + recent_rows(
        settings, recent, keyword
    ):
        if row.recent:
            prefix = f"最近请求 {row.number}. {row.source.name}  "
            stamp = f"  {row.recent.seen:%H:%M:%S}"
            preview = Text(row.recent.content)
            preview.truncate(
                max(1, width - Text(prefix + stamp).cell_len), overflow="ellipsis"
            )
            summaries.append(prefix + preview.plain + stamp)
        else:
            summaries.append(
                f"已登记 {row.number}. {row.source.name}  {row.source.ruleset or '跟随默认'}"
            )
    return summaries


class SourceTable(DataTable[Text]):
    """Keep single clicks distinct from Enter and genuine double clicks."""

    def __init__(self, *, registered: bool) -> None:
        super().__init__(
            show_header=not registered,
            classes="source-names" if registered else "request-history",
            cursor_type="row",
            show_row_labels=False,
            cursor_foreground_priority="renderable",
        )
        self.first_click: int | None = None
        self.entries: list[SourceRow] = []
        self.rendered_width = 0

    @property
    def selected(self) -> SourceRow | None:
        return self.entries[self.cursor_row] if self.entries else None

    def set_entries(self, entries: list[SourceRow]) -> None:
        if self.entries == entries and self.columns:
            return
        previous = self.selected
        position = 0
        if previous and entries:
            for index, row in enumerate(entries):
                if previous.same_item(row):
                    position = index
                    break
            else:
                position = min(self.cursor_row, len(entries) - 1)
        self.entries = entries
        self.render_rows(position)

    def on_resize(self) -> None:
        if self.size.width and self.size.width != self.rendered_width:
            self.render_rows(self.cursor_row)

    def render_rows(self, position: int) -> None:
        self.first_click = None
        self.clear(columns=True)
        self.rendered_width = self.size.width
        # Leave a cell for the scrollbar and one space on either side of each cell.
        width = (self.rendered_width or self.app.size.width - 4) - 1
        name_width = (
            min(26, max(18, width // 4)) if self.show_header else max(1, width - 2)
        )
        self.add_column("来源名称", width=name_width)
        content_width = max(1, width - name_width - 2 * 8 - 4 * 2)
        if self.show_header:
            self.add_column("登记状态", width=8)
            self.add_column("请求内容", width=content_width)
            self.add_column("请求时间", width=8)
        for row in self.entries:
            name = Text(f"{row.number}  {row.source.name}", no_wrap=True)
            name.truncate(name_width, overflow="ellipsis")
            if row.recent:
                status = (
                    Text("未登记", "#a6a6a6") if row.new else Text("已登记", "#63d98b")
                )
                content = Text(row.recent.content, no_wrap=True)
                content.truncate(content_width, overflow="ellipsis")
                self.add_row(name, status, content, Text(f"{row.recent.seen:%H:%M:%S}"))
            else:
                self.add_row(name)
        if self.entries:
            self.move_cursor(row=position)

    def on_click(self, event: events.Click) -> None:
        # DataTable normally selects a cell on any click at the cursor.
        event.prevent_default()
        row = event.style.meta.get("row", -1)
        previous = self.first_click
        self.first_click = None
        if event.button != 1 or not 0 <= row < self.row_count:
            return
        self.focus()
        # The clicked row is already visible. Scrolling to the previous cursor
        # here would move the row under the pointer before the second click.
        self.move_cursor(row=row, scroll=False)
        if event.chain == 1:
            self.first_click = row
        elif event.chain == 2 and previous == row:
            self.action_select_cursor()


class SourcePreview(VerticalScroll, can_focus=False):
    DEFAULT_CSS = """
    SourcePreview { width: 1fr; height: 1fr; padding: 0 1; border: round $panel; scrollbar-size-vertical: 1; }
    """

    def __init__(self) -> None:
        self.body = Static(markup=False)
        super().__init__(self.body)

    def show_source(self, source: Source, default: str) -> None:
        binding = source.ruleset or f"跟随默认（当前为「{default}」）"
        conditions = [
            (label, value)
            for label, value in (
                ("请求方式", source.method),
                ("Origin", source.origin),
                ("User-Agent", source.user_agent),
                ("_source", source._source),
                *source.headers,
            )
            if value is not None
        ]
        lines = [source.name, f"使用的规则集  {binding}", "", "匹配条件"]
        if conditions:
            width = min(16, max(cell_len(label) for label, _ in conditions))
            for label, value in conditions:
                gap = " " * (2 + max(0, width - cell_len(label)))
                lines.append(f"{label}{gap}{value}")
        else:
            lines.append("无匹配条件")
        text = "\n".join(lines)
        if self.body.content != text:
            self.body.update(text)
            self.scroll_home(animate=False)


class SourceSection(Vertical):
    DEFAULT_CSS = """
    SourceSection { height: 1fr; }
    SourceSection Input { margin: 1 0; }
    SourceSection .empty { height: 1fr; content-align: center middle; text-align: center; color: $text-muted; }
    SourceSection SourceTable {
        height: 1fr; border: none; padding: 0; background: $surface;
        scrollbar-size-vertical: 1; overflow-x: hidden;
    }
    SourceSection .source-names { width: 38%; margin-right: 2; border: tall $border-blurred; }
    SourceSection .source-names:focus { border: tall $border; }
    SourceSection .request-history.empty-table { height: 1; }
    SourceSection SourceTable > .datatable--header {
        color: $text-muted; background: $surface-lighten-1; text-style: none;
    }
    """

    def __init__(self, registered: bool):
        super().__init__()
        self.registered = registered
        self.caption = "已登记" if registered else "最近请求"
        self.tab = Tab(
            self.caption, id="registered-tab" if registered else "recent-tab"
        )
        placeholder = (
            "按名称、规则集或匹配条件筛选"
            if registered
            else "按名称、请求内容或请求特征筛选"
        )
        self.search = Input(placeholder=placeholder, select_on_focus=False)
        self.empty = Static(classes="empty")
        self.listing = SourceTable(registered=registered)
        self.preview = SourcePreview() if registered else None
        self.body = (
            Horizontal(self.listing, self.preview) if self.preview else self.listing
        )

    def compose(self) -> ComposeResult:
        yield self.search
        yield self.body
        yield self.empty

    def update_rows(self, rows: list[SourceRow], has_data: bool) -> None:
        label = f"{self.caption} {len(rows)}"
        if self.tab.label_text != label:
            self.tab.label = label
        if self.registered:
            message = (
                "没有匹配的来源"
                if has_data
                else "暂无已登记来源\n切换到「最近请求」选择一条请求进行登记"
            )
            self.body.display = bool(rows)
        else:
            message = (
                "没有匹配的请求"
                if has_data
                else "暂无请求记录\n客户端发起合成请求后，按 F5 刷新"
            )
            self.listing.set_class(not rows, "empty-table")
        self.listing.can_focus = bool(rows)
        self.empty.display = not rows
        self.empty.update(message)
        self.listing.set_entries(rows)


class UnregisterDialog(ModalScreen[bool]):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("left", "focus('#confirm')", "删除"),
        ("right", "focus('#keep')", "保留"),
    ]
    AUTO_FOCUS = "#keep"

    def __init__(self, name: str):
        super().__init__()
        self.name_label = name

    def compose(self) -> ComposeResult:
        yield confirmation_panel(
            "取消登记",
            Text(f"来源「{self.name_label}」的配置将被删除。"),
            ("confirm", "删除"),
            ("keep", "保留"),
        )

    def on_click(self, event: events.Click) -> None:
        if event.screen_offset not in self.query_one(".dialog").region:
            self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")


class SourceScreen(ManagementScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("f5", "refresh_clients", "刷新"),
        Binding("ctrl+up", "reorder(-1)", "上移", priority=True),
        Binding("ctrl+down", "reorder(1)", "下移", priority=True),
        ("f9", "unregister", "取消登记"),
        Binding("f6,ctrl+tab,ctrl+shift+tab", "switch_tab", "切换标签", priority=True),
        *(replace(binding, priority=True) for binding in LIST_NAVIGATION),
    ]
    AUTO_FOCUS = "Input"
    DEFAULT_CSS = """
    SourceScreen #source-tabs { height: 1; }
    SourceScreen Tabs { width: 1fr; height: 1; }
    SourceScreen Tabs Underline { display: none; }
    SourceScreen Tab { margin-right: 1; padding: 0 2; background: $surface; }
    SourceScreen Tab.-active { text-style: bold; color: #ffffff; background: $primary; }
    SourceScreen #switch-source-tab { margin-left: 2; }
    SourceScreen #switch-source-tab, SourceScreen #reorder-hint { width: auto; color: $text-muted; }
    """

    def __init__(self, api: Flask) -> None:
        super().__init__()
        self.store: ConfigStore = api.config["CONFIG_STORE"]
        self.api = api
        self.registered = SourceSection(True)
        self.recent = SourceSection(False)
        self.settings = self.store.load()
        self.active = (
            self.recent
            if not self.settings.sources
            and api.extensions["recent_requests"].snapshot()
            else self.registered
        )
        self.tabs = Tabs(
            self.registered.tab, self.recent.tab, active=self.active.tab.id
        )
        self.tabs.can_focus = False
        self.registered.display = self.active is self.registered
        self.recent.display = self.active is self.recent
        self.open_source = Shortcut("Enter", "打开", "open", id="open-source")
        self.open_source.disabled = True
        self.reorder_hint = Static("Ctrl+↑↓ 调整顺序", id="reorder-hint")
        self.unregister = Shortcut(
            "F9", "取消登记", "unregister", id="unregister-selected"
        )
        self.reorder_hint.display = self.unregister.display = False

    def compose(self) -> ComposeResult:
        yield Static("来源管理", classes="page-title")
        with Horizontal(id="source-tabs"):
            yield self.tabs
            yield Static("F6 切换标签", id="switch-source-tab")
        yield self.registered
        yield self.recent
        with Horizontal(classes="actions"):
            yield self.open_source
            yield Shortcut("F5", "刷新", "refresh_clients", id="refresh-sources")
            yield Shortcut("Esc", "返回", "app.pop_screen", id="leave-sources")
            yield self.reorder_hint
            yield self.unregister

    def action_open(self) -> None:
        row = self.active.listing.selected
        if row:
            self.app.push_screen(
                SourceEditor(self.store, row.source, new=row.new, recent=row.recent)
            )

    def action_switch_tab(self) -> None:
        self.tabs.action_next_tab()

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        self.active = (
            self.registered if event.tab is self.registered.tab else self.recent
        )
        self.registered.display = self.active is self.registered
        self.recent.display = self.active is self.recent
        self.set_focus(self.active.search)
        self.update_selection()

    async def action_move(self, direction: str) -> None:
        if self.active.listing.entries:
            await self.active.listing.run_action(direction)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table is self.active.listing:
            self.update_selection()

    def update_selection(self) -> None:
        section = self.active
        selected = section.listing.selected
        if selected is None:
            self.set_focus(section.search)
        elif section.preview:
            section.preview.show_source(selected.source, self.settings.default)
        self.open_source.disabled = selected is None
        label = "登记" if selected and selected.new else "打开"
        self.open_source.update(Text.assemble(("Enter", "bold #ffffff"), " ", label))
        self.unregister.display = selected is not None and section.registered
        self.reorder_hint.display = (
            self.unregister.display and len(section.listing.entries) > 1
        )

    def save_sources(
        self, original: tuple[Source, ...], updated: tuple[Source, ...]
    ) -> None:
        try:
            settings = self.store.load()
            if settings.sources != original:
                raise ValueError("来源配置已更改，请刷新后重试。")
            self.store.save(replace(settings, sources=updated))
        except (ValueError, TypeError, OSError, tomlkit.exceptions.TOMLKitError) as exc:
            self.notify(str(exc), severity="error")
            return
        self.refresh_list()

    def action_reorder(self, offset: int) -> None:
        index = self.registered.listing.cursor_row
        rows = self.registered.listing.entries
        if (
            self.active is not self.registered
            or not rows
            or not 0 <= index + offset < len(rows)
        ):
            return
        # Swap only visible neighbours, preserving the slots of filtered-out sources.
        left, right = rows[index].number - 1, rows[index + offset].number - 1
        updated = list(self.settings.sources)
        updated[left], updated[right] = updated[right], updated[left]
        self.save_sources(self.settings.sources, tuple(updated))

    def action_unregister(self) -> None:
        selected = self.active.listing.selected
        if selected is None or not self.active.registered:
            return
        original = self.settings.sources
        index = selected.number - 1

        def confirm(accepted: bool | None) -> None:
            if accepted:
                self.save_sources(original, original[:index] + original[index + 1 :])

        self.app.push_screen(UnregisterDialog(selected.source.name), confirm)

    def action_refresh_clients(self) -> None:
        self.refresh_list()

    def on_screen_resume(self) -> None:
        self.refresh_list()

    def on_input_changed(self) -> None:
        self.refresh_list()

    def refresh_list(self) -> None:
        self.settings = self.store.load()
        recent = self.api.extensions["recent_requests"].snapshot()
        self.registered.update_rows(
            registered_rows(self.settings, self.registered.search.value),
            bool(self.settings.sources),
        )
        self.recent.update_rows(
            recent_rows(self.settings, recent, self.recent.search.value), bool(recent)
        )
        self.update_selection()

    def on_input_submitted(self) -> None:
        self.action_open()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table is self.active.listing:
            self.action_open()


def parse_headers(text: str) -> tuple[tuple[str, str], ...]:
    result = []
    names = set()
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or not re.fullmatch(r"[!#$%&'*+.^_~|0-9A-Za-z`-]+", key):
            raise ValueError(f"第 {number} 行请使用「请求头名称: 值」格式。")
        if key.lower() in names:
            raise ValueError(f"第 {number} 行的请求头名称重复。")
        names.add(key.lower())
        result.append((key, value.strip()))
    return tuple(result)


class HeaderList(SelectionList[tuple[str, str]]):
    def _get_left_gutter_width(self) -> int:
        return 6  # "❯ [*] "

    def render_line(self, y: int) -> Strip:
        # Keep OptionList's prompt and replace SelectionList's checkbox.
        line = OptionList.render_line(self, y)
        index = self.scroll_offset.y + y
        if index >= self.option_count:
            return line
        selected = self.get_option_at_index(index).value in self.selected
        cursor = "❯ " if self.highlighted == index else "  "
        mark = "[*] " if selected else "[ ] "
        prefix = (
            Strip(
                [
                    Segment(cursor, Style(color="#80caff")),
                    Segment(mark, Style(color="#65d890" if selected else "#a6a6a6")),
                ]
            )
            .apply_style(self.rich_style)
            .apply_meta({"option": index})
        )
        return Strip.join([prefix, line])


class HeaderPicker(ModalScreen[list[tuple[str, str]]]):
    AUTO_FOCUS = "SelectionList"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "accept", "填入", priority=True),
        ("escape", "cancel", "返回"),
    ]

    def __init__(self, recent: RecentRequest):
        super().__init__()
        self.options = HeaderList(
            *((Text(f"{key}: {value}"), (key, value)) for key, value in recent.headers)
        )

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog source-popup") as panel:
            panel.border_title = "从本次请求中选取"
            yield self.options
            with Horizontal():
                yield Shortcut("Space", "选择", "toggle_header")
                yield Shortcut("Enter", "填入", "accept", id="accept-headers")
                yield Shortcut("Esc", "返回", "cancel")

    def action_toggle_header(self) -> None:
        self.options.action_select()

    def action_accept(self) -> None:
        self.dismiss(self.options.selected)

    def action_cancel(self) -> None:
        self.dismiss()


class UserAgentHelp(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "返回")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog source-popup") as panel:
            panel.border_title = "帮助"
            yield Static(
                Text.assemble(
                    ("User-Agent\n", "bold #ffffff"),
                    ("  Chat", "#ffd866"),
                    "     包含 Chat\n",
                    ("  =Chat", "#ffd866"),
                    "    完全等于 Chat\n",
                    ("  不支持通配符或正则表达式。", "#a6a6a6"),
                )
            )
            with Horizontal():
                yield Shortcut("Esc", "返回", "app.pop_screen", id="close-help")


class SourceForm(VerticalScroll):
    def on_resize(self) -> None:
        if isinstance(self.screen.focused, TextArea):
            self.scroll_end(animate=False, immediate=True)


class SourceField(Horizontal):
    def __init__(self, label: str, control: Input | Select) -> None:
        self.label = Static(label)
        self.control = control
        super().__init__(self.label, control, classes="field")

    def on_click(self, event: events.Click) -> None:
        # Let native clicks position the caret or select an open menu item.
        if event.widget is self or event.widget is self.label:
            self.control.focus()
            if isinstance(self.control, Select):
                self.control.action_show_overlay()


class SourceEditor(ManagementScreen):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "leave", "返回"),
        ("ctrl+s", "save", "保存"),
        ("f1", "ua_help", "帮助"),
        ("f2", "pick_headers", "从本次请求中选取"),
    ]
    DEFAULT_CSS = """
    SourceEditor > VerticalScroll { scrollbar-size-vertical: 1; scrollbar-gutter: stable; }
    SourceEditor .form-body { height: auto; min-height: 100%; margin-right: 2; }
    SourceEditor .page-title, SourceEditor .group-label { text-style: bold; }
    SourceEditor .group-label { height: 1; margin: 1 0; }
    SourceEditor .group-label Static { width: 1fr; }
    SourceEditor .group-label Shortcut { width: auto; text-style: none; }
    SourceEditor .pair { height: auto; layout: vertical; }
    SourceEditor .field { height: 3; padding: 1 2; background: #26282b; }
    SourceEditor .field:even { background: #202225; }
    SourceEditor .pair .field:last-child, SourceEditor .single { margin-top: 1; }
    SourceEditor .field > Static { width: 12; color: $text-muted; }
    SourceEditor .field:focus-within {
        background: #143d59; border-left: outer #70c8ff; padding: 1 2 1 1;
    }
    SourceEditor .field:focus-within > Static { color: $text; text-style: bold; }
    SourceEditor Input, SourceEditor Select { width: 1fr; }
    SourceEditor Input, SourceEditor Input:focus, SourceEditor SelectCurrent,
    SourceEditor Select:focus SelectCurrent { padding: 0; background: transparent; }
    SourceEditor Select SelectOverlay, SourceEditor Select SelectOverlay:focus {
        offset: -2 1; background: #ffffff; color: #202225; background-tint: transparent;
        border: none; padding: 1; max-height: 11; scrollbar-size-vertical: 1;
    }
    SourceEditor Select SelectOverlay > .option-list--option { padding: 0 1 !important; }
    SourceEditor Select SelectOverlay:focus > .option-list--option-highlighted {
        background: #0078d4; color: #ffffff; text-style: bold;
    }
    SourceEditor Select SelectOverlay > .option-list--option-hover {
        background: #dceeff; color: #202225;
    }
    SourceEditor TextArea { width: 1fr; height: 1fr; min-height: 7; padding: 1 2; background: #26282b; }
    SourceEditor TextArea:focus {
        background: #143d59; border-left: outer #70c8ff !important; padding: 1 2 1 1;
    }
    SourceEditor > .actions #source-help { dock: right; }
    SourceEditor.short TextArea { min-height: 5; }
    SourceEditor.short Select SelectOverlay:focus { padding: 0 1; max-height: 3; }
    SourceEditor #source-status { width: auto; }
    SourceEditor.wide .pair { layout: horizontal; }
    SourceEditor.wide .pair .field:first-child { width: 47fr; margin-right: 3; }
    SourceEditor.wide .pair .field:last-child { width: 54fr; margin-top: 0; }
    """

    def __init__(
        self,
        store: ConfigStore,
        source: Source,
        *,
        new: bool = False,
        recent: RecentRequest | None = None,
    ) -> None:
        super().__init__()
        self.store = store
        self.original = None if new else source
        self.initial = source
        self.recent = recent
        self.settings = store.load()

    def compose(self) -> ComposeResult:
        with Horizontal(classes="page-title"):
            yield Static("来源设置")
            self.status = Static(id="source-status")
            yield self.status
        with SourceForm(), Vertical(classes="form-body"):
            with Vertical(classes="pair"):
                self.title_input = Input(
                    self.initial.name, compact=True, id="source-name"
                )
                yield SourceField("名称", self.title_input)
                self.binding = Select(
                    [
                        (Text(f"跟随默认（当前为「{self.settings.default}」）"), ""),
                        *((Text(name), name) for name in self.settings.rulesets),
                    ],
                    allow_blank=False,
                    value=self.initial.ruleset or "",
                    compact=True,
                )
                yield SourceField("规则集", self.binding)
            yield Static("匹配条件", classes="group-label")
            with Vertical(classes="pair"):
                self.method = Select(
                    [("GET", "GET"), ("POST", "POST"), ("不限", "")],
                    allow_blank=False,
                    value=self.initial.method or "",
                    compact=True,
                )
                yield SourceField("请求方式", self.method)
                self.origin = Input(self.initial.origin or "", compact=True)
                yield SourceField("Origin", self.origin)
            self.user_agent = Input(self.initial.user_agent or "", compact=True)
            yield SourceField("User-Agent", self.user_agent).add_class("single")
            self.query_source = Input(self.initial._source or "", compact=True)
            yield SourceField("_source", self.query_source).add_class("single")
            self.headers_input = TextArea(
                "\n".join(f"{k}: {v}" for k, v in self.initial.headers),
                compact=True,
                highlight_cursor_line=False,
            )
            with Horizontal(classes="group-label"):
                yield Static("自定义请求头")
                if self.recent is not None:
                    yield Shortcut(
                        "F2", "从本次请求中选取", "pick_headers", id="pick-headers"
                    )
            yield self.headers_input
        with Horizontal(classes="actions"):
            yield Shortcut("Ctrl+S", "保存", "save", id="save-source")
            yield Shortcut("Esc", "返回", "leave", id="leave-source")
            yield Shortcut("F1", "帮助", "ua_help", id="source-help")

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        parent = event.widget.parent
        if isinstance(parent, Horizontal) and parent.has_class("field"):
            parent.scroll_visible(animate=False)
        elif isinstance(parent, Select) and isinstance(event.widget, OptionList):
            self.fit_menu(event.widget)
        elif event.widget is self.headers_input:
            self.headers_input.scroll_visible(animate=False)

    def fit_menu(self, menu: OptionList) -> None:
        compact = self.has_class("short")
        # Textual measures option hit areas from the prompt, excluding CSS padding.
        for index, option in enumerate(menu.options):
            current = str(option.prompt)
            label = current.strip("\n")
            prompt = label if compact else f"\n{label}\n"
            if current != prompt:
                menu.replace_option_prompt_at_index(index, Text(prompt))
        menu.scroll_to_highlight()
        form = self.query_one(VerticalScroll)
        assert isinstance(menu.parent, Select)
        menu_top = menu.parent.region.bottom + 1
        overflow = menu_top + (3 if compact else 11) - form.region.bottom
        if overflow > 0:
            form.scroll_relative(y=overflow, animate=False)

    def action_ua_help(self) -> None:
        self.app.push_screen(UserAgentHelp())

    def action_pick_headers(self) -> None:
        if self.recent is None:
            return

        def fill(selected: list[tuple[str, str]] | None) -> None:
            if not selected:
                return
            lines = self.headers_input.text.splitlines()
            positions = {
                line.partition(":")[0].strip().lower(): i
                for i, line in enumerate(lines)
                if ":" in line
            }
            for key, value in selected:
                line = f"{key}: {value}"
                index = positions.get(key.lower())
                if index is None:
                    lines.append(line)
                else:
                    lines[index] = line
            self.headers_input.text = "\n".join(lines)
            self.headers_input.focus()

        self.app.push_screen(HeaderPicker(self.recent), fill)

    def on_resize(self) -> None:
        self.set_class(self.app.size.width >= 100, "wide")
        self.set_class(self.app.size.height < 20, "short")
        if isinstance(self.focused, OptionList):
            self.call_after_refresh(self.fit_menu, self.focused)
        elif self.focused is not None:
            self.call_after_refresh(self.focused.scroll_visible, animate=False)

    def has_changes(self) -> bool:
        try:
            return self.draft() != self.initial
        except ValueError:
            return True

    def update_status(self) -> None:
        status = Text()
        if self.has_changes():
            status.append("未保存", style="yellow")
        elif self.original is None:
            status.append("未登记", style="dim")
        self.status.update(status)

    def on_mount(self) -> None:
        self.update_status()

    def on_input_changed(self) -> None:
        self.update_status()

    def on_select_changed(self) -> None:
        self.update_status()

    def on_text_area_changed(self) -> None:
        self.update_status()

    def draft(self) -> Source:
        return Source(
            name=self.title_input.value.strip(),
            ruleset=str(self.binding.value) or None,
            method=str(self.method.value) or None,
            origin=self.origin.value.strip() or None,
            user_agent=self.user_agent.value.strip() or None,
            _source=self.query_source.value.strip() or None,
            headers=parse_headers(self.headers_input.text),
        )

    def persist(self) -> bool:
        try:
            current = self.store.load()
            if current.sources != self.settings.sources or (
                self.original and self.original not in current.sources
            ):
                raise ValueError("来源配置已更改，请重新打开来源设置。")
            entries = list(current.sources)
            if not self.title_input.value.strip():
                raise ValueError("请输入来源名称")
            item = self.draft()
            if any(
                other != self.original and other.name == item.name for other in entries
            ):
                raise ValueError("来源名称不能重复。")
            # Existing name-only entries can still release a ruleset binding.
            if not item.has_conditions() and (
                self.original is None or self.original.has_conditions()
            ):
                raise ValueError("请至少填写一个匹配条件。")
            rename = None
            if self.original:
                entries[entries.index(self.original)] = item
                if self.original.name != item.name:
                    rename = (self.original.name, item.name)
            else:
                entries.append(item)
            updated = replace(current, sources=tuple(entries))
            self.store.save(updated, source_rename=rename)
        except (ValueError, TypeError, OSError, tomlkit.exceptions.TOMLKitError) as exc:
            self.notify(str(exc), severity="error")
            return False
        self.settings = updated
        self.original = self.initial = item
        self.update_status()
        return True

    def action_save(self) -> None:
        if self.persist():
            self.notify("已保存")

    def action_leave(self) -> None:
        def leave(choice: str | None) -> None:
            if choice == "discard" or (choice == "save" and self.persist()):
                self.dismiss()

        if self.has_changes():
            self.app.push_screen(LeaveDialog("来源设置"), leave)
        else:
            leave("discard")
