"""ORI Deck — Decky Loader 插件后端（root）。

职责：热键监听（evdev）、Ctrl+V 注入（uinput）、配置读写、拉起 deck 用户 worker；
录音/识别/LLM/剪贴板都在 worker 里完成。前端通过 callable 与 ori_deck_state 事件交互。
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any, Optional

PLUGIN_DIR = Path(__file__).resolve().parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

try:  # Decky 运行时提供；本地开发/测试环境允许缺省
    import decky  # type: ignore
except Exception:  # pragma: no cover - 仅在非 Decky 环境命中
    decky = None  # type: ignore

from backend import config as deck_cfg
from backend.controller import Controller
from backend.linux_input import HotkeyListener, VirtualKeyboard
from backend.worker_manager import WorkerManager, resolve_user

logger = logging.getLogger("ori_deck")


def _log_info(msg: str, *args: object) -> None:
    if decky is not None:
        try:
            decky.logger.info(msg, *args)
            return
        except Exception:
            pass
    logger.info(msg, *args)


def _log_warn(msg: str, *args: object) -> None:
    if decky is not None:
        try:
            decky.logger.warning(msg, *args)
            return
        except Exception:
            pass
    logger.warning(msg, *args)


def _log_exc(msg: str) -> None:
    if decky is not None:
        try:
            decky.logger.exception(msg)
            return
        except Exception:
            pass
    logger.exception(msg)


class Plugin:
    def __init__(self) -> None:
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._cfg_path: Optional[Path] = None
        self._home: Optional[Path] = None
        self._plugin_dir: Path = PLUGIN_DIR
        self._uid: Optional[int] = None
        self._gid: Optional[int] = None

        self._wm: Optional[WorkerManager] = None
        self._controller: Optional[Controller] = None
        self._vk: Optional[VirtualKeyboard] = None
        self._listener: Optional[HotkeyListener] = None
        self._listener_error = ""
        self._hotkey_key = "F24"
        self._hotkey_mode = "hold"
        self._unloading = False

    # ---- 路径/用户 ----

    def _resolve_paths(self) -> None:
        env = os.environ
        if decky is not None:
            plugin_dir = getattr(decky, "DECKY_PLUGIN_DIR", "")
            user_home = getattr(decky, "DECKY_USER_HOME", "")
        else:
            plugin_dir = ""
            user_home = ""
        self._plugin_dir = Path(plugin_dir) if plugin_dir else PLUGIN_DIR
        home = Path(user_home) if user_home else deck_cfg.user_home(env)
        self._home = home
        self._cfg_path = deck_cfg.config_path(home)
        self._uid, self._gid = deck_cfg.resolve_deck_uid_gid(env)
        if os.name == "posix":
            try:
                st = home.stat()
                self._uid, self._gid = st.st_uid, st.st_gid
            except OSError:
                pass

    # ---- 状态广播 ----

    def _build_payload(self) -> dict[str, Any]:
        if self._controller is not None:
            payload = self._controller.snapshot()
        else:
            payload = {
                "state": "idle", "session_id": 0, "interim": "",
                "last_result": None, "last_error": "",
            }
        payload["hotkey"] = self._hotkey_key
        payload["mode"] = self._hotkey_mode
        payload["hotkey_error"] = self._listener_error
        payload["worker"] = self._wm.snapshot() if self._wm is not None else {}
        return payload

    def _publish_from_thread(self) -> None:
        payload = self._build_payload()
        self._emit_from_thread("ori_deck_state", payload)

    def _emit_from_thread(self, name: str, payload: Any) -> None:
        if decky is None or self.loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(decky.emit(name, payload), self.loop)
        except Exception:
            _log_exc("向 QAM 发送事件失败")

    def _controller_emit(self, snap: dict[str, Any]) -> None:
        # Controller 线程调用；补全其他字段后推送前端
        payload = dict(snap)
        payload["hotkey"] = self._hotkey_key
        payload["mode"] = self._hotkey_mode
        payload["hotkey_error"] = self._listener_error
        payload["worker"] = self._wm.snapshot() if self._wm is not None else {}
        self._emit_from_thread("ori_deck_state", payload)

    # ---- 注入 ----

    def _inject_ctrl_v(self) -> bool:
        try:
            if self._vk is None:
                self._vk = VirtualKeyboard()
            self._vk.press_ctrl_v()
            _log_info("已通过 uinput 发送 Ctrl+V")
            return True
        except Exception:
            _log_exc("uinput 注入 Ctrl+V 失败")
            return False

    # ---- 热键 ----

    def _apply_hotkey_cfg(self, cfg: dict[str, Any]) -> None:
        hk = cfg.get("hotkey", {})
        self._hotkey_key = str(hk.get("key", "F24") or "F24")
        self._hotkey_mode = str(hk.get("mode", "hold") or "hold")

    def _on_hotkey_down(self) -> None:
        _log_info("热键按下（%s）", self._hotkey_key)
        if self._controller is not None:
            self._controller.on_hotkey_down()

    def _on_hotkey_up(self) -> None:
        _log_info("热键松开（%s）", self._hotkey_key)
        if self._controller is not None:
            self._controller.on_hotkey_up()

    def _start_listener(self) -> None:
        self._listener_error = ""
        try:
            listener = HotkeyListener(
                self._hotkey_key, self._on_hotkey_down, self._on_hotkey_up,
            )
            listener.start()
            self._listener = listener
            _log_info("热键监听已启动：%s", self._hotkey_key)
        except Exception as exc:
            self._listener = None
            self._listener_error = f"热键监听启动失败：{exc}"
            _log_warn("%s", self._listener_error)

    def _stop_listener(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                _log_exc("停止热键监听异常")

    def _restart_listener(self) -> None:
        self._stop_listener()
        self._start_listener()
        self._publish_from_thread()

    # ---- worker 回调 ----

    def _on_worker_event(self, ev: dict[str, Any]) -> None:
        kind = ev.get("event")
        sid = ev.get("session_id", "")
        if kind == "state":
            _log_info("worker[%s] 状态：%s", sid, ev.get("state", ""))
        elif kind == "interim":
            _log_info("worker[%s] 中间结果 %d 字", sid, len(str(ev.get("text", "") or "")))
        elif kind == "error":
            _log_warn("worker[%s] 错误：%s", sid, ev.get("message", ""))
        elif kind == "canceled":
            _log_info("worker[%s] 已取消", sid)
        elif kind == "done":
            _log_info(
                "worker[%s] 完成：%d 字 corrected=%s clipboard_ok=%s backend=%s error=%s",
                sid, len(str(ev.get("text", "") or "")), ev.get("corrected"),
                ev.get("clipboard_ok"), ev.get("clipboard_backend", ""),
                ev.get("error", ""),
            )
        if self._controller is not None:
            self._controller.on_worker_event(ev)

    def _on_worker_status(self, _snap: dict[str, Any]) -> None:
        self._publish_from_thread()

    def _on_worker_exit(self, message: str) -> None:
        if self._controller is not None:
            self._controller.on_worker_exit(message)

    # ---- Decky 生命周期 ----

    async def _main(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._resolve_paths()
        assert self._cfg_path is not None
        try:
            if not self._cfg_path.exists():
                deck_cfg.save_config(
                    deck_cfg.load_config(self._cfg_path), self._cfg_path,
                    self._uid, self._gid,
                )
            cfg = deck_cfg.load_config(self._cfg_path)
        except Exception as exc:
            _log_exc("加载配置失败")
            cfg = deck_cfg.normalize_config({})
            _log_warn("使用默认配置：%s", exc)
        self._apply_hotkey_cfg(cfg)

        self._vk = VirtualKeyboard()
        self._wm = WorkerManager(
            plugin_dir=self._plugin_dir,
            config_path=self._cfg_path,
            user=resolve_user(home=self._home),
            on_event=self._on_worker_event,
            on_status=self._on_worker_status,
            on_exit=self._on_worker_exit,
        )
        self._controller = Controller(
            send=self._wm.send,
            inject=self._inject_ctrl_v,
            emit=self._controller_emit,
            mode_getter=lambda: self._hotkey_mode,
        )
        self._start_listener()
        self._wm.start()
        _log_info(
            "ORI Deck 已加载：hotkey=%s mode=%s worker_installed=%s",
            self._hotkey_key, self._hotkey_mode, self._wm.installed,
        )
        self._publish_from_thread()

    async def _unload(self) -> None:
        self._unloading = True
        self._stop_listener()
        if self._controller is not None:
            try:
                self._controller.cancel()
            except Exception:
                pass
        if self._wm is not None:
            try:
                self._wm.stop()
            except Exception:
                _log_exc("停止 worker 异常")
        if self._vk is not None:
            try:
                self._vk.close()
            except Exception:
                pass
        _log_info("ORI Deck 已卸载")

    async def _uninstall(self) -> None:
        await self._unload()

    # ---- QAM 可调用方法 ----

    async def get_config(self) -> dict[str, Any]:
        assert self._cfg_path is not None
        cfg = deck_cfg.load_config(self._cfg_path)
        return {
            "config": cfg,
            "engines": list(deck_cfg.ENGINES),
            "hotkey_choices": list(deck_cfg.HOTKEY_CHOICES),
            "clipboard_backends": [
                "auto", "klipper", "wl-copy", "xclip", "xsel", "none",
            ],
        }

    async def save_config(self, cfg: Any) -> dict[str, Any]:
        assert self._cfg_path is not None
        old_key = self._hotkey_key
        old_mode = self._hotkey_mode
        try:
            saved = deck_cfg.save_config(cfg, self._cfg_path, self._uid, self._gid)
        except Exception as exc:
            _log_exc("保存配置失败")
            return {"ok": False, "message": f"保存失败：{exc}"}
        self._apply_hotkey_cfg(saved)
        if self._hotkey_key != old_key or self._hotkey_mode != old_mode:
            await asyncio.to_thread(self._restart_listener)
        else:
            self._publish_from_thread()
        return {"ok": True, "config": saved}

    async def get_status(self) -> dict[str, Any]:
        return self._build_payload()

    async def setup_worker(self) -> dict[str, Any]:
        wm = self._wm
        if wm is None:
            return {"ok": False, "message": "插件尚未初始化"}
        ok, message = await asyncio.to_thread(wm.bootstrap)
        if ok:
            wm.start()
        self._publish_from_thread()
        return {"ok": ok, "message": message}

    async def restart_worker(self) -> dict[str, Any]:
        wm = self._wm
        if wm is None:
            return {"ok": False, "message": "插件尚未初始化"}
        await asyncio.to_thread(wm.stop)
        started = await asyncio.to_thread(wm.start)
        self._publish_from_thread()
        msg = wm.snapshot().get("message", "")
        return {"ok": started, "message": msg}


# Decky 通过 Plugin 实例加载；模块级实例同时也是本地调试入口
plugin = Plugin()
