"""插件配置：JSON 存储，字段语义沿用主程序 config.yaml 的 engine/provider/llm 结构。"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ENGINES = ("aliyun", "tencent", "volcengine", "xfyun")

# Steam Deck 内置手柄按键（QAM 下拉项）：背键 / 肩键 / 触摸板，与 linux_input.DECK_BUTTON_BITS 保持一致。
# 热键配置支持用 '+' 连接多个按键组成组合键（如 "DECK_L4+DECK_R4"）。
DEFAULT_HOTKEY = "DECK_L4"
HOTKEY_CHOICES = (
    "DECK_L4", "DECK_L5", "DECK_R4", "DECK_R5",
    "DECK_L1", "DECK_R1",
    "DECK_LPAD_CLICK", "DECK_RPAD_CLICK",
    "DECK_LPAD_TOUCH", "DECK_RPAD_TOUCH",
)


def normalize_hotkey_key(value: Any) -> str:
    """校验单个或 '+' 组合键，去重并统一大写；非法值回退默认热键。"""
    if not isinstance(value, str):
        return DEFAULT_HOTKEY
    keys: list[str] = []
    for raw in value.split("+"):
        key = raw.strip().upper()
        if not key:
            continue
        if key not in HOTKEY_CHOICES:
            return DEFAULT_HOTKEY
        if key not in keys:
            keys.append(key)
    return "+".join(keys) if keys else DEFAULT_HOTKEY

# 与主程序 asr_voice/postprocess/llm_corrector.py 的 DEFAULT_PROMPT_ZH 保持一致
DEFAULT_LLM_PROMPT = (
    "修正以下 ASR 识别的中文文本。直接输出修正后的纯文本，"
    "不要输出任何说明、解释、前缀、引号或\"请提供文本\"之类的话语。\n"
    "规则：\n"
    "- 修正同音错别字（结合上下文，如\"识图\"->\"识别\"）\n"
    "- 仅当句子较长（含多个分句/逗号自然断点）时补全标点；"
    "短句（几个字、单个词）不加任何标点，保持原样\n"
    "- 去除口癖（\"那个\"\"然后\"\"嗯\"等无意义填充词）\n"
    "- 不增删原意、不重写\n\n"
    "文本：{text}"
)

DEFAULTS: dict[str, Any] = {
    "engine": "aliyun",
    "aliyun": {
        "api_key": "",
        "model": "paraformer-realtime-v2",
        "disfluency_removal": True,
        "max_sentence_silence": 800,
        "vocabulary_id": "",
        "language_hints": "",
    },
    "tencent": {
        "app_id": "",
        "secret_id": "",
        "secret_key": "",
        "engine_model_type": "Hy-ASR",
        "filter_punc": 1,
        "convert_num_mode": 1,
        "filter_dirty": 0,
        "filter_modal": 2,
        "hotword_id": "",
        "customization_id": "",
    },
    "volcengine": {
        "api_key": "",
        "app_id": "",
        "access_token": "",
        "resource_id": "volc.seedasr.sauc.duration",
        "enable_ddc": True,
        "enable_nonstream": True,
    },
    "xfyun": {
        "edition": "llm",
        "app_id": "",
        "api_key": "",
        "api_secret": "",
        "lang": "autodialect",
        "std_app_id": "",
        "std_api_key": "",
        "std_lang": "cn",
        "pd": "",
        "std_punc": True,
        "filter_modal": True,
        "std_filter_modal": True,
    },
    "llm": {
        "enable": False,
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-flash",
        "timeout_ms": 3000,
        "prompt": DEFAULT_LLM_PROMPT,
    },
    "hotkey": {
        "key": DEFAULT_HOTKEY,
        "mode": "hold",  # hold=按住说话 | toggle=按一下开始、再按一下结束
    },
    "recording": {
        "auto_stop_seconds": 10,
        "max_session_seconds": 60,
        "energy_threshold": 500,
    },
    "clipboard": {
        "backend": "auto",  # auto | klipper | wl-copy | gtk | xclip | xsel | fake | none
    },
    "feedback": {
        "sound": True,   # 开始/完成/出错提示音（pw-play/paplay）
        "notify": True,  # 桌面模式 notify-send 通知
    },
}


def user_home(env: dict[str, str] | None = None) -> Path:
    env = env or os.environ
    return Path(env.get("DECKY_USER_HOME") or env.get("HOME") or os.path.expanduser("~"))


def config_path(home: Path | None = None) -> Path:
    home = home or user_home()
    return home / ".config" / "ori-deck" / "config.json"


def _deep_merge(base: Any, override: Any) -> Any:
    if isinstance(base, dict) and isinstance(override, dict):
        out = {}
        for key, default_val in base.items():
            out[key] = _deep_merge(default_val, override.get(key, default_val))
        return out
    if isinstance(base, bool):
        return bool(override) if isinstance(override, bool) else base
    if isinstance(base, (int, float)) and not isinstance(base, bool):
        if isinstance(override, bool):
            return base
        try:
            return type(base)(override)
        except (TypeError, ValueError):
            return base
    if isinstance(base, str):
        return override if isinstance(override, str) else base
    return copy.deepcopy(override) if override is not None else copy.deepcopy(base)


def normalize_config(data: Any) -> dict[str, Any]:
    """把任意来源的 dict 归一化成完整配置：补默认值、丢弃未知键、纠正基础类型。"""
    if not isinstance(data, dict):
        data = {}
    cfg = _deep_merge(DEFAULTS, data)
    if cfg.get("engine") not in ENGINES:
        cfg["engine"] = DEFAULTS["engine"]
    if cfg.get("hotkey", {}).get("mode") not in ("hold", "toggle"):
        cfg["hotkey"]["mode"] = "hold"
    cfg["hotkey"]["key"] = normalize_hotkey_key(cfg.get("hotkey", {}).get("key"))
    if cfg.get("clipboard", {}).get("backend") not in (
        "auto", "klipper", "wl-copy", "gtk", "xclip", "xsel", "fake", "none",
    ):
        cfg["clipboard"]["backend"] = "auto"
    rec = cfg["recording"]
    rec["auto_stop_seconds"] = max(0, min(120, int(rec.get("auto_stop_seconds", 10))))
    rec["max_session_seconds"] = max(5, min(600, int(rec.get("max_session_seconds", 60))))
    rec["energy_threshold"] = max(0, min(32767, int(rec.get("energy_threshold", 500))))
    cfg["llm"]["timeout_ms"] = max(500, min(60000, int(cfg["llm"].get("timeout_ms", 3000))))
    prompt = cfg["llm"].get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        cfg["llm"]["prompt"] = DEFAULT_LLM_PROMPT
    return cfg


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    path = Path(path) if path else config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return normalize_config({})
    except Exception:
        return normalize_config({})
    return normalize_config(raw)


def _chown_deck(path: Path, uid: int | None, gid: int | None) -> None:
    if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    if uid is None or gid is None:
        return
    try:
        os.chown(path, uid, gid)
    except OSError:
        pass


def save_config(cfg: Any, path: Path | str | None = None,
                uid: int | None = None, gid: int | None = None) -> dict[str, Any]:
    path = Path(path) if path else config_path()
    clean = normalize_config(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 目录本身也让 deck 用户可进入（root 首次创建时）
    if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0:
        _chown_deck(path.parent, uid, gid)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.chmod(tmp_name, 0o600)
        tmp = Path(tmp_name)
        _chown_deck(tmp, uid, gid)
        os.replace(tmp, path)
        _chown_deck(path, uid, gid)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return clean


def engine_missing_fields(cfg: dict[str, Any], engine: str | None = None) -> list[str]:
    """返回当前引擎缺少的必填字段名；空列表表示已配置完整。"""
    engine = engine or cfg.get("engine", "aliyun")
    sec = cfg.get(engine, {})
    missing: list[str] = []
    if engine == "aliyun":
        if not str(sec.get("api_key", "")).strip():
            missing.append("aliyun.api_key")
    elif engine == "tencent":
        for key in ("app_id", "secret_id", "secret_key"):
            if not str(sec.get(key, "")).strip():
                missing.append(f"tencent.{key}")
    elif engine == "volcengine":
        has_new = bool(str(sec.get("api_key", "")).strip())
        has_old = bool(str(sec.get("app_id", "")).strip()) and bool(
            str(sec.get("access_token", "")).strip()
        )
        if not (has_new or has_old):
            missing.append("volcengine.api_key")
    elif engine == "xfyun":
        if sec.get("edition") == "std":
            for key in ("std_app_id", "std_api_key"):
                if not str(sec.get(key, "")).strip():
                    missing.append(f"xfyun.{key}")
        else:
            for key in ("app_id", "api_key", "api_secret"):
                if not str(sec.get(key, "")).strip():
                    missing.append(f"xfyun.{key}")
    else:
        missing.append("engine")
    return missing


def resolve_deck_uid_gid(env: dict[str, str] | None = None) -> tuple[int | None, int | None]:
    """解析 deck 用户的 uid/gid（用于把配置/运行时目录归属切到该用户）。"""
    env = env or os.environ
    if os.name != "posix":
        return None, None
    try:
        import pwd
        name = env.get("DECKY_USER") or "deck"
        try:
            pw = pwd.getpwnam(name)
        except KeyError:
            pw = pwd.getpwuid(os.getuid())
        return pw.pw_uid, pw.pw_gid
    except Exception:
        return None, None


__all__ = [
    "DEFAULT_HOTKEY", "DEFAULTS", "ENGINES", "HOTKEY_CHOICES", "config_path",
    "engine_missing_fields", "load_config", "normalize_config", "normalize_hotkey_key",
    "resolve_deck_uid_gid", "save_config", "user_home",
]
