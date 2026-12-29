# sba-mcp: the Second Brain Assistant's vault for every agent (Phase 2). Claude/ChatGPT apps, Claude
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
  owner = config.defaultConfigurationOptions.username;
  # The owner's own agents on this host (Claude Code, Codex): sba-mcp's local
  # app (personal scope, no sign-in) through a socket only the owner can open.
  ownerSocket = "/run/sba/owner-mcp.sock";
  stateDir = "${hcfg.stateDir}/sba";
  domain = config.homelab.domain;
  port = 8770;
  sandbox = import ./sandbox.nix { inherit lib; };
  officeAccounts = lib.unique cfg.mcp.officeAccounts;
  officeSecret = account: "sba/office_${account}";
  officeState = "sba-office";
  # Watches need changedetection.io (its API key lives in its datastore) and
  # the Telegram alert credentials (each watch notifies through them).
  watching = (config.modules.changedetection.enable or false) && (config.modules.telegramAlerts.enable or false);
  # The owner's documents (modules/system/paperless.nix), as its `sba` user.
  documents = config.modules.paperless.enable or false;
  recipes = config.modules.tandoor.enable or false;
  # Saved links; linkwarden-owner writes the token (modules/system/linkwarden.nix).
  links = config.modules.linkwarden.enable or false;
  # Its own folder (tandoor-recipes' key service resets /var/lib/tandoor-secrets
  # to 0700): traversable, not listable; the file is the owner's, so it can be
  # written without root. sba-mcp gets it through LoadCredential and restarts
  # when it changes (sba-mcp-tandoor-token.path).
  tandoorTokenDir = "/var/lib/sba-tokens";
  tandoorToken = "${tandoorTokenDir}/tandoor";
  # The owner's money (modules/system/sure.nix), with the API key sure-sba-key registers.
  money = config.modules.sure.enable or false;

  # One Authentik provider per scope (authentik-blueprints.nix pins their
  # client ids). Each id is tied to its own issuer, so a token from one
  # provider never passes for the other; the personal one is advertised
  # for discovery.
  issuer = slug: "https://auth.${domain}/application/o/${slug}/";
  clients = {
    sba = {
      name = "sba";
      scope = "personal";
      issuer = issuer "sba-oidc";
    };
    sba-work = {
      name = "sba-work";
      scope = "work";
      issuer = issuer "sba-work-oidc";
    };
    # The work Claude and ChatGPT web accounts (confidential, web callbacks).
    sba-work-web = {
      name = "sba-work-web";
      scope = "work";
      issuer = issuer "sba-work-web-oidc";
    };
  };

  env = {
    SB_WRITER = "mcp"; # its own journal: never commits Hermes's half-done capture
    SB_PRIVATE_FOLDERS = builtins.toJSON cfg.privateFolders;
    SB_CALDAV_URL = "https://cloud.${domain}/remote.php/dav";
    SB_CALDAV_USER = cfg.nextcloudUser;
    SB_CALDAV_PASSWORD_FILE = "%d/caldav-password";
    SB_CALENDAR_ID = if cfg.mcp.calendarId == null then "" else cfg.mcp.calendarId;
    SB_CALENDAR_TIMEZONE = if config.time.timeZone == null then "UTC" else config.time.timeZone;
    SB_OLLAMA_SOCKET = cfg.mcp.ollamaSocket;
    SB_MCP_SOCKET = cfg.mcp.hermesSocket;
    SB_MCP_ISSUER = clients.sba.issuer;
    SB_MCP_CLIENTS = builtins.toJSON clients;
    SB_MCP_PUBLIC_URL = "https://sba.${domain}/mcp";
    SB_MCP_PORT = toString port;
  }
  // lib.optionalAttrs watching {
    # Hermes's sba-watch: page and price watches in changedetection.io.
    SB_WATCH_URL = "http://127.0.0.1:${toString config.services.changedetection-io.port}";
    SB_WATCH_DB_FILE = "%d/changedetection-db";
    SB_ALERT_TOKEN_FILE = "%d/alert-token";
    SB_ALERT_CHAT_FILE = "%d/alert-chat";
  }
  // lib.optionalAttrs documents {
    SB_PAPERLESS_URL = "http://127.0.0.1:${toString config.services.paperless.port}";
    SB_PAPERLESS_TOKEN_FILE = "%d/paperless-token";
    SB_PAPERLESS_LINK = "https://${config.services.paperless.domain}";
  }
  // lib.optionalAttrs recipes {
    SB_TANDOOR_URL = "http://127.0.0.1:${toString config.services.tandoor-recipes.port}";
    SB_TANDOOR_TOKEN_FILE = "%d/tandoor-token";
    SB_TANDOOR_LINK = "https://${config.homelab.services.tandoor.subdomain}.${domain}";
  }
  // lib.optionalAttrs links {
    SB_LINKWARDEN_URL = "http://127.0.0.1:${toString config.services.linkwarden.port}";
    SB_LINKWARDEN_TOKEN_FILE = "%d/linkwarden-token";
    SB_LINKWARDEN_LINK = "https://${config.homelab.services.linkwarden.subdomain}.${domain}";
  }
  // lib.optionalAttrs money {
    SB_SURE_URL = "http://${config.modules.sure.apiAddress}";
    SB_SURE_KEY_FILE = "%d/sure-key";
    SB_SURE_LINK = "https://${config.modules.sure.subdomain}.${config.homelab.domain}";
    SB_SURE_MCP_TOKEN_FILE = "%d/sure-mcp-token";
  }
  // lib.optionalAttrs (officeAccounts != [ ]) {
    SB_OFFICE_STATE = "/var/lib/${officeState}";
    SB_OFFICE_ACCOUNTS = lib.concatStringsSep " " officeAccounts;
  }
  // lib.listToAttrs (
    map (
      account:
      lib.nameValuePair "SB_OFFICE_${lib.toUpper (lib.replaceStrings [ "-" ] [ "_" ] account)}_FILE"
        "%d/office-${account}"
    ) officeAccounts
  );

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
  systemd.sockets.sba-embed = {
    description = "Ollama for the Second Brain Assistant's sandboxes";
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = cfg.mcp.ollamaSocket;
      SocketUser = "root";
      SocketGroup = hcfg.group;
      SocketMode = "0660";
    };
  };
  systemd.services.sba-embed = {
    description = "Ollama for the Second Brain Assistant's sandboxes (proxy)";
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

  # Hermes's socket is the hermes group's; this one is the owner's alone and
  # forwards to it, for `sba-mcp-stdio` (Claude Code and Codex on this host).
  # Writes are recorded as the local caller with the agent name they pass.
  systemd.sockets.sba-owner-mcp = {
    description = "Second Brain Assistant for the owner's agents on this host";
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = ownerSocket;
      SocketUser = owner;
      SocketMode = "0600";
    };
  };
  systemd.services.sba-owner-mcp = {
    description = "Second Brain Assistant for the owner's agents on this host (proxy)";
    requires = [ "sba-mcp.service" ];
    after = [ "sba-mcp.service" ];
    serviceConfig = {
      ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd --exit-idle-time=10min /run/sba/mcp/hermes.sock";
      User = hcfg.user;
      Group = hcfg.group;
      PrivateNetwork = true; # Unix sockets only
      PrivateTmp = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      NoNewPrivileges = true;
      RestrictAddressFamilies = [ "AF_UNIX" ];
    };
  };

  # The Nextcloud app password ("sba tasks"): root-only on disk, handed
  # to the unit by LoadCredential.
  sops.secrets = { "sba/caldav_password" = { }; }
    // lib.genAttrs (map officeSecret officeAccounts) (_: {
      restartUnits = [ "sba-mcp.service" ];
    });

  systemd.tmpfiles.rules = lib.optionals recipes [
    "d ${tandoorTokenDir} 0711 root root -"
    "f ${tandoorToken} 0600 ${owner} users -"
  ];

  environment.systemPackages = [
    (pkgs.writeShellScriptBin "sba-mcp-stdio" ''
      export SB_MCP_OWNER_SOCKET=${ownerSocket}
      exec ${cfg.tools}/bin/sba-mcp-stdio "$@"
    '')
  ] ++ lib.optional recipes (pkgs.writeShellScriptBin "tandoor-hermes-token" ''
    set -eu
    [ "$(id -u)" = 0 ] || { echo 'Run as root: sudo tandoor-hermes-token' >&2; exit 1; }
    umask 077
    read -rs -p 'Paste a Tandoor read-only API token: ' token
    printf '\n'
    [[ "$token" =~ ^tda_[a-f0-9_]+$ ]] || { echo 'Expected a Tandoor API token starting with tda_.' >&2; exit 1; }
    printf 'Authorization: Bearer %s\n' "$token" |
      ${pkgs.curl}/bin/curl --fail --silent --show-error --max-time 15 -H @- \
        -o /dev/null '${env.SB_TANDOOR_URL}/api/recipe/?page_size=1'
    # In place, so the file stays the owner's; sba-mcp-tandoor-token.path restarts sba-mcp.
    printf '%s\n' "$token" > ${tandoorToken}
  '');

  systemd.paths.sba-mcp-tandoor-token = lib.mkIf recipes {
    wantedBy = [ "paths.target" ];
    pathConfig.PathChanged = tandoorToken;
  };
  systemd.services.sba-mcp-tandoor-token = lib.mkIf recipes {
    description = "Restart sba-mcp with the new Tandoor token";
    serviceConfig.Type = "oneshot";
    script = "systemctl try-restart sba-mcp.service";
  };

  systemd.paths.sba-mcp-linkwarden-token = lib.mkIf links {
    wantedBy = [ "paths.target" ];
    pathConfig.PathChanged = config.modules.linkwarden.tokenFile;
  };
  systemd.services.sba-mcp-linkwarden-token = lib.mkIf links {
    description = "Restart sba-mcp with the new Linkwarden token";
    serviceConfig.Type = "oneshot";
    script = "systemctl try-restart sba-mcp.service";
  };

  systemd.services.sba-mcp = {
    description = "Second Brain Assistant: the vault for every agent (MCP)";
    wantedBy = [ "multi-user.target" ];
    after = [
      "sba-init.service"
      "network-online.target"
    ]
    ++ lib.optional watching "changedetection-io.service"
    ++ lib.optional documents "paperless-setup.service"
    ++ lib.optional money "sure-prepare.service";
    requires = [ "sba-init.service" ];
    wants = [ "network-online.target" ];
    environment = env;
    serviceConfig =
      sandbox
      // vaultMounts
      // {
        User = hcfg.user;
        Group = hcfg.group;
        ExecStart = "${cfg.tools}/bin/sba-mcp";
        Restart = "on-failure";
        RestartSec = 5;
        # The socket dir and socket are the hermes group's (UMask 0007).
        RuntimeDirectory = "sba/mcp";
        RuntimeDirectoryMode = "0750";
        UMask = "0007";
        LoadCredential = [ "caldav-password:${config.sops.secrets."sba/caldav_password".path}" ]
          ++ map (account: "office-${account}:${config.sops.secrets.${officeSecret account}.path}") officeAccounts
          ++ lib.optionals watching [
            # The whole datastore: the API key is in it, and it is the owner's anyway.
            "changedetection-db:${config.services.changedetection-io.datastorePath}/changedetection.json"
            "alert-token:${config.sops.secrets."alerts/telegram_bot_token".path}"
            "alert-chat:${config.sops.secrets."alerts/telegram_chat_id".path}"
          ]
          ++ lib.optional documents "paperless-token:${config.sops.secrets."sba/paperless_token".path}"
          ++ lib.optional recipes "tandoor-token:${tandoorToken}"
          ++ lib.optional links "linkwarden-token:${config.modules.linkwarden.tokenFile}"
          ++ lib.optionals money [
            "sure-key:/var/lib/sure/secrets/sba-api-key"
            "sure-mcp-token:/var/lib/sure/secrets/mcp-token"
          ];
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
        # CGNAT/ULA ranges, so allowed explicitly). 127.0.0.1 is allowed for
        # Caddy's inbound connections (the filter applies both ways); the only
        # loopback service this code dials is changedetection.io (watches).
        # Sure's web container (on its podman network) is the one private
        # address allowed through, when finance is on.
        IPAddressAllow = [
          "127.0.0.1/32"
          "100.100.100.100/32"
          "fd7a:115c:a1e0::53/128"
        ]
        ++ lib.optional money "${lib.head (lib.splitString ":" config.modules.sure.apiAddress)}/32";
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
      }
      // lib.optionalAttrs (officeAccounts != [ ]) {
        StateDirectory = officeState;
        StateDirectoryMode = "0700";
      };
  };

  # The index follows the vault, device edits included, every 10 minutes.
  systemd.services.sba-index = {
    description = "Refresh the vault's search index";
    after = [ "sba-init.service" ];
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
        ExecStart = "${cfg.tools}/bin/sba-index";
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
  systemd.timers.sba-index = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "2min";
      OnUnitActiveSec = "10min";
    };
  };

  # Public behind Caddy and the tunnel, without forward auth: MCP clients
  # cannot do a browser login per request, so sba-mcp checks Authentik's
  # tokens itself. Caddy flushes text/event-stream (streamable HTTP) as it comes.
  homelab.services.sba = {
    monitoring.units = [ "sba-mcp" ];
    displayName = "Second Brain Assistant";
    subdomain = "sba";
    inherit port;
    auth = "oidc";
    groups = [ "homelab-admin" ];
    icon = "obsidian.png";
  };
}
