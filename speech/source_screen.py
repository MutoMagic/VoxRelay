from dataclasses import dataclass, replace
from typing import ClassVar

import tomlkit
from flask import Flask
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, OptionList, Select, Static

from speech.config import ConfigStore, Settings
from speech.controls import LIST_NAVIGATION, ManagementScreen, Shortcut, key_hints
from speech.editor import LeaveDialog
from speech.sources import RecentRequest, Source, match_source


@dataclass(frozen=True)
class SourceRow:
    number: int
    source: Source
    recent: RecentRequest | None = None
    new: bool = False


def source_rows(
    settings: Settings, recent: tuple[RecentRequest, ...], keyword: str
) -> list[SourceRow]:
    rows: list[SourceRow] = []
    query = keyword.strip().casefold()

    for index, source in enumerate(settings.sources, 1):
        binding = source.ruleset or f"跟随默认（当前为「{settings.default}」）"
        features = [
            value for value in (source.method, source.product, source.origin) if value
        ]
        features.extend(key for key, _ in source.headers)
        if not features:
            features.append("仅按来源名称")
        if query in "  ".join([source.name, *features, binding]).casefold():
            rows.append(SourceRow(index, source))
    for index, entry in enumerate(recent, 1):
        match = match_source(settings.sources, entry)
        source = match or entry.candidate
        fields = [
            source.name,
            entry.candidate.name,
            entry.method,
            entry.product or "",
            entry.origin or "",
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
    for row in source_rows(settings, recent, keyword):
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

    def __init__(self) -> None:
        super().__init__(
            cursor_type="row",
            show_row_labels=False,
            cursor_foreground_priority="renderable",
        )
        self.first_click: int | None = None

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


class SourceSection(Vertical):
    DEFAULT_CSS = """
    SourceSection { height: 1fr; }
    SourceSection .section-title { color: #ffffff; text-style: bold; height: 1; }
    SourceSection .empty { height: 1fr; content-align: center middle; text-align: center; color: $text-muted; }
    SourceSection SourceTable {
        height: 1fr; border: none; padding: 0; background: $surface;
        scrollbar-size-vertical: 1; overflow-x: hidden;
    }
    SourceSection SourceTable.empty-table { height: 1; }
    SourceSection SourceTable > .datatable--header {
        color: $text-muted; background: $surface-lighten-1; text-style: none;
    }
    SourceSection SourceTable.inactive > .datatable--cursor {
        background: transparent; color: $foreground; text-style: none;
    }
    """

    def __init__(self, registered: bool):
        super().__init__()
        self.registered = registered
        self.title_label = Static(classes="section-title")
        self.empty = Static(classes="empty")
        self.listing = SourceTable()
        self.rows: list[SourceRow] = []

    def compose(self) -> ComposeResult:
        yield self.title_label
        yield self.listing
        yield self.empty

    def update_rows(self, rows: list[SourceRow], has_data: bool) -> None:
        self.rows = [row for row in rows if (row.recent is None) == self.registered]
        if self.registered:
            message = (
                "没有匹配的来源"
                if has_data
                else "暂无已登记来源\n从下方选择请求进行登记"
            )
        else:
            message = (
                "没有匹配的请求"
                if has_data
                else "暂无请求记录\n客户端发起合成请求后，按 F5 刷新"
            )
        self.listing.set_class(not self.rows, "empty-table")
        self.listing.can_focus = bool(self.rows)
        self.empty.display = not self.rows
        self.empty.update(message)
        self.render_rows()

    def on_resize(self) -> None:
        self.render_rows()

    def render_rows(self) -> None:
        title = "已登记来源" if self.registered else "最近请求"
        self.title_label.update(f"{title} {len(self.rows)}")
        table = self.listing
        index = table.cursor_row
        table.first_click = None
        table.clear(columns=True)
        # Reserve one scrollbar cell and one space on either side of each cell.
        width = (self.size.width or self.app.size.width - 4) - 1
        name_width = min(26, max(18, width // 4))
        table.add_column("来源名称", width=name_width)
        if self.registered:
            detail_width = max(1, width - name_width - 4)
            table.add_column("使用的规则集", width=detail_width)
        else:
            detail_width = max(1, width - name_width - 2 * 8 - 4 * 2)
            table.add_column("登记状态", width=8)
            table.add_column("请求内容", width=detail_width)
            table.add_column("请求时间", width=8)
        for row in self.rows:
            name = Text(f"{row.number}  {row.source.name}", no_wrap=True)
            name.truncate(name_width, overflow="ellipsis")
            if row.recent:
                status = (
                    Text("未登记", "#a6a6a6") if row.new else Text("已登记", "#63d98b")
                )
                content = Text(row.recent.content, no_wrap=True)
                content.truncate(detail_width, overflow="ellipsis")
                table.add_row(
                    name, status, content, Text(f"{row.recent.seen:%H:%M:%S}")
                )
            else:
                binding = Text(row.source.ruleset or "跟随默认", no_wrap=True)
                binding.truncate(detail_width, overflow="ellipsis")
                table.add_row(name, binding)
        if self.rows:
            table.move_cursor(row=min(index, len(self.rows) - 1))

    @property
    def selected(self) -> SourceRow | None:
        return self.rows[self.listing.cursor_row] if self.rows else None


class UnregisterDialog(ModalScreen[bool]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]
    AUTO_FOCUS = "OptionList"

    def __init__(self, name: str):
        super().__init__()
        self.name_label = name

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(f"确认取消「{self.name_label}」的来源登记？", markup=False)
            yield OptionList("保留登记", Text("确认取消登记", style="bold #ff6257"))
            yield Static(key_hints("↑↓ 选择", "Enter 确认", "Esc 返回"), classes="hint")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option_index == 1)


class SourceScreen(ManagementScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("f5", "refresh_clients", "刷新"),
        Binding("ctrl+up", "reorder(-1)", "上移", priority=True),
        Binding("ctrl+down", "reorder(1)", "下移", priority=True),
        ("f9", "unregister", "取消登记"),
        # Keep cross-section navigation when Tab moves focus into either list.
        *(replace(binding, priority=True) for binding in LIST_NAVIGATION),
    ]
    AUTO_FOCUS = "Input"
    DEFAULT_CSS = """
    SourceScreen #recent-section { margin-top: 1; }
    SourceScreen #reorder-hint { width: auto; color: $text-muted; }
    SourceScreen #unregister-selected { dock: right; margin-right: 0; }
    """

    def __init__(self, api: Flask) -> None:
        super().__init__()
        self.store: ConfigStore = api.config["CONFIG_STORE"]
        self.api = api
        self.search = Input(placeholder="按名称、规则集、请求内容或请求特征筛选")
        self.registered = SourceSection(True)
        self.recent = SourceSection(False)
        self.recent.id = "recent-section"
        self.active = self.registered
        self.sources: tuple[Source, ...] = ()
        self.open_source = Shortcut("Enter", "打开", "open", id="open-source")
        self.open_source.disabled = True
        self.reorder_hint = Static("Ctrl+↑↓ 调整顺序", id="reorder-hint")
        self.unregister = Shortcut(
            "F9", "取消登记", "unregister", id="unregister-selected"
        )
        self.reorder_hint.display = self.unregister.display = False

    def compose(self) -> ComposeResult:
        yield Static("来源管理", classes="page-title")
        yield self.search
        yield self.registered
        yield self.recent
        with Horizontal(classes="actions"):
            yield self.open_source
            yield Shortcut("F5", "刷新", "refresh_clients", id="refresh-sources")
            yield Shortcut("Esc", "返回", "app.pop_screen", id="leave-sources")
            yield self.reorder_hint
            yield self.unregister

    def action_open(self) -> None:
        row = self.active.selected
        if row:
            self.app.push_screen(SourceEditor(self.store, row.source, new=row.new))

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        for section in (self.registered, self.recent):
            if (
                event.widget is section.listing
                and section is not self.active
                and section.rows
            ):
                self.select_section(section)

    async def action_move(self, direction: str) -> None:
        listing = self.active.listing
        if (
            direction == "cursor_down"
            and self.active is self.registered
            and self.recent.rows
            and listing.cursor_row == listing.row_count - 1
        ):
            self.select_section(self.recent, 0)
        elif (
            direction == "cursor_up"
            and self.active is self.recent
            and self.registered.rows
            and listing.cursor_row == 0
        ):
            self.select_section(self.registered, len(self.registered.rows) - 1)
        elif self.active.rows:
            await listing.run_action(direction)

    def select_section(self, section: SourceSection, index: int | None = None) -> None:
        if (
            section is not self.active
            and self.active.listing.has_focus
            and section.rows
        ):
            section.listing.focus()
        self.active = section
        for group in (self.registered, self.recent):
            group.listing.set_class(group is not section, "inactive")
        if section.rows and index is not None:
            section.listing.move_cursor(row=index)
        self.update_actions()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table is self.active.listing:
            self.update_actions()

    def update_actions(self) -> None:
        section = self.active
        selected = section.selected
        self.open_source.disabled = selected is None
        label = "登记" if selected and selected.new else "打开"
        self.open_source.update(Text.assemble(("Enter", "bold #ffffff"), " ", label))
        self.unregister.display = selected is not None and section.registered
        self.reorder_hint.display = self.unregister.display and len(section.rows) > 1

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
        rows = self.registered.rows
        if (
            self.active is not self.registered
            or not rows
            or not 0 <= index + offset < len(rows)
        ):
            return
        # Swap only visible neighbours, preserving the slots of filtered-out sources.
        left, right = rows[index].number - 1, rows[index + offset].number - 1
        updated = list(self.sources)
        updated[left], updated[right] = updated[right], updated[left]
        self.save_sources(self.sources, tuple(updated))

    def action_unregister(self) -> None:
        selected = self.active.selected
        if selected is None or not self.active.registered:
            return
        original = self.sources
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
        selected = self.active.selected
        settings = self.store.load()
        self.sources = settings.sources
        recent = self.api.extensions["recent_requests"].snapshot()
        rows = source_rows(settings, recent, self.search.value)
        self.registered.update_rows(rows, bool(settings.sources))
        self.recent.update_rows(rows, bool(recent))
        if selected:
            for index, row in enumerate(self.active.rows):
                if row.recent is selected.recent and (
                    row.recent is not None or row.source == selected.source
                ):
                    self.select_section(self.active, index)
                    return
        self.select_section(self.registered if self.registered.rows else self.recent, 0)

    def on_input_submitted(self) -> None:
        self.action_open()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table is self.active.listing:
            self.action_open()


class SourceEditor(ManagementScreen):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "leave", "返回"),
        ("ctrl+s", "save", "保存"),
    ]
    DEFAULT_CSS = """
    SourceEditor VerticalScroll Horizontal { height: 3; }
    SourceEditor Input, SourceEditor Select { width: 1fr; }
    SourceEditor .group-label { margin-top: 1; text-style: bold; }
    SourceEditor Horizontal Input:first-child { margin-right: 2; }
    """

    def __init__(
        self, store: ConfigStore, source: Source, *, new: bool = False
    ) -> None:
        super().__init__()
        self.store = store
        self.original = None if new else source
        self.initial = source
        self.settings = store.load()
        self.position = (
            len(self.settings.sources) + 1
            if new or source not in self.settings.sources
            else self.settings.sources.index(source) + 1
        )

    def compose(self) -> ComposeResult:
        self.status = Static(classes="page-title")
        yield self.status
        with VerticalScroll():
            self.title_input = Input(self.initial.name)
            self.title_input.border_title = "来源名称"
            yield self.title_input
            yield Static("使用的规则集", classes="group-label")
            self.binding = Select(
                [
                    (Text(f"跟随默认（当前为「{self.settings.default}」）"), ""),
                    *(
                        (Text("固定 · " + name), name)
                        for name in self.settings.rulesets
                    ),
                ],
                allow_blank=False,
                value=self.initial.ruleset or "",
            )
            yield self.binding
            yield Static(
                "匹配条件 · 留空即忽略，全部留空时仅按 X-VoxRelay-Source 名称匹配",
                classes="group-label",
            )
            with Horizontal():
                self.priority = Input(str(self.position), type="integer")
                self.priority.border_title = "同等条件时的顺序（从 1 开始）"
                yield self.priority
                self.method = Input(self.initial.method or "")
                self.method.border_title = "请求方式 GET / POST"
                yield self.method
            self.origin = Input(self.initial.origin or "")
            self.origin.border_title = "Origin"
            yield self.origin
            self.product = Input(self.initial.product or "")
            self.product.border_title = "UA 产品名（不含版本号）"
            yield self.product
            headers = tomlkit.inline_table()
            headers.update(dict(self.initial.headers))
            self.headers_input = Input(
                headers.as_string() if headers else "", placeholder='{ X-Device = "A" }'
            )
            self.headers_input.border_title = "其他请求头（TOML）"
            yield self.headers_input
        with Horizontal(classes="actions"):
            yield Shortcut("Ctrl+S", "保存", "save", id="save-source")
            yield Shortcut("Esc", "返回", "leave", id="leave-source")

    def has_changes(self) -> bool:
        try:
            return self.draft() != (self.initial, self.position)
        except (ValueError, tomlkit.exceptions.TOMLKitError):
            return True

    def update_status(self) -> None:
        label = "登记为来源" if not self.original else "来源设置"
        self.status.update(
            label + ("  ·  未保存" if not self.original or self.has_changes() else "")
        )

    def on_mount(self) -> None:
        self.update_status()

    def on_input_changed(self) -> None:
        self.update_status()

    def on_select_changed(self) -> None:
        self.update_status()

    def draft(self) -> tuple[Source, int]:
        headers = tomlkit.parse(
            "headers = " + (self.headers_input.value.strip() or "{}")
        ).unwrap()["headers"]
        if not isinstance(headers, dict) or not all(
            isinstance(v, str) for v in headers.values()
        ):
            raise ValueError('请求头示例 { X-Device = "A" }')
        return Source(
            self.title_input.value.strip(),
            str(self.binding.value) or None,
            self.method.value.strip().upper() or None,
            self.origin.value.strip() or None,
            self.product.value.strip() or None,
            tuple(headers.items()),
        ), int(self.priority.value)

    def persist(self) -> bool:
        try:
            current = self.store.load()
            if current.sources != self.settings.sources or (
                self.original and self.original not in current.sources
            ):
                raise ValueError("来源配置已更改，请重新打开来源设置。")
            entries = list(current.sources)
            if self.original:
                entries.remove(self.original)
            rename = None
            item, position = self.draft()
            if not 1 <= position <= len(entries) + 1:
                raise ValueError(f"顺序应在 1 到 {len(entries) + 1} 之间。")
            if self.original and self.original.name != item.name:
                rename = (self.original.name, item.name)
            entries.insert(position - 1, item)
            updated = replace(current, sources=tuple(entries))
            self.store.save(updated, source_rename=rename)
        except (ValueError, TypeError, OSError, tomlkit.exceptions.TOMLKitError) as exc:
            self.notify(str(exc), severity="error")
            return False
        self.settings = updated
        self.original = self.initial = item
        self.position = position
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
            self.app.push_screen(LeaveDialog(), leave)
        else:
            leave("discard")
