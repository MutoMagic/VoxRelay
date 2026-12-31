import asyncio
from dataclasses import replace
from typing import ClassVar

import tomlkit
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from speech.config import ConfigStore, Settings
from speech.controls import (
    LIST_NAVIGATION,
    ActionButton,
    ManagementScreen,
    Shortcut,
    confirmation_panel,
    key_hints,
    page_title,
)
from speech.preview import Preview, preview
from speech.rules import CollapseWhitespace, Reference, Replace, RuleSet, Step
from speech.sources import Source


def rule_summaries(settings: Settings, query: str) -> dict[str, str]:
    return {
        name: f"{name} · {len(rule.steps)} 步 · {rule.rate or '跟随全局'}"
        + (" · 当前默认" if settings.default == name else "")
        for name, rule in settings.rulesets.items()
        if query.strip().casefold() in name.casefold()
    }


DeleteChoice = Source | tuple[RuleSet, int] | str


class DeleteDialog(ModalScreen[DeleteChoice]):
    AUTO_FOCUS = "OptionList"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]

    def __init__(self, settings: Settings, name: str):
        super().__init__()
        self.choices: dict[str, DeleteChoice] = {}
        for source in settings.sources:
            if source.ruleset == name:
                self.choices[f"绑定来源 · {source.name} · 前往设置"] = source
        for rule in settings.rulesets.values():
            for i, step in enumerate(rule.steps):
                if step == Reference(name):
                    self.choices[
                        f"直接引用者 · {rule.name} 第 {i + 1} 步 · 前往编辑"
                    ] = (rule, i)
        if self.choices or settings.default == name:
            self.title_text = f"无法删除「{name}」。"
            if settings.default == name:
                self.title_text += "请先更换默认规则集。"
            if not self.choices:
                self.choices["返回"] = "cancel"
        else:
            self.title_text = f"确认删除「{name}」？"
            self.choices = {"取消": "cancel", "确认删除": "delete"}

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.title_text, markup=False)
            yield OptionList(*(Text(label) for label in self.choices))
            yield ActionButton("返回", "app.pop_screen")
            yield Static(key_hints("Enter 选择", "Esc 返回"), classes="hint")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(list(self.choices.values())[event.option_index])


def clip(value: str, width: int) -> str:
    label = Text(value.replace("\n", r"\n").replace("\r", r"\r"))
    label.truncate(max(1, width), overflow="ellipsis")
    return label.plain


def describe_step(step: Step, width: int) -> str:
    if isinstance(step, Replace):
        old, new = step.old, step.new or "删除"
        available = width - 3
        left = min(
            Text(old).cell_len, max(available // 2, available - Text(new).cell_len)
        )
        return f"{clip(old, left)} → {clip(new, available - left)}"
    if isinstance(step, Reference):
        return f"引用「{clip(step.target, width - 8)}」"
    if isinstance(step, CollapseWhitespace):
        return "合并空白"
    raise TypeError(f"未知预处理规则 {type(step).__name__}")


class RulePreview(Static):
    """Display saved fields only. References stay folded, even for long chains."""

    DEFAULT_CSS = """
    RulePreview { width: 1fr; height: 1fr; padding: 0 1; border: round $panel; }
    """

    def show_rule(self, settings: Settings, rule: RuleSet | None) -> None:
        self.settings = settings
        self.rule = rule
        self.refresh()

    def on_resize(self) -> None:
        self.refresh()

    rule: RuleSet | None = None

    def render(self) -> Text:
        rule = self.rule
        if rule is None:
            return Text("没有匹配的规则集")
        width, height = self.content_size
        voice = rule.voice or f"跟随全局（{self.settings.voice}）"
        rate = rule.rate or f"跟随全局（{self.settings.rate}）"
        lines = [
            rule.name,
            f"音色      {voice}",
            f"语速      {rate}",
            f"严格模式  {'开启' if rule.strict else '关闭'}",
            "",
            "文本预处理",
        ]
        if not rule.steps:
            lines.append("未设置")
        else:
            available = max(0, height - len(lines))
            count = len(rule.steps)
            shown = count if count <= available else max(0, available - 1)
            for index, step in enumerate(rule.steps[:shown], 1):
                prefix = f"{index}. "
                lines.append(prefix + describe_step(step, width - len(prefix)))
            if shown < count:
                lines.append(f"… 另有 {count - shown} 条")
        return Text("\n".join(clip(line, width) for line in lines), no_wrap=True)


def toolbar(*buttons: ActionButton) -> HorizontalGroup:
    return HorizontalGroup(*buttons, classes="rule-actions")


class RuleList(ManagementScreen):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("ctrl+n", "new_rule", "新建"),
        Binding("delete", "delete", "删除", priority=True),
        *LIST_NAVIGATION,
    ]

    def __init__(self, store: ConfigStore):
        super().__init__()
        self.store = store

    DEFAULT_CSS = """
    RuleList OptionList { width: 38%; height: 1fr; margin-right: 2; }
    """

    def compose(self) -> ComposeResult:
        yield Static("规则集", classes="page-title")
        self.query_input = Input(placeholder="输入名称筛选或新建")
        self.names: list[str] = []
        self.options = OptionList()
        self.details = RulePreview()
        yield self.query_input
        yield Horizontal(self.options, self.details)
        with Horizontal(classes="actions"):
            self.edit_rule = Shortcut("Enter", "编辑", "open", id="edit-rule")
            yield self.edit_rule
            yield Shortcut("Ctrl+N", "新建", "new_rule", id="new-rule")
            yield Shortcut("Esc", "返回", "app.pop_screen", id="leave-rules")
            self.delete_rule = Shortcut(
                "Delete", "删除", "delete_rule", id="delete-rule"
            )
            self.delete_rule.add_class("danger")
            yield self.delete_rule

    def action_open(self) -> None:
        self.options.action_select()

    async def action_move(self, direction: str) -> None:
        await self.options.run_action(direction)

    def on_option_list_option_highlighted(self) -> None:
        self.update_preview()

    def update_preview(self) -> None:
        index = self.options.highlighted
        self.edit_rule.disabled = self.delete_rule.disabled = index is None
        rule = self.settings.rulesets[self.names[index]] if index is not None else None
        self.details.show_rule(self.settings, rule)

    def on_screen_resume(self) -> None:
        self.settings = self.store.load()
        self.refresh_list()

    def on_input_changed(self) -> None:
        self.refresh_list()

    def refresh_list(self) -> None:
        index = self.options.highlighted
        selected = self.names[index] if index is not None else None
        rows = rule_summaries(self.settings, self.query_input.value)
        self.names = list(rows)
        self.options.set_options(
            Text(name + (" · 当前默认" if name == self.settings.default else ""))
            for name in rows
        )
        self.options.highlighted = (
            self.names.index(selected)
            if selected is not None and selected in rows
            else (0 if rows else None)
        )

        self.update_preview()

    def action_delete(self) -> None:
        field = self.query_input
        if field.has_focus and (
            not field.selection.is_empty or field.cursor_position < len(field.value)
        ):
            field.action_delete_right()
        else:
            self.action_delete_rule()

    def action_delete_rule(self) -> None:
        index = self.options.highlighted
        if index is None:
            return
        name = self.names[index]
        settings = self.store.load()
        if name not in settings.rulesets:
            self.on_screen_resume()
            return

        def resolve(choice: DeleteChoice | None) -> None:
            if isinstance(choice, Source):
                from speech.source_screen import SourceEditor

                self.app.push_screen(SourceEditor(self.store, choice))
            elif isinstance(choice, tuple):
                rule, step = choice
                self.app.push_screen(RuleEditor(self.store, settings, rule, step))
            elif choice == "delete":
                if self.store.load() != settings:
                    self.notify("配置已变更，请重新检查后再删除。")
                    return
                del settings.rulesets[name]
                try:
                    self.store.save(settings)
                except (
                    ValueError,
                    TypeError,
                    OSError,
                    tomlkit.exceptions.TOMLKitError,
                ) as exc:
                    self.notify(f"删除失败，{exc}", severity="error")

        self.app.push_screen(DeleteDialog(settings, name), resolve)

    def action_new_rule(self) -> None:
        name = self.query_input.value.strip()
        if not name or name in self.settings.rulesets:
            self.notify("请输入尚未使用的规则集名称。")
            self.query_input.focus()
            return
        self.app.push_screen(RuleEditor(self.store, self.settings, RuleSet(name)))

    def on_input_submitted(self) -> None:
        self.action_open()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        rule = self.settings.rulesets[self.names[event.option_index]]
        self.app.push_screen(RuleEditor(self.store, self.settings, rule))


VOICES = {
    "zh-CN-XiaoxiaoNeural": "晓晓（女",
    "zh-CN-YunxiNeural": "云希（男",
    "zh-CN-XiaoyiNeural": "晓伊（女",
    "zh-CN-YunjianNeural": "云健（男",
    "zh-CN-YunyangNeural": "云扬（男",
    "en-US-AriaNeural": "Aria（女",
    "en-US-GuyNeural": "Guy（男",
}


class VoicePicker(ModalScreen[str]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]
    AUTO_FOCUS = "OptionList"

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static("常用音色")
            yield OptionList(
                *(f"{label}，{name}）" for name, label in VOICES.items()), "跟随全局"
            )
            yield ActionButton("返回", "app.pop_screen")
            yield Static(
                key_hints("↑↓ 选择", "Enter 确认", "Esc 返回手动输入"), classes="hint"
            )

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss([*VOICES, ""][event.option_index])


class ReplaceDialog(ModalScreen[Replace]):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]

    def __init__(self, step: Replace):
        super().__init__()
        self.step = step

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static("字面替换")
            self.old = Input(self.step.old)
            self.old.border_title = "查找"
            self.new = Input(self.step.new)
            self.new.border_title = "替换为（留空表示删除）"
            yield self.old
            yield self.new
            yield toolbar(
                ActionButton("确认", "confirm"), ActionButton("取消", "app.pop_screen")
            )
            yield Static(key_hints("Enter 下一项 / 确认", "Esc 取消"), classes="hint")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input is self.old and self.old.value:
            self.new.focus()
        else:
            self.action_confirm()

    def action_confirm(self) -> None:
        if not self.old.value:
            self.old.focus()
            self.notify("查找内容不能为空。", severity="error")
        else:
            self.dismiss(Replace(self.old.value, self.new.value))


def step_label(step: Step) -> str:
    if isinstance(step, Reference):
        return f"引用「{step.target}」"
    if isinstance(step, Replace):
        return f"字面替换 {step.old!r} → {step.new!r}"
    if isinstance(step, CollapseWhitespace):
        return "合并空白（例如 A   B → A B）"
    raise TypeError(f"未知预处理规则 {type(step).__name__}")


class ImportMode(ModalScreen[str]):
    AUTO_FOCUS = "OptionList"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static("从其他规则集导入")
            yield OptionList(
                "引用 · 只跟随对方的文本预处理", "复制 · 导入一份可编辑的副本"
            )
            yield ActionButton("返回", "app.pop_screen")
            yield Static(key_hints("↑↓ 选择", "Enter 确认", "Esc 返回"), classes="hint")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(("reference", "copy")[event.option_index])


class ImportPicker(ModalScreen[str]):
    AUTO_FOCUS = "OptionList"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]

    def __init__(self, settings: Settings, name: str, mode: str):
        super().__init__()
        self.copying = mode == "copy"
        self.names = [n for n in settings.rulesets if not self.copying or n != name]
        self.owner_name = name
        direct, indirect = settings.referrers(name)
        self.blocked = direct | indirect

    def option(self, name: str) -> Option:
        if name == self.owner_name:
            return Option(Text(name + " · 不能引用自身"), disabled=True)
        if not self.copying and name in self.blocked:
            return Option(Text(name + " · 会造成循环引用"), disabled=True)
        return Option(Text(name))

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            kind = "复制" if self.copying else "引用"
            yield Static(f"选择{kind}目标")
            yield OptionList(*(self.option(name) for name in self.names))
            yield ActionButton("返回", "app.pop_screen")
            yield Static(key_hints("↑↓ 选择", "Enter 确认", "Esc 返回"), classes="hint")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.names[event.option_index])


class CopyDialog(ModalScreen[bool]):
    AUTO_FOCUS = "Checkbox"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "取消"),
        Binding("enter", "confirm", "确认", priority=True),
    ]

    def __init__(self, rule: RuleSet, blocked: bool):
        super().__init__()
        self.rule = rule
        self.keep = Checkbox("保留内部引用", not blocked, disabled=blocked)
        self.note = Static()

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(
                f"复制「{self.rule.name}」的预处理步骤",
                markup=False,
            )
            yield self.keep
            yield self.note
            yield toolbar(
                ActionButton("确认", "confirm"), ActionButton("取消", "app.pop_screen")
            )
            yield Static(
                key_hints("空格 切换", "Enter 确认", "Esc 取消"), classes="hint"
            )

    def on_mount(self) -> None:
        self.on_checkbox_changed()

    def on_checkbox_changed(self) -> None:
        if self.keep.disabled:
            self.note.update("保留内部引用会造成循环引用，已改为递归展开全部引用。")
            return
        effect = (
            "副本独立于原规则集，内部引用继续跟随更新。"
            if self.keep.value
            else "递归展开全部引用，副本完全独立。"
        )
        if not self.rule.references:
            effect += "\n当前规则集没有内部引用。"
        self.note.update(effect)

    def action_confirm(self) -> None:
        self.dismiss(self.keep.value)


class Impact(ManagementScreen):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "返回")]

    def __init__(self, settings: Settings, name: str):
        super().__init__()
        direct, indirect = settings.referrers(name)
        affected = direct | indirect | {name}
        sources = [
            source.name
            for source in settings.sources
            if (source.ruleset or settings.default) in affected
        ]
        if settings.default in affected:
            sources.append("未登记客户端")
        self.rows = [
            f"直接引用者 · {'、'.join(sorted(direct)) or '无'}",
            f"间接引用者 · {'、'.join(sorted(indirect)) or '无'}",
            f"受影响来源 · {'、'.join(sources) or '无'}",
        ]

    def compose(self) -> ComposeResult:
        yield page_title("影响范围")
        yield OptionList(*(Text(row) for row in self.rows))
        yield ActionButton("返回", "app.pop_screen")


class LeaveDialog(ModalScreen[str]):
    AUTO_FOCUS = "#cancel"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "取消"),
        ("left", "app.focus_previous", "上一项"),
        ("right", "app.focus_next", "下一项"),
    ]

    def __init__(self, title: str) -> None:
        super().__init__()
        self.dialog_title = title

    def compose(self) -> ComposeResult:
        yield confirmation_panel(
            self.dialog_title,
            Text("离开前要保存修改吗？"),
            ("save", "保存"),
            ("discard", "不保存"),
            ("cancel", "取消"),
        )

    def on_click(self, event: events.Click) -> None:
        if event.screen_offset not in self.query_one(".dialog").region:
            self.dismiss("cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id)


class DraftPreview(ManagementScreen):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "back", "返回"),
        ("f10", "preview(True)", "试听"),
    ]

    def __init__(self, settings: Settings, rule: RuleSet, text: str):
        super().__init__()
        self.settings = settings
        self.rule = rule
        self.sample = Input(text, placeholder="输入待播报文本")

    def compose(self) -> ComposeResult:
        yield page_title(f"草稿预览 · {self.rule.name}")
        self.sample.border_title = "待播报文本"
        yield self.sample
        yield toolbar(
            ActionButton("静音预览", "preview(False)"),
            ActionButton("试听", "preview(True)"),
        )
        yield Static("处理结果")
        self.output = RichLog(wrap=True, min_width=1)
        yield self.output
        yield ActionButton("返回编辑", "back")

    def action_back(self) -> None:
        self.dismiss()

    def page_entries(self) -> list[tuple[str, str, str]]:
        return [("静音预览", "Enter", "preview(False)"), *super().page_entries()]

    def on_input_submitted(self) -> None:
        self.action_preview(False)

    def action_preview(self, play: bool) -> None:
        self.output.clear()
        try:
            result = preview(self.settings, self.rule, self.sample.value)
        except ValueError as exc:
            self.output.write(str(exc))
            return
        for line in result.lines:
            self.output.write(line)
        if play:
            self.run_worker(self.listen(result))

    async def listen(self, result: Preview) -> None:
        try:
            await asyncio.to_thread(result.play)
        except (OSError, ValueError, RuntimeError) as exc:
            self.output.write(f"试听失败，{exc}")


class StepList(OptionList):
    BINDINGS: ClassVar[list[BindingType]] = [
        ("question_mark", "screen.step_help", "步骤操作")
    ]


class StepHelp(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "关闭")]
    DEFAULT_CSS = """
    StepHelp { align: center middle; }
    StepHelp Vertical { width: 54; max-width: 100%; height: auto; background: $surface; border: round $accent; padding: 1 2; }
    StepHelp HorizontalGroup { margin-top: 1; align-horizontal: right; }
    """

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("[bold]步骤操作[/]\n")
            yield Static(
                "Enter      编辑字面替换，或将引用转为副本\nCtrl+↑↓    移动选中的步骤\nDelete     移除选中的步骤\nF2         引用或复制其他规则集的步骤"
            )
            with HorizontalGroup():
                yield Shortcut("Esc", "关闭", "app.pop_screen", id="close-help")


class RuleEditor(ManagementScreen):
    AUTO_FOCUS = "#rate"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "leave", "返回"),
        ("ctrl+s", "save", "保存"),
        ("ctrl+g", "impact", "影响范围"),
        ("f2", "import_steps", "导入"),
        ("f5", "add_replace", "添加替换"),
        ("f6", "append_space", "合并空白"),
        ("ctrl+up", "move_step(-1)", "上移"),
        ("ctrl+down", "move_step(1)", "下移"),
        ("delete", "remove_step", "删除"),
        ("f7", "voices", "常用音色"),
        ("f9", "preview", "草稿预览"),
        ("f8", "toggle_default", "设为默认"),
    ]
    DEFAULT_CSS = """
    RuleEditor Horizontal { height: 3; }
    RuleEditor OptionList { height: 1fr; }
    RuleEditor .danger { dock: right; }
    RuleEditor Checkbox { width: auto; margin-left: 2; }
    RuleEditor #steps-title > Static:first-child { width: auto; margin-right: 2; text-style: bold; }
    RuleEditor Input { width: 1fr; }
    RuleEditor .page-title { text-style: bold; }
    """

    def __init__(
        self,
        store: ConfigStore,
        settings: Settings,
        rule: RuleSet,
        focus_step: int | None = None,
    ):
        super().__init__()
        self.store = store
        self.rule = rule
        self.steps = list(rule.steps)
        self.focus_step = focus_step
        self.sample = ""
        self.saved_default = settings.default
        self.saved = settings.rulesets.get(rule.name)
        self.is_default = settings.default == rule.name

    def compose(self) -> ComposeResult:
        yield Static(f"编辑「{self.rule.name}」", markup=False, classes="page-title")
        self.rate = Input(
            value=self.rule.rate or "", placeholder="如 +20%，留空跟随全局", id="rate"
        )
        self.rate.border_title = "语速"
        self.strict = Checkbox("严格模式", self.rule.strict)
        self.default_box = Checkbox(
            "设为默认", self.is_default, disabled=self.is_default
        )
        with Horizontal():
            yield self.rate
            yield self.strict
            yield self.default_box
        self.voice = Input(
            value=self.rule.voice or "", placeholder="完整 Edge 音色名，留空跟随全局"
        )
        self.voice.border_title = "音色"
        yield self.voice
        voice_actions = toolbar(
            ActionButton("常用音色", "voices"),
            ActionButton("影响范围", "impact"),
            ActionButton("草稿预览", "preview"),
        )
        voice_actions.id = "voice-actions"
        yield voice_actions
        with HorizontalGroup(id="steps-title"):
            yield Static("预处理步骤")
            yield Shortcut("?", "步骤操作", "step_help")
        yield toolbar(
            ActionButton("字面替换", "add_replace"),
            ActionButton("合并空白", "append_space"),
            ActionButton("导入", "import_steps"),
            ActionButton("上移", "move_step(-1)"),
            ActionButton("下移", "move_step(1)"),
            ActionButton("删除", "remove_step", danger=True),
        )
        self.step_list = StepList(*(Text(step_label(step)) for step in self.steps))
        yield self.step_list
        self.status = Static("未保存" if self.saved is None else "", markup=False)
        yield self.status
        with HorizontalGroup(classes="actions"):
            yield Shortcut("Ctrl+S", "保存", "save", id="save-rule")
            yield Shortcut("Esc", "返回", "leave", id="leave-rule")

    def on_resize(self) -> None:
        self.set_class(self.app.size.height < 24, "short")

    def action_step_help(self) -> None:
        self.app.push_screen(StepHelp())

    def on_mount(self) -> None:
        if self.focus_step is not None:
            self.call_after_refresh(self.show_steps, self.focus_step)

    def action_preview(self) -> None:
        dialog = DraftPreview(self.store.load(), self.current_rule(), self.sample)

        def remember(_: None) -> None:
            self.sample = dialog.sample.value

        self.app.push_screen(dialog, remember)

    def action_toggle_default(self) -> None:
        if not self.default_box.disabled:
            self.default_box.toggle()

    def action_voices(self) -> None:
        def choose(value: str | None) -> None:
            if value is not None:
                self.voice.value = value

        self.app.push_screen(VoicePicker(), choose)

    def current_rule(self) -> RuleSet:
        return replace(
            self.rule,
            steps=tuple(self.steps),
            rate=self.rate.value.strip() or None,
            voice=self.voice.value.strip() or None,
            strict=self.strict.value,
        )

    def action_save(self) -> bool:
        rule = self.current_rule()
        settings = self.store.load()
        if settings.rulesets.get(rule.name) != self.saved or (
            (self.default_box.value or settings.default == rule.name)
            and settings.default != self.saved_default
        ):
            self.status.update("规则集或默认选择已更改，请重新打开编辑器。")
            return False
        settings.rulesets[rule.name] = rule
        if self.default_box.value:
            settings = replace(settings, default=rule.name)
        try:
            self.store.save(settings)
        except (ValueError, TypeError, OSError, tomlkit.exceptions.TOMLKitError) as exc:
            self.status.update(f"保存失败，{exc}")
            return False
        self.saved = rule
        self.saved_default = settings.default
        self.is_default = self.default_box.value
        self.default_box.disabled = self.is_default
        self.status.update("已保存")
        return True

    def show_steps(self, index: int) -> None:
        self.step_list.set_options(Text(step_label(step)) for step in self.steps)
        self.step_list.highlighted = (
            min(index, len(self.steps) - 1) if self.steps else None
        )
        self.step_list.focus()
        self.update_status()

    def action_impact(self) -> None:
        settings = self.store.load()
        if self.default_box.value:
            settings = replace(settings, default=self.rule.name)
        self.app.push_screen(Impact(settings, self.rule.name))

    def action_import_steps(self) -> None:
        settings = self.store.load()

        def select(mode: str | None) -> None:
            if mode is None:
                return

            def append(target: str | None) -> None:
                if target is None:
                    return
                if mode == "copy":
                    self.copy_steps(settings, target, len(self.steps))
                else:
                    self.steps.append(Reference(target))
                    self.show_steps(len(self.steps) - 1)

            self.app.push_screen(ImportPicker(settings, self.rule.name, mode), append)

        self.app.push_screen(ImportMode(), select)

    def copy_steps(self, settings: Settings, target: str, index: int) -> None:
        rule = settings.rulesets.get(target)
        if rule is None:
            self.notify("引用目标已删除，请检查当前草稿。", severity="error")
            return

        def confirm(keep: bool | None) -> None:
            if keep is None:
                return
            self.steps[index : index + 1] = (
                rule.steps if keep else settings.expanded_steps(target)
            )
            self.show_steps(index)

        direct, indirect = settings.referrers(self.rule.name)
        self.app.push_screen(CopyDialog(rule, target in direct | indirect), confirm)

    def action_append_space(self) -> None:
        self.steps.append(CollapseWhitespace())
        self.show_steps(len(self.steps) - 1)

    def edit_replace(self, index: int, step: Replace) -> None:
        def accept(value: Replace | None) -> None:
            if value is not None:
                self.steps[index : index + 1] = [value]
                self.show_steps(index)

        self.app.push_screen(ReplaceDialog(step), accept)

    def action_add_replace(self) -> None:
        self.edit_replace(len(self.steps), Replace("", ""))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        step = self.steps[event.option_index]
        if isinstance(step, Replace):
            self.edit_replace(event.option_index, step)
        elif isinstance(step, Reference):
            self.copy_steps(self.store.load(), step.target, event.option_index)

    def action_move_step(self, offset: int) -> None:
        index = self.step_list.highlighted
        if index is not None and 0 <= index + offset < len(self.steps):
            self.steps.insert(index + offset, self.steps.pop(index))
            self.show_steps(index + offset)

    def action_remove_step(self) -> None:
        index = self.step_list.highlighted
        if index is not None:
            self.steps.pop(index)
            self.show_steps(index)

    def has_changes(self) -> bool:
        return (
            self.saved != self.current_rule()
            or self.default_box.value != self.is_default
        )

    def update_status(self) -> None:
        self.status.update("未保存" if self.has_changes() else "已保存")

    def on_input_changed(self) -> None:
        self.update_status()

    def on_checkbox_changed(self) -> None:
        self.update_status()

    def action_leave(self) -> None:
        if not self.has_changes():
            self.dismiss()
            return

        def resume(choice: str | None) -> None:
            if choice == "discard" or (choice == "save" and self.action_save()):
                self.dismiss()

        self.app.push_screen(LeaveDialog("规则集设置"), resume)
