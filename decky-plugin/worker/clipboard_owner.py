#!/usr/bin/env python3
"""用 GTK3（或 Tkinter 回退）写入 X11 剪贴板并保持所有权一段时间。

SteamOS 游戏模式没有 Klipper，也没有 wl-copy/xclip；系统自带的 /usr/bin/python3
带 PyGObject/Tkinter，可在 DISPLAY=:0 上设置剪贴板，供 uinput Ctrl+V 立即粘贴。
"""
from __future__ import annotations

import argparse
import os
import sys


def _serve_gtk(text: str, display: str, ttl: float) -> bool:
    if display:
        os.environ["DISPLAY"] = display
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    gdisplay = Gdk.Display.open(display) if display else Gdk.Display.get_default()
    if gdisplay is None:
        raise RuntimeError(f"无法打开 X11 显示：{display or 'default'}")
    clipboard = Gtk.Clipboard.get_for_display(gdisplay, Gdk.SELECTION_CLIPBOARD)
    clipboard.set_text(text, -1)
    try:
        clipboard.store()
    except Exception:
        pass
    print("READY", flush=True)
    GLib.timeout_add(int(max(1.0, ttl) * 1000), Gtk.main_quit)
    Gtk.main()
    return True


def _serve_tk(text: str, ttl: float) -> bool:
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    root.clipboard_clear()
    root.clipboard_append(text)
    root.update()
    print("READY", flush=True)
    root.after(int(max(1.0, ttl) * 1000), root.destroy)
    root.mainloop()
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--display", default="")
    parser.add_argument("--ttl", type=float, default=60.0)
    args = parser.parse_args()
    text = sys.stdin.read()
    if not text:
        print("empty text", file=sys.stderr)
        return 2
    if args.display:
        os.environ["DISPLAY"] = args.display
    errors = []
    # SteamOS 系统 python 自带 tkinter，X11 剪贴板最稳；GTK3 作为备选
    try:
        if _serve_tk(text, args.ttl):
            return 0
    except Exception as exc:
        errors.append(f"tk: {exc}")
    try:
        if _serve_gtk(text, args.display, args.ttl):
            return 0
    except Exception as exc:
        errors.append(f"gtk: {exc}")
    print("; ".join(errors), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
