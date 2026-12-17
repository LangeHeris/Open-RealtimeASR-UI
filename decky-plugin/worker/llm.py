"""LLM 文本修正（worker 侧）：复用主程序的 OpenAI 兼容客户端与默认修正指令。"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# 与 asr_voice/postprocess/llm_corrector.py 的 DEFAULT_PROMPT_ZH 保持一致（改一边记得同步）
DEFAULT_PROMPT_ZH = (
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


def build_prompt(prompt: str | None, text: str) -> str:
    template = (prompt or "").strip() or DEFAULT_PROMPT_ZH
    if "{text}" in template:
        return template.replace("{text}", text)
    return f"{template}\n\n{text}"


def correct_text(text: str, llm_cfg: dict[str, Any]) -> tuple[str, bool, str]:
    """返回 (文本, 是否实际修正, 错误信息)。失败/超时降级返回原文。"""
    text = (text or "").strip()
    if not text:
        return text, False, ""
    if not bool(llm_cfg.get("enable", False)):
        return text, False, ""
    api_key = str(llm_cfg.get("api_key", "") or "").strip()
    if not api_key:
        return text, False, "LLM 修正已开启但未填 api_key"
    base_url = str(llm_cfg.get("base_url", "") or "").strip()
    model = str(llm_cfg.get("model", "") or "").strip()
    if not base_url or not model:
        return text, False, "LLM base_url/model 未填写"
    try:
        timeout_ms = int(llm_cfg.get("timeout_ms", 3000) or 3000)
    except (TypeError, ValueError):
        timeout_ms = 3000
    try:
        from .ori_core.postprocess.openai_client import chat_completion
        reply = chat_completion(
            base_url=base_url,
            api_key=api_key,
            model=model,
            content=build_prompt(llm_cfg.get("prompt", ""), text),
            timeout_ms=timeout_ms,
            temperature=0.3,
            max_tokens=1024,
            disable_thinking=True,
        )
        corrected = (reply or "").strip()
        if not corrected:
            return text, False, "LLM 返回空文本，已用原文"
        return corrected, True, ""
    except Exception as exc:
        logger.warning("LLM 修正失败，降级用原文：%s", exc)
        return text, False, f"LLM 修正失败，已用原文：{exc}"


__all__ = ["DEFAULT_PROMPT_ZH", "build_prompt", "correct_text"]
