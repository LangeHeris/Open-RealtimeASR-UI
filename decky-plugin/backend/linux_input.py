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


# ---- Steam Deck 内置手柄（hidraw 原始报告） ----
# 报告格式见 Linux drivers/hid/hid-steam.c 的 Steam Deck 0x09 输入报告：
# 64 字节，byte0=0x01，byte1=0x00，byte2=0x09，按钮位图在 byte8..15（u64 小端）。
# 按键位与 SDL SteamDeck HIDAPI 的定义一致。
DECK_REPORT_SIZE = 64
DECK_REPORT_TYPE = 0x09
DECK_HID_ID = "0003:000028DE:00001205"  # Valve Steam Deck Controller

DECK_BUTTON_BITS: dict[str, int] = {
    "DECK_R1": 2,            # 8.2 右肩键
    "DECK_L1": 3,            # 8.3 左肩键
    "DECK_L5": 15,           # 9.7 左下背键
    "DECK_R5": 16,           # 10.0 右下背键
    "DECK_LPAD_CLICK": 17,   # 10.1 左触摸板按下
    "DECK_RPAD_CLICK": 18,   # 10.2 右触摸板按下
    "DECK_LPAD_TOUCH": 19,   # 10.3 左触摸板触摸
    "DECK_RPAD_TOUCH": 20,   # 10.4 右触摸板触摸
    "DECK_L4": 41,           # 13.1 左上背键
    "DECK_R4": 42,           # 13.2 右上背键
}


def is_deck_control(name: str) -> bool:
    return str(name or "").strip().upper() in DECK_BUTTON_BITS


def parse_deck_controls(spec: str) -> list[str]:
    """解析单个或 '+' 连接的组合键（如 DECK_L4+DECK_R4），返回去重后的按键名列表。"""
    keys: list[str] = []
    for raw in str(spec or "").split("+"):
        key = raw.strip().upper()
        if not key:
            continue
        if key not in DECK_BUTTON_BITS:
            raise ValueError(f"不支持的 Deck 手柄按键：{raw!r}")
        if key not in keys:
            keys.append(key)
    if not keys:
        raise ValueError("热键为空")
    return keys


def is_deck_hotkey(spec: str) -> bool:
    """是否为合法的单个/组合 Deck 手柄热键。"""
    try:
        parse_deck_controls(spec)
        return True
    except ValueError:
        return False


def resolve_deck_control(name: str) -> int:
    """Deck 手柄按键名 -> 按钮位图 bit 序号；未知名称抛 ValueError。"""
    key = str(name or "").strip().upper()
    if key not in DECK_BUTTON_BITS:
        raise ValueError(f"不支持的 Deck 手柄按键：{name!r}")
    return DECK_BUTTON_BITS[key]


def parse_deck_report(data: bytes) -> Optional[int]:
    """解析 Steam Deck 手柄原始 HID 报告，返回按钮位图；不是 0x09 输入报告时返回 None。"""
    if (
        len(data) < DECK_REPORT_SIZE
        or data[0] != 0x01
        or data[1] != 0x00
        or data[2] != DECK_REPORT_TYPE
    ):
        return None
    return int.from_bytes(data[8:16], "little")


def find_deck_hidraw_devices() -> list[str]:
    """返回 Steam Deck 内置手柄对应的 /dev/hidraw*（含键鼠接口，由报告类型过滤）。"""
    found: list[str] = []
    for sys_dir in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(os.path.join(sys_dir, "device", "uevent"), "r", encoding="utf-8") as fh:
                uevent = fh.read().upper()
        except OSError:
            continue
        if f"HID_ID={DECK_HID_ID}" not in uevent:
            continue
        path = os.path.join("/dev", os.path.basename(sys_dir))
        if os.path.exists(path):
            found.append(path)
    return found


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


class DeckButtonListener:
    """监听 Steam Deck 内置手柄的单个背键/肩键/触摸板状态。

    直接读取 /dev/hidraw* 的 0x09 原始输入报告，与 Steam Input 并存（hidraw 支持多读者），
    不依赖 Steam 控制器布局映射。每 1 秒重扫设备，休眠/控制器重枚举后自动恢复。
    """

    def __init__(
        self,
        control_name: str,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
        rescan_seconds: float = 1.0,
    ) -> None:
        self.keys = parse_deck_controls(control_name)
        self.control_name = "+".join(self.keys)
        self._mask = 0
        for key in self.keys:
            self._mask |= 1 << resolve_deck_control(key)
        self._on_press = on_press
        self._on_release = on_release
        self._rescan_seconds = rescan_seconds
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pressed = False

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ori-deck-deck-hotkey", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _apply_buttons(self, buttons: int) -> None:
        self._set_pressed((buttons & self._mask) == self._mask)

    def _set_pressed(self, pressed: bool) -> None:
        if pressed == self._pressed:
            return
        self._pressed = pressed
        self._safe_call(self._on_press if pressed else self._on_release)

    def _run(self) -> None:
        sel = selectors.DefaultSelector()
        devices: dict[int, str] = {}
        states: dict[int, bool] = {}
        last_scan = 0.0
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_scan >= self._rescan_seconds:
                    last_scan = now
                    self._rescan(sel, devices, states)
                if not devices:
                    self._stop.wait(0.2)
                    continue
                for key, _ in sel.select(timeout=0.25):
                    fd = key.fd
                    try:
                        data = os.read(fd, DECK_REPORT_SIZE)
                    except BlockingIOError:
                        continue
                    except OSError:
                        data = b""
                    if not data:
                        self._remove(sel, devices, states, fd)
                        continue
                    buttons = parse_deck_report(data)
                    if buttons is None:
                        continue
                    states[fd] = (buttons & self._mask) == self._mask
                    self._set_pressed(any(states.values()))
        except Exception:
            logger.exception("Steam Deck 手柄热键监听异常退出")
        finally:
            for fd in list(devices):
                try:
                    sel.unregister(fd)
                except Exception:
                    pass
                try:
                    os.close(fd)
                except OSError:
                    pass
            sel.close()

    def _rescan(self, sel: selectors.BaseSelector, devices: dict[int, str],
                states: dict[int, bool]) -> None:
        wanted = set(find_deck_hidraw_devices())
        for fd, path in list(devices.items()):
            if path not in wanted:
                self._remove(sel, devices, states, fd)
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
            states[fd] = False
            logger.info("Steam Deck 手柄监听设备：%s", path)

    def _remove(self, sel: selectors.BaseSelector, devices: dict[int, str],
                states: dict[int, bool], fd: int) -> None:
        devices.pop(fd, None)
        states.pop(fd, None)
        try:
            sel.unregister(fd)
        except Exception:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        self._set_pressed(any(states.values()))

    @staticmethod
    def _safe_call(cb: Callable[[], None]) -> None:
        try:
            cb()
        except Exception:
            logger.exception("Steam Deck 手柄热键回调异常")


def create_hotkey_listener(
    key_name: str,
    on_press: Callable[[], None],
    on_release: Callable[[], None],
    rescan_seconds: float = 1.0,
) -> HotkeyListener | DeckButtonListener:
    """Deck 手柄按键/组合键走 hidraw 监听，其他名称沿用 evdev 键盘热键。"""
    if is_deck_hotkey(key_name):
        return DeckButtonListener(key_name, on_press, on_release, rescan_seconds)
    return HotkeyListener(key_name, on_press, on_release, rescan_seconds)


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
    "DECK_BUTTON_BITS", "DECK_HID_ID", "DECK_REPORT_SIZE", "DECK_REPORT_TYPE",
    "DeckButtonListener", "EV_KEY", "EV_SYN", "HotkeyListener", "InputEvent", "KEY_CODES",
    "KEY_LEFTCTRL", "KEY_V", "UinputSetup", "UI_DEV_CREATE", "UI_DEV_DESTROY",
    "UI_DEV_SETUP", "UI_SET_EVBIT", "UI_SET_KEYBIT", "VirtualKeyboard",
    "create_hotkey_listener", "find_deck_hidraw_devices", "find_key_devices",
    "is_deck_control", "is_deck_hotkey", "parse_deck_controls", "parse_deck_report",
    "resolve_deck_control", "resolve_key",
]
