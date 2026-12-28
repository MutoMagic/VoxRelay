"""Keep Tk's normal Windows taskbar and minimize behavior with a custom title bar."""

import ctypes
import sys
import tkinter as tk

GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_MAXIMIZEBOX = 0x00010000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_NOSENDCHANGING = 0x0400


def hide_caption(root: tk.Tk) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(root.winfo_id())
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    # Disable resizing in the native frame. Tk's resizable(False, False) would
    # reapply a minimum size including the old caption on every restore.
    user32.SetWindowLongW(
        hwnd, GWL_STYLE, style & ~(WS_CAPTION | WS_THICKFRAME | WS_MAXIMIZEBOX)
    )
    flags = (
        SWP_FRAMECHANGED
        | SWP_NOSENDCHANGING
        | SWP_NOMOVE
        | SWP_NOZORDER
        | SWP_NOACTIVATE
    )
    user32.SetWindowPos(
        hwnd, 0, 0, 0, root.winfo_reqwidth(), root.winfo_reqheight(), flags
    )


def bind_drag(root: tk.Tk, title: tk.Label) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    offset = (0, 0)

    def start(event: tk.Event) -> None:
        nonlocal offset
        offset = (event.x_root - root.winfo_rootx(), event.y_root - root.winfo_rooty())

    def move(event: tk.Event) -> None:
        x, y = event.x_root - offset[0], event.y_root - offset[1]
        flags = SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        user32.SetWindowPos(user32.GetParent(root.winfo_id()), 0, x, y, 0, 0, flags)

    title.bind("<Button-1>", start)
    title.bind("<B1-Motion>", move)
