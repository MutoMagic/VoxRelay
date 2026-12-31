from typing import ClassVar

from rich.cells import cell_len, set_cell_size
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

LIST_NAVIGATION = (
    Binding("up", "move('cursor_up')", "上一项", show=False),
    Binding("down", "move('cursor_down')", "下一项", show=False),
    Binding("pageup", "move('page_up')", "上一页", show=False),
    Binding("pagedown", "move('page_down')", "下一页", show=False),
)


def key_hints(*hints: str) -> str:
    return "  ".join(hints)


class Shortcut(Static):
    """A clickable key and label, distinct from keyboard-only hints."""

    DEFAULT_CSS = """
    Shortcut { width: auto; color: $text-muted; pointer: pointer; }
    Shortcut:hover { background: $surface-lighten-2; }
    """

    def __init__(self, key: str, label: str, action: str, *, id: str | None = None):
        text = Text(key, style="bold #ffffff")
        super().__init__(Text.assemble(text, f" {label}" if label else ""), id=id)
        self.action = action

    async def on_click(self) -> None:
        await self.screen.run_action(self.action)


class PageHelp(Shortcut):
    DEFAULT_CSS = "PageHelp { width: 3; text-align: center; }"

    def __init__(self) -> None:
        super().__init__("?", "", "page_help")


def page_title(title: str) -> HorizontalGroup:
    return HorizontalGroup(
        Static(title, markup=False),
        PageHelp(),
        classes="page-title",
    )


class ManagementScreen(Screen[None]):
    DEFAULT_CSS = """
    ManagementScreen #size-warning {
        dock: top; height: auto; color: $warning; background: $surface;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("question_mark", "page_help", show=False)
    ]

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "page_help":
            return bool(self.query(PageHelp))
        return super().check_action(action, parameters)

    def page_entries(self) -> list[tuple[str, str, str]]:
        entries = []
        for binding in Binding.make_bindings(self.BINDINGS):
            if not binding.show or self.check_action(binding.action, ()) is False:
                continue
            key = "+".join(
                {"escape": "Esc", "up": "↑", "down": "↓"}.get(part, part.title())
                for part in binding.key.split("+")
            )
            entries.append((binding.description, key, binding.action))
        return sorted(entries, key=lambda entry: entry[1] == "Esc")

    def action_page_help(self) -> None:
        entries = self.page_entries()

        async def execute(action: str | None) -> None:
            if action and self.app.screen is self:
                await self.run_action(action)

        self.app.push_screen(ActionPanel(entries, local=True), execute)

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
        width: auto; height: 1; padding: 0 1; margin-right: 2;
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


def confirmation_panel(
    title: str, question: Text, *choices: tuple[str, str]
) -> Vertical:
    buttons = []
    for name, label in choices:
        text = Text(f"[ {label} ]")
        button = Button(text, id=name, compact=True)
        # Textual reserves two extra cells for auto-sized buttons.
        button.styles.line_pad = 0
        button.styles.width = text.cell_len
        buttons.append(button)
    panel = Vertical(
        Static(question), Horizontal(*buttons), classes="dialog confirmation"
    )
    panel.border_title = title
    panel.styles.width = min(62, max(36, question.cell_len + 6))
    return panel


MANAGEMENT_CSS = """
.hint { color: $text-muted; height: auto; }
.page-title > Static:first-child { width: 1fr; }
ManagementScreen > * { margin: 0 2; }
ManagementScreen > .page-title { margin: 1 2 0 2; }
SourceEditor > .page-title {
    height: 3; margin: 0 2; padding: 1 3 0 0; border-bottom: solid #36393e;
}
SourceEditor.wide > .page-title { margin: 0 8; }
SourceEditor.short > .page-title { height: 1; margin: 0 2; padding-top: 0; border-bottom: none; }
SourceScreen > #source-tabs { margin: 1 2 0 2; }
ManagementScreen > .actions { height: 1; margin: 1 2; }
SourceEditor > .actions { margin: 1 2 0 2; height: 2; border-top: solid #36393e; }
SourceEditor.wide > VerticalScroll { margin: 1 8 0 8; }
SourceEditor.wide > .actions { margin: 1 8; }
SourceEditor > VerticalScroll { margin: 1 2 0 2; }
SourceEditor.short > .actions, SourceEditor.short > VerticalScroll { margin: 0 2; }
ManagementScreen > .actions Shortcut { margin-right: 2; }
SourceEditor > .actions #source-help { margin-right: 3; }
ManagementScreen > .actions Shortcut.danger,
SourceScreen > .actions #unregister-selected { dock: right; margin-right: 0; }
ManagementScreen > .actions Shortcut.danger { color: $error; }
ManagementScreen > .actions Shortcut:disabled {
    opacity: 50%; color: $text-muted; pointer: default; background: transparent;
}
RuleList > Input, DraftPreview > Input { margin: 1 2; }
RuleEditor > .page-title, RuleEditor > #steps-title { margin: 1 2; }
RuleEditor > Input, RuleEditor > StepList { margin: 1 2 0 2; }
RuleEditor > .actions { margin: 0 2 1 2; }
RuleEditor .rule-actions .danger { margin-right: 0; }
RuleEditor.short > .page-title, RuleEditor.short > #steps-title { margin: 1 2 0 2; }
RuleEditor.short > Input, RuleEditor.short > StepList { margin: 0 2; }
DraftPreview > ActionButton { margin: 1 2; }
DraftPreview > RichLog { margin: 1 2 0 2; padding: 0 1; }
RuleEditor > #voice-actions { margin: 1 2 0 2; }
DraftPreview > .rule-actions { margin: 0 2 1 2; }
ModalScreen { padding: 0; align: center middle; background: $background 94%; }
ModalScreen > .dialog {
    width: 62; max-width: 96%; height: auto; max-height: 96%;
    background: $surface; border: round $surface-lighten-2; padding: 1 2;
    overflow-y: auto;
}
.dialog.source-popup Horizontal { height: 1; margin-top: 1; }
.dialog.source-popup Shortcut { margin-right: 4; }
.dialog.source-popup > SelectionList, .dialog.source-popup > Static:first-child { margin-bottom: 0; text-style: none; }
.dialog.confirmation, .dialog.source-popup {
    border: solid #bbc1c9;
    border-title-align: center; border-title-color: #ffd866; border-title-style: bold;
}
.confirmation Horizontal { height: 1; align: center middle; }
.confirmation Button { margin-left: 2; min-width: 0; padding: 0; background: transparent; text-style: bold; }
.confirmation Button:first-child { margin-left: 0; }
.confirmation Button:hover { background: $surface-lighten-2; }
.confirmation Button:focus { background: $primary; color: $text; background-tint: transparent; }
.dialog > Static:first-child { text-style: bold; margin-bottom: 1; }
.dialog > OptionList { height: auto; max-height: 10; border: none; margin-bottom: 1; }
.dialog > Input, .dialog > .rule-actions { margin-bottom: 1; }
.dialog > .hint { margin-top: 1; }
CopyDialog .rule-actions { margin-top: 1; }
RuleList OptionList, RuleEditor OptionList, SourceEditor OptionList, ModalScreen OptionList { scrollbar-size-vertical: 0; }
RuleList OptionList:hover, RuleEditor OptionList:hover, SourceEditor OptionList:hover, ModalScreen OptionList:hover { scrollbar-size-vertical: 1; }
OptionList > .option-list--option-hover { background: $primary 40%; }
HeaderList > .option-list--option-highlighted, HeaderList > .option-list--option-hover {
    background: transparent; color: $foreground; text-style: none;
}
RuleEditor Input, SourceScreen Input, RuleList Input,
ModalScreen Input {
    background: $boost;
    border: tall $surface-lighten-2;
    color: $text;
}
RuleEditor Input:focus, SourceScreen Input:focus,
RuleList Input:focus, ModalScreen Input:focus {
    background: $primary 12%;
    border: tall $accent;
}
RuleList Input > .input--placeholder, RuleEditor Input > .input--placeholder,
SourceEditor Input > .input--placeholder, SourceScreen Input > .input--placeholder,
ModalScreen Input > .input--placeholder { color: $text-muted; }
"""


PAGE_ACTIONS = (
    ("来源管理", "F3", "sources"),
    ("规则集管理", "F4", "rules"),
    ("控制台", "", "console"),
)


class ActionPanel(ModalScreen[str]):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "关闭"),
        Binding("up", "move('cursor_up')", priority=True),
        Binding("down", "move('cursor_down')", priority=True),
        Binding("pageup", "move('page_up')", priority=True),
        Binding("pagedown", "move('page_down')", priority=True),
    ]
    DEFAULT_CSS = """
    ActionPanel { align: center middle; padding: 0; }
    ActionPanel Vertical {
        width: 62; max-width: 96%; height: auto; max-height: 94%;
        background: $surface; border: round $accent; padding: 0 2;
    }
    ActionPanel OptionList {
        border: none; padding: 0; height: auto; min-height: 1; max-height: 14;
    }
    ActionPanel .heading { text-style: bold; color: $accent; }
    ActionPanel HorizontalGroup, ActionPanel OptionList { margin-top: 1; }
    ActionPanel #navigation { width: 1fr; color: $text-muted; }
    """

    def __init__(
        self,
        entries: list[tuple[str, str, str]],
        *,
        local: bool = False,
    ):
        super().__init__()
        self.local = local
        self.entries = entries
        self.search = Input(placeholder="搜索操作或快捷键")
        self.options = OptionList(compact=True)
        self.rows = entries
        self.navigation = Static(id="navigation")

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("本页操作" if self.local else "操作面板", classes="heading")
            if not self.local:
                yield self.search
            yield self.options
            yield Static("没有匹配项", id="empty")
            with HorizontalGroup():
                yield self.navigation
                yield Shortcut("Esc", "关闭", "app.pop_screen", id="close-panel")

    def on_mount(self) -> None:
        (self.options if self.local else self.search).focus()
        # Populate the rows before the first layout so the close shortcut stays put.
        self.filter_entries()

    def on_resize(self) -> None:
        self.call_after_refresh(self.filter_entries)

    def on_input_changed(self) -> None:
        self.filter_entries()

    def filter_entries(self) -> None:
        query = self.search.value.strip().casefold()
        self.rows = []
        width = self.options.size.width
        items: list[Option] = []
        group = ""
        for entry in self.entries:
            name, key, action = entry
            if query not in f"{name} {key}".casefold():
                continue
            if not self.local and not query:
                section = "页面" if entry in PAGE_ACTIONS else "程序"
                if section != group:
                    group = section
                    items.append(
                        Option(
                            Text(("\n" if items else "") + group, style="bold"),
                            disabled=True,
                        )
                    )
                    self.rows.append(("", "", ""))
            self.rows.append(entry)
            label = (
                set_cell_size(name, max(1, width - 1 - cell_len(key)))
                if width
                else name + "  "
            )
            items.append(
                Option(
                    Text.assemble(label, (key, "dim")),
                    disabled=not action,
                )
            )
        self.options.set_options(items)
        self.options.highlighted = next(
            (i for i, item in enumerate(items) if not item.disabled), None
        )
        self.query_one("#empty").display = not self.rows
        self.update_navigation()

    def update_navigation(self) -> None:
        hints = ["↑↓ 选择", "Enter 执行"]
        if len(self.rows) > 14:
            hints.append("PgUp/PgDn 翻页")
        self.navigation.update(key_hints(*hints) if self.rows else "")

    async def action_move(self, direction: str) -> None:
        await self.options.run_action(direction)

    def on_input_submitted(self) -> None:
        self.options.action_select()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.rows[event.option_index][2])


def show_panel(app: App, *program_actions: tuple[str, str, str]) -> None:
    screen = app.screen
    if screen.is_modal:
        return
    entries = [
        *PAGE_ACTIONS,
        *program_actions,
        ("退出程序", "Ctrl+Q", "quit"),
    ]

    async def execute(action: str | None) -> None:
        if action and app.screen is screen:
            await app.run_action(action)

    app.push_screen(ActionPanel(entries), execute)
