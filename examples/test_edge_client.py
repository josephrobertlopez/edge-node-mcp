#!/usr/bin/env python3
"""Standalone smoke-test for the phone edge-node, runnable from your DESKTOP.
Verifies the Tailscale path + bearer auth + MCP handshake, lists tools, and reads device_status.

Install:  pip install mcp
Run:      EDGE_URL=http://<phone-magicdns>:8765/mcp EDGE_TOKEN=<your-token> python test_edge_client.py
"""
import os, sys, asyncio
try:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
except ImportError:
    sys.exit("pip install mcp")

URL = os.environ.get("EDGE_URL", "http://localhost:8765/mcp")
TOK = os.environ.get("EDGE_TOKEN")
if not TOK:
    sys.exit("set EDGE_TOKEN (same secret as the server)")

async def main():
    print(f"connecting to {URL} ...")
    async with streamablehttp_client(URL, headers={"Authorization": f"Bearer {TOK}"}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            print("OK — tools:", sorted(t.name for t in tools.tools))
            res = await s.call_tool("device_status", {})
            print("device_status:", (res.content[0].text if res.content else "<none>")[:400])

if __name__ == "__main__":
    asyncio.run(main())
