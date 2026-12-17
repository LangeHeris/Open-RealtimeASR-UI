"""Linux 输入层（纯标准库 + ctypes，无 python-evdev 依赖）：

- HotkeyListener：轮询 /dev/input/event* 的 EV_KEY 事件（root 后端运行，权限天然满足）
- VirtualKeyboard：创建 /dev/uinput 虚拟键盘，发 Ctrl+V（不能发任意 Unicode，中文走剪贴板）

模块可在非 Linux 上导入（常量/结构体用于单测），实际 IO 仅在 Linux 上工作。
"""
from __future__ import annotations

import ctypes
import glob
import logging
import os
import selectors
import threading
import time
from ctypes import Structure, c_char, c_int, c_int32, c_long, c_uint16, c_uint32
from typing import Callable, Optional

logger = logging.getLogger(__name__)

EV_SYN = 0x00
EV_KEY = 0x01

KEY_LEFTCTRL = 29
KEY_RIGHTCTRL = 97
KEY_LEFTALT = 56
KEY_RIGHTALT = 100
KEY_V = 47
KEY_GRAVE = 41

KEY_CODES: dict[str, int] = {
    "F13": 183, "F14": 184, "F15": 185, "F16": 186, "F17": 187, "F18": 188,
    "F19": 189, "F20": 190, "F21": 191, "F22": 192, "F23": 193, "F24": 194,
    "RIGHTCTRL": KEY_RIGHTCTRL, "RIGHTALT": KEY_RIGHTALT, "GRAVE": KEY_GRAVE,
    "F1": 59, "F2": 60, "F3": 61, "F4": 62, "F5": 63, "F6": 64,
    "F7": 65, "F8": 66, "F9": 67, "F10": 68, "F11": 87, "F12": 88,
}


def resolve_key(name: str) -> int:
    """热键名 -> Linux keycode；未知名称抛 ValueError。"""
    key = str(name or "").strip().upper()
    if key not in KEY_CODES:
        raise ValueError(f"不支持的热键：{name!r}")
    return KEY_CODES[key]


class InputEvent(Structure):
    """struct input_event（64 位 Linux：timeval 两个 long，共 24 字节）。"""
    _fields_ = [
        ("tv_sec", c_long),
        ("tv_usec", c_long),
        ("type", c_uint16),
        ("code", c_uint16),
        ("value", c_int32),
    ]


class InputId(Structure):
    _fields_ = [
        ("bustype", c_uint16),
        ("vendor", c_uint16),
        ("product", c_uint16),
        ("version", c_uint16),
    ]


class UinputSetup(Structure):
    """kernel struct uinput_setup：input_id + name[80] + ff_effects_max（共 92 字节）。"""
    _fields_ = [
        ("id", InputId),
        ("name", c_char * 80),
        ("ff_effects_max", c_uint32),
    ]


# ioctl 编号（asm-generic/ioctl.h）
_IO_READ = 2
_IOC_WRITE = 1
_IOC_NRBITS = 8
_IOC_TYPEBITS = 8
_IOC_SIZEBITS = 14
_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = _IOC_NRSHIFT + _IOC_NRBITS
_IOC_SIZESHIFT = _IOC_TYPESHIFT + _IOC_TYPEBITS
_IOC_DIRSHIFT = _IOC_SIZESHIFT + _IOC_SIZEBITS


def _ioc(direction: int, typ: str, nr: int, size: int) -> int:
    return (
        (direction << _IOC_DIRSHIFT)
        | (ord(typ) << _IOC_TYPESHIFT)
        | (size << _IOC_SIZESHIFT)
        | (nr << _IOC_NRSHIFT)
    )


def _eviocgbit(ev: int, length: int) -> int:
    return _ioc(_IO_READ, "E", 0x20 + ev, length)


def _eviocgname(length: int) -> int:
    return _ioc(_IO_READ, "E", 0x06, length)


UI_DEV_CREATE = _ioc(0, "U", 1, 0)
UI_DEV_DESTROY = _ioc(0, "U", 2, 0)
UI_DEV_SETUP = _ioc(_IOC_WRITE, "U", 3, ctypes.sizeof(UinputSetup))
UI_SET_EVBIT = _ioc(_IOC_WRITE, "U", 100, ctypes.sizeof(c_int))
UI_SET_KEYBIT = _ioc(_IOC_WRITE, "U", 101, ctypes.sizeof(c_int))


def _ioctl(fd: int, request: int, arg: object = 0, mutate: bool = False) -> None:
    import fcntl  # 仅 POSIX；延迟导入保证 Windows 可导入本模块做单测
    if mutate:
        fcntl.ioctl(fd, request, arg, True)
    else:
        fcntl.ioctl(fd, request, arg)


def _device_supports_key(fd: int, keycode: int) -> bool:
    """设备支持 EV_KEY 且键位图包含 keycode（打不开/不支持时返回 False）。"""
    try:
        ev_buf = bytearray(8)
        _ioctl(fd, _eviocgbit(0, len(ev_buf)), ev_buf, True)
        if not (ev_buf[EV_KEY // 8] & (1 << (EV_KEY % 8))):
            return False
        if keycode is None:
            return True
        bit_len = max((keycode + 8) // 8, 8)
        key_buf = bytearray(bit_len)
        _ioctl(fd, _eviocgbit(EV_KEY, len(key_buf)), key_buf, True)
        return bool(key_buf[keycode // 8] & (1 << (keycode % 8)))
    except Exception:
        return False


def _device_name(fd: int) -> str:
    try:
        buf = bytearray(256)
        _ioctl(fd, _eviocgname(len(buf)), buf, True)
        return bytes(buf).split(b"\0", 1)[0].decode("utf-8", "replace")
    except Exception:
        return ""


def find_key_devices(keycode: int) -> list[tuple[str, str]]:
    """返回支持该按键的 /dev/input/event* 列表 [(path, name)]。"""
    found: list[tuple[str, str]] = []
    for path in sorted(glob.glob("/dev/input/event*")):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            if _device_supports_key(fd, keycode):
                found.append((path, _device_name(fd)))
        finally:
            os.close(fd)
    return found


class HotkeyListener:
    """全局监听一个按键的按下/松开（value=1/0，忽略自动重复 value=2）。

    每 1 秒重扫一次设备，热插拔键盘或 Steam Input 虚拟键盘后自动接管。
    """

    def __init__(
        self,
        key_name: str,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
        rescan_seconds: float = 1.0,
    ) -> None:
        self.key_name = key_name
        self.code = resolve_key(key_name)
        self._on_press = on_press
        self._on_release = on_release
        self._rescan_seconds = rescan_seconds
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ori-deck-hotkey", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self) -> None:
        sel = selectors.DefaultSelector()
        devices: dict[int, str] = {}
        last_scan = 0.0
        event_size = ctypes.sizeof(InputEvent)
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_scan >= self._rescan_seconds:
                    last_scan = now
                    self._rescan(sel, devices)
                if not devices:
                    self._stop.wait(0.2)
                    continue
                for key, _ in sel.select(timeout=0.25):
                    fd = key.fd
                    try:
                        data = os.read(fd, event_size * 32)
                    except BlockingIOError:
                        continue
                    except OSError:
                        data = b""
                    if not data:
                        self._remove(sel, devices, fd)
                        continue
                    for off in range(0, len(data) - event_size + 1, event_size):
                        ev = InputEvent.from_buffer_copy(data[off:off + event_size])
                        if ev.type != EV_KEY or ev.code != self.code:
                            continue
                        if ev.value == 1:
                            self._safe_call(self._on_press)
                        elif ev.value == 0:
                            self._safe_call(self._on_release)
        except Exception:
            logger.exception("热键监听异常退出")
        finally:
            for fd in list(devices):
                sel.unregister(fd)
                try:
                    os.close(fd)
                except OSError:
                    pass
            sel.close()

    def _rescan(self, sel: selectors.BaseSelector, devices: dict[int, str]) -> None:
        wanted = {path for path, _name in find_key_devices(self.code)}
        # 移除已消失的设备
        for fd, path in list(devices.items()):
            if path not in wanted:
                self._remove(sel, devices, fd)
        have_paths = set(devices.values())
        for path in sorted(wanted - have_paths):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            try:
                sel.register(fd, selectors.EVENT_READ)
            except Exception:
                os.close(fd)
                continue
            devices[fd] = path
            logger.info("热键监听设备：%s (%s)", path, _device_name_copy(fd))

    @staticmethod
    def _remove(sel: selectors.BaseSelector, devices: dict[int, str], fd: int) -> None:
        devices.pop(fd, None)
        try:
            sel.unregister(fd)
        except Exception:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    @staticmethod
    def _safe_call(cb: Callable[[], None]) -> None:
        try:
            cb()
        except Exception:
            logger.exception("热键回调异常")


def _device_name_copy(fd: int) -> str:
    try:
        return _device_name(fd)
    except Exception:
        return ""


class VirtualKeyboard:
    """/dev/uinput 虚拟键盘：仅注册 Ctrl 与 V，用于一次 Ctrl+V 粘贴。"""

    KEY_LEFTCTRL = KEY_LEFTCTRL
    KEY_V = KEY_V

    def __init__(self, name: str = "ORI Deck Virtual Keyboard") -> None:
        self.name = name
        self._fd: Optional[int] = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    def open(self) -> None:
        if self._fd is not None:
            return
        fd = os.open("/dev/uinput", os.O_RDWR | os.O_NONBLOCK)
        try:
            _ioctl(fd, UI_SET_EVBIT, EV_KEY)
            _ioctl(fd, UI_SET_KEYBIT, KEY_LEFTCTRL)
            _ioctl(fd, UI_SET_KEYBIT, KEY_V)
            setup = UinputSetup()
            setup.id.bustype = 0x03  # BUS_USB
            setup.id.vendor = 0x1209
            setup.id.product = 0x0001
            setup.id.version = 1
            encoded = self.name.encode("utf-8")[:79]
            setup.name = encoded
            _ioctl(fd, UI_DEV_SETUP, bytes(setup))
            _ioctl(fd, UI_DEV_CREATE)
        except Exception:
            os.close(fd)
            raise
        self._fd = fd
        time.sleep(0.35)  # 等 udev/合成器识别新设备

    def _write_event(self, ev_type: int, code: int, value: int) -> None:
        if self._fd is None:
            raise RuntimeError("虚拟键盘尚未打开")
        ev = InputEvent(0, 0, ev_type, code, value)
        os.write(self._fd, bytes(ev))

    def _sync(self) -> None:
        self._write_event(EV_SYN, 0, 0)

    def press_ctrl_v(self) -> None:
        with self._lock:
            if self._fd is None:
                self.open()
            self._write_event(EV_KEY, KEY_LEFTCTRL, 1)
            self._sync()
            self._write_event(EV_KEY, KEY_V, 1)
            self._sync()
            time.sleep(0.04)
            self._write_event(EV_KEY, KEY_V, 0)
            self._sync()
            self._write_event(EV_KEY, KEY_LEFTCTRL, 0)
            self._sync()

    def close(self) -> None:
        with self._lock:
            if self._fd is None:
                return
            try:
                _ioctl(self._fd, UI_DEV_DESTROY)
            except Exception:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def __del__(self) -> None:  # pragma: no cover - 兜底清理
        try:
            self.close()
        except Exception:
            pass


__all__ = [
    "EV_KEY", "EV_SYN", "HotkeyListener", "InputEvent", "KEY_CODES",
    "KEY_LEFTCTRL", "KEY_V", "UinputSetup", "UI_DEV_CREATE", "UI_DEV_DESTROY",
    "UI_DEV_SETUP", "UI_SET_EVBIT", "UI_SET_KEYBIT", "VirtualKeyboard",
    "find_key_devices", "resolve_key",
]
