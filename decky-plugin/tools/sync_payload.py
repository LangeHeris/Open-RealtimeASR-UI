"""把主程序的流式 ASR 引擎与 OpenAI 兼容客户端同步进插件 payload。

用法（仓库根目录）：
    C:/Project/Python/3.12.7/python.exe decky-plugin/tools/sync_payload.py

规则：
- 只拷贝插件需要的文件（四个云引擎 + openai_client），不整包复制 asr_voice；
- 引擎文件保持原始字节，插件只做打包载体，不在此处改 ORI 核心逻辑；
- ori_core/asr/__init__.py 里补上包标记（引擎模块间用相对导入）。
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_DIR.parent
SRC = REPO_ROOT / "asr_voice"

ASR_MODULES = (
    "tencent_realtime.py",   # 共享常量 + 腾讯引擎（其它引擎从它取 SLICE_/STATE_ 常量）
    "aliyun_realtime.py",
    "volcengine_realtime.py",
    "xfyun_realtime.py",
)
POSTPROCESS_MODULES = ("openai_client.py",)


def _copy(src_dir: Path, names: tuple[str, ...], dst_dir: Path) -> list[Path]:
    dst_dir.mkdir(parents=True, exist_ok=True)
    init = dst_dir / "__init__.py"
    if not init.exists():
        init.write_text("", encoding="utf-8")
    copied: list[Path] = []
    for name in names:
        src = src_dir / name
        if not src.is_file():
            raise SystemExit(f"[ERROR] 缺少源文件：{src}")
        dst = dst_dir / name
        shutil.copy2(src, dst)
        copied.append(dst)
    return copied


def main() -> int:
    if not (SRC / "asr").is_dir():
        print(f"[ERROR] 找不到源目录：{SRC / 'asr'}", file=sys.stderr)
        return 1
    copied = _copy(SRC / "asr", ASR_MODULES, PLUGIN_DIR / "worker" / "ori_core" / "asr")
    copied += _copy(
        SRC / "postprocess", POSTPROCESS_MODULES,
        PLUGIN_DIR / "worker" / "ori_core" / "postprocess",
    )
    for item in copied:
        print(f"[OK] {item.relative_to(PLUGIN_DIR)} ({item.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
