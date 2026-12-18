"""操作反馈（worker / deck 用户侧）：轻量提示音 + 桌面通知。

- 提示音：pw-play / paplay 播放 assets/feedback/{start,done,error}.wav（游戏模式也走 PipeWire）
- 桌面通知：notify-send（桌面模式 KDE 弹通知；游戏模式无通知守护进程时静默失败）
- 全部异步、静默失败，不影响识别链路
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def _run_bg(argv: list[str], timeout: float, env: Optional[dict[str, str]] = None) -> None:
    def _worker() -> None:
        try:
            subprocess.run(
                argv,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
            )
        except Exception:
            logger.debug("反馈命令失败：%s", argv[0], exc_info=True)

    threading.Thread(target=_worker, name="ori-deck-feedback", daemon=True).start()


def play_cue(name: str, plugin_dir: Optional[str] = None,
             env: Optional[dict[str, str]] = None) -> bool:
    """播放 start/done/error 提示音；返回是否已派发。"""
    base = Path(plugin_dir) if plugin_dir else Path(__file__).resolve().parent.parent
    wav = base / "assets" / "feedback" / f"{name}.wav"
    if not wav.is_file():
        return False
    env = env or os.environ
    for tool in ("pw-play", "paplay"):
        exe = shutil.which(tool, path=env.get("PATH"))
        if exe:
            _run_bg([exe, str(wav)], timeout=3.0, env=env)
            return True
    return False


def notify(title: str, body: str, env: Optional[dict[str, str]] = None) -> bool:
    """发桌面通知；无 notify-send 或无通知服务时静默跳过。"""
    env = env or os.environ
    exe = shutil.which("notify-send", path=env.get("PATH"))
    if not exe:
        return False
    _run_bg([exe, "-a", "ORI Deck", "-t", "2500", title, body[:200]], timeout=2.0, env=env)
    return True


def notify_tracked(
    title: str,
    body: str,
    *,
    timeout_ms: int = 8000,
    replaces_id: int = 0,
    critical: bool = False,
    env: Optional[dict[str, str]] = None,
) -> Optional[int]:
    """发通知并返回通知 ID（用于后续替换/更新）；失败返回 None。"""
    env = env or os.environ
    exe = shutil.which("notify-send", path=env.get("PATH"))
    if not exe:
        return None
    cmd = [exe, "-a", "ORI Deck", "-p", "-t", str(max(500, int(timeout_ms)))]
    if replaces_id:
        cmd += ["-r", str(int(replaces_id))]
    if critical:
        cmd += ["-u", "critical"]
    cmd += [title, body[:500]]
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        )
    except Exception:
        logger.debug("notify-send 失败", exc_info=True)
        return None
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.isdigit():
            return int(line)
    return None


def close_notification(nid: int, env: Optional[dict[str, str]] = None) -> None:
    """关闭指定通知（部分通知守护进程不支持 replace-id，需要显式关闭旧通知）。"""
    if not nid:
        return
    env = env or os.environ
    exe = shutil.which("gdbus", path=env.get("PATH"))
    if not exe:
        return
    try:
        subprocess.run(
            [
                exe, "call", "--session",
                "--dest", "org.freedesktop.Notifications",
                "--object-path", "/org/freedesktop/Notifications",
                "--method", "org.freedesktop.Notifications.CloseNotification",
                str(int(nid)),
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
    except Exception:
        logger.debug("关闭通知失败", exc_info=True)


__all__ = ["close_notification", "notify", "notify_tracked", "play_cue"]
