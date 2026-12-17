"""麦克风采集（deck 用户 worker 侧）：优先 PipeWire/PulseAudio 命令行输出 16k s16le PCM。

不依赖 sounddevice/PortAudio：直接起 `parec` / `pw-record` 子进程读 stdout。
PipeWire 的录音工具可能输出带 RIFF 头的 WAV，PcmStreamParser 自动剥掉并保留裸 PCM。
"""
from __future__ import annotations

import shutil
import subprocess
import threading
from typing import Iterator, Optional

SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
BLOCK_BYTES = 3200  # 100ms @ 16k mono s16le


def capture_argv() -> Optional[list[str]]:
    """返回可用的录音命令候选（按优先级）；找不到任何工具返回 None。

    优先 pw-record：SteamOS 上 parec 虽存在，但经 SSH/后台会话启动时可能拿不到
    默认采集流（实测返回 0 字节）；pw-record 直连 PipeWire 正常出 16k PCM。
    """
    if shutil.which("pw-record"):
        return ["pw-record", "--format", "s16", "--rate", "16000", "--channels", "1", "-"]
    if shutil.which("pw-cat"):
        return ["pw-cat", "--record", "--format", "s16", "--rate", "16000", "--channels", "1", "-"]
    if shutil.which("parec"):
        return ["parec", "--format=s16le", "--rate=16000", "--channels=1"]
    return None


class PcmStreamParser:
    """从录音子进程 stdout 剥离可能的 WAV 头，只输出裸 PCM 字节流。"""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._mode = "detect"  # detect | raw | wav_header | wav_data

    def feed(self, data: bytes) -> bytes:
        if not data:
            return b""
        if self._mode == "raw":
            return data
        self._buf.extend(data)
        if self._mode == "wav_data":
            out = bytes(self._buf)
            self._buf.clear()
            return out
        if self._mode == "detect":
            if len(self._buf) < 4:
                return b""
            if bytes(self._buf[:4]) != b"RIFF":
                self._mode = "raw"
                out = bytes(self._buf)
                self._buf.clear()
                return out
            if len(self._buf) < 12:
                return b""
            if bytes(self._buf[:4]) != b"RIFF" or bytes(self._buf[8:12]) != b"WAVE":
                self._mode = "raw"
                out = bytes(self._buf)
                self._buf.clear()
                return out
            del self._buf[:12]
            self._mode = "wav_header"
            return self._feed_wav_chunks()
        if self._mode == "wav_header":
            return self._feed_wav_chunks()
        return b""

    def _feed_wav_chunks(self) -> bytes:
        while True:
            if len(self._buf) < 8:
                return b""
            chunk_id = bytes(self._buf[:4])
            size = int.from_bytes(self._buf[4:8], "little")
            if chunk_id == b"data":
                del self._buf[:8]
                self._mode = "wav_data"
                out = bytes(self._buf)
                self._buf.clear()
                return out
            # 其它块（fmt/list 等）：整块跳过（奇数长度有 1 字节填充）
            total = 8 + size + (size & 1)
            if len(self._buf) < total:
                return b""
            del self._buf[:total]


class AudioCapture:
    """起录音子进程并按块产出 bytes（PCM s16le）。"""

    def __init__(self, argv: Optional[list[str]] = None) -> None:
        self.argv = argv or capture_argv()
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._stop = threading.Event()

    def start(self) -> None:
        if not self.argv:
            raise RuntimeError("找不到录音命令（parec / pw-record / pw-cat）")
        self._stop.clear()
        self._proc = subprocess.Popen(
            self.argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        except Exception:
            pass
        for pipe in (proc.stdout, proc.stderr):
            try:
                if pipe is not None:
                    pipe.close()
            except Exception:
                pass
        self._proc = None

    def read_error(self) -> str:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return ""
        try:
            return proc.stderr.read(2000).decode("utf-8", "replace").strip()
        except Exception:
            return ""

    def blocks(self, block_bytes: int = BLOCK_BYTES) -> Iterator[bytes]:
        """阻塞产出 PCM 块；子进程退出或 stop() 后结束。"""
        if self._proc is None or self._proc.stdout is None:
            return
        parser = PcmStreamParser()
        pending = bytearray()
        fd = self._proc.stdout.fileno()
        while not self._stop.is_set():
            try:
                chunk = self._proc.stdout.read1(4096) if hasattr(self._proc.stdout, "read1") \
                    else self._proc.stdout.read(4096)
            except Exception:
                break
            if not chunk:
                break
            raw = parser.feed(chunk)
            if raw:
                pending.extend(raw)
                while len(pending) >= block_bytes:
                    out = bytes(pending[:block_bytes])
                    del pending[:block_bytes]
                    yield out
        # 进程结束：残留不足一块的尾音丢弃（避免半帧进引擎）


__all__ = [
    "AudioCapture", "BLOCK_BYTES", "CHANNELS", "PcmStreamParser", "SAMPLE_RATE",
    "SAMPLE_WIDTH", "capture_argv",
]
