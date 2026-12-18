"""剪贴板写入（deck 用户 worker 侧）。

SteamOS 不预装 wl-clipboard / xclip；桌面模式用 Plasma 自带的 Klipper（qdbus6/qdbus），
游戏模式（gamescope）无 Klipper 进程，需要插件自带 `bin/wl-copy`（或 `bin/xclip`）才会命中。
"""
from __future__ import annotations

import glob
import os
import select
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


@dataclass
class ClipboardResult:
    ok: bool
    backend: str
    error: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "backend": self.backend, "error": self.error}


def _find_bin(name: str, plugin_dir: Optional[str], path: Optional[str]) -> Optional[str]:
    if plugin_dir:
        local = Path(plugin_dir) / "bin" / name
        if local.is_file() and os.access(local, os.X_OK):
            return str(local)
    return shutil.which(name, path=path)


def discover_wayland_display(env: dict[str, str]) -> Optional[str]:
    if env.get("WAYLAND_DISPLAY"):
        return env["WAYLAND_DISPLAY"]
    runtime = env.get("XDG_RUNTIME_DIR")
    if not runtime or not Path(runtime).is_dir():
        return None
    names = []
    for pattern in ("wayland-*", "gamescope-*"):
        for entry in glob.glob(str(Path(runtime) / pattern)):
            names.append(Path(entry).name)
    # 优先 gamescope（游戏模式），否则字典序
    names.sort(key=lambda n: (not n.startswith("gamescope"), n))
    return names[0] if names else None


def discover_x11_display(env: dict[str, str]) -> Optional[str]:
    if env.get("DISPLAY"):
        return env["DISPLAY"]
    for sock in sorted(glob.glob("/tmp/.X11-unix/X*")):
        suffix = Path(sock).name[1:]
        if suffix.isdigit():
            return f":{suffix}"
    return None


def _run(cmd: list[str], *, input_text: Optional[str], env: dict[str, str],
         timeout: float) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd,
            input=input_text,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if proc.returncode == 0:
            return True, ""
        return False, (proc.stderr or "").strip()[:300]
    except subprocess.TimeoutExpired:
        return False, "命令超时"
    except Exception as exc:
        return False, str(exc)


_gtk_owner_proc: Optional[subprocess.Popen] = None
_gtk_owner_lock = threading.Lock()


def _run_gtk_clipboard(
    text: str, env: dict[str, str], plugin_dir: Optional[str] = None, timeout: float = 3.0,
) -> tuple[bool, str]:
    """用系统 Python + GTK 设置 X11 剪贴板，并让持有进程后台保活一段时间。"""
    global _gtk_owner_proc
    owner = (Path(plugin_dir) / "worker" / "clipboard_owner.py"
             if plugin_dir else Path(__file__).resolve().parent / "clipboard_owner.py")
    if not owner.is_file():
        return False, "找不到 clipboard_owner.py"
    py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else shutil.which(
        "python3", path=env.get("PATH"))
    if not py:
        return False, "未找到系统 python3"
    display = env.get("DISPLAY") or discover_x11_display(env)
    if not display:
        return False, "无 X11 DISPLAY"
    xenv = dict(env)
    xenv["DISPLAY"] = display
    cmd = [py, str(owner), "--display", display, "--ttl", "60"]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=xenv,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    except Exception as exc:
        return False, str(exc)
    try:
        assert proc.stdin is not None
        proc.stdin.write(text)
        proc.stdin.close()
    except Exception as exc:
        try:
            proc.kill()
        except Exception:
            pass
        return False, str(exc)
    ready = False
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            r, _, _ = select.select([proc.stdout], [], [], 0.1)
            if not r:
                continue
            line = proc.stdout.readline() if proc.stdout is not None else ""
            if line.strip() == "READY":
                ready = True
                break
            if not line:
                break
    except Exception:
        ready = False
    if not ready:
        err = ""
        try:
            err = (proc.stderr.read() if proc.stderr is not None else "").strip()[:300]
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
        return False, err or "GTK 剪贴板未就绪"
    with _gtk_owner_lock:
        old = _gtk_owner_proc
        _gtk_owner_proc = proc
    if old is not None and old.poll() is None:
        try:
            old.terminate()
        except Exception:
            pass
    threading.Thread(target=proc.wait, name="ori-deck-clipboard-owner", daemon=True).start()
    return True, ""


def set_clipboard(
    text: str,
    backend: str = "auto",
    *,
    env: Optional[dict[str, str]] = None,
    plugin_dir: Optional[str] = None,
    runner: Callable[..., tuple[bool, str]] = _run,
    gtk_runner: Callable[..., tuple[bool, str]] = _run_gtk_clipboard,
) -> ClipboardResult:
    """把文本写入剪贴板。backend=auto 依次尝试 Klipper / wl-copy / gtk / xclip / xsel。"""
    env = dict(os.environ if env is None else env)
    if not text:
        return ClipboardResult(False, backend, "empty text")
    if backend == "fake":
        return ClipboardResult(True, "fake")
    if backend == "none":
        return ClipboardResult(False, "none", "clipboard.backend=none")

    order = ["klipper", "wl-copy", "gtk", "xclip", "xsel"] if backend == "auto" else [backend]
    errors: list[str] = []
    path = env.get("PATH", "")
    for name in order:
        if name == "klipper":
            qdbus = _find_bin("qdbus6", plugin_dir, path) or _find_bin("qdbus", plugin_dir, path)
            if not qdbus:
                errors.append("klipper: 无 qdbus6/qdbus")
                continue
            if not env.get("DBUS_SESSION_BUS_ADDRESS"):
                errors.append("klipper: 无 DBUS_SESSION_BUS_ADDRESS")
                continue
            cmd = [qdbus, "org.kde.klipper", "/klipper", "setClipboardContents", text]
            ok, err = runner(cmd, input_text=None, env=env, timeout=3.0)
            if ok:
                return ClipboardResult(True, "klipper")
            errors.append(f"klipper: {err or '调用失败'}")
        elif name == "wl-copy":
            exe = _find_bin("wl-copy", plugin_dir, path)
            if not exe:
                errors.append("wl-copy: 未找到（可把静态二进制放到插件 bin/）")
                continue
            wenv = dict(env)
            display = discover_wayland_display(wenv)
            if display:
                wenv["WAYLAND_DISPLAY"] = display
            ok, err = runner([exe], input_text=text, env=wenv, timeout=3.0)
            if ok:
                return ClipboardResult(True, "wl-copy")
            errors.append(f"wl-copy: {err or '调用失败'}")
        elif name == "gtk":
            xenv = dict(env)
            display = discover_x11_display(xenv)
            if display:
                xenv["DISPLAY"] = display
            ok, err = gtk_runner(text, xenv, plugin_dir, timeout=3.0)
            if ok:
                return ClipboardResult(True, "gtk")
            errors.append(f"gtk: {err or '调用失败'}")
        elif name == "xclip":
            exe = _find_bin("xclip", plugin_dir, path)
            if not exe:
                errors.append("xclip: 未找到")
                continue
            xenv = dict(env)
            display = discover_x11_display(xenv)
            if display:
                xenv["DISPLAY"] = display
            ok, err = runner(
                [exe, "-selection", "clipboard", "-loops", "1"],
                input_text=text, env=xenv, timeout=3.0,
            )
            if ok:
                return ClipboardResult(True, "xclip")
            errors.append(f"xclip: {err or '调用失败'}")
        elif name == "xsel":
            exe = _find_bin("xsel", plugin_dir, path)
            if not exe:
                errors.append("xsel: 未找到")
                continue
            xenv = dict(env)
            display = discover_x11_display(xenv)
            if display:
                xenv["DISPLAY"] = display
            ok, err = runner([exe, "--clipboard", "--input"], input_text=text, env=xenv, timeout=3.0)
            if ok:
                return ClipboardResult(True, "xsel")
            errors.append(f"xsel: {err or '调用失败'}")
        else:
            errors.append(f"未知剪贴板后端：{name}")
    return ClipboardResult(False, backend, "；".join(errors))


__all__ = [
    "ClipboardResult", "discover_wayland_display", "discover_x11_display",
    "set_clipboard",
]
