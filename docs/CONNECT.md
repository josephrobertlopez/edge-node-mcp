# Connect your desktop Claude Code to the phone edge-node

What your desktop needs to talk to the `edge-node` MCP server running on the Pixel. The server
runs **on the phone**; your desktop is just an MCP client over the Tailscale mesh.

## Prerequisites
1. **Tailscale on both** desktop and phone, same tailnet, both `up`. Note the phone's **MagicDNS
   name** (e.g. `<PHONE-MAGICDNS>.tailnet-xxxx.ts.net`) — that's your stable connection target (it keeps
   working as the phone roams Wi-Fi↔cellular).
2. The **server running on the phone**: `bash run_edge_node.sh` (it must bind the phone's tailnet
   IP — set `EDGE_BIND_HOST` to the phone's `100.x` address, not 127.0.0.1).
3. The **same `EDGE_TOKEN`** secret on both ends (you set it in `run_edge_node.sh`; you pass it here).

## Wire it into Claude Code (preferred — private, no public exposure)
```bash
claude mcp add --transport http edge-node \
  http://<PHONE-MAGICDNS>:8765/mcp \
  --header "Authorization: Bearer <EDGE_TOKEN>"
```
…or drop `mcp.client.json` into your project as `.mcp.json` (fill in MagicDNS + token). Then in
Claude Code just ask it to call `device_status` or `rag_search`.

## Verify the connection first (optional, no Claude needed)
```bash
pip install mcp
EDGE_URL=http://<PHONE-MAGICDNS>:8765/mcp EDGE_TOKEN=<your-token> python test_edge_client.py
# -> prints the tool list + a device_status reading if the mesh + auth are good
```

## The 12 tools your desktop will see
`device_status` · `rag_search` · `rag_ask` · `rag_index` · `embed_texts` · `classify_image` ·
`generate_local` · `run_shell` (off by default) · `read_file` · `write_file` · `list_dir` · `search_files`

## claude.ai / Claude Desktop custom connector (optional, wider exposure)
Those connect from Anthropic's cloud, so the server needs **public HTTPS**: on the phone run
`tailscale funnel 8765` (or a Cloudflare tunnel), then in claude.ai go **Customize → Connectors →
add custom connector** with the public `https://…/mcp` URL + the bearer header. This widens
exposure vs. the direct path above — prefer the direct path.

## Troubleshooting
- **401** → token mismatch (client header ≠ server `EDGE_TOKEN`).
- **connection refused / timeout** → server not bound on the tailnet IP, or Tailscale down on one
  side, or wrong MagicDNS/port. Confirm `tailscale ping <phone>` works from the desktop.
- **server keeps dying on the phone** → Android's phantom-process killer; on the phone run once:
  `adb shell settings put global settings_enable_monitor_phantom_procs false` (on-device adb), then
  restart `run_edge_node.sh`.
- **battery/thermal show null in `device_status`** → expected inside proot; install `termux-api`
  on the phone to populate them.
