import asyncio
from dataclasses import replace
from typing import ClassVar

import tomlkit
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal
from textual.screen import ModalScreen, Screen
from textual.widgets import Checkbox, Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from speech.config import ConfigStore, Settings
from speech.preview import Preview, preview
from speech.rules import CollapseWhitespace, Reference, Replace, RuleSet, Step


def rule_summaries(settings: Settings, query: str) -> dict[str, str]:
    return {
        name: f"{name} · {len(rule.steps)} 步 · {rule.rate or '跟随全局'}"
        + (" · 当前默认" if settings.default == name else "")
        for name, rule in settings.rulesets.items()
        if query.strip().casefold() in name.casefold()
    }


class RuleList(Screen[None]):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("ctrl+n", "new_rule", "新建"),
    ]

    def __init__(self, store: ConfigStore):
        super().__init__()
        self.store = store

    def compose(self) -> ComposeResult:
        yield Static(
            "规则集 · Tab 选取 · Enter 编辑 · Ctrl+N 按输入名称新建 · Esc 返回"
        )
        self.query_input = Input(placeholder="输入名称筛选或新建")
        self.options = OptionList()
        yield self.query_input
        yield self.options

    def on_screen_resume(self) -> None:
        self.settings = self.store.load()
        self.refresh_list()

    def on_input_changed(self) -> None:
        self.refresh_list()

    def refresh_list(self) -> None:
        rows = rule_summaries(self.settings, self.query_input.value)
        self.names = list(rows)
        self.options.set_options(Text(row) for row in rows.values())
        self.options.highlighted = 0 if rows else None

    def action_new_rule(self) -> None:
        name = self.query_input.value.strip()
        if not name or name in self.settings.rulesets:
            self.notify("请输入尚未使用的规则集名称。")
            self.query_input.focus()
            return
        self.app.push_screen(RuleEditor(self.store, RuleSet(name)))

    def on_input_submitted(self) -> None:
        self.options.action_select()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        rule = self.settings.rulesets[self.names[event.option_index]]
        self.app.push_screen(RuleEditor(self.store, rule))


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
        yield Static("常用音色 · ↑↓ 选择 · Enter 确认 · Esc 返回手动输入")
        yield OptionList(
            *(f"{label}，{name}）" for name, label in VOICES.items()), "跟随全局"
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
        yield Static("字面替换 · Enter 下一项 / 确认 · Esc 取消")
        self.old = Input(self.step.old)
        self.old.border_title = "查找"
        self.new = Input(self.step.new)
        self.new.border_title = "替换为（留空表示删除）"
        yield self.old
        yield self.new

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not self.old.value:
            self.old.focus()
            self.notify("查找内容不能为空。", severity="error")
        elif event.input is self.old:
            self.new.focus()
        else:
            self.dismiss(Replace(self.old.value, self.new.value))


def step_label(step: Step) -> str:
    if isinstance(step, Reference):
        return f"引用「{step.target}」"
    if isinstance(step, Replace):
        return f"字面替换 {step.old!r} → {step.new!r}"
    return "合并空白（例如 A   B → A B）"


class ImportMode(ModalScreen[str]):
    AUTO_FOCUS = "OptionList"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]

    def compose(self) -> ComposeResult:
        yield Static("从其他规则集导入 · Enter 确认 · Esc 返回")
        yield OptionList("引用 · 只跟随对方的文本预处理")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss("reference")


class ReferencePicker(ModalScreen[str]):
    AUTO_FOCUS = "OptionList"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]

    def __init__(self, settings: Settings, name: str):
        super().__init__()
        self.names = list(settings.rulesets)
        self.owner_name = name
        direct, indirect = settings.referrers(name)
        self.blocked = direct | indirect

    def option(self, name: str) -> Option:
        if name == self.owner_name:
            return Option(Text(name + " · 不能引用自身"), disabled=True)
        if name in self.blocked:
            return Option(Text(name + " · 会造成循环引用"), disabled=True)
        return Option(Text(name))

    def compose(self) -> ComposeResult:
        yield Static("选择引用目标 · ↑↓ 选择 · Enter 确认 · Esc 返回")
        yield OptionList(*(self.option(name) for name in self.names))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.names[event.option_index])


class Impact(ModalScreen[None]):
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
        yield Static("影响范围 · Esc 返回编辑")
        yield OptionList(*(Text(row) for row in self.rows))


class LeaveDialog(ModalScreen[str]):
    AUTO_FOCUS = "OptionList"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "app.pop_screen", "取消")]

    def compose(self) -> ComposeResult:
        yield Static("尚有修改未保存 · ↑↓ 选择 · Enter 确认")
        yield OptionList("取消", "放弃修改", "保存")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(("cancel", "discard", "save")[event.option_index])


class DraftPreview(ModalScreen[None]):
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "返回"),
        ("f10", "preview(True)", "试听"),
    ]

    def __init__(self, settings: Settings, rule: RuleSet, text: str):
        super().__init__()
        self.settings = settings
        self.rule = rule
        self.sample = Input(text, placeholder="输入待播报文本")

    def compose(self) -> ComposeResult:
        yield Static(
            f"草稿「{self.rule.name}」 · Enter 静音预览 · F10 试听 · Esc 返回编辑",
            markup=False,
        )
        yield self.sample
        self.output = RichLog(wrap=True, min_width=1)
        yield self.output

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


class RuleEditor(Screen[None]):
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
        ("f7", "voices", "音色"),
        ("f9", "preview", "草稿预览"),
        ("f8", "toggle_default", "默认"),
    ]
    DEFAULT_CSS = """
    RuleEditor Horizontal { height: 3; }
    RuleEditor Checkbox { width: auto; }
    RuleEditor Input { width: 1fr; }
    RuleEditor .heading { background: $boost; text-style: bold; }
    """

    def __init__(self, store: ConfigStore, rule: RuleSet):
        super().__init__()
        self.store = store
        self.rule = rule
        self.steps = list(rule.steps)
        self.sample = ""
        settings = store.load()
        self.saved = settings.rulesets.get(rule.name)
        self.is_default = settings.default == rule.name

    def compose(self) -> ComposeResult:
        yield Static(
            f"编辑「{self.rule.name}」 · Ctrl+S 保存 · Esc 返回 · Tab 切换",
            markup=False,
            classes="heading",
        )
        self.rate = Input(
            value=self.rule.rate or "", placeholder="如 +20%，留空跟随全局", id="rate"
        )
        self.rate.border_title = "语速"
        self.strict = Checkbox("严格模式", self.rule.strict)
        self.default_box = Checkbox(
            "F8 设为默认", self.is_default, disabled=self.is_default
        )
        with Horizontal():
            yield self.rate
            yield self.strict
            yield self.default_box
        self.voice = Input(
            value=self.rule.voice or "", placeholder="完整 Edge 音色名，留空跟随全局"
        )
        self.voice.border_title = "音色 · F7 常用音色"
        yield self.voice
        yield Static("F2 从其他规则集导入 · Ctrl+G 查看影响范围")
        yield Static("F5 字面替换 · F6 合并空白（A   B → A B） · F9 预览 / 试听")
        yield Static("步骤列表 · Enter 编辑替换 · Ctrl+↑↓ 移动 · Del 删除")
        self.step_list = OptionList(*(Text(step_label(step)) for step in self.steps))
        yield self.step_list
        self.status = Static("未保存" if self.saved is None else "", markup=False)
        yield self.status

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
        settings.rulesets[rule.name] = rule
        if self.default_box.value:
            settings = replace(settings, default=rule.name)
        try:
            self.store.save(settings)
        except (ValueError, TypeError, OSError, tomlkit.exceptions.TOMLKitError) as exc:
            self.status.update(f"保存失败，{exc}")
            return False
        self.saved = rule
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
        def select(mode: str | None) -> None:
            if mode == "reference":
                self.app.push_screen(
                    ReferencePicker(self.store.load(), self.rule.name), append
                )

        def append(target: str | None) -> None:
            if target is not None:
                self.steps.append(Reference(target))
                self.show_steps(len(self.steps) - 1)

        self.app.push_screen(ImportMode(), select)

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

    def action_move_step(self, offset: int) -> None:
        index = self.step_list.highlighted
        if (
            self.step_list.has_focus
            and index is not None
            and 0 <= index + offset < len(self.steps)
        ):
            self.steps.insert(index + offset, self.steps.pop(index))
            self.show_steps(index + offset)

    def action_remove_step(self) -> None:
        index = self.step_list.highlighted
        if self.step_list.has_focus and index is not None:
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

    def action_leave(self, quit_app: bool = False) -> None:
        finish = self.app.exit if quit_app else self.dismiss
        if not self.has_changes():
            finish()
            return

        def resume(choice: str | None) -> None:
            if choice == "discard" or (choice == "save" and self.action_save()):
                finish()

        self.app.push_screen(LeaveDialog(), resume)
