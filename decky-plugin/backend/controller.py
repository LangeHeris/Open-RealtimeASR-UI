"""纯 Python 会话状态机：热键事件 + worker 事件 -> 注入 Ctrl+V + 前端状态快照。

不依赖 Qt/Decky/Linux，方便单测；实际设备 IO 由 main.py 注入。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional


class Controller:
    """按住/切换录音状态机。

    状态：idle -> connecting -> recording -> stopping -> correcting -> idle
    - 热键按下：idle 时发起 start（toggle 模式下活动态再次按下则请求 stop）
    - 热键松开：hold 模式下活动态请求 stop
    - worker 的 done 事件带文本时：若剪贴板写入成功则调 inject()，随后回 idle
    """

    def __init__(
        self,
        send: Callable[[dict[str, Any]], bool],
        inject: Callable[[], bool],
        emit: Callable[[dict[str, Any]], None],
        mode_getter: Callable[[], str],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._send = send
        self._inject = inject
        self._emit = emit
        self._mode_getter = mode_getter
        self._clock = clock
        self._lock = threading.RLock()

        self.state = "idle"
        self.session_id = 0
        self.started_at = 0.0
        self.interim = ""
        self.last_result: Optional[dict[str, Any]] = None
        self.last_error = ""

    # ---- 快照 ----

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self.state,
                "session_id": self.session_id,
                "interim": self.interim,
                "last_result": self.last_result,
                "last_error": self.last_error,
            }

    def _emit_locked(self) -> None:
        try:
            self._emit(self.snapshot())
        except Exception:
            pass

    # ---- 热键 ----

    def on_hotkey_down(self) -> None:
        with self._lock:
            mode = self._mode_getter()
            if mode == "toggle":
                if self.state == "idle":
                    self._start_locked()
                elif self.state in ("connecting", "recording"):
                    self._stop_locked()
                return
            if self.state == "idle":
                self._start_locked()

    def on_hotkey_up(self) -> None:
        with self._lock:
            if self._mode_getter() == "hold" and self.state in ("connecting", "recording"):
                self._stop_locked()

    def _start_locked(self) -> None:
        self.session_id += 1
        sid = self.session_id
        self.state = "connecting"
        self.interim = ""
        self.last_error = ""
        self.started_at = self._clock()
        if not self._send({"cmd": "start", "session_id": sid}):
            self.state = "idle"
            self.last_error = "worker 未运行或未安装依赖"
        self._emit_locked()

    def _stop_locked(self) -> None:
        self.state = "stopping"
        self._send({"cmd": "stop", "session_id": self.session_id})
        self._emit_locked()

    def cancel(self) -> None:
        with self._lock:
            if self.state not in ("idle", "stopping"):
                self._send({"cmd": "cancel", "session_id": self.session_id})
            self.state = "idle"
            self.interim = ""
            self._emit_locked()

    # ---- worker 事件 ----

    def on_worker_event(self, ev: dict[str, Any]) -> None:
        if not isinstance(ev, dict):
            return
        kind = ev.get("event")
        sid = ev.get("session_id")
        with self._lock:
            if sid is not None and sid != self.session_id:
                return
            if kind == "state":
                wstate = ev.get("state")
                if wstate == "connecting" and self.state == "connecting":
                    pass
                elif wstate == "listening" and self.state in ("connecting", "recording"):
                    self.state = "recording"
                elif wstate == "recognizing" and self.state == "recording":
                    pass
                elif wstate == "correcting" and self.state == "stopping":
                    self.state = "correcting"
                else:
                    return
                self._emit_locked()
            elif kind == "interim":
                if self.state in ("connecting", "recording"):
                    self.interim = str(ev.get("text", "") or "")
                    self._emit_locked()
            elif kind == "error":
                self.last_error = str(ev.get("message", "") or "worker 错误")
                if self.state not in ("idle", "correcting"):
                    self.state = "idle"
                self.interim = ""
                self._emit_locked()
            elif kind == "canceled":
                self.state = "idle"
                self.interim = ""
                self._emit_locked()
            elif kind == "done":
                self._handle_done_locked(ev)

    def _handle_done_locked(self, ev: dict[str, Any]) -> None:
        text = str(ev.get("text", "") or "").strip()
        clip_ok = bool(ev.get("clipboard_ok", False))
        worker_error = str(ev.get("error", "") or "")
        injected = False
        inject_error = ""
        if text and clip_ok:
            try:
                injected = bool(self._inject())
            except Exception as exc:
                injected = False
                inject_error = f"注入失败：{exc}"
        elif text and not clip_ok:
            worker_error = worker_error or "剪贴板写入失败"

        self.last_result = {
            "text": text,
            "raw_text": str(ev.get("raw_text", text) or ""),
            "corrected": bool(ev.get("corrected", False)),
            "clipboard_ok": clip_ok,
            "clipboard_backend": str(ev.get("clipboard_backend", "") or ""),
            "injected": injected,
            "auto_stopped": bool(ev.get("auto_stopped", False)),
            "at": self._clock(),
        }
        if worker_error:
            self.last_error = worker_error
        elif inject_error:
            self.last_error = inject_error
        else:
            self.last_error = ""
        self.state = "idle"
        self.interim = ""
        self._emit_locked()

    def on_worker_exit(self, message: str = "worker 已退出") -> None:
        with self._lock:
            if self.state != "idle":
                self.last_error = message
                self.state = "idle"
                self.interim = ""
                self._emit_locked()
            else:
                self.last_error = message
                self._emit_locked()


__all__ = ["Controller"]
