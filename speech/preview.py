import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from speech.config import Settings
from speech.rules import RuleSet
from speech.speech_synthesis import InvalidVoice, synthesize


@dataclass(frozen=True)
class Preview:
    lines: list[str]
    speech: tuple[str, str, str]

    def play(self) -> None:
        try:
            play_mp3(synthesize(*self.speech))
        except InvalidVoice as exc:
            raise ValueError("音色无效。") from exc


def play_mp3(audio: bytes) -> None:
    if sys.platform != "win32":
        try:
            subprocess.run(
                ["mpv", "--no-video", "--really-quiet", "-"],
                input=audio,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            raise RuntimeError("请检查 mpv 和音频输出设备。") from exc
    else:
        from ctypes import windll

        def send(command: str) -> None:
            error = windll.winmm.mciSendStringW(command, None, 0, None)
            if error:
                raise OSError(f"Windows 播放失败（MCI {error}）。")

        with TemporaryDirectory() as folder:
            path = Path(folder) / "preview.mp3"
            path.write_bytes(audio)
            alias = "vox" + uuid4().hex
            send(f'open "{path}" type mpegvideo alias {alias}')
            try:
                send(f"play {alias} wait")
            finally:
                send(f"close {alias}")


def preview(settings: Settings, rule: RuleSet, text: str) -> Preview:
    if not text.strip() or len(text) > 4096 or text.strip() == "$TTSTEXT":
        raise ValueError("请输入 1 至 4096 个字符的有效文本。")
    trace: list[tuple[str, str]] = []
    speech = settings.prepare(rule, text, trace=trace)
    final, voice, rate = speech
    if not final.strip() or final.strip() == "$TTSTEXT":
        raise ValueError("预处理后没有可播报的文本。")
    lines = [f"预览「{rule.name}」原文 · {text}"]
    lines.extend(f"{label} · {value}" for label, value in trace)
    lines.extend([f"最终文本 · {final}", f"音色与语速 · {voice} {rate}"])
    return Preview(lines, speech)
