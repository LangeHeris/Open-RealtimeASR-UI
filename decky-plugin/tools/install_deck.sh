#!/usr/bin/env bash
# 把本目录（decky-plugin）安装/更新到 Decky Loader：
#   bash decky-plugin/tools/install_deck.sh
# 然后在 Deck 的 Decky 菜单里重载插件（或重启 plugin_loader）。
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${DECKY_PLUGINS_DIR:-$HOME/homebrew/plugins}/ori-deck"

mkdir -p "$DEST"
cp -f "$SRC/plugin.json" "$SRC/main.py" "$SRC/package.json" "$DEST/"
rm -rf "$DEST/backend" "$DEST/worker"
cp -R "$SRC/backend" "$DEST/backend"
cp -R "$SRC/worker" "$DEST/worker"
find "$DEST" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$DEST" -name '*.pyc' -delete 2>/dev/null || true

if [ -d "$SRC/dist" ]; then
  rm -rf "$DEST/dist"
  cp -R "$SRC/dist" "$DEST/dist"
else
  echo "[WARN] 缺少 dist/：先在开发机执行 npm install && npm run build" >&2
fi

if [ -d "$SRC/bin" ]; then
  rm -rf "$DEST/bin"
  cp -R "$SRC/bin" "$DEST/bin"
  chmod +x "$DEST/bin"/* 2>/dev/null || true
fi

echo "[OK] 已安装到：$DEST"
echo "     在 Decky 菜单中重载插件，或执行：sudo systemctl restart plugin_loader.service"
echo "     首次使用请在 QAM 点「安装识别依赖（numpy / websockets）」。"
