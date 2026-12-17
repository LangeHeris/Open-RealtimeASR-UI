"""云引擎工厂：把插件配置接到主程序的流式 ASR 客户端（worker/ori_core 内的同步副本）。"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from .config_bridge import engine_missing_fields

logger = logging.getLogger(__name__)

ResultCallback = Callable[[str, int, int], None]
ErrorCallback = Callable[[Any, str], None]
StateCallback = Callable[[str], None]

SLICE_START = 0
SLICE_INTERMEDIATE = 1
SLICE_FINAL = 2


def create_engine(
    cfg: dict[str, Any],
    *,
    on_result: ResultCallback,
    on_error: ErrorCallback,
    on_state: StateCallback,
) -> Any:
    """按 cfg.engine 创建引擎实例；密钥缺失抛 ValueError。"""
    engine = str(cfg.get("engine", "aliyun"))
    missing = engine_missing_fields(cfg, engine)
    if missing:
        raise ValueError("引擎未配置完整：" + "、".join(missing))

    if engine == "aliyun":
        from .ori_core.asr.aliyun_realtime import AliyunRealtimeASR
        a = cfg.get("aliyun", {})
        return AliyunRealtimeASR(
            api_key=str(a.get("api_key", "")),
            model=str(a.get("model", "paraformer-realtime-v2") or "paraformer-realtime-v2"),
            sample_rate=16000,
            disfluency_removal=bool(a.get("disfluency_removal", True)),
            max_sentence_silence=int(a.get("max_sentence_silence", 800) or 800),
            vocabulary_id=str(a.get("vocabulary_id", "") or ""),
            language_hints=str(a.get("language_hints", "") or ""),
            on_result=on_result,
            on_error=on_error,
            on_state=on_state,
        )

    if engine == "tencent":
        from .ori_core.asr.tencent_realtime import TencentRealtimeASR
        t = cfg.get("tencent", {})
        return TencentRealtimeASR(
            app_id=str(t.get("app_id", "")),
            secret_id=str(t.get("secret_id", "")),
            secret_key=str(t.get("secret_key", "")),
            engine_model_type=str(t.get("engine_model_type", "Hy-ASR") or "Hy-ASR"),
            filter_punc=int(t.get("filter_punc", 1) or 0),
            convert_num_mode=int(t.get("convert_num_mode", 1) or 0),
            filter_dirty=int(t.get("filter_dirty", 0) or 0),
            filter_modal=int(t.get("filter_modal", 2) or 0),
            hotword_id=str(t.get("hotword_id", "") or ""),
            customization_id=str(t.get("customization_id", "") or ""),
            on_result=on_result,
            on_error=on_error,
            on_state=on_state,
        )

    if engine == "volcengine":
        from .ori_core.asr.volcengine_realtime import VolcengineRealtimeASR
        v = cfg.get("volcengine", {})
        return VolcengineRealtimeASR(
            api_key=str(v.get("api_key", "") or ""),
            resource_id=str(v.get("resource_id", "") or "volc.seedasr.sauc.duration"),
            app_id=str(v.get("app_id", "") or ""),
            access_token=str(v.get("access_token", "") or ""),
            enable_ddc=bool(v.get("enable_ddc", True)),
            enable_nonstream=bool(v.get("enable_nonstream", True)),
            on_result=on_result,
            on_error=on_error,
            on_state=on_state,
        )

    if engine == "xfyun":
        from .ori_core.asr.xfyun_realtime import XfyunRealtimeASR, XfyunStdASR
        x = cfg.get("xfyun", {})
        if str(x.get("edition", "llm")) == "std":
            return XfyunStdASR(
                app_id=str(x.get("std_app_id", "")),
                api_key=str(x.get("std_api_key", "")),
                lang=str(x.get("std_lang", "cn") or "cn"),
                pd=str(x.get("pd", "") or ""),
                punc=bool(x.get("std_punc", True)),
                filter_modal=bool(x.get("std_filter_modal", True)),
                on_result=on_result,
                on_error=on_error,
                on_state=on_state,
            )
        return XfyunRealtimeASR(
            app_id=str(x.get("app_id", "")),
            api_key=str(x.get("api_key", "")),
            api_secret=str(x.get("api_secret", "")),
            lang=str(x.get("lang", "autodialect") or "autodialect"),
            pd=str(x.get("pd", "") or ""),
            filter_modal=bool(x.get("filter_modal", True)),
            on_result=on_result,
            on_error=on_error,
            on_state=on_state,
        )

    raise ValueError(f"不支持的引擎：{engine}")


class FakeEngine:
    """仅测试/协议验证用：不连网，stop() 时吐出预设文本。"""

    def __init__(self, text: str, *,
                 on_result: Optional[ResultCallback] = None,
                 on_error: Optional[ErrorCallback] = None,
                 on_state: Optional[StateCallback] = None) -> None:
        self.text = text
        self.on_result = on_result
        self.on_error = on_error
        self.on_state = on_state
        self._connected = False
        self._sent = 0

    @property
    def state(self) -> str:
        return "connected" if self._connected else "disconnected"

    def is_connected(self) -> bool:
        return self._connected

    @property
    def flush_tail_on_stop(self) -> bool:
        return True

    def start(self) -> None:
        self._connected = True
        if self.on_state:
            self.on_state("connected")

    def send_audio(self, block: Any) -> None:
        self._sent += 1

    def stop(self) -> None:
        self._connected = False
        if self.text and self.on_result:
            self.on_result(self.text, SLICE_FINAL, 0)
        if self.on_state:
            self.on_state("disconnected")


__all__ = [
    "FakeEngine", "SLICE_FINAL", "SLICE_INTERMEDIATE", "SLICE_START", "create_engine",
]
