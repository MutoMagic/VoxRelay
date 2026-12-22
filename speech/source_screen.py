from dataclasses import replace
from typing import ClassVar

import tomlkit
from flask import Flask
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Input, OptionList, Select, Static
from textual.widgets.option_list import Option

from speech.config import ConfigStore
from speech.controls import LIST_NAVIGATION, ActionButton, ManagementScreen
from speech.editor import LeaveDialog
from speech.sources import Source

PANEL_LINKS = (
    "[@click=app.shortcuts]? 快捷键[/]  [@click=app.command_palette]Ctrl+P 操作面板[/]"
)


def source_summaries(api: Flask, keyword: str) -> list[tuple[str, Source, bool]]:
    settings = api.config["CONFIG_STORE"].load()
    recent = api.extensions["recent_clients"].snapshot()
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


class SourceScreen(ManagementScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("f5", "refresh_clients", "刷新"),
        *LIST_NAVIGATION,
    ]
    AUTO_FOCUS = "Input"
    DEFAULT_CSS = """
    SourceScreen OptionList { height: 1fr; }
    SourceScreen Horizontal { height: 1; }
    """

    def __init__(self, api: Flask) -> None:
        super().__init__()
        self.store: ConfigStore = api.config["CONFIG_STORE"]
        self.api = api
        self.search = Input(placeholder="按名称、规则集或请求特征筛选")
        self.listing = OptionList()

    def compose(self) -> ComposeResult:
        yield Static("来源管理")
        yield self.search
        yield self.listing
        with Horizontal():
            yield ActionButton("刷新", "refresh_clients")
            yield ActionButton("返回", "app.pop_screen")
        yield Static(
            "↑↓ 选择 Enter 打开 PgUp/PgDn 翻页 F5 刷新 Esc 返回  " + PANEL_LINKS,
            classes="hint",
        )

    async def action_move(self, direction: str) -> None:
        await self.listing.run_action(direction)

    def action_refresh_clients(self) -> None:
        self.refresh_list()

    def on_screen_resume(self) -> None:
        self.refresh_list()

    def on_input_changed(self) -> None:
        self.refresh_list()

    def refresh_list(self) -> None:
        self.listing.clear_options()
        self.rows: dict[int, tuple[Source, bool]] = {}
        rows = source_summaries(self.api, self.search.value)
        for title, registered in (
            ("已登记来源  ·  匹配条件  ·  使用的规则集", True),
            ("最近见过的客户端  ·  请求特征  ·  最近请求时间", False),
        ):
            self.listing.add_option(Option(title, disabled=True))
            for label, source, saved in rows:
                if saved == registered:
                    self.rows[self.listing.option_count] = source, registered
                    self.listing.add_option(Option(Text(label)))
        self.listing.highlighted = next(iter(self.rows), None)

    def on_input_submitted(self) -> None:
        self.listing.action_select()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        source, registered = self.rows[event.option_index]
        self.app.push_screen(SourceEditor(self.store, source, new=not registered))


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
    SourceEditor .danger { margin-left: 5; }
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
        yield self.status
        with VerticalScroll():
            self.title_input = Input(self.initial.name)
            self.title_input.border_title = "来源名称"
            yield self.title_input
            yield Static("使用的规则集")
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
                "匹配条件 · 留空即忽略，全部留空时仅按 X-VoxRelay-Source 名称匹配"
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
        self.hint = Static(classes="hint")
        yield self.hint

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
        self.hint.update(
            "Tab 切换 · Ctrl+S 保存 · Esc 返回"
            + (" · F9 取消登记" if self.original else "")
            + "  "
            + PANEL_LINKS
        )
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

    def action_leave(self, quit_app: bool = False, *, unregister: bool = False) -> None:
        def leave(choice: str | None) -> None:
            if choice == "discard" or (choice == "save" and self.persist()):
                if unregister and not self.persist(remove=True):
                    return
                if quit_app:
                    self.app.exit()
                else:
                    self.dismiss()

        if self.has_changes():
            self.app.push_screen(LeaveDialog(), leave)
        else:
            leave("discard")
