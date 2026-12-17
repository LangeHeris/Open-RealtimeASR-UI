"""worker 进程管理（root 插件后端侧）：

- worker 以 deck 用户身份运行（音频/剪贴板都在用户会话里）
- 独立 venv 位于 ~/.local/share/ori-deck/worker-venv，首次由 QAM「安装依赖」创建
- IPC：stdin 传 JSON 命令，stdout 读 JSON 事件，stderr 进日志
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


def resolve_user(env: dict[str, str] | None = None,
                 home: Optional[Path | str] = None) -> dict[str, Any]:
    """返回 worker 运行用户信息：name/uid/gid/home。优先按 home 目录属主判定。"""
    env = env or os.environ
    name = env.get("DECKY_USER") or "deck"
    home = str(home or env.get("DECKY_USER_HOME") or "")
    if os.name == "posix":
        try:
            import pwd
            pw = None
            if home:
                try:
                    st = Path(home).stat()
                    pw = pwd.getpwuid(st.st_uid)
                except OSError:
                    pw = None
            if pw is None:
                try:
                    pw = pwd.getpwnam(name)
                except KeyError:
                    pw = pwd.getpwuid(os.getuid())
            return {
                "name": pw.pw_name,
                "uid": pw.pw_uid,
                "gid": pw.pw_gid,
                "home": home or pw.pw_dir,
                "drop": bool(os.geteuid() == 0 and pw.pw_uid != 0),
            }
        except Exception:
            pass
    return {
        "name": env.get("USER") or name,
        "uid": os.getuid() if hasattr(os, "getuid") else None,
        "gid": os.getgid() if hasattr(os, "getgid") else None,
        "home": home or env.get("HOME") or os.path.expanduser("~"),
        "drop": False,
    }


def find_system_python() -> Optional[str]:
    for cand in ("/usr/bin/python3", "/usr/local/bin/python3"):
        if Path(cand).is_file():
            return cand
    return shutil.which("python3")


class WorkerManager:
    def __init__(
        self,
        plugin_dir: Path | str,
        config_path: Path | str,
        user: Optional[dict[str, Any]] = None,
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
        on_status: Optional[Callable[[dict[str, Any]], None]] = None,
        on_exit: Optional[Callable[[str], None]] = None,
        fake: bool = False,
    ) -> None:
        self.plugin_dir = Path(plugin_dir)
        self.config_path = Path(config_path)
        self.user = user or resolve_user()
        self._on_event = on_event
        self._on_status = on_status
        self._on_exit = on_exit
        self._fake = fake

        self.home = Path(self.user["home"])
        self.data_dir = self.home / ".local" / "share" / "ori-deck"
        self.venv_dir = self.data_dir / "worker-venv"
        self.venv_python = self.venv_dir / "bin" / "python"

        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._threads: list[threading.Thread] = []
        self._message = ""
        self._stopping = False
        self._bootstrapping = False
        self._last_stderr = ""

    # ---- 状态 ----

    @property
    def installed(self) -> bool:
        return self.venv_python.is_file()

    @property
    def running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "installed": self.installed,
                "running": self.running,
                "message": self._message,
                "venv": str(self.venv_dir),
                "user": self.user.get("name", ""),
                "bootstrapping": self._bootstrapping,
            }

    def _notify_status(self) -> None:
        if self._on_status:
            try:
                self._on_status(self.snapshot())
            except Exception:
                logger.exception("worker 状态回调异常")

    def _set_message(self, message: str) -> None:
        with self._lock:
            self._message = message
        self._notify_status()

    # ---- 子进程环境 ----

    def _worker_env(self) -> dict[str, str]:
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.home),
            "USER": self.user.get("name", "deck"),
            "LOGNAME": self.user.get("name", "deck"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(self.plugin_dir),
            "ORI_DECK_PLUGIN_DIR": str(self.plugin_dir),
            "ORI_DECK_CONFIG": str(self.config_path),
            "ORI_DECK_USER_HOME": str(self.home),
        }
        uid = self.user.get("uid")
        if uid is not None and Path(f"/run/user/{uid}").is_dir():
            env["XDG_RUNTIME_DIR"] = f"/run/user/{uid}"
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{uid}/bus"
        if env.get("XDG_RUNTIME_DIR"):
            env["PULSE_SERVER"] = f"unix:{env['XDG_RUNTIME_DIR']}/pulse/native"
        return env

    def _drop_kwargs(self) -> dict[str, Any]:
        if self.user.get("drop") and os.name == "posix":
            return {
                "user": self.user["uid"],
                "group": self.user["gid"],
                "extra_groups": [],
            }
        return {}

    # ---- 依赖引导 ----

    def bootstrap(self, timeout_s: float = 600.0) -> tuple[bool, str]:
        """以 deck 用户创建 venv 并安装 requirements；阻塞（调用方放线程）。"""
        with self._lock:
            if self._bootstrapping:
                return False, "依赖安装已在进行"
            self._bootstrapping = True
        self._set_message("正在安装识别依赖（numpy / websockets）…")
        try:
            sys_py = find_system_python()
            if not sys_py:
                msg = "找不到系统 python3（无法创建 worker 运行环境）"
                self._set_message(msg)
                return False, msg
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self._chown_to_user(self.data_dir)
            if not self.venv_python.is_file():
                ok, out = self._run_as_user(
                    [sys_py, "-m", "venv", str(self.venv_dir)],
                    cwd=self.home, timeout=timeout_s,
                )
                if not ok:
                    msg = f"创建 venv 失败：{out[-400:]}"
                    self._set_message(msg)
                    return False, msg
            else:
                self._chown_to_user(self.venv_dir)
            req = self.plugin_dir / "worker" / "requirements.txt"
            ok, out = self._run_as_user(
                [str(self.venv_python), "-m", "pip", "install",
                 "--disable-pip-version-check", "--no-input", "-r", str(req)],
                cwd=self.home, timeout=timeout_s,
            )
            if not ok:
                msg = f"安装依赖失败：{out[-400:]}"
                self._set_message(msg)
                return False, msg
            self._set_message("识别依赖已安装")
            return True, "识别依赖已安装"
        except Exception as exc:
            logger.exception("bootstrap worker 异常")
            self._set_message(f"安装依赖异常：{exc}")
            return False, f"安装依赖异常：{exc}"
        finally:
            with self._lock:
                self._bootstrapping = False
            self._notify_status()

    def _chown_to_user(self, path: Path) -> None:
        if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0:
            return
        if not self.user.get("drop"):
            return
        try:
            os.chown(path, self.user["uid"], self.user["gid"])
        except OSError:
            pass

    def _run_as_user(self, argv: list[str], cwd: Path, timeout: float) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                argv,
                cwd=str(cwd),
                env=self._worker_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                **self._drop_kwargs(),
            )
            return proc.returncode == 0, proc.stdout or ""
        except subprocess.TimeoutExpired:
            return False, "命令超时"
        except Exception as exc:
            return False, str(exc)

    # ---- 进程生命周期 ----

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return True
            if not self.installed:
                self._message = "未安装识别依赖（在 QAM 点「安装识别依赖」）"
            else:
                self._stopping = False
                try:
                    self._proc = self._spawn()
                except Exception as exc:
                    logger.exception("启动 worker 失败")
                    self._proc = None
                    self._message = f"启动 worker 失败：{exc}"
                    self._notify_status()
                    return False
                self._message = "worker 运行中"
                self._last_stderr = ""
                for target, name in ((self._read_stdout, "ori-deck-worker-out"),
                                     (self._read_stderr, "ori-deck-worker-err")):
                    th = threading.Thread(target=target, name=name, daemon=True)
                    th.start()
                    self._threads.append(th)
        self._notify_status()
        return True

    def _spawn(self) -> subprocess.Popen[str]:
        worker_main = self.plugin_dir / "worker" / "main.py"
        argv = [str(self.venv_python), str(worker_main), "--config", str(self.config_path)]
        if self._fake:
            argv.append("--fake")
        kwargs: dict[str, Any] = {
            "cwd": str(self.plugin_dir),
            "env": self._worker_env(),
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "start_new_session": True,
        }
        kwargs.update(self._drop_kwargs())
        return subprocess.Popen(argv, **kwargs)

    def send(self, cmd: dict[str, Any]) -> bool:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return False
            try:
                proc.stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                return True
            except Exception:
                logger.exception("向 worker 发送命令失败")
                return False

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            self._stopping = True
            proc = self._proc
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                try:
                    proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    proc.stdin.flush()
                except Exception:
                    pass
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._kill_tree(proc)
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                self._message = "worker 已停止"
        self._notify_status()

    @staticmethod
    def _kill_tree(proc: subprocess.Popen[str]) -> None:
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            else:
                proc.terminate()
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass

    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("worker 非 JSON 输出：%s", line[:200])
                    continue
                if isinstance(ev, dict) and self._on_event:
                    try:
                        self._on_event(ev)
                    except Exception:
                        logger.exception("处理 worker 事件异常")
        except Exception:
            logger.exception("读取 worker stdout 异常")
        finally:
            self._on_exit_proc(proc)

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                text = line.rstrip("\n")
                if text:
                    self._last_stderr = text[-400:]
                    logger.info("worker: %s", text)
        except Exception:
            logger.exception("读取 worker stderr 异常")

    def _on_exit_proc(self, proc: subprocess.Popen[str]) -> None:
        try:
            rc = proc.wait(timeout=1.0)
        except Exception:
            rc = None
        with self._lock:
            if self._proc is not proc:
                return
            self._proc = None
            msg = f"worker 已退出（code={rc}）"
            tail = self._last_stderr
            if self._stopping:
                self._message = "worker 已停止"
            else:
                self._message = msg + (f"：{tail}" if tail else "")
        self._notify_status()
        if not self._stopping and self._on_exit:
            try:
                self._on_exit(msg)
            except Exception:
                logger.exception("worker 退出回调异常")


__all__ = ["WorkerManager", "find_system_python", "resolve_user"]
