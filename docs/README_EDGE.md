# edge-node — MCP server turning the Pixel 10a into a capability endpoint

A Python MCP server (streamable-HTTP) that runs in **Termux → proot** on the phone and exposes the
device's real capabilities (status, on-device RAG, CPU embeddings, TPU CNN classify, local LLM
generation, a guarded shell, sandboxed files) to a **remote Claude Code over Tailscale**. Safe by
default: bearer-token auth, bound to the tailnet interface, shell disabled, files sandboxed.

## 1. Install (in the proot)
The server needs its own Python env (the existing `ragenv` got corrupted by `uv`'s copy-mode on this
filesystem; use **pip**, which writes files correctly here):
```bash
uv venv --seed --python 3.11 /root/edgenv
/root/edgenv/bin/python -m pip install "mcp[cli]" uvicorn starlette fastembed numpy
# classify_image only: also `pip install ai-edge-litert pillow` (see §6)
```
`edge_node.py` imports `rag_cli.py` (already on the phone) for embeddings + generation — it does not
reimplement them. If fastembed/numpy can't import, RAG tools return a clear error and the rest still serve.

## 2. Configure (env — all have defaults in run_edge_node.sh)
| Var | Meaning |
|---|---|
| `EDGE_TOKEN` | **required** bearer secret (defense-in-depth behind Tailscale ACLs) |
| `EDGE_BIND_HOST` | phone's **tailnet IP** (100.x). Never `0.0.0.0` without a tunnel. Empty → auto-detect, else 127.0.0.1 |
| `EDGE_BIND_PORT` | default 8765 |
| `EDGE_FILE_ROOT` | sandbox root for file tools (default `~/edge_files`) |
| `EDGE_SHELL_ENABLE` | `0` (default, shell refused) / `1` to enable the guarded shell |
| `RAG_SCRIPTS_DIR`, `LLM_DIR` | where `rag_cli.py` + `litert_lm_main` live |
| `MOBILENET_TFLITE`, `EDGETPU_DELEGATE_LIB`, `MOBILENET_LABELS` | classify_image config — **confirm these** (§6) |

## 3. Run (wake-lock + auto-restart)
```bash
# edit the env block at the top of run_edge_node.sh first (EDGE_TOKEN, EDGE_BIND_HOST)
bash /data/data/com.termux/files/home/llm/run_edge_node.sh
```
It acquires `termux-wake-lock` (survives screen-off), supervises the process (restart on crash/OOM),
and releases the wake-lock on exit. For hands-off boot, wrap it in `termux-services` if installed.

## 4. Tailscale (the mesh / "moshable" property)
- Install the **Tailscale app** on the phone and `tailscale up`; note its **MagicDNS name**
  (e.g. `<PHONE-MAGICDNS>.tailnet-xxxx.ts.net`) and tailnet IP (`100.x.y.z`).
- Set `EDGE_BIND_HOST` to that 100.x IP so the server listens only on the mesh.
- Tailscale's WireGuard/UDP transport **survives the phone roaming Wi-Fi↔cellular and changing IPs** —
  the desktop keeps using the one stable MagicDNS name regardless (the mosh-like property).
- Tailscale **ACLs are the primary access boundary**; the bearer token is defense in depth.

## 5. Connect Claude Code — two paths
**A) Desktop Claude Code → phone directly (preferred, stays private):** no public exposure; CC reaches
the phone over the tailnet.
```bash
claude mcp add --transport http edge-node \
  http://<PHONE-MAGICDNS>:8765/mcp \
  --header "Authorization: Bearer <EDGE_TOKEN>"
```
or drop `mcp.client.json` in as `.mcp.json` (fill in MagicDNS + token). Then ask CC to call
`device_status` / `rag_search`.

**B) claude.ai / Claude Desktop custom connector (optional, wider exposure):** these connect from
Anthropic's cloud, so the server needs **public HTTPS**. Expose it with `tailscale funnel 8765`
(or a Cloudflare tunnel), then in claude.ai go **Customize → Connectors → add custom connector** with
the public `https://…/mcp` URL + the bearer header. This widens exposure vs. path A — prefer A.

## 6. classify_image — CONFIRM YOUR PATHS ⚠️
This is the one tool whose exact local invocation you must verify on your device:
- Point `MOBILENET_TFLITE` at your int8 MobileNet (default uses the one in `LLM_DIR`).
- The TPU path needs a tflite Python runtime **with an NNAPI/EdgeTPU delegate**. Install
  `ai-edge-litert` (or `tflite-runtime`) + `pillow`. Set `EDGETPU_DELEGATE_LIB` to your delegate `.so`
  if you have one; otherwise it runs **CPU XNNPACK** and says so.
- The tool **reports which delegate actually ran** (`delegate` field). The measured 20× TPU path was
  via the C++ `benchmark_model --use_nnapi --nnapi_accelerator_name=google-edgetpu`; reaching that
  exact path from Python may need delegate tuning — verify, and treat the model/delegate paths as
  config you confirm. **Never** run a transformer/LLM on the TPU (measured dead end).

## 7. Tools (what the remote Claude sees)
- `device_status()` — battery/thermal/load/uptime + which backends are live. Check headroom before heavy decode.
- `rag_search(query,k,agent)` — retrieval only (no LLM, cheap). `agent=True` = MMR diverse.
- `rag_ask(question,backend,agent)` — on-device grounded generation.
- `rag_index(folder)` — (re)build the index over .txt/.md.
- `embed_texts(texts,normalize)` — CPU BGE-small vectors.
- `classify_image(image_path,top_k)` — MobileNet on TPU/CPU (see §6).
- `generate_local(prompt,backend)` — raw on-device LLM.
- `run_shell(command,timeout)` — guarded; disabled unless `EDGE_SHELL_ENABLE=1`.
- `read_file/write_file/list_dir/search_files` — sandboxed under `EDGE_FILE_ROOT`.

## 8. Known constraints (measured on this device — do not re-litigate)
- LLMs → GPU only, q8 `.litertlm`; **decode is thermally unstable** (~16 cold → ~11 warm tok/s) — call
  `device_status` first. CNNs → TPU (~20×). LLM/embeddings/diffusion-on-TPU are **measured dead ends**.
- `litert_lm_main` pays ~9–14 s init per launch; `rag_ask`/`generate_local` reflect that in `seconds`.
- Inside the proot sandbox, **battery/thermal sysfs is often unreadable** → `device_status` returns null
  for those with a note (install `termux-api` / run from native Termux to populate them). Not a crash.
