"""Decky 插件 worker：以 deck 用户运行，负责录音、云识别、LLM 修正、写剪贴板。

IPC（换行分隔 JSON）：
  stdin:  {"cmd":"start","session_id":1} / {"cmd":"stop","session_id":1}
          / {"cmd":"cancel","session_id":1} / {"cmd":"ping"} / {"cmd":"quit"}
  stdout: {"event":"state","session_id":1,"state":"connecting|listening|correcting"}
          {"event":"interim","session_id":1,"text":"..."}
          {"event":"done","session_id":1,"text":"...","raw_text":"...",
           "corrected":false,"clipboard_ok":true,"clipboard_backend":"klipper",
           "auto_stopped":false,"error":""}
          {"event":"error","session_id":1,"message":"..."}
          {"event":"canceled","session_id":1}
          {"event":"pong"}
  stderr: 日志（root 侧只记日志，不当协议解析）
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

_PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(_PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_DIR))

logger = logging.getLogger("ori_deck_worker")

PENDING_AUDIO_MAX_BLOCKS = 200  # 约 20 秒（100ms/块）


class WorkerSession:
    def __init__(self, worker: "Worker", session_id: int, config_path: Path,
                 plugin_dir: Path, fake: bool = False) -> None:
        self.worker = worker
        self.session_id = session_id
        self.config_path = config_path
        self.plugin_dir = plugin_dir
        self.fake = fake

        self._stop = threading.Event()
        self._cancel = threading.Event()
        self._auto_stopped = False
        self._lock = threading.Lock()
        self._finals: list[str] = []
        self._fatal_error = ""
        self._capture: Any = None
        self._engine: Any = None
        self._last_voice = time.monotonic()
        self._started_at = time.monotonic()
        self._fb_cfg: dict[str, Any] = {"sound": True, "notify": True}
        self._notify_id: int = 0
        self._cfg_loaded = False

    # ---- 反馈（提示音/通知） ----

    def _cue(self, name: str) -> None:
        if not bool(self._fb_cfg.get("sound", True)):
            return
        try:
            from worker.feedback import play_cue
            play_cue(name, str(self.plugin_dir))
        except Exception:
            logger.debug("提示音播放异常", exc_info=True)

    def _notify(self, title: str, body: str) -> None:
        self._notify_replace(title, body, timeout_ms=8000)

    def _notify_replace(self, title: str, body: str, *,
                        timeout_ms: int = 8000, critical: bool = False) -> None:
        """发通知并复用同一通知 ID，避免录音中/识别中/结果提示堆叠。"""
        if not bool(self._fb_cfg.get("notify", True)):
            return
        try:
            from worker.feedback import close_notification, notify_tracked
            if self._notify_id:
                close_notification(self._notify_id)
            nid = notify_tracked(
                title, body, timeout_ms=timeout_ms,
                replaces_id=0, critical=critical,
            )
            if nid:
                self._notify_id = nid
        except Exception:
            logger.debug("通知发送异常", exc_info=True)

    # ---- 外部控制（主线程调用） ----

    def request_stop(self) -> None:
        self._stop.set()

    def request_cancel(self) -> None:
        self._cancel.set()
        self._stop.set()

    # ---- 事件 ----

    def _emit(self, payload: dict[str, Any]) -> None:
        self.worker._emit({"session_id": self.session_id, **payload})
        if payload.get("event") == "error" and self._cfg_loaded:
            msg = str(payload.get("message", "") or "识别出错")
            self._cue("error")
            self._notify_replace("ORI Deck 出错", msg[:300], timeout_ms=12000)

    def _emit_state(self, state: str) -> None:
        self._emit({"event": "state", "state": state})

    # ---- 引擎回调（引擎 asyncio 线程调用） ----

    def _on_result(self, text: str, slice_type: int, index: int) -> None:
        if self._cancel.is_set():
            return
        with self._lock:
            finals = "".join(self._finals)
            if slice_type == 2:  # SLICE_FINAL
                if text:
                    self._finals.append(text)
                    self._last_voice = time.monotonic()
            elif slice_type in (0, 1):  # START / INTERMEDIATE
                if text:
                    self._last_voice = time.monotonic()
                    if self._stop.is_set():
                        return
                    display = text if text.startswith(finals) else finals + text
                    self._emit({"event": "interim", "text": display})

    def _on_error(self, code: Any, message: str) -> None:
        err = f"{message}（code={code}）" if message else f"识别引擎错误（code={code}）"
        logger.warning("引擎回调错误：%s", err)
        with self._lock:
            if not self._fatal_error:
                self._fatal_error = err
        if not self._stop.is_set():
            self._stop.set()

    def _on_state(self, state: str) -> None:
        logger.info("引擎状态：%s", state)

    # ---- 会话主流程（会话线程） ----

    def run(self) -> None:
        try:
            self._run_inner()
        except Exception as exc:
            logger.exception("会话异常")
            self._emit({"event": "error", "message": f"会话异常：{exc}"})
        finally:
            self._cleanup()
            self.worker._on_session_finished(self)

    def _run_inner(self) -> None:
        from worker.config_bridge import load_worker_config
        from worker.engines import FakeEngine, SLICE_FINAL, create_engine

        try:
            cfg = load_worker_config(self.config_path)
        except Exception as exc:
            self._emit({"event": "error", "message": f"读取配置失败：{exc}"})
            return
        if self.fake:
            cfg["clipboard"]["backend"] = "fake"
        self._fb_cfg = dict(cfg.get("feedback", {"sound": True, "notify": True}))
        self._cfg_loaded = True

        self._emit_state("connecting")
        self._notify_replace("ORI Deck", "正在连接识别服务…", timeout_ms=5000)
        try:
            if self.fake:
                text = os.environ.get("ORI_DECK_FAKE_TEXT", "测试文本 hello")
                self._engine = FakeEngine(
                    text, on_result=self._on_result, on_error=self._on_error,
                    on_state=self._on_state,
                )
            else:
                self._engine = create_engine(
                    cfg, on_result=self._on_result, on_error=self._on_error,
                    on_state=self._on_state,
                )
        except Exception as exc:
            self._emit({"event": "error", "message": str(exc)})
            return

        engine = self._engine
        rec_cfg = cfg.get("recording", {})
        auto_stop_s = float(rec_cfg.get("auto_stop_seconds", 10) or 0)
        max_session_s = float(rec_cfg.get("max_session_seconds", 60) or 0)
        hk_mode = str(cfg.get("hotkey", {}).get("mode", "hold") or "hold")
        threshold = float(rec_cfg.get("energy_threshold", 500) or 0)
        self._last_voice = time.monotonic()
        self._started_at = self._last_voice
        pending: list[Any] = []

        # 先进入录音并启动采集：云端握手较慢时把开头语音缓存到 pending，
        # 连接成功后再补发，避免用户按住后等几秒才真正开始录音。
        self._emit_state("listening")
        self._cue("start")
        self._notify_replace(
            "正在录音",
            "再按一次触发键结束" if hk_mode == "toggle" else "松开触发键结束",
            timeout_ms=max(30000, int(max_session_s * 1000) + 5000),
            critical=True,
        )

        if self.fake:
            try:
                engine.start()
                if self._cancel.is_set():
                    self._notify_replace("ORI Deck", "已取消", timeout_ms=1500)
                    self._emit({"event": "canceled"})
                    return
                self._run_fake_loop(max_session_s)
            except Exception as exc:
                logger.exception("录音/识别循环异常")
                with self._lock:
                    if not self._fatal_error:
                        self._fatal_error = f"录音/识别异常：{exc}"
            finally:
                self._stop_capture()
        else:
            def _capture_worker() -> None:
                try:
                    self._run_capture_loop(
                        engine, cfg, auto_stop_s, max_session_s, threshold, pending,
                    )
                except Exception as exc:
                    logger.exception("录音/识别循环异常")
                    with self._lock:
                        if not self._fatal_error:
                            self._fatal_error = f"录音/识别异常：{exc}"
                    self._stop.set()

            capture_thread = threading.Thread(
                target=_capture_worker, name="ori-deck-capture", daemon=True,
            )
            capture_thread.start()
            try:
                engine.start()
            except Exception as exc:
                logger.exception("引擎启动失败")
                self._stop.set()
                capture_thread.join(timeout=2.0)
                try:
                    engine.stop()
                except Exception:
                    pass
                if self._cancel.is_set():
                    self._notify_replace("ORI Deck", "已取消", timeout_ms=1500)
                    self._emit({"event": "canceled"})
                    return
                self._emit({"event": "error", "message": f"连接识别服务失败：{exc}"})
                return

            if self._cancel.is_set():
                self._stop.set()
                capture_thread.join(timeout=1.0)
                self._notify_replace("ORI Deck", "已取消", timeout_ms=1500)
                self._emit({"event": "canceled"})
                return

            if self._stop.is_set():
                # 用户在连接完成前已松手：把连接期间缓存的音频补发后再收尾
                capture_thread.join(timeout=1.5)
                if engine.is_connected() and pending:
                    for buffered in pending:
                        engine.send_audio(buffered)
                    pending.clear()
            else:
                capture_thread.join()

        if self._cancel.is_set():
            self._notify_replace("ORI Deck", "已取消", timeout_ms=1500)
            self._emit({"event": "canceled"})
            return

        self._emit_state("stopping")
        self._notify_replace("ORI Deck", "正在识别…", timeout_ms=10000)
        try:
            engine.stop()
        except Exception:
            logger.exception("关闭引擎异常")
        finally:
            self._engine = None

        with self._lock:
            raw_text = "".join(self._finals).strip()
            fatal_error = self._fatal_error
        if fatal_error and not raw_text:
            self._emit({"event": "error", "message": fatal_error})
            return

        final_text = raw_text
        corrected = False
        warning = ""
        llm_cfg = cfg.get("llm", {})
        if raw_text and bool(llm_cfg.get("enable", False)):
            self._emit_state("correcting")
            self._notify_replace("ORI Deck", "正在修正文本…", timeout_ms=10000)
            from worker.llm import correct_text
            final_text, corrected, llm_err = correct_text(raw_text, llm_cfg)
            if llm_err:
                warning = llm_err

        clipboard_ok = False
        clipboard_backend = ""
        error = warning
        if final_text:
            from worker.clipboard import set_clipboard
            result = set_clipboard(
                final_text,
                backend=str(cfg.get("clipboard", {}).get("backend", "auto") or "auto"),
                plugin_dir=str(self.plugin_dir),
            )
            clipboard_ok = result.ok
            clipboard_backend = result.backend
            if not result.ok:
                error = "剪贴板写入失败：" + (result.error or "未知原因")
        elif fatal_error:
            error = fatal_error

        if final_text and clipboard_ok:
            self._cue("done")
            self._notify_replace("识别完成", final_text[:500], timeout_ms=12000)
        elif error:
            self._cue("error")
            self._notify_replace("ORI Deck 出错", error[:300], timeout_ms=12000)
        else:
            self._cue("done")
            self._notify_replace("ORI Deck", "没有识别到内容", timeout_ms=6000)

        self._emit({
            "event": "done",
            "text": final_text,
            "raw_text": raw_text,
            "corrected": corrected,
            "clipboard_ok": clipboard_ok,
            "clipboard_backend": clipboard_backend,
            "auto_stopped": self._auto_stopped,
            "error": error,
        })

    # ---- 采集循环实现 ----

    def _run_fake_loop(self, max_session_s: float) -> None:
        while not self._stop.is_set():
            if max_session_s > 0 and time.monotonic() - self._started_at >= max_session_s:
                self._auto_stopped = True
                break
            self._stop.wait(0.05)

    def _run_capture_loop(self, engine: Any, cfg: dict[str, Any], auto_stop_s: float,
                          max_session_s: float, threshold: float,
                          pending: list[Any]) -> None:
        import numpy as np
        from worker.capture import AudioCapture

        capture = AudioCapture()
        capture.start()
        self._capture = capture
        try:
            for block in capture.blocks():
                if self._stop.is_set():
                    break
                samples = np.frombuffer(block, dtype="<i2")
                if samples.size == 0:
                    continue
                rms = float(np.sqrt(np.mean(np.square(samples.astype(np.float32)))))
                now = time.monotonic()
                if rms >= threshold:
                    with self._lock:
                        self._last_voice = now
                if auto_stop_s > 0 and now - self._last_voice >= auto_stop_s:
                    self._auto_stopped = True
                    logger.info("静音超过 %.1fs，自动结束录音", auto_stop_s)
                    break
                if max_session_s > 0 and now - self._started_at >= max_session_s:
                    self._auto_stopped = True
                    logger.info("录音达到 %.1fs 上限，自动结束", max_session_s)
                    break
                if engine.is_connected():
                    if pending:
                        for buffered in pending:
                            engine.send_audio(buffered)
                        pending.clear()
                    engine.send_audio(samples)
                elif len(pending) < PENDING_AUDIO_MAX_BLOCKS:
                    pending.append(samples)
        except Exception:
            err = ""
            try:
                err = capture.read_error()
            except Exception:
                pass
            raise RuntimeError(f"录音失败：{err}" if err else "录音失败") from None
        finally:
            self._stop_capture()

    def _stop_capture(self) -> None:
        capture = self._capture
        self._capture = None
        if capture is not None:
            try:
                capture.stop()
            except Exception:
                logger.exception("停止录音异常")

    def _cleanup(self) -> None:
        self._stop_capture()
        engine = self._engine
        self._engine = None
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass


class Worker:
    def __init__(self, config_path: Path, plugin_dir: Path, fake: bool = False) -> None:
        self.config_path = config_path
        self.plugin_dir = plugin_dir
        self.fake = fake
        self._write_lock = threading.Lock()
        self._lock = threading.RLock()
        self._session: Optional[WorkerSession] = None
        self._thread: Optional[threading.Thread] = None
        self._quit = False

    def _emit(self, payload: dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False)
        with self._write_lock:
            try:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
            except Exception:
                pass

    def _on_session_finished(self, session: WorkerSession) -> None:
        with self._lock:
            if self._session is session:
                self._session = None

    def _start(self, session_id: int) -> None:
        with self._lock:
            if self._session is not None:
                self._emit({"event": "error", "session_id": session_id,
                            "message": "上一段录音尚未结束"})
                return
            session = WorkerSession(
                self, session_id, self.config_path, self.plugin_dir, fake=self.fake,
            )
            self._session = session
            thread = threading.Thread(target=session.run, name="ori-deck-session", daemon=True)
            self._thread = thread
        thread.start()

    def _get_session(self) -> Optional[WorkerSession]:
        with self._lock:
            return self._session

    def _shutdown(self) -> None:
        session = self._get_session()
        if session is not None:
            session.request_cancel()
            thread = self._thread
            if thread is not None:
                thread.join(timeout=3.0)

    def serve(self) -> int:
        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("忽略非法命令：%s", line[:200])
                continue
            name = cmd.get("cmd")
            sid = int(cmd.get("session_id", 0) or 0)
            if name == "start":
                self._start(sid)
            elif name == "stop":
                session = self._get_session()
                if session is not None and session.session_id == sid:
                    session.request_stop()
            elif name == "cancel":
                session = self._get_session()
                if session is not None:
                    session.request_cancel()
            elif name == "ping":
                self._emit({"event": "pong"})
            elif name == "quit":
                self._quit = True
                break
            else:
                logger.warning("未知命令：%s", name)
        self._shutdown()
        return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="ORI Deck worker")
    ap.add_argument("--config", default=os.environ.get("ORI_DECK_CONFIG", ""))
    ap.add_argument("--plugin-dir", default=os.environ.get("ORI_DECK_PLUGIN_DIR", ""))
    ap.add_argument("--fake", action="store_true", help="测试模式：不录音不联网不写剪贴板")
    args = ap.parse_args(argv)
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config_path = Path(args.config) if args.config else Path.home() / ".config/ori-deck/config.json"
    plugin_dir = Path(args.plugin_dir) if args.plugin_dir else _PLUGIN_DIR
    worker = Worker(config_path, plugin_dir, fake=args.fake)
    return worker.serve()


if __name__ == "__main__":
    raise SystemExit(main())
