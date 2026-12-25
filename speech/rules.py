import re
from dataclasses import dataclass


class PreprocessingError(ValueError):
    pass


EDGE_VOICE_NAME = re.compile(
    r"[a-z]{2,}-[A-Z]{2,}-.+Neural|Microsoft Server Speech Text to Speech Voice \(.+,.+\)"
)
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"


@dataclass(frozen=True)
class Replace:
    old: str
    new: str

    def apply(self, text: str) -> str:
        if not self.old:
            raise PreprocessingError("替换规则的查找内容不能为空。")
        return text.replace(self.old, self.new)


@dataclass(frozen=True)
class CollapseWhitespace:
    def apply(self, text: str) -> str:
        return " ".join(text.split())


@dataclass(frozen=True)
class Reference:
    target: str


Step = Replace | CollapseWhitespace | Reference


@dataclass(frozen=True)
class RuleSet:
    name: str
    steps: tuple[Step, ...] = ()
    voice: str | None = None
    rate: str | None = None
    strict: bool = False

    @property
    def references(self) -> set[str]:
        return {step.target for step in self.steps if isinstance(step, Reference)}


DEFAULT = RuleSet("通用")
DANMAKU = RuleSet(
    "弹幕",
    steps=(
        Replace("弹幕", "旦幕"),
        Replace("彈幕", "旦幕"),
        Replace("：", ""),
        Replace(":", ""),
        CollapseWhitespace(),
    ),
    rate="+20%",
)
