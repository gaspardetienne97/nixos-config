# Hardening shared by the Hermes gateway, second-brain-init and the
# vault-mcp units (one list, no drift). It tightens the hermes-agent module's
# own (ProtectSystem=strict, writable stateDir/workingDirectory,
# ProtectHome=false); the terminal tool runs in the gateway's sandbox, so
# these limits bind the agent too.
{ lib }:
{
  ProtectHome = lib.mkForce true;
  PrivateDevices = true;
  ProtectProc = "invisible";
  ProtectKernelTunables = true;
  ProtectKernelModules = true;
  ProtectKernelLogs = true;
  ProtectControlGroups = true;
  ProtectClock = true;
  ProtectHostname = true;
  RestrictNamespaces = true;
  RestrictRealtime = true;
  RestrictSUIDSGID = true;
  LockPersonality = true;
  CapabilityBoundingSet = "";
  AmbientCapabilities = "";
  SystemCallArchitectures = "native";
  # @pkey: deno (yt-dlp's JS runtime for YouTube challenges) calls
  # pkey_alloc/pkey_mprotect and dies with SIGSYS (status 31) without it.
  SystemCallFilter = [
    "@system-service"
    "@pkey"
  ];
  # Local daemons reachable over Unix sockets (tailscaled's LocalAPI,
  # PostgreSQL, Avahi, CUPS), which no IP filter covers; `-` tolerates the
  # ones not running.
  # /run/second-brain/stt.sock stays reachable: voice notes and videos.
  InaccessiblePaths = [
    "-/run/tailscale"
    "-/run/postgresql"
    "-/run/avahi-daemon"
    "-/run/cups"
  ];
}
