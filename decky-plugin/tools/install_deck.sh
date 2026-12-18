#!/usr/bin/env bash
# 把 decky-plugin 安装/更新到 Decky Loader，并顺手创建 worker 运行环境：
#   bash decky-plugin/tools/install_deck.sh
# 适用于 Steam Deck 桌面模式终端（deck 用户）。
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGINS_DIR="${DECKY_PLUGINS_DIR:-$HOME/homebrew/plugins}"
DEST="$PLUGINS_DIR/ori-deck"

run_priv() {
  if [ "${#PRIV[@]}" -gt 0 ]; then
    "${PRIV[@]}" "$@"
  else
    "$@"
  fi
}

if [ -d "$PLUGINS_DIR" ] && [ ! -w "$PLUGINS_DIR" ]; then
  PRIV=(sudo)
elif [ ! -d "$PLUGINS_DIR" ]; then
  mkdir -p "$PLUGINS_DIR" 2>/dev/null || PRIV=(sudo)
else
  PRIV=()
fi

run_priv mkdir -p "$DEST"
run_priv cp -f "$SRC/plugin.json" "$SRC/main.py" "$SRC/package.json" "$SRC/LICENSE" "$DEST/" 2>/dev/null \
  || run_priv cp -f "$SRC/plugin.json" "$SRC/main.py" "$SRC/package.json" "$DEST/"

run_priv rm -rf "$DEST/backend" "$DEST/worker"
run_priv cp -R "$SRC/backend" "$DEST/backend"
run_priv cp -R "$SRC/worker" "$DEST/worker"
run_priv find "$DEST" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
run_priv find "$DEST" -name '*.pyc' -delete 2>/dev/null || true

if [ -d "$SRC/dist" ]; then
  run_priv rm -rf "$DEST/dist"
  run_priv cp -R "$SRC/dist" "$DEST/dist"
else
  echo "[WARN] 缺少 dist/：先在开发机执行 npm install && npm run build" >&2
fi

if [ -d "$SRC/assets" ]; then
  run_priv rm -rf "$DEST/assets"
  run_priv cp -R "$SRC/assets" "$DEST/assets"
fi

if [ -d "$SRC/bin" ]; then
  run_priv rm -rf "$DEST/bin"
  run_priv cp -R "$SRC/bin" "$DEST/bin"
  run_priv chmod +x "$DEST/bin"/* 2>/dev/null || true
fi
run_priv chmod -R a+rX "$DEST" 2>/dev/null || true

echo "[OK] 插件已安装到：$DEST"

# worker 依赖：以 deck 用户建独立 venv（与 QAM「安装识别依赖」等价，可跳过）
VENV="$HOME/.local/share/ori-deck/worker-venv"
if [ "${ORI_DECK_SKIP_BOOTSTRAP:-0}" != "1" ] && [ ! -x "$VENV/bin/python" ]; then
  echo "[..] 正在创建 worker 运行环境并安装 numpy / websockets（首次约 1-3 分钟）"
  if command -v python3 >/dev/null 2>&1; then
    if python3 -m venv "$VENV"; then
      if ! "$VENV/bin/python" -m pip install --disable-pip-version-check --no-input \
          -r "$DEST/worker/requirements.txt"; then
        echo "[WARN] 依赖安装失败：稍后可在 QAM 点「安装识别依赖」重试" >&2
      fi
    else
      echo "[WARN] 创建 venv 失败（系统 python3 缺 venv 模块？）：稍后在 QAM 点「安装识别依赖」" >&2
    fi
  else
    echo "[WARN] 找不到 python3：稍后在 QAM 点「安装识别依赖」" >&2
  fi
elif [ -x "$VENV/bin/python" ]; then
  echo "[OK] worker 运行环境已存在：$VENV"
fi

if command -v systemctl >/dev/null 2>&1; then
  if sudo systemctl restart plugin_loader.service 2>/dev/null; then
    echo "[OK] 已重启 Decky plugin_loader"
  else
    echo "[提示] 请在 Decky 菜单重载插件，或执行：sudo systemctl restart plugin_loader.service"
  fi
fi

echo
echo "下一步："
echo "  1) 配置引擎/密钥/LLM/热键（二选一）："
echo "     - 游戏模式 QAM -> Decky -> ORI Deck 填写并点「保存配置」；或"
echo "     - 桌面模式编辑 ~/.config/ori-deck/config.json 后重启 plugin_loader"
echo "  2) 桌面模式打开任意输入框（浏览器/文本编辑器），按住所选 Deck 手柄按键（背键/肩键/触摸板）说话，松手自动粘贴。"
echo "     触发键直接监听内置手柄原始输入，无需在 Steam 控制器布局里映射成键盘键。"
