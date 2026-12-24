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
from textual.widgets import Input, OptionList, Select, Static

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


def source_columns(
    width: int, name: Text, detail: str, content: str | None = None
) -> Text:
    # Leave a cell for the scrollbar so hovering never shifts a column.
    if content is None:
        available = max(2, width - 1 - 2)
        first = available // 2
        cells = [(name, first), (Text(detail), available - first)]
    else:
        available = max(3, width - 1 - 4)
        first = min(max(20, width // 4), 30, available // 2)
        last = min(max(12, width // 5), 24, available // 3)
        middle = available - first - last
        cells = [(name, first), (Text(content), middle), (Text(detail), last)]
    result = Text(no_wrap=True, overflow="crop")
    for cell, size in cells:
        cell.truncate(size, overflow="ellipsis", pad=True)
        if result:
            result.append("  ")
        result.append(cell)
    return result


class SourceSection(Vertical):
    DEFAULT_CSS = """
    SourceSection { height: 1fr; }
    SourceSection .section-title { color: $text-muted; height: 1; margin-top: 1; }
    SourceSection .empty { height: 1fr; content-align: center middle; text-align: center; color: $text-muted; }
    SourceSection OptionList { height: 1fr; border: none; background: $surface; padding: 0; }
    SourceSection OptionList:focus { border: none; }
    """

    def __init__(self, registered: bool):
        super().__init__()
        self.registered = registered
        self.title_label = Static(classes="section-title")
        self.empty = Static(classes="empty")
        self.listing = OptionList(compact=True)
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
        self.listing.display = bool(self.rows)
        self.empty.display = not self.rows
        self.empty.update(message)
        self.render_rows()

    def on_resize(self) -> None:
        self.render_rows()

    def render_rows(self) -> None:
        width = self.size.width or self.app.size.width - 4
        title = Text.assemble(
            ("已登记来源" if self.registered else "最近请求", "bold #ffffff"),
            f" {len(self.rows)}",
        )
        if self.rows:
            title = source_columns(
                width,
                title,
                "使用的规则集" if self.registered else "请求时间",
                None if self.registered else "请求内容",
            )
        self.title_label.update(title)
        labels = []
        for row in self.rows:
            name = Text(f"{row.number}  {row.source.name}")
            if row.recent:
                labels.append(
                    source_columns(
                        width, name, f"{row.recent.seen:%H:%M:%S}", row.recent.content
                    )
                )
            else:
                labels.append(
                    source_columns(width, name, row.source.ruleset or "跟随默认")
                )
        index = self.listing.highlighted
        self.listing.set_options(labels)
        self.listing.highlighted = index

    @property
    def selected(self) -> SourceRow | None:
        index = self.listing.highlighted
        return self.rows[index] if index is not None else None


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
    SourceScreen SourceSection { margin-top: 1; }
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
        self.active.listing.action_select()

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        for section in (self.registered, self.recent):
            if (
                event.widget is section.listing
                and section is not self.active
                and section.rows
            ):
                self.select_section(section, 0)

    async def action_move(self, direction: str) -> None:
        listing = self.active.listing
        if (
            direction == "cursor_down"
            and self.active is self.registered
            and self.recent.rows
            and listing.highlighted == listing.option_count - 1
        ):
            self.select_section(self.recent, 0)
        elif (
            direction == "cursor_up"
            and self.active is self.recent
            and self.registered.rows
            and listing.highlighted == 0
        ):
            self.select_section(self.registered, len(self.registered.rows) - 1)
        elif self.active.rows:
            await listing.run_action(direction)

    def select_section(self, section: SourceSection, index: int) -> None:
        if (
            section is not self.active
            and self.active.listing.has_focus
            and section.rows
        ):
            section.listing.focus()
        self.active = section
        for group in (self.registered, self.recent):
            group.listing.highlighted = (
                index if group is section and group.rows else None
            )
        self.update_actions()

    def on_option_list_option_highlighted(
        self, event: OptionList.OptionHighlighted
    ) -> None:
        if event.option_list is self.active.listing:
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
        index = self.registered.listing.highlighted
        rows = self.registered.rows
        if (
            self.active is not self.registered
            or index is None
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

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        group = (
            self.registered
            if event.option_list is self.registered.listing
            else self.recent
        )
        self.select_section(group, event.option_index)
        row = group.rows[event.option_index]
        self.app.push_screen(SourceEditor(self.store, row.source, new=row.new))


class SourceEditor(ManagementScreen):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "leave", "返回"),
        ("ctrl+s", "save", "保存"),
        ("f9", "unregister", "取消登记"),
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
            self.unregister = Shortcut(
                "F9", "取消登记", "unregister", id="unregister-source"
            )
            self.unregister.add_class("danger")
            yield self.unregister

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
        self.refresh_actions()

    def refresh_actions(self) -> None:
        self.unregister.display = self.original is not None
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

    def persist(self, *, remove: bool = False) -> bool:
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
            if not remove:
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
        if not remove:
            self.original = self.initial = item
            self.position = position
            self.refresh_actions()
        return True

    def action_save(self) -> None:
        if self.persist():
            self.notify("已保存")

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "unregister":
            return self.original is not None
        return super().check_action(action, parameters)

    def action_unregister(self) -> None:
        if self.original:
            self.action_leave(unregister=True)

    def action_leave(self, *, unregister: bool = False) -> None:
        def leave(choice: str | None) -> None:
            if choice == "discard" or (choice == "save" and self.persist()):
                if unregister and not self.persist(remove=True):
                    return
                self.dismiss()

        if self.has_changes():
            self.app.push_screen(LeaveDialog(), leave)
        else:
            leave("discard")
