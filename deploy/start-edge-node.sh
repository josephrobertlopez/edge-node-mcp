#!/data/data/com.termux/files/usr/bin/sh
# Termux:Boot autostart for the edge-node MCP server.
# Place at ~/.termux/boot/start-edge-node.sh (chmod +x). Requires the Termux:Boot app installed
# + battery optimization disabled for Termux. Phantom-process killer must also be disabled:
#   adb shell settings put global settings_enable_monitor_phantom_procs false
termux-wake-lock
sleep 15   # let Tailscale / network come up; the supervisor also retries if the bind isn't ready
proot-distro login ubuntu --shared-tmp -- bash -lc \
  'cd /data/data/com.termux/files/home/llm && \
   EDGE_TOKEN=CHANGE-ME-set-your-token \
   EDGE_BIND_HOST=<PHONE-TAILNET-IP> \
   EDGE_SHELL_ENABLE=1 \
   bash run_edge_node.sh' >> /data/data/com.termux/files/home/llm/logs/boot.log 2>&1
