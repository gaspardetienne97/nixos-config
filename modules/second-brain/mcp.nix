# vault-mcp: the vault for every agent (Phase 2). Claude/ChatGPT apps, Claude
# Code, Codex and Al reach it through Caddy with Authentik tokens (the client
# decides personal or work scope); Hermes reaches it on a Unix socket.
# A Unix-socket proxy gives the sandboxes Ollama's embeddings, and a timer
# keeps the hybrid search index in step with the vault.
# Design: docs/plans/2026-12-14-shared-knowledge-base-design.md
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;
  hcfg = config.services.hermes-agent;
  stateDir = "${hcfg.stateDir}/second-brain";
  domain = config.homelab.domain;
  port = 8770;
  sandbox = import ./sandbox.nix { inherit lib; };

  # One Authentik provider per scope (authentik-blueprints.nix pins their
  # client ids). Each id is tied to its own issuer, so a token from one
  # provider never passes for the other; the personal one is advertised
  # for discovery.
  issuer = slug: "https://auth.${domain}/application/o/${slug}/";
  clients = {
    vault-mcp = {
      name = "vault-mcp";
      scope = "personal";
      issuer = issuer "vault-mcp-oidc";
    };
    vault-mcp-work = {
      name = "vault-mcp-work";
      scope = "work";
      issuer = issuer "vault-mcp-work-oidc";
    };
  };

  env = {
    SB_WRITER = "mcp"; # its own journal: never commits Hermes's half-done capture
    SB_PRIVATE_FOLDERS = builtins.toJSON cfg.privateFolders;
    SB_CALDAV_URL = "https://cloud.${domain}/remote.php/dav";
    SB_CALDAV_USER = cfg.nextcloudUser;
    SB_CALDAV_PASSWORD_FILE = "%d/caldav-password";
    SB_OLLAMA_SOCKET = cfg.mcp.ollamaSocket;
    SB_MCP_SOCKET = cfg.mcp.hermesSocket;
    SB_MCP_ISSUER = clients.vault-mcp.issuer;
    SB_MCP_CLIENTS = builtins.toJSON clients;
    SB_MCP_PUBLIC_URL = "https://mcp.${domain}/mcp";
    SB_MCP_PORT = toString port;
  };

  # The vault as Hermes sees it: /vault becomes an empty read-only tmpfs
  # (backups, Nextcloud data, ...), with only the vault mounted back.
  vaultMounts = {
    TemporaryFileSystem = [ "/vault:ro" ];
    # No `-`: a missing folder must fail the unit, not leave it writable.
    BindReadOnlyPaths = map (d: "${cfg.vaultDir}/${d}") [
      ".obsidian"
      "Templates"
      "40-Archive"
    ];
  };
in
lib.mkIf (cfg.enable && cfg.mcp.enable) {
  assertions = [
    {
      assertion = config.modules.ollama.enable or false;
      message = "modules.secondBrain.mcp embeds with the local Ollama (modules.ollama).";
    }
  ];

  # Ollama over a Unix socket: the sandboxes deny TCP to loopback.
  systemd.sockets.ollama-embed = {
    description = "Ollama for the second-brain sandboxes";
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = cfg.mcp.ollamaSocket;
      SocketUser = "root";
      SocketGroup = hcfg.group;
      SocketMode = "0660";
    };
  };
  systemd.services.ollama-embed = {
    description = "Ollama for the second-brain sandboxes (proxy)";
    requires = [ "ollama.service" ];
    after = [ "ollama.service" ];
    serviceConfig = {
      ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd --exit-idle-time=10min 127.0.0.1:11434";
      DynamicUser = true;
      PrivateTmp = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      NoNewPrivileges = true;
      RestrictAddressFamilies = [
        "AF_UNIX"
        "AF_INET"
      ];
      IPAddressAllow = [ "127.0.0.1/32" ];
      IPAddressDeny = "any";
    };
  };
  services.ollama.loadModels = [ "nomic-embed-text" ];

  # The Nextcloud app password ("vault-mcp tasks"): root-only on disk, handed
  # to the unit by LoadCredential.
  sops.secrets."second-brain/caldav_password" = { };

  systemd.services.vault-mcp = {
    description = "The vault for every agent (MCP)";
    wantedBy = [ "multi-user.target" ];
    after = [
      "second-brain-init.service"
      "network-online.target"
    ];
    requires = [ "second-brain-init.service" ];
    wants = [ "network-online.target" ];
    environment = env;
    serviceConfig =
      sandbox
      // vaultMounts
      // {
        User = hcfg.user;
        Group = hcfg.group;
        ExecStart = "${cfg.tools}/bin/vault-mcp";
        Restart = "on-failure";
        RestartSec = 5;
        # The socket dir and socket are the hermes group's (UMask 0007).
        RuntimeDirectory = "vault-mcp";
        RuntimeDirectoryMode = "0750";
        UMask = "0007";
        LoadCredential = [ "caldav-password:${config.sops.secrets."second-brain/caldav_password".path}" ];
        ProtectSystem = "strict";
        PrivateTmp = true;
        NoNewPrivileges = true;
        ReadWritePaths = [ stateDir ];
        BindPaths = [ cfg.vaultDir ];
        RestrictAddressFamilies = [
          "AF_UNIX"
          "AF_INET"
          "AF_INET6"
        ];
        # Outbound: Authentik's keys and Nextcloud by their public names (both
        # resolve to Cloudflare), and DNS (MagicDNS, inside the denied
        # CGNAT/ULA ranges, so allowed explicitly). 127.0.0.1 is allowed only
        # because the filter also applies to Caddy's inbound connections; this
        # code dials loopback only through Unix sockets.
        IPAddressAllow = [
          "127.0.0.1/32"
          "100.100.100.100/32"
          "fd7a:115c:a1e0::53/128"
        ];
        IPAddressDeny = [
          "::1/128"
          "10.0.0.0/8"
          "172.16.0.0/12"
          "192.168.0.0/16"
          "169.254.0.0/16"
          "100.64.0.0/10"
          "fc00::/7"
          "fe80::/10"
        ];
      };
  };

  # The index follows the vault, device edits included, every 10 minutes.
  systemd.services.second-brain-index = {
    description = "Refresh the vault's search index";
    after = [ "second-brain-init.service" ];
    environment = {
      inherit (env) SB_PRIVATE_FOLDERS SB_OLLAMA_SOCKET;
    };
    serviceConfig =
      sandbox
      // vaultMounts
      // {
        Type = "oneshot";
        User = hcfg.user;
        Group = hcfg.group;
        ExecStart = "${cfg.tools}/bin/vault-index";
        ProtectSystem = "strict";
        PrivateTmp = true;
        NoNewPrivileges = true;
        ReadWritePaths = [ stateDir ];
        BindReadOnlyPaths = vaultMounts.BindReadOnlyPaths ++ [ cfg.vaultDir ];
        # Unix sockets (the Ollama proxy) still work without a network.
        PrivateNetwork = true;
        RestrictAddressFamilies = [ "AF_UNIX" ];
        Nice = 10;
      };
  };
  systemd.timers.second-brain-index = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "2min";
      OnUnitActiveSec = "10min";
    };
  };

  # Public behind Caddy and the tunnel, without forward auth: MCP clients
  # cannot do a browser login per request, so vault-mcp checks Authentik's
  # tokens itself. Caddy flushes text/event-stream (streamable HTTP) as it comes.
  homelab.services.vault-mcp = {
    displayName = "Vault MCP";
    subdomain = "mcp";
    inherit port;
    auth = "oidc";
    groups = [ "homelab-admin" ];
    icon = "obsidian.png";
  };
}
