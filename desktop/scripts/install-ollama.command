#!/bin/bash
# Optional standalone installation, never invoked by the app, its build, or other installers.
set -euo pipefail
umask 077
if [[ "$(uname -sm)" != "Darwin arm64" ]]; then
    echo "需要 Apple Silicon Mac。"
    exit 1
fi
target="$HOME/Applications/Ollama.app"
if [[ -d /Applications/Ollama.app ]]; then target=/Applications/Ollama.app; fi
if [[ ! -d "$target" ]]; then
    echo "下载官方 Ollama 安装包，验证 macOS 签名后安装至个人应用目录。"
    mkdir -p "$HOME/Applications"
    work="$(mktemp -d "${TMPDIR:-/tmp}/stn-ollama.XXXXXXXX")"
    curl --proto '=https' --proto-redir '=https' --fail --location --progress-bar --retry 2 \
        https://ollama.com/download/Ollama.dmg --output "$work/Ollama.dmg"
    mkdir "$work/volume"
    hdiutil attach -readonly -nobrowse -mountpoint "$work/volume" "$work/Ollama.dmg"
    trap 'hdiutil detach "$work/volume" >/dev/null || true' EXIT
    app="$work/volume/Ollama.app"
    codesign --verify --deep --strict "$app"
    spctl --assess --type execute "$app"
    [[ ! -e "$target" && ! -L "$target" ]] || { echo "目标已存在，停止安装。"; exit 1; }
    ditto "$app" "$target"
    hdiutil detach "$work/volume"
    trap - EXIT
    rm "$work/Ollama.dmg"
    rmdir "$work/volume" 2>/dev/null || true
    rmdir "$work" 2>/dev/null || true
fi
codesign --verify --deep --strict "$target"
export OLLAMA_HOST=http://127.0.0.1:11434
echo "正在启动 Ollama。如首次启动出现系统确认，请在 Mac 上完成；可以选择保留在个人应用目录。"
open "$target"
for ((i=0;i<90;i++)); do
    if curl -fs --max-time 2 --noproxy '*' "$OLLAMA_HOST/api/version" >/dev/null; then break; fi
    sleep 2
done
curl -fsS --max-time 5 --noproxy '*' "$OLLAMA_HOST/api/version"
echo
# First launch can move the bundle from ~/Applications to /Applications.
# Resolve the signed bundle after startup, even when the CLI isn't on PATH.
run_ollama() {
    local app cli
    for app in /Applications/Ollama.app "$HOME/Applications/Ollama.app"; do
        cli="$app/Contents/Resources/ollama"
        if [[ -x "$cli" ]]; then
            codesign --verify --deep --strict "$app"
            "$cli" "$@"
            return
        fi
    done
    echo "无法找到 Ollama 命令行工具。请确认应用已完成首次启动，再重试。" >&2
    return 1
}
echo "正在下载 qwen3.5:9b（约 6.6 GB），已有文件将复用。"
run_ollama pull qwen3.5:9b
run_ollama list
run_ollama show qwen3.5:9b
echo "已在本机核验模型。打开研究工作台 → 数据与模型 → 检测 Ollama。"
