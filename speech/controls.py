from typing import ClassVar

from rich.cells import cell_len, set_cell_size
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Input, OptionList, Static

LIST_NAVIGATION = (
    Binding("up", "move('cursor_up')", "上一项", show=False),
    Binding("down", "move('cursor_down')", "下一项", show=False),
    Binding("pageup", "move('page_up')", "上一页", show=False),
    Binding("pagedown", "move('page_down')", "下一页", show=False),
)


class ManagementScreen(Screen[None]):
    DEFAULT_CSS = """
    ManagementScreen #size-warning {
        dock: top; height: auto; color: $warning; background: $surface;
    }
    """

    def on_mount(self) -> None:
        self.size_warning = Static(id="size-warning")
        self.mount(self.size_warning)
        self.update_size_hint()

    def on_resize(self) -> None:
        if self.is_mounted:
            self.update_size_hint()

    def update_size_hint(self) -> None:
        width, height = self.app.size
        self.size_warning.display = width < 80 or height < 24
        if self.size_warning.display:
            self.size_warning.update(f"当前 {width}×{height}，建议至少 80×24")


class ActionButton(Static):
    """Run a screen action without changing the selected field."""

    DEFAULT_CSS = """
    ActionButton {
        width: auto; height: 1; padding: 0 1; margin-right: 1;
        background: $primary; color: $text; text-style: bold;
        pointer: pointer;
    }
    ActionButton.danger { background: $error-darken-2; }
    ActionButton:hover { text-style: bold reverse; }
    """

    def __init__(self, label: str, action: str, *, danger: bool = False):
        super().__init__(label, markup=False, classes="danger" if danger else "")
        self.action = action

    async def on_click(self) -> None:
        await self.screen.run_action(self.action)


MANAGEMENT_CSS = """
.hint { color: $text-muted; height: auto; }
RuleList OptionList, RuleEditor OptionList, SourceEditor OptionList, SourceScreen OptionList, ModalScreen OptionList { scrollbar-size-vertical: 0; }
RuleList OptionList:hover, RuleEditor OptionList:hover, SourceEditor OptionList:hover, SourceScreen OptionList:hover, ModalScreen OptionList:hover { scrollbar-size-vertical: 1; }
OptionList > .option-list--option-hover { background: $primary 40%; }
RuleEditor Input, SourceEditor Input, SourceScreen Input, RuleList Input,
ModalScreen Input, SourceEditor SelectCurrent {
    background: $boost;
    border: tall $surface-lighten-2;
    color: $text;
}
RuleEditor Input:focus, SourceEditor Input:focus, SourceScreen Input:focus,
RuleList Input:focus, ModalScreen Input:focus, SourceEditor Select:focus SelectCurrent {
    background: $primary 12%;
    border: tall $accent;
}
RuleList Input > .input--placeholder, RuleEditor Input > .input--placeholder,
SourceEditor Input > .input--placeholder, SourceScreen Input > .input--placeholder,
ModalScreen Input > .input--placeholder { color: $text-muted; }
"""


class ActionPanel(ModalScreen[str]):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "关闭"),
        Binding("up", "move('cursor_up')", priority=True),
        Binding("down", "move('cursor_down')", priority=True),
        Binding("pageup", "move('page_up')", priority=True),
        Binding("pagedown", "move('page_down')", priority=True),
    ]
    DEFAULT_CSS = """
    ActionPanel { align: center middle; }
    ActionPanel Vertical {
        width: 62; max-width: 96%; height: auto; max-height: 94%;
        background: $surface; border: round $accent; padding: 0 1;
    }
    ActionPanel OptionList {
        border: none; padding: 0; height: auto; min-height: 1; max-height: 12;
    }
    ActionPanel .heading { text-style: bold; color: $accent; }
    """

    def __init__(self, entries: list[tuple[str, str, str]], help_only: bool):
        super().__init__()
        self.entries = entries
        self.help_only = help_only
        self.search = Input(
            placeholder="搜索快捷键" if help_only else "搜索操作或快捷键"
        )
        self.options = OptionList(compact=True)
        self.rows = entries

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(
                ("快捷键" if self.help_only else "操作面板")
                + "   [@click=app.pop_screen]关闭 ×[/]",
                classes="heading",
            )
            yield self.search
            yield self.options
            yield Static("没有匹配项", id="empty")
            yield Static(
                "↑↓ 浏览 · PgUp/PgDn 翻页 · Esc 关闭"
                if self.help_only
                else "↑↓ 选择 · PgUp/PgDn 翻页 · Enter 确认 · Esc 关闭",
                classes="hint",
            )

    def on_mount(self) -> None:
        self.call_after_refresh(self.filter_entries)

    def on_resize(self) -> None:
        self.call_after_refresh(self.filter_entries)

    def on_input_changed(self) -> None:
        self.filter_entries()

    def filter_entries(self) -> None:
        query = self.search.value.strip().casefold()
        self.rows = [
            (name, key, action)
            for name, key, action in self.entries
            if query in f"{name} {key}".casefold()
        ]
        width = self.options.size.width - 1
        self.options.clear_options()
        self.options.add_options(
            Text.assemble(
                set_cell_size(name, max(1, width - cell_len(key))), (key, "dim")
            )
            for name, key, _ in self.rows
        )
        self.options.highlighted = 0 if self.rows else None
        self.query_one("#empty").display = not self.rows

    async def action_move(self, direction: str) -> None:
        await self.options.run_action(direction)

    def on_input_submitted(self) -> None:
        self.options.action_select()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.rows[event.option_index][2])


def show_panel(app: App, *, help_only: bool = False) -> None:
    screen = app.screen
    if isinstance(screen, ActionPanel):
        return
    main = screen is app.screen_stack[0]
    target = app if main else screen
    entries = []
    for binding in Binding.make_bindings(target.BINDINGS):
        if main and binding.key not in {"f3", "f4"}:
            continue
        if not binding.show or binding.key in {"up", "down", "pageup", "pagedown"}:
            continue
        if not binding.description or target.check_action(binding.action, ()) is False:
            continue
        key = binding.key_display or "+".join(
            "Esc" if part == "escape" else part.title()
            for part in binding.key.split("+")
        )
        entries.append((binding.description, key, binding.action))
    if help_only:
        if main:
            entries.extend(
                [
                    ("浏览命令历史", "↑ / ↓", ""),
                    ("补全候选", "Tab / Enter", ""),
                    ("关闭候选", "Esc", ""),
                    ("移到行首或行尾", "Home / End", ""),
                    ("翻阅日志", "PgUp / PgDn", ""),
                    ("最早或最新日志", "Ctrl+Home / Ctrl+End", ""),
                ]
            )
        else:
            entries.append(("切换焦点", "Tab / Shift+Tab", ""))
            if screen.query(OptionList):
                entries.extend(
                    [
                        ("选择列表项", "↑ / ↓", ""),
                        ("列表翻页", "PgUp / PgDn", ""),
                        ("确认选中项", "Enter", ""),
                    ]
                )
        entries.append(("操作面板", "Ctrl+P", ""))

    async def execute(action: str | None) -> None:
        if action and not help_only and app.screen is screen:
            await app.run_action(action, target)

    app.push_screen(ActionPanel(entries, help_only), execute)
