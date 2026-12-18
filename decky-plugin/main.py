"""ORI Deck — Decky Loader 插件后端（root）。

职责：热键监听（evdev）、Ctrl+V 注入（uinput）、配置读写、拉起 deck 用户 worker；
录音/识别/LLM/剪贴板都在 worker 里完成。前端通过 callable 与 ori_deck_state 事件交互。
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

PLUGIN_DIR = Path(__file__).resolve().parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

try:  # Decky 运行时提供；本地开发/测试环境允许缺省
    import decky  # type: ignore
except Exception:  # pragma: no cover - 仅在非 Decky 环境命中
    decky = None  # type: ignore

from backend import config as deck_cfg
from backend.controller import Controller
from backend.linux_input import (
    DeckButtonListener,
    HotkeyListener,
    VirtualKeyboard,
    create_hotkey_listener,
)
from backend.worker_manager import WorkerManager, resolve_user

logger = logging.getLogger("ori_deck")

# 桌面模式下只有 Plasma 桌面背景会把 Ctrl+V 当成“粘贴文本为文件”。
# 不要包含 dolphin：资源管理器地址栏是文本输入框，需要正常自动粘贴。
_DESKTOP_APP_HINTS = (
    "plasmashell", "kdesktop",
)


def _desktop_session_active() -> bool:
    """桌面模式会运行 plasmashell / kwin_wayland；游戏模式没有。"""
    for name in ("plasmashell", "kwin_wayland"):
        try:
            proc = subprocess.run(
                ["pgrep", "-x", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
            )
        except Exception:
            continue
        if proc.returncode == 0:
            return True
    return False


def _foreground_app_id() -> str:
    """从 SteamOS foreground_booster 日志读取当前焦点 appid；失败返回空串。"""
    try:
        proc = subprocess.run(
            [
                "journalctl", "-b", "-t", "foreground_booster",
                "--no-pager", "-o", "cat", "-n", "300",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        )
    except Exception:
        return ""
    appid = ""
    for line in (proc.stdout or "").splitlines():
        m = re.search(
            r'(?:New window focused|Previous unmanaged app focused): appid = "([^"]*)"',
            line,
        )
        if m:
            appid = m.group(1).strip()
    return appid


def _is_non_input_focus(appid: str) -> bool:
    aid = str(appid or "").lower()
    return bool(aid) and any(hint in aid for hint in _DESKTOP_APP_HINTS)


_IMPORT_CANDIDATES = (
    (".config", "ori-deck", "import.yaml"),
    (".config", "ori-deck", "import.yml"),
    (".config", "ori-deck", "import.json"),
    ("Downloads", "config.yaml"),
    ("Downloads", "config.yml"),
    ("Downloads", "ori-deck-import.yaml"),
    ("Desktop", "config.yaml"),
    (".asr_voice", "config.yaml"),
    ("config.yaml",),
)
_IMPORT_SECTIONS = ("aliyun", "tencent", "volcengine", "xfyun", "llm")


def _load_config_document(path: Path) -> dict[str, Any]:
    """读取主程序 config.yaml 或 JSON 配置；Decky 内置 Python 无 PyYAML 时回退系统 python3。"""
    text = path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    try:
        proc = subprocess.run(
            [
                "/usr/bin/python3", "-c",
                "import json,sys,yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1], encoding='utf-8')) or {}, ensure_ascii=False))",
                str(path),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5.0,
        )
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _coerce_imported_value(default: Any, current: Any, value: Any) -> Any:
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "yes", "on", "1"):
                return True
            if low in ("false", "no", "off", "0"):
                return False
        return current
    if isinstance(default, (int, float)) and not isinstance(default, bool):
        if isinstance(value, bool):
            return current
        try:
            return type(default)(value)
        except (TypeError, ValueError):
            return current
    if isinstance(default, str):
        if not isinstance(value, str):
            return current
        # 主配置里没填的密钥不覆盖插件里已填的值
        if not value.strip() and str(current or "").strip():
            return current
        return value
    return current


def merge_main_config(current: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """把主程序 config.yaml 的引擎密钥/模型/LLM 合并进插件配置，保留触发键/录音设置。"""
    cfg = deck_cfg.normalize_config(current)
    engine = str(source.get("engine", "") or "").strip().lower()
    if engine in deck_cfg.ENGINES:
        cfg["engine"] = engine
    for section in _IMPORT_SECTIONS:
        src_sec = source.get(section)
        if not isinstance(src_sec, dict):
            continue
        defaults = deck_cfg.DEFAULTS.get(section, {})
        cur_sec = cfg.setdefault(section, {})
        for key, default_val in defaults.items():
            if key not in src_sec:
                continue
            cur_sec[key] = _coerce_imported_value(default_val, cur_sec.get(key), src_sec[key])
    if cfg["xfyun"].get("edition") not in ("llm", "std"):
        cfg["xfyun"]["edition"] = deck_cfg.DEFAULTS["xfyun"]["edition"]
    return deck_cfg.normalize_config(cfg)


def find_import_config(home: Path) -> Path | None:
    for parts in _IMPORT_CANDIDATES:
        path = home.joinpath(*parts)
        if path.is_file():
            return path
    return None


_WEB_PORT_START = 8765
_WEB_TOKEN_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_WEB_CLIPBOARD_BACKENDS = ["auto", "klipper", "wl-copy", "gtk", "xclip", "xsel", "none"]


def _detect_lan_ip() -> str:
    """探测本机局域网 IPv4；离线或失败时返回 127.0.0.1。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


class _WebConfigHandler(BaseHTTPRequestHandler):
    """局域网配置服务：GET / 页面，GET/POST /api/config 读写插件配置（访问码保护）。"""

    server_version = "ORIDeckConfig/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def _plugin(self) -> Optional["Plugin"]:
        return getattr(self.server, "plugin", None)

    def _token_ok(self) -> bool:
        plugin = self._plugin()
        if plugin is None:
            return False
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        token = (qs.get("token") or [""])[0]
        if not token:
            token = self.headers.get("X-ORI-Token", "")
        expected = str(getattr(plugin, "_web_token", "") or "")
        return bool(expected) and hmac.compare_digest(str(token), expected)

    def _send_bytes(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, body, "application/json; charset=utf-8")

    def _serve_index(self) -> None:
        plugin = self._plugin()
        html = ""
        if plugin is not None:
            try:
                html = plugin._web_page_html()
            except Exception:
                html = ""
        if not html:
            html = (
                "<!doctype html><meta charset='utf-8'><title>ORI Deck</title>"
                "<body style='font-family:sans-serif;padding:24px'>"
                "<h1>ORI Deck</h1><p>配置页面资源缺失，请重新安装插件。</p></body>"
            )
        self._send_bytes(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._serve_index()
            return
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        if path == "/api/config":
            if not self._token_ok():
                self._send_json(401, {"ok": False, "message": "访问码无效"})
                return
            plugin = self._plugin()
            if plugin is None:
                self._send_json(500, {"ok": False, "message": "插件未初始化"})
                return
            try:
                cfg = plugin._load_current_config()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "config": cfg,
                        "engines": list(deck_cfg.ENGINES),
                        "clipboard_backends": list(_WEB_CLIPBOARD_BACKENDS),
                    },
                )
            except Exception as exc:
                _log_warn("读取配置网页配置失败：%s", exc)
                self._send_json(500, {"ok": False, "message": f"读取配置失败：{exc}"})
            return
        self._send_json(404, {"ok": False, "message": "未找到"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path != "/api/config":
            self._send_json(404, {"ok": False, "message": "未找到"})
            return
        if not self._token_ok():
            self._send_json(401, {"ok": False, "message": "访问码无效"})
            return
        plugin = self._plugin()
        if plugin is None:
            self._send_json(500, {"ok": False, "message": "插件未初始化"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            self._send_json(400, {"ok": False, "message": "请求内容为空或过大"})
            return
        try:
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("配置必须是 JSON 对象")
        except Exception as exc:
            self._send_json(400, {"ok": False, "message": f"无法解析配置：{exc}"})
            return
        try:
            saved = plugin._apply_web_config(data)
        except Exception as exc:
            _log_warn("保存配置网页配置失败：%s", exc)
            self._send_json(500, {"ok": False, "message": f"保存失败：{exc}"})
            return
        self._send_json(200, {"ok": True, "config": saved, "message": "已保存，下一次录音生效"})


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
        self._listener: Optional[HotkeyListener | DeckButtonListener] = None
        self._listener_error = ""
        self._hotkey_key = deck_cfg.DEFAULT_HOTKEY
        self._hotkey_mode = "hold"
        self._unloading = False
        self._web_server: Optional[ThreadingHTTPServer] = None
        self._web_thread: Optional[threading.Thread] = None
        self._web_port = 0
        self._web_token = ""
        self._lan_ip = ""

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
        if _desktop_session_active():
            appid = _foreground_app_id()
            if _is_non_input_focus(appid):
                _log_info(
                    "当前焦点为桌面背景（%s），跳过自动粘贴；文本已复制到剪贴板",
                    appid,
                )
                return False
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
        self._hotkey_key = str(hk.get("key", deck_cfg.DEFAULT_HOTKEY) or deck_cfg.DEFAULT_HOTKEY)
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
            listener = create_hotkey_listener(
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

    # ---- 局域网配置服务 ----

    def _web_page_html(self) -> str:
        path = self._plugin_dir / "assets" / "web_config.html"
        return path.read_text(encoding="utf-8")

    def _load_current_config(self) -> dict[str, Any]:
        assert self._cfg_path is not None
        return deck_cfg.load_config(self._cfg_path)

    def _apply_web_config(self, data: dict[str, Any]) -> dict[str, Any]:
        assert self._cfg_path is not None
        old_key, old_mode = self._hotkey_key, self._hotkey_mode
        saved = deck_cfg.save_config(data, self._cfg_path, self._uid, self._gid)
        self._apply_hotkey_cfg(saved)
        if self._hotkey_key != old_key or self._hotkey_mode != old_mode:
            self._restart_listener()
        else:
            self._publish_from_thread()
        return saved

    def _start_web_config_server(
        self,
        port_start: int = _WEB_PORT_START,
        bind_host: Optional[str] = None,
    ) -> None:
        if self._web_server is not None:
            return
        self._web_token = "".join(secrets.choice(_WEB_TOKEN_ALPHABET) for _ in range(6))
        # 默认只绑定检测到的局域网 IP，不监听 0.0.0.0，减少在其它网卡/接口上的暴露面
        host = bind_host or _detect_lan_ip()
        self._lan_ip = host
        ports = [0] if port_start == 0 else list(range(port_start, port_start + 10))
        for port in ports:
            try:
                server = ThreadingHTTPServer((host, port), _WebConfigHandler)
            except OSError:
                continue
            server.daemon_threads = True
            server.plugin = self  # type: ignore[attr-defined]
            thread = threading.Thread(
                target=server.serve_forever,
                name="ori-deck-web-config",
                daemon=True,
            )
            thread.start()
            self._web_server = server
            self._web_thread = thread
            self._web_port = int(server.server_address[1])
            _log_info(
                "局域网配置服务已启动：http://%s:%s/ 访问码=%s（仅监听该地址）",
                self._lan_ip, self._web_port, self._web_token,
            )
            return
        _log_warn("局域网配置服务启动失败：无法监听 %s:%s 起的端口", host, port_start)

    def _stop_web_config_server(self) -> None:
        server = self._web_server
        self._web_server = None
        self._web_thread = None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                _log_exc("停止局域网配置服务异常")

    def _web_info(self) -> dict[str, Any]:
        running = self._web_server is not None
        url = f"http://{self._lan_ip}:{self._web_port}/" if running else ""
        return {
            "running": running,
            "url": url,
            "token": self._web_token if running else "",
            "lan_ip": self._lan_ip,
            "port": self._web_port,
        }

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
        # 局域网配置服务默认不启动：必须在 QAM 里由用户确认后才开启
        self._start_listener()
        self._wm.start()
        _log_info(
            "ORI Deck 已加载：hotkey=%s mode=%s worker_installed=%s",
            self._hotkey_key, self._hotkey_mode, self._wm.installed,
        )
        self._publish_from_thread()

    async def _unload(self) -> None:
        self._unloading = True
        await asyncio.to_thread(self._stop_web_config_server)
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
                "auto", "klipper", "wl-copy", "gtk", "xclip", "xsel", "none",
            ],
            "web": self._web_info(),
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

    async def import_main_config(self) -> dict[str, Any]:
        if self._home is None or self._cfg_path is None:
            return {"ok": False, "message": "插件尚未初始化"}
        path = find_import_config(self._home)
        if path is None:
            return {
                "ok": False,
                "message": (
                    "未找到导入文件：把主程序的 config.yaml 复制到 Deck 的「下载」文件夹，"
                    "或放到 ~/.config/ori-deck/import.yaml 后再点导入"
                ),
            }
        try:
            source = await asyncio.to_thread(_load_config_document, path)
        except Exception as exc:
            _log_exc("读取导入配置失败")
            return {"ok": False, "message": f"读取配置失败：{exc}"}
        if not source:
            return {"ok": False, "message": f"无法解析配置文件：{path.name}"}
        try:
            current = deck_cfg.load_config(self._cfg_path)
            merged = merge_main_config(current, source)
            saved = deck_cfg.save_config(merged, self._cfg_path, self._uid, self._gid)
        except Exception as exc:
            _log_exc("导入配置失败")
            return {"ok": False, "message": f"导入失败：{exc}"}
        self._apply_hotkey_cfg(saved)
        self._publish_from_thread()
        engine = str(saved.get("engine", ""))
        return {
            "ok": True,
            "message": f"已导入 {path.name}（当前引擎：{engine}），下一次录音生效",
            "config": saved,
            "source": str(path),
        }

    async def get_web_config_info(self) -> dict[str, Any]:
        return self._web_info()

    async def start_web_config(self) -> dict[str, Any]:
        if self._web_server is None:
            await asyncio.to_thread(self._start_web_config_server)
        info = self._web_info()
        info["ok"] = bool(info.get("running"))
        info["message"] = (
            "局域网配置服务已启动" if info.get("running")
            else "启动失败：端口被占用或无法监听局域网地址"
        )
        return info

    async def stop_web_config(self) -> dict[str, Any]:
        await asyncio.to_thread(self._stop_web_config_server)
        info = self._web_info()
        info["ok"] = True
        info["message"] = "局域网配置服务已停止"
        return info

    async def refresh_web_config(self) -> dict[str, Any]:
        if self._web_server is not None:
            current_ip = await asyncio.to_thread(_detect_lan_ip)
            if current_ip != self._lan_ip:
                # Wi-Fi 切换后 IP 变化：重启监听并轮换访问码，QAM 会显示新地址和访问码
                await asyncio.to_thread(self._stop_web_config_server)
                await asyncio.to_thread(self._start_web_config_server)
        return self._web_info()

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
