# edge-node-mcp

An MCP server that runs on a phone and exposes its on-device models and accelerator to an AI agent over a private Tailscale network.

> **Status:** Working prototype.
>
> **Family:** Agent tooling

## What it exposes

Device status, on-device RAG and embeddings, image classification on the phone's accelerator, local LLM generation, sandboxed file tools and an optional guarded shell (off by default).

## Run it

1. Copy `.env.example` to `.env` and set `EDGE_TOKEN`. Bind to the phone's tailnet address, never `0.0.0.0`.
2. Follow [docs/README_EDGE.md](docs/README_EDGE.md) to install the Python env on the phone and start `src/run_edge_node.sh`.
3. Connect a client as in [docs/CONNECT.md](docs/CONNECT.md); `examples/` has a client config and a test client.

Safe by default: bearer-token auth, tailnet-only bind, shell disabled, files sandboxed.
