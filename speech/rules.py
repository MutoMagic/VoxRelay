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
class RuleSet:
    name: str
    steps: tuple[Replace | CollapseWhitespace, ...] = ()
    voice: str | None = None
    rate: str | None = None
    strict: bool = False

    def prepare(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        *,
        trace: list[str] | None = None,
    ) -> tuple[str, str, str]:
        for index, step in enumerate(self.steps, 1):
            try:
                text = step.apply(text)
            except PreprocessingError as exc:
                if self.strict:
                    raise PreprocessingError(
                        f"「{self.name}」第 {index} 步预处理失败，{exc}"
                    ) from exc
            if trace is not None:
                trace.append(text)
        return text, voice or self.voice or DEFAULT_VOICE, rate or self.rate or "+0%"


DEFAULT = RuleSet("默认")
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
