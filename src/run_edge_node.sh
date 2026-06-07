#!/data/data/com.termux/files/usr/bin/bash
# run_edge_node.sh — start the edge-node MCP server with wake-lock + auto-restart supervision.
# Run from the PROOT shell (where edgenv + edge_node.py live). Edit the env block below.
set -u

# ───────── env (EDIT THESE) ─────────
export EDGE_TOKEN="${EDGE_TOKEN:-CHANGE-ME-to-a-long-random-secret}"   # REQUIRED
export EDGE_BIND_HOST="${EDGE_BIND_HOST:-}"        # phone's TAILNET ip (100.x.y.z). Empty -> auto-detect below.
export EDGE_BIND_PORT="${EDGE_BIND_PORT:-8765}"
export EDGE_FILE_ROOT="${EDGE_FILE_ROOT:-/data/data/com.termux/files/home/edge_files}"
export EDGE_SHELL_ENABLE="${EDGE_SHELL_ENABLE:-0}"
export RAG_SCRIPTS_DIR="${RAG_SCRIPTS_DIR:-/data/data/com.termux/files/home/llm}"
export LLM_DIR="${LLM_DIR:-/data/data/com.termux/files/home/llm}"
export MOBILENET_TFLITE="${MOBILENET_TFLITE:-$LLM_DIR/mobilenet_v1_1.0_224_quant.tflite}"
export EDGETPU_DELEGATE_LIB="${EDGETPU_DELEGATE_LIB:-}"                 # confirm your NNAPI/EdgeTPU delegate .so
export TOKENIZERS_PARALLELISM=false
export ORT_LOGGING_LEVEL=3

PY=/root/edgenv/bin/python
SRV=/data/data/com.termux/files/home/llm/edge_node.py
WAKELOCK=/data/data/com.termux/files/usr/bin/termux-wake-lock
WAKEUNLOCK=/data/data/com.termux/files/usr/bin/termux-wake-unlock

# auto-detect tailnet IP if not set (best effort; tailscale is android-side, may not be visible in proot)
if [ -z "$EDGE_BIND_HOST" ]; then
  EDGE_BIND_HOST=$(ip -4 addr 2>/dev/null | grep -oE '100\.[0-9]+\.[0-9]+\.[0-9]+' | head -1)
  [ -z "$EDGE_BIND_HOST" ] && EDGE_BIND_HOST=127.0.0.1 && \
    echo "[warn] no tailnet 100.x iface seen in proot -> binding 127.0.0.1. Set EDGE_BIND_HOST to your phone's tailnet IP for mesh access." >&2
  export EDGE_BIND_HOST
fi

[ "$EDGE_TOKEN" = "CHANGE-ME-to-a-long-random-secret" ] && \
  echo "[warn] EDGE_TOKEN is the default placeholder — set a real secret!" >&2

# wake-lock so the phone keeps serving while screen-off (best effort)
"$WAKELOCK" 2>/dev/null && echo "[edge-node] wake-lock acquired" || echo "[edge-node] (no termux-wake-lock; continuing)"
cleanup(){ "$WAKEUNLOCK" 2>/dev/null; echo "[edge-node] stopped"; exit 0; }
trap cleanup INT TERM

echo "[edge-node] supervisor up — host=$EDGE_BIND_HOST port=$EDGE_BIND_PORT shell=$EDGE_SHELL_ENABLE"
while true; do
  "$PY" "$SRV"
  code=$?
  echo "[edge-node] exited (code $code) — restarting in 2s" >&2
  sleep 2
done
