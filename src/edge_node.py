#!/usr/bin/env python3
"""edge-node — MCP server exposing a Pixel 10a (Tensor G4 / Mali / Darwinn TPU, GrapheneOS,
Termux+proot) as capability tools for a remote Claude Code over a Tailscale mesh.

Transport: MCP streamable-HTTP (FastMCP) behind a bearer-token ASGI gate, served by uvicorn,
bound to the tailnet interface (NOT 0.0.0.0). Reuses rag_cli for embeddings + generation.

Run via run_edge_node.sh (sets env, wake-lock, restart supervisor). See README_EDGE.md.
"""
import os, sys, glob, time, json, signal, subprocess, fnmatch, shutil

# ───────────────────────────── config (env, defaults here) ─────────────────────────────
EDGE_TOKEN        = os.environ.get("EDGE_TOKEN")                       # REQUIRED (fail fast)
EDGE_BIND_HOST    = os.environ.get("EDGE_BIND_HOST", "127.0.0.1")      # set to phone's tailnet IP
EDGE_BIND_PORT    = int(os.environ.get("EDGE_BIND_PORT", "8765"))
EDGE_FILE_ROOT    = os.path.realpath(os.environ.get("EDGE_FILE_ROOT",
                       "/data/data/com.termux/files/home/edge_files"))
EDGE_SHELL_ENABLE = os.environ.get("EDGE_SHELL_ENABLE", "0") == "1"
EDGE_SHELL_TIMEOUT= int(os.environ.get("EDGE_SHELL_TIMEOUT", "60"))
RAG_SCRIPTS_DIR   = os.environ.get("RAG_SCRIPTS_DIR", "/data/data/com.termux/files/home/llm")
LLM_DIR           = os.environ.get("LLM_DIR", "/data/data/com.termux/files/home/llm")
MOBILENET_TFLITE  = os.environ.get("MOBILENET_TFLITE",
                       os.path.join(LLM_DIR, "mobilenet_v1_1.0_224_quant.tflite"))
MOBILENET_LABELS  = os.environ.get("MOBILENET_LABELS",
                       os.path.join(LLM_DIR, "labels_mobilenet_quant_v1_224.txt"))
EDGETPU_DELEGATE_LIB = os.environ.get("EDGETPU_DELEGATE_LIB", "")      # e.g. a libnnapi/edgetpu delegate .so
MAX_STREAM        = 32 * 1024                                          # shell output cap per stream

if not EDGE_TOKEN:
    sys.exit("FATAL: EDGE_TOKEN is unset. Export a strong secret before starting (see README_EDGE.md).")

# ───────────────────────────── reuse rag_cli (LAZY — keep startup fast) ──────────────────
# Importing rag_cli pulls fastembed/onnxruntime (~10-15s). Doing that at boot makes the server
# slow to bind, which lets Android's phantom-process killer kill it mid-startup. So defer it:
# the server binds in ~2s, and fastembed loads on the first RAG call instead.
sys.path.insert(0, RAG_SCRIPTS_DIR)
RAG_OK, RAG_ERR = None, ""               # tri-state: None=not loaded yet, True/False after first use
rag_cli = None
np = None
IDX_VEC_PATH = os.path.join(LLM_DIR, "rag_index.npy")   # known path; checked without importing rag_cli

def _ensure_rag():
    """Lazy-load numpy+rag_cli on first RAG call. Returns None on success, or an error dict."""
    global RAG_OK, RAG_ERR, rag_cli, np
    if RAG_OK is None:
        try:
            import numpy as _np
            import rag_cli as _rc          # embedder, chunk, retrieve, build_prompt, run_llm, IDX_*
            np, rag_cli, RAG_OK = _np, _rc, True
        except Exception as e:
            RAG_OK, RAG_ERR = False, repr(e)
    return None if RAG_OK else {"error": f"RAG deps unavailable: {RAG_ERR}. Install fastembed+numpy."}

def _need_rag():
    return _ensure_rag()

# ───────────────────────────── helpers ─────────────────────────────
def _truncate(s: str):
    b = s.encode("utf-8", "replace")
    if len(b) <= MAX_STREAM:
        return s, False
    return b[:MAX_STREAM].decode("utf-8", "ignore"), True

def _safe_path(path: str) -> str:
    """Resolve `path` under EDGE_FILE_ROOT; raise if it escapes (.. or symlink). Returns realpath."""
    candidate = path if os.path.isabs(path) else os.path.join(EDGE_FILE_ROOT, path)
    rp = os.path.realpath(candidate)
    root = EDGE_FILE_ROOT
    if rp != root and not rp.startswith(root + os.sep):
        raise PermissionError(f"path escapes sandbox EDGE_FILE_ROOT={root}")
    return rp

def _read_first(*paths):
    for p in paths:
        try:
            with open(p) as f:
                return f.read().strip()
        except Exception:
            continue
    return None

def _hottest_thermal():
    temps = []
    for t in glob.glob("/sys/class/thermal/thermal_zone*/temp") + \
             glob.glob("/sys/devices/virtual/thermal/thermal_zone*/temp"):
        v = _read_first(t)
        if v and v.lstrip("-").isdigit():
            milli = int(v)
            temps.append(milli / 1000.0 if abs(milli) > 1000 else float(milli))
    return max(temps) if temps else None

def _battery():
    # best: termux-battery-status (Termux:API); not available in proot/without termux-api -> None
    exe = shutil.which("termux-battery-status")
    if exe:
        try:
            out = subprocess.run([exe], capture_output=True, text=True, timeout=8).stdout
            d = json.loads(out)
            return {"percent": d.get("percentage"), "status": d.get("status"), "source": "termux-api"}
        except Exception:
            pass
    pct = _read_first("/sys/class/power_supply/battery/capacity")
    st  = _read_first("/sys/class/power_supply/battery/status")
    if pct is not None:
        return {"percent": int(pct) if pct.isdigit() else pct, "status": st, "source": "sysfs"}
    return {"percent": None, "status": None, "source": "unavailable (install termux-api or run probe from native Termux)"}

# ───────────────────────────── MCP server + tools ─────────────────────────────
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
# FastMCP's DNS-rebinding protection rejects non-localhost Host headers with 421. Clients reach us by
# tailnet IP / MagicDNS / funnel under varying Host headers, and the real boundaries are Tailscale ACLs
# + the bearer token — so default the host check OFF. Set EDGE_ALLOWED_HOSTS="h1:port,h2" to re-enable
# strict allow-listing (e.g. "<PHONE-MAGICDNS>:8765,<PHONE-TAILNET-IP>:8765").
_allowed = os.environ.get("EDGE_ALLOWED_HOSTS", "").strip()
if _allowed and _allowed != "*":
    _sec = TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                     allowed_hosts=[h.strip() for h in _allowed.split(",") if h.strip()],
                                     allowed_origins=["*"])
else:
    _sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
mcp = FastMCP("edge-node", transport_security=_sec)

# ---- Status ----
@mcp.tool()
def device_status() -> dict:
    """Report phone battery %, charge state, hottest thermal-zone temp (°C), load/uptime, and which
    backends look live (litert_lm_main, RAG index, EdgeTPU libs). USE THIS before heavy decode — decode
    is thermally unstable (~16 tok/s cold drops to ~11 warm). Some readings are unavailable inside the
    proot sandbox and report null with a note; that is expected, not a crash."""
    return {
        "battery": _battery(),
        "thermal_c": _hottest_thermal(),
        "loadavg": (_read_first("/proc/loadavg") or "").split()[:3] or None,
        "uptime_s": float((_read_first("/proc/uptime") or "0").split()[0] or 0),
        "backends": {
            "llm_litert_gpu":  os.path.exists(os.path.join(LLM_DIR, "litert_lm_main")),
            "rag_index":       os.path.exists(IDX_VEC_PATH),
            "rag_deps":        ("loaded" if RAG_OK else "failed" if RAG_OK is False else "lazy-not-loaded"),
            "tpu_edgetpu_lib": os.path.exists("/vendor/lib64/libedgetpu_litert.so"),
            "mobilenet_model": os.path.exists(MOBILENET_TFLITE),
        },
        "notes": (f"RAG degraded: {RAG_ERR}" if RAG_OK is False else None),
    }

# ---- RAG ----
@mcp.tool()
def rag_search(query: str, k: int = 4, agent: bool = False) -> dict:
    """Retrieve the top-k most relevant indexed chunks for `query` — retrieval ONLY, no LLM (cheap, no
    decode cost). Use when the remote caller wants to reason over the chunks itself. agent=True uses MMR
    diverse retrieval. Returns {results:[{score, source, text}]}."""
    err = _need_rag()
    if err: return err
    hits = rag_cli.retrieve(query, k=k, agent=agent)
    return {"results": [{"score": float(s), "source": m.get("src"), "text": c} for s, c, m in hits]}

@mcp.tool()
def rag_ask(question: str, backend: str = "auto", agent: bool = False) -> dict:
    """Answer `question` with on-device grounded generation (retrieve + LLM on the phone GPU/CPU).
    Use to delegate the whole RAG turn to the device. backend=auto|gpu|cpu (auto tries GPU then CPU).
    Returns {answer, sources[], backend, decode_tok_s, seconds}."""
    err = _need_rag()
    if err: return err
    hits = rag_cli.retrieve(question, k=rag_cli.TOPK, agent=agent)
    ans, used, dec, wall = rag_cli.run_llm(rag_cli.build_prompt(question, hits), backend)
    return {"answer": ans, "sources": sorted({m.get("src") for _, _, m in hits}),
            "backend": used, "decode_tok_s": dec, "seconds": round(wall, 2)}

@mcp.tool()
def rag_index(folder: str) -> dict:
    """(Re)build the RAG index over every .txt/.md under `folder` (CPU int8 embeddings, persisted).
    Returns {files, chunks, seconds}. Run this before rag_search/rag_ask on a new corpus."""
    err = _need_rag()
    if err: return err
    root = os.path.expanduser(folder)
    files = []
    for ext in ("*.txt", "*.md", "*.markdown", "*.text"):
        files += glob.glob(os.path.join(root, "**", ext), recursive=True)
    if not files:
        return {"error": f"no .txt/.md files under {root}"}
    chunks, meta = [], []
    for f in sorted(files):
        try:
            txt = open(f, encoding="utf-8", errors="ignore").read()
        except Exception:
            continue
        for j, c in enumerate(rag_cli.chunk(txt)):
            chunks.append(c); meta.append({"src": os.path.relpath(f, root), "chunk": j})
    t = time.time()
    vecs = np.array(list(rag_cli.embedder().embed(chunks)), dtype=np.float32)
    vecs /= (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9)
    np.save(rag_cli.IDX_VEC, vecs)
    json.dump({"chunks": chunks, "meta": meta, "model": rag_cli.EMB_NAME}, open(rag_cli.IDX_META, "w"))
    return {"files": len(files), "chunks": len(chunks), "seconds": round(time.time() - t, 2)}

# ---- Embeddings ----
@mcp.tool()
def embed_texts(texts: list[str], normalize: bool = True) -> dict:
    """Embed a list of strings with CPU BGE-small (BAAI/bge-small-en-v1.5). Returns {model, dim, vectors}.
    Use for client-side semantic search/clustering without putting an LLM on the device."""
    err = _need_rag()
    if err: return err
    vecs = np.array(list(rag_cli.embedder().embed(list(texts))), dtype=np.float32)
    if normalize:
        vecs /= (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9)
    return {"model": rag_cli.EMB_NAME, "dim": int(vecs.shape[1]) if vecs.size else 0,
            "vectors": vecs.tolist()}

# ---- Vision / CNN on the TPU ----
@mcp.tool()
def classify_image(image_path: str, top_k: int = 5) -> dict:
    """Classify an image PURELY on the Pixel's Darwinn EdgeTPU. Converts the image to a 220x224
    BMP and runs MobileNet-v1 through a prebuilt label_image binary pinned to the NNAPI
    'google-edgetpu' accelerator with the NNAPI CPU device DISABLED — so inference runs on the
    TPU or fails loudly (never silent CPU fallback). Returns {results:[{label,score,index}],
    delegate, backend, avg_ms, model}. ~1.4 ms/inference (≈20x CPU)."""
    import os, re, subprocess
    from PIL import Image
    try:
        bmp_path = "/data/data/com.termux/files/home/edge_files/_classify.bmp"
        Image.open(image_path).convert("RGB").resize((224, 224)).save(bmp_path)
        env = {**os.environ, "LD_LIBRARY_PATH": "/vendor/lib64:.:./"}
        result = subprocess.run(
            ["./label_image",
             "-m", "mobilenet_v1_1.0_224_quant.tflite",
             "-i", bmp_path,
             "-l", "labels_mobilenet_quant_v1_224.txt",
             "--use_nnapi=true",
             "--nnapi_accelerator_name=google-edgetpu",
             "--disable_nnapi_cpu=true",
             "-c", "10"],
            cwd="/data/data/com.termux/files/home/llm",
            env=env, capture_output=True, text=True, timeout=60)
        output = result.stdout + result.stderr
        # PURE-TPU GUARD: no silent CPU fallback
        if "Applied NNAPI delegate" not in output:
            return {"error": "EdgeTPU delegate not applied (not pure TPU)", "detail": output[-500:]}
        results = []
        for line in output.splitlines():
            m = re.search(r"(\d+\.\d+): (\d+) (.*)", line)
            if m:
                score, idx, label = m.groups()
                results.append({"label": label.strip(), "score": float(score), "index": int(idx)})
        results = sorted(results, key=lambda x: x["score"], reverse=True)[:top_k]
        avg = re.search(r"average time: (\d+\.\d+) ms", output)
        return {
            "results": results,
            "delegate": "google-edgetpu (NNAPI, cpu-disabled)",
            "backend": "edgetpu",
            "avg_ms": float(avg.group(1)) if avg else None,
            "model": "mobilenet_v1_1.0_224_quant.tflite",
        }
    except Exception as e:
        return {"error": repr(e)}


@mcp.tool()
def generate_local(prompt: str, backend: str = "auto") -> dict:
    """Generate text fully on the phone (litert_lm_main, GPU/CPU). Thin wrap of the device LLM for
    'do this on my hardware' delegation. backend=auto|gpu|cpu. Returns {text, backend, decode_tok_s, seconds}.
    Decode is slow+thermal (~11–16 tok/s); prefer short outputs / long context."""
    err = _need_rag()
    if err: return err
    ans, used, dec, wall = rag_cli.run_llm(prompt, backend)
    return {"text": ans, "backend": used, "decode_tok_s": dec, "seconds": round(wall, 2)}

# ---- Shell (guarded) ----
import re
_DENY = re.compile(r"(rm\s+-rf\s+/(?!\w)|:\(\)\s*\{|mkfs|dd\s+.*of=/dev/|>\s*/dev/sd|"
                   r"\bshutdown\b|\breboot\b|\bhalt\b|\bpoweroff\b|chmod\s+-R\s+000\s+/)", re.I)

@mcp.tool()
def run_shell(command: str, timeout: int = 60) -> dict:
    """Run a shell command in the phone's proot. DISABLED unless EDGE_SHELL_ENABLE=1. Enforces a timeout,
    a 32 KB/stream output cap, and a denylist of destructive commands (rm -rf /, mkfs, raw dd, fork bombs,
    shutdown/reboot). Returns {stdout, stderr, exit_code, truncated}."""
    if not EDGE_SHELL_ENABLE:
        return {"error": "shell disabled (set EDGE_SHELL_ENABLE=1 to enable)"}
    if _DENY.search(command):
        return {"error": "refused: command matches destructive denylist"}
    to = min(int(timeout), EDGE_SHELL_TIMEOUT)
    try:
        p = subprocess.run(["bash", "-lc", command], capture_output=True, text=True, timeout=to)
        so, st = _truncate(p.stdout); se, et = _truncate(p.stderr)
        return {"stdout": so, "stderr": se, "exit_code": p.returncode, "truncated": st or et}
    except subprocess.TimeoutExpired:
        return {"error": f"timeout after {to}s", "exit_code": 124, "truncated": False}

# ---- Files (sandboxed under EDGE_FILE_ROOT) ----
@mcp.tool()
def read_file(path: str, max_bytes: int = 1_000_000) -> dict:
    """Read a file under EDGE_FILE_ROOT (paths outside the sandbox are refused). Returns {path, bytes,
    truncated, content}."""
    try: rp = _safe_path(path)
    except PermissionError as e: return {"error": str(e)}
    if not os.path.isfile(rp): return {"error": "not a file"}
    with open(rp, "rb") as f: data = f.read(max_bytes + 1)
    trunc = len(data) > max_bytes
    return {"path": rp, "bytes": min(len(data), max_bytes), "truncated": trunc,
            "content": data[:max_bytes].decode("utf-8", "replace")}

@mcp.tool()
def write_file(path: str, content: str) -> dict:
    """Write text to a file under EDGE_FILE_ROOT (creating parent dirs). Paths outside the sandbox are
    refused. Returns {path, bytes_written}."""
    try: rp = _safe_path(path)
    except PermissionError as e: return {"error": str(e)}
    os.makedirs(os.path.dirname(rp), exist_ok=True)
    with open(rp, "w", encoding="utf-8") as f: f.write(content)
    return {"path": rp, "bytes_written": len(content.encode("utf-8"))}

@mcp.tool()
def list_dir(path: str = ".") -> dict:
    """List entries of a directory under EDGE_FILE_ROOT. Returns {path, entries:[{name, type, size}]}."""
    try: rp = _safe_path(path)
    except PermissionError as e: return {"error": str(e)}
    if not os.path.isdir(rp): return {"error": "not a directory"}
    out = []
    for name in sorted(os.listdir(rp)):
        fp = os.path.join(rp, name)
        out.append({"name": name, "type": "dir" if os.path.isdir(fp) else "file",
                    "size": os.path.getsize(fp) if os.path.isfile(fp) else None})
    return {"path": rp, "entries": out}

@mcp.tool()
def search_files(glob_pattern: str, contains: str = None) -> dict:
    """Find files under EDGE_FILE_ROOT matching a glob (e.g. '**/*.py'), optionally filtering to those
    whose text contains a substring. Returns {matches:[path,...]}."""
    matches = []
    base = EDGE_FILE_ROOT
    for fp in glob.glob(os.path.join(base, glob_pattern), recursive=True):
        try: rp = _safe_path(fp)
        except PermissionError: continue
        if not os.path.isfile(rp): continue
        if contains:
            try:
                if contains not in open(rp, encoding="utf-8", errors="ignore").read():
                    continue
            except Exception:
                continue
        matches.append(os.path.relpath(rp, base))
    return {"matches": sorted(matches)[:500]}

# ───────────────────────────── bearer-auth ASGI gate + uvicorn ─────────────────────────────
class BearerGate:
    """Pure-ASGI middleware: require `Authorization: Bearer <EDGE_TOKEN>` on HTTP; pass lifespan through.
    Pure ASGI (not BaseHTTPMiddleware) so streamable-HTTP/SSE streaming isn't buffered/broken."""
    def __init__(self, app, token): self.app, self.token = app, token
    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            hdrs = dict(scope.get("headers") or [])
            if hdrs.get(b"authorization", b"").decode() != f"Bearer {self.token}":
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return
        await self.app(scope, receive, send)

def main():
    import uvicorn
    app = BearerGate(mcp.streamable_http_app(), EDGE_TOKEN)   # MCP endpoint mounted at /mcp
    print(f"[edge-node] serving MCP on http://{EDGE_BIND_HOST}:{EDGE_BIND_PORT}/mcp "
          f"(shell={'on' if EDGE_SHELL_ENABLE else 'off'}, rag={'ok' if RAG_OK else 'degraded'}, "
          f"file_root={EDGE_FILE_ROOT})", flush=True)
    os.makedirs(EDGE_FILE_ROOT, exist_ok=True)
    uvicorn.run(app, host=EDGE_BIND_HOST, port=EDGE_BIND_PORT, log_level="info")

if __name__ == "__main__":
    main()
