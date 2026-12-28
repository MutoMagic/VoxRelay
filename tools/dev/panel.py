"""The F12 window runs in its own process, without a listening network port."""

import math
import os
import subprocess
import sys
import tkinter as tk
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tkinter import messagebox, ttk

from tools.dev import Channel

BG = "#191919"
FG = "#f5f5f5"
MUTED = "#c1c1c1"
BLUE = "#56bafa"
RED = "#ff9185"
FONT = "Microsoft YaHei UI" if sys.platform == "win32" else "sans-serif"
PIN, PINNED = ("\ue840", "\ue842") if sys.platform == "win32" else ("置顶", "已置顶")

CONFIRM = {
    "clear_sources": "清空开发环境中的所有已登记来源？\n规则集和最近请求会保留。",
    "clear_rules": "清空自定义规则集并恢复内置规则集？\n默认规则集将恢复为「通用」，绑定自定义规则集的来源将改为跟随默认。",
    "reset": "将开发环境恢复到首次启动的状态？\n\n将停止连续生成，清空最近请求，并删除 .dev/config/settings.toml 中的来源、规则集和其他自定义设置。\n\n正式配置和其他文件不会受影响。",
}


def interval_ms(value: str) -> int:
    seconds = float(value)
    if not math.isfinite(seconds) or not 0.1 <= seconds <= 3600:
        raise ValueError
    return round(seconds * 1000)


class Panel:
    def __init__(self, root: tk.Tk, channel: Channel, directory: Path, limit: int):
        self.root = root
        self.channel = channel
        self.directory = directory
        self.limit = limit
        self.pending: str | None = None
        self.delay = tk.StringVar(root, "3")
        self.counts = [tk.StringVar(root, "0") for _ in range(3)]
        self.scale = root.winfo_fpixels("1i") / 96
        root.title("VoxRelay 开发工具")
        root.configure(bg=BG)
        if sys.platform != "win32":
            root.resizable(False, False)
        self.icon = tk.PhotoImage(width=32, height=32)
        for x, h in zip(range(2, 32, 6), (5, 10, 15, 9, 5)):
            self.icon.put(BLUE, to=(x, 16 - h, x + 4, 16 + h))
        root.iconphoto(True, self.icon)

        if sys.platform == "win32":
            self.title_bar()
        self.body = tk.Frame(root, bg=BG, padx=self.px(18), pady=self.px(14))
        self.body.pack(fill="both")
        self.styles()
        self.request_controls()
        self.separator()
        self.config_controls()
        self.separator()
        footer = self.row()
        self.symbol(footer, "\ue838")
        self.button(footer, "打开配置目录", self.open_directory).pack(side="left")
        self.button(
            footer, "重置开发数据…", lambda: self.confirm("reset"), fg=RED
        ).pack(side="right")
        self.delay.trace_add("write", self.change_delay)
        self.sync_counts()
        self.receive()

    def px(self, n: int) -> int:
        return round(n * self.scale)

    def title_bar(self) -> None:
        from tools.dev.window import bind_drag

        bar = tk.Frame(self.root, bg=BG, height=self.px(33))
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self.badge = self.icon.subsample(2)
        title = tk.Label(
            bar,
            text=self.root.title(),
            image=self.badge,
            compound="left",
            padx=self.px(8),
            font=(FONT, 10),
            bg=BG,
            fg=FG,
            anchor="w",
        )
        title.pack(side="left", fill="both", expand=True)
        bind_drag(self.root, title)

        def caption_button(
            glyph: str, action: Callable[[], None], size: int = 9
        ) -> tk.Button:
            slot = tk.Frame(bar, bg=BG, width=self.px(44))
            slot.pack(side="left", fill="y")
            slot.pack_propagate(False)
            btn = self.button(slot, glyph, action)
            btn.configure(font=("Segoe MDL2 Assets", size))
            btn.pack(fill="both", expand=True)
            return btn

        self.pin = caption_button(PIN, self.toggle_pin, 12)
        caption_button("\ue921", self.root.iconify)
        # Keep the disabled maximize position of the fixed-size window.
        maximize = caption_button("\ue922", lambda: None)
        maximize.configure(state="disabled", cursor="")
        maximize.unbind("<Enter>")
        close = caption_button("\ue8bb", self.root.destroy)
        close.bind("<Enter>", lambda _: close.configure(bg="#c42b1c"))
        tk.Frame(self.root, bg="#383838", height=1).pack(fill="x")

    def row(self, gap: int = 0) -> tk.Frame:
        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x", pady=(self.px(gap), 0))
        return row

    def separator(self) -> None:
        tk.Frame(self.body, bg="#555555", height=1).pack(fill="x", pady=self.px(15))

    def label(
        self, row: tk.Frame, text: str, *, bold: bool = False, muted: bool = False
    ) -> None:
        tk.Label(
            row,
            text=text,
            bg=BG,
            fg=MUTED if muted else FG,
            font=(FONT, 13 if bold else 11, "bold" if bold else "normal"),
        ).pack(side="left")

    def counter(self, row: tk.Frame, index: int) -> None:
        tk.Label(
            row, textvariable=self.counts[index], font=(FONT, 11), bg=BG, fg=MUTED
        ).pack(side="left", padx=self.px(8))

    def symbol(self, row: tk.Frame, glyph: str) -> None:
        if sys.platform == "win32":
            tk.Label(
                row, text=glyph, font=("Segoe MDL2 Assets", 13), bg=BG, fg=FG
            ).pack(side="left", padx=(0, self.px(6)))

    def styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        for name, bg, fg, edge, hover in (
            ("TButton", "#242424", FG, "#777777", "#393939"),
            ("Primary.TButton", BLUE, BG, BLUE, "#87cbff"),
        ):
            style.configure(
                name,
                font=(FONT, 11),
                padding=(self.px(12), self.px(5)),
                width=0,
                background=bg,
                foreground=fg,
                bordercolor=edge,
                lightcolor=bg,
                darkcolor=bg,
                relief="flat",
            )
            style.map(
                name,
                background=[
                    ("disabled", BG),
                    ("pressed", "#438abb"),
                    ("active", hover),
                ],
                foreground=[("disabled", "#777777")],
                bordercolor=[("disabled", "#444444"), ("focus", BLUE)],
            )
        style.configure(
            "TSpinbox",
            padding=3,
            foreground=FG,
            fieldbackground="#101010",
            background="#2c2c2c",
            arrowcolor=FG,
            insertcolor=FG,
            bordercolor="#747474",
            lightcolor=BG,
            darkcolor=BG,
        )
        style.map(
            "TSpinbox",
            bordercolor=[("focus", BLUE)],
            background=[("active", "#505050")],
        )

    def button(
        self, row: tk.Frame, text: str, action: Callable[[], None], *, fg: str = FG
    ) -> tk.Button:
        btn = tk.Button(
            row,
            text=text,
            command=action,
            font=(FONT, 11),
            relief="flat",
            bd=0,
            disabledforeground="#707070",
            cursor="hand2",
            padx=self.px(4),
            pady=self.px(2),
            bg=BG,
            fg=fg,
            activebackground="#454545",
            activeforeground=fg,
        )
        btn.bind("<Enter>", lambda _: btn.configure(bg="#353535"))
        btn.bind("<Leave>", lambda _: btn.configure(bg=BG))
        btn.bind("<Return>", lambda _: btn.invoke())
        return btn

    def request_controls(self) -> None:
        header = self.row()
        self.label(header, "最近请求", bold=True)
        self.counter(header, 0)
        self.clear = self.button(header, "清空", self.clear_requests)
        self.clear.pack(side="right")
        if sys.platform != "win32":
            self.pin = self.button(header, PIN, self.toggle_pin, fg=MUTED)
            self.pin.pack(side="right")
        buttons = self.row(14)
        for i, (label, command) in enumerate(
            [
                ("添加 1 条", "one"),
                ("添加 5 条", "five"),
                (f"填满 {self.limit} 条", "fill"),
            ]
        ):
            buttons.columnconfigure(
                i * 2, weight=1, uniform="amount", minsize=self.px(120)
            )
            if i:
                buttons.columnconfigure(i * 2 - 1, minsize=self.px(8))
            btn = ttk.Button(
                buttons,
                text=label,
                command=partial(self.send, command),
                cursor="hand2",
                style="Primary.TButton" if i == 0 else "TButton",
            )
            btn.grid(row=0, column=i * 2, sticky="ew", ipady=self.px(3))
            if command == "fill":
                self.fill = btn

        line = self.row(13)
        self.label(line, "连续生成")
        tk.Frame(line, width=self.px(11), bg=BG).pack(side="left")
        self.label(line, "每", muted=True)
        self.spin = ttk.Spinbox(
            line,
            from_=0.1,
            to=3600,
            increment=0.1,
            width=5,
            textvariable=self.delay,
            font=(FONT, 11),
        )
        self.spin.pack(side="left", padx=self.px(6))
        self.label(line, "秒添加 1 条", muted=True)
        self.switch = tk.Canvas(
            line,
            width=self.px(44),
            height=self.px(22),
            bg=BG,
            cursor="hand2",
            highlightthickness=1,
            highlightcolor=BLUE,
            highlightbackground=BG,
            takefocus=True,
        )
        self.switch.pack(side="right", padx=self.px(4))
        for event in ("<Button-1>", "<space>", "<Return>"):
            self.switch.bind(event, lambda _: self.toggle())
        self.draw_switch()

    def config_controls(self) -> None:
        self.label(self.row(), "示例配置", bold=True)
        for i, (label, glyph, command) in enumerate(
            [("已登记来源", "\ue71b", "sources"), ("规则集", "\uec7a", "rules")], 1
        ):
            row = self.row(12)
            self.symbol(row, glyph)
            self.label(row, label)
            self.counter(row, i)
            self.button(row, "清空", partial(self.confirm, "clear_" + command)).pack(
                side="right"
            )
            ttk.Button(
                row,
                text="添加示例",
                command=partial(self.send, command),
                cursor="hand2",
            ).pack(side="right", padx=self.px(18))

    def draw_switch(self) -> None:
        active = self.pending is not None
        track = BLUE if active else "#666666"
        switch = self.switch
        switch.delete("all")
        switch.create_line(
            self.px(11),
            self.px(11),
            self.px(33),
            self.px(11),
            fill=track,
            width=self.px(22),
            capstyle="round",
        )
        left = 25 if active else 3
        switch.create_oval(
            self.px(left),
            self.px(3),
            self.px(left + 16),
            self.px(19),
            fill=BG if active else FG,
            outline="",
        )

    def stop(self) -> None:
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending = None
            self.draw_switch()

    def toggle(self) -> None:
        if self.pending:
            self.stop()
            return
        try:
            delay = interval_ms(self.delay.get())
        except ValueError:
            self.spin.focus_set()
            messagebox.showwarning(
                "间隔无效", "请输入 0.1 到 3600 之间的秒数。", parent=self.root
            )
            return
        self.pending = self.root.after(delay, self.generate)
        self.draw_switch()

    def generate(self) -> None:
        self.pending = None
        self.send("one")
        self.toggle()

    def change_delay(self, *_: str) -> None:
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending = self.root.after(700, self.restart)

    def restart(self) -> None:
        self.stop()
        self.toggle()

    def clear_requests(self) -> None:
        self.stop()
        self.send("clear_requests")

    def confirm(self, command: str) -> None:
        if messagebox.askokcancel(
            "确认操作", CONFIRM[command], default="cancel", parent=self.root
        ):
            if command == "reset":
                self.stop()
            self.send(command)

    def toggle_pin(self) -> None:
        pinned = not self.root.attributes("-topmost")
        self.root.attributes("-topmost", pinned)
        self.pin.configure(text=PINNED if pinned else PIN, fg=BLUE if pinned else FG)

    def open_directory(self) -> None:
        try:
            self.directory.mkdir(exist_ok=True, parents=True)
            if sys.platform == "win32":
                os.startfile(self.directory)
            else:
                subprocess.Popen(
                    [
                        "open" if sys.platform == "darwin" else "xdg-open",
                        str(self.directory),
                    ]
                )
        except OSError as exc:
            messagebox.showerror("无法打开配置目录", str(exc), parent=self.root)

    def send(self, command: str) -> None:
        try:
            self.channel.send(command)
        except OSError:
            self.root.quit()

    def sync_counts(self) -> None:
        self.send("counts")
        self.root.after(600, self.sync_counts)

    def receive(self) -> None:
        try:
            while self.channel.poll():
                data = self.channel.recv()
                if data == "show":
                    self.root.deiconify()
                    self.root.lift()
                    self.root.focus_force()
                elif isinstance(data, str):
                    messagebox.showwarning("开发工具", data, parent=self.root)
                else:
                    requests, sources, rules = data
                    self.counts[0].set(f"{requests} / {self.limit}")
                    self.counts[1].set(str(sources))
                    self.counts[2].set(str(rules))
                    self.fill.configure(
                        state="disabled" if requests >= self.limit else "normal"
                    )
                    self.clear.configure(
                        state="normal" if requests or self.pending else "disabled"
                    )
        except (OSError, EOFError):
            self.root.quit()
            return
        self.root.after(80, self.receive)


def run_panel(channel: Channel, directory: Path, limit: int) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()
    try:
        root = tk.Tk()
        root.withdraw()
        Panel(root, channel, directory, limit)
        root.update_idletasks()
        x = max(0, root.winfo_screenwidth() - root.winfo_reqwidth() - 42)
        y = max(40, (root.winfo_screenheight() - root.winfo_reqheight()) // 2)
        root.geometry(f"+{x}+{y}")
        root.deiconify()
        if sys.platform == "win32":
            from tools.dev.window import hide_caption

            root.update_idletasks()
            hide_caption(root)
        root.mainloop()
    except tk.TclError as exc:
        channel.send(f"error:无法打开开发工具窗口，{exc}")
    finally:
        channel.close()
