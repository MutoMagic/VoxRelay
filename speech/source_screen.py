from dataclasses import replace
from typing import ClassVar

import tomlkit
from flask import Flask
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input, OptionList, Select, Static

from speech.config import ConfigStore, Settings
from speech.controls import LIST_NAVIGATION, ActionButton, ManagementScreen, page_title
from speech.editor import LeaveDialog
from speech.sources import RecentClient, Source


def source_summaries(
    settings: Settings, recent: tuple[RecentClient, ...], keyword: str
) -> list[tuple[str, Source, bool]]:
    rows: list[tuple[str, Source, bool]] = []
    query = keyword.strip().casefold()

    def add(index: int, source: Source, registered: bool, detail: str) -> None:
        features = [
            value for value in (source.method, source.product, source.origin) if value
        ]
        features.extend(key for key, _ in source.headers)
        if not features:
            features.append("仅按来源名称")
        if query not in "  ".join([source.name, *features, detail]).casefold():
            return
        summary = " · ".join(features[:3])
        if len(features) > 3:
            summary += f" · 另 {len(features) - 3} 项"
        label = f"{index}. {source.name}  {summary}  {detail}"
        rows.append((label, source, registered))

    for index, source in enumerate(settings.sources, 1):
        binding = source.ruleset or f"跟随默认（当前为「{settings.default}」）"
        add(index, source, True, binding)
    for index, entry in enumerate(recent, 1):
        method = "" if entry.source.method else entry.method + "  "
        add(index, entry.source, False, f"{method}{entry.seen:%H:%M:%S}  登记为来源")
    return rows


class SourceSection(Vertical):
    DEFAULT_CSS = """
    SourceSection { height: 1fr; }
    SourceSection .section-title { text-style: bold; }
    SourceSection .empty { height: 1fr; content-align: center middle; text-align: center; color: $text-muted; }
    SourceSection OptionList { height: 1fr; border: none; background: $surface; padding: 0 1; }
    SourceSection OptionList:focus { border: none; }
    """

    def __init__(self, registered: bool):
        super().__init__()
        self.registered = registered
        self.title_label = Static(classes="section-title")
        self.empty = Static(classes="empty")
        self.listing = OptionList()
        self.sources: list[Source] = []

    def compose(self) -> ComposeResult:
        yield self.title_label
        yield self.listing
        yield self.empty

    def update_rows(self, rows: list[tuple[str, Source, bool]], has_data: bool) -> None:
        if self.registered:
            name = "已登记来源"
            columns = "匹配条件  ·  使用的规则集"
            message = (
                "没有匹配的来源"
                if has_data
                else "暂无已登记来源\n从下方的最近请求中选择客户端进行登记"
            )
        else:
            name = "最近见过的客户端"
            columns = "请求特征  ·  最近请求时间"
            message = (
                "没有匹配的客户端"
                if has_data
                else "暂无请求记录\n客户端发起合成请求后，按 F5 刷新"
            )
        items = [
            (label, source) for label, source, saved in rows if saved == self.registered
        ]
        self.sources = [source for _, source in items]
        self.title_label.update(
            f"{name}  {len(items)}" + (f"    [dim]{columns}[/]" if items else "")
        )
        self.listing.display = bool(items)
        self.empty.display = not items
        self.empty.update(message)
        self.listing.set_options(Text(label) for label, _ in items)


class SourceScreen(ManagementScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("f5", "refresh_clients", "刷新"),
        *LIST_NAVIGATION,
    ]
    AUTO_FOCUS = "Input"
    DEFAULT_CSS = """
    SourceScreen SourceSection { margin-top: 1; }
    SourceScreen Horizontal { height: 1; }
    """

    def __init__(self, api: Flask) -> None:
        super().__init__()
        self.store: ConfigStore = api.config["CONFIG_STORE"]
        self.api = api
        self.search = Input(placeholder="按名称、规则集或请求特征筛选")
        self.registered = SourceSection(True)
        self.recent = SourceSection(False)
        self.active = self.registered

    def compose(self) -> ComposeResult:
        yield page_title("来源管理")
        yield self.search
        yield self.registered
        yield self.recent
        with Horizontal(classes="actions"):
            yield ActionButton("刷新", "refresh_clients")
            yield ActionButton("返回", "app.pop_screen")

    def page_entries(self) -> list[tuple[str, str, str]]:
        return [
            ("打开选中项", "Enter", "open" if self.active.sources else ""),
            *super().page_entries(),
        ]

    def action_open(self) -> None:
        self.active.listing.action_select()

    async def action_move(self, direction: str) -> None:
        listing = self.active.listing
        if (
            direction == "cursor_down"
            and self.active is self.registered
            and self.recent.sources
            and listing.highlighted == listing.option_count - 1
        ):
            self.select_section(self.recent, 0)
        elif (
            direction == "cursor_up"
            and self.active is self.recent
            and self.registered.sources
            and listing.highlighted == 0
        ):
            self.select_section(self.registered, len(self.registered.sources) - 1)
        elif self.active.sources:
            await listing.run_action(direction)

    def select_section(self, section: SourceSection, index: int) -> None:
        self.active = section
        for group in (self.registered, self.recent):
            group.listing.highlighted = (
                index if group is section and group.sources else None
            )

    def action_refresh_clients(self) -> None:
        self.refresh_list()

    def on_screen_resume(self) -> None:
        self.refresh_list()

    def on_input_changed(self) -> None:
        self.refresh_list()

    def refresh_list(self) -> None:
        index = self.active.listing.highlighted
        selected = (
            self.active.sources[index]
            if index is not None and self.active.sources
            else None
        )
        settings = self.store.load()
        recent = self.api.extensions["recent_clients"].snapshot()
        rows = source_summaries(settings, recent, self.search.value)
        self.registered.update_rows(rows, bool(settings.sources))
        self.recent.update_rows(rows, bool(recent))
        if selected is not None and selected in self.active.sources:
            self.select_section(self.active, self.active.sources.index(selected))
        else:
            self.select_section(
                self.registered if self.registered.sources else self.recent, 0
            )

    def on_input_submitted(self) -> None:
        self.active.listing.action_select()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        group = (
            self.registered
            if event.option_list is self.registered.listing
            else self.recent
        )
        source = group.sources[event.option_index]
        self.app.push_screen(SourceEditor(self.store, source, new=not group.registered))


class SourceEditor(ManagementScreen):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "leave", "返回"),
        ("ctrl+s", "save", "保存"),
        ("f9", "unregister", "取消登记"),
    ]
    DEFAULT_CSS = """
    SourceEditor Horizontal { height: 3; }
    SourceEditor Input, SourceEditor Select { width: 1fr; }
    SourceEditor .actions { height: 1; }
    SourceEditor .danger { dock: right; }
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
        self.status = Static()
        yield page_title(self.status)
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
            yield ActionButton("保存", "save")
            yield ActionButton("返回", "leave")
            self.unregister = ActionButton("取消登记", "unregister", danger=True)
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
