# Hermes on Telegram, ChatGPT Plus (openai-codex OAuth).
# Enforcement is by construction: the unit's mounts decide what the agent can
# write, config.yaml/.env are read-only inside the unit, and the vault-* tools
# are the only sanctioned writers (path policy + compare-and-swap + git).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;
  hcfg = config.services.hermes-agent;
  hermesHome = "${hcfg.stateDir}/.hermes";
  stateDir = "${hcfg.stateDir}/second-brain";
  notesDir = "${hcfg.stateDir}/workspace/notes";

  # Hardening shared by the gateway and second-brain-init (one list, no
  # drift). It tightens the module's own (ProtectSystem=strict, writable
  # stateDir/workingDirectory, ProtectHome=false); the terminal tool runs in
  # the gateway's sandbox, so these limits bind the agent too.
  sandbox = {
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
    InaccessiblePaths = [
      "-/run/tailscale"
      "-/run/postgresql"
      "-/run/avahi-daemon"
      "-/run/cups"
    ];
  };

  tools = pkgs.callPackage ./tools/package.nix {
    settings = {
      SB_VAULT_DIR = cfg.vaultDir;
      SB_STATE_DIR = stateDir;
      # Where the gateway caches Telegram attachments (doc_<hex>_<name>), with
      # HERMES_HOME=<stateDir>/.hermes: the only local files vault-extract reads.
      SB_DOCUMENT_DIR = "${hermesHome}/cache/documents";
      # Downloaded (~480 MB) on first use into <state>/whisper-models,
      # separate from Hermes' own voice-note STT cache.
      SB_WHISPER_MODEL = "small";
      # CPU-only: `small`/int8 runs near real time, so cap at 45 min of
      # caption-less audio (memory ~1 GB at the cap).
      SB_WHISPER_MAX_SECONDS = "2700";
    };
  };
in
{
  options.modules.secondBrain.tools = lib.mkOption {
    type = lib.types.package;
    readOnly = true;
    default = tools;
    description = "The second-brain-tools package.";
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        # `or false`: keeps working once modules/knowledge-agent is deleted.
        assertion = !(config.modules.knowledgeAgent.enable or false);
        message = "Disable modules.knowledgeAgent before enabling modules.secondBrain (both configure services.hermes-agent).";
      }
    ];

    services.hermes-agent = {
      enable = true;
      addToSystemPackages = true;
      extraPackages = [ tools ];
      workingDirectory = "${hcfg.stateDir}/workspace";
      documents."AGENTS.md" = ./agent/AGENTS.md;

      environment = {
        # Hermes' own file tools may only write its state; the vault changes
        # only through vault-write.
        HERMES_WRITE_SAFE_ROOT = hcfg.stateDir;
      };
      # TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_USERS, TELEGRAM_HOME_CHANNEL.
      environmentFiles = [ config.sops.secrets."second-brain/telegram_env".path ];

      settings = {
        # config.yaml is Nix-managed, so `hermes model` cannot persist a choice.
        model = {
          provider = "openai-codex";
          default = "gpt-6-luna";
        };

        unauthorized_dm_behavior = "ignore";

        approvals = {
          mode = "manual";
          timeout = 300;
          cron_mode = "deny";
          single_query_mode = "deny";
          unattended_mode = "deny";
          deny = [
            "hermes send*"
            "hermes config*"
            "hermes auth*"
            "hermes gateway*"
            "sudo *"
            "systemctl *"
            # History is the undo mechanism; only vault-commit/vault-undo touch it.
            "git *"
            "*vault.git*"
          ];
        };

        skills = {
          write_approval = true;
          guard_agent_created = true;
          # A store path: read-only, so the agent cannot rewrite its skills.
          external_dirs = [ "${./skills}" ];
          auto_load = [ "capture" ];
          # Built-ins that compete with capture (v1 lesson: youtube-content
          # answered links with chat summaries) or write the vault directly.
          disabled = [
            "youtube-content"
            "obsidian"
            "llm-wiki"
            "google-workspace"
          ];
        };

        agent.disabled_toolsets = [
          "browser"
          "computer_use"
          "image_gen"
          "video_gen"
          "homeassistant"
          "spotify"
          "kanban"
          "connections"
          "tts"
        ];

        # No lingering user manager (below), so cron runs as a direct child
        # of the sandboxed gateway.
        cron.require_restart_safe_scope = false;

        stt = {
          provider = "local";
          local.model = "small";
        };

        auxiliary.title_generation.model_upgrade_enabled = false;
      };
    };

    sops.secrets."second-brain/telegram_env" = {
      mode = "0400";
      restartUnits = [ "hermes-agent.service" ];
    };

    # The module lingers the service user for `systemd-run --user`; a
    # lingering manager is an unsandboxed place to start processes from.
    users.users.${hcfg.user} = {
      linger = false;
      extraGroups = [ "vault" ];
    };

    systemd.tmpfiles.rules = [
      "d ${stateDir} 0750 ${hcfg.user} ${hcfg.group} - -"
      # The capture skill writes a fresh text file here per vault-write and
      # never reuses one; without pruning they pile up (and get backed up).
      # The age field makes systemd-tmpfiles-clean delete files older than 7d.
      "d ${notesDir} 0750 ${hcfg.user} ${hcfg.group} 7d"
    ];

    # Git history + the _meta seed, before the gateway starts. It runs git
    # on a git dir the agent can write (config, attributes), so it gets the
    # agent's sandbox plus no network and a read-only system.
    systemd.services.second-brain-init = {
      description = "Create the vault's git history";
      wantedBy = [ "multi-user.target" ];
      before = [ "hermes-agent.service" ];
      after = [ "systemd-tmpfiles-setup.service" ];
      serviceConfig = sandbox // {
        Type = "oneshot";
        RemainAfterExit = true;
        User = hcfg.user;
        ExecStart = "${tools}/bin/vault-init";
        PrivateNetwork = true;
        RestrictAddressFamilies = [ "AF_UNIX" ];
        ProtectSystem = "strict";
        ReadWritePaths = [
          stateDir
          cfg.vaultDir
        ];
        PrivateTmp = true;
        NoNewPrivileges = true;
      };
    };

    systemd.services.hermes-agent.serviceConfig = sandbox // {
      ReadOnlyPaths = [
        "${hermesHome}/config.yaml"
        "${hermesHome}/.env"
      ];
      RestrictAddressFamilies = [
        "AF_UNIX"
        "AF_INET"
        "AF_INET6"
        "AF_NETLINK"
      ];
      # /vault (backups, Nextcloud data, ...) becomes an empty read-only
      # tmpfs; only the vault is mounted back, writable, with the folders the
      # agent must never touch mounted read-only on top.
      # No local/LAN/tailnet services for the agent (SSRF via redirects, and
      # its terminal tool has curl). DNS is Tailscale MagicDNS on this host
      # (/etc/resolv.conf: 100.100.100.100 and fd7a:115c:a1e0::53), which sit
      # inside the denied CGNAT/ULA ranges, so they are allowed explicitly.
      # Phase 3's SearXNG on 127.0.0.1 will need its own allow entry.
      # Phase 2's dashboard/api_server needs TCP loopback too (wake.py posts
      # to its own API, cron forwards through it): plan a narrow route then
      # rather than lifting the 127.0.0.0/8 deny.
      # The IP filter only sees sockets with addresses; Unix sockets of local
      # services are closed separately (InaccessiblePaths in `sandbox`).
      IPAddressAllow = [
        "100.100.100.100/32"
        "fd7a:115c:a1e0::53/128"
      ];
      IPAddressDeny = [
        "127.0.0.0/8"
        "::1/128"
        "10.0.0.0/8"
        "172.16.0.0/12"
        "192.168.0.0/16"
        "169.254.0.0/16"
        "100.64.0.0/10"
        "fc00::/7"
        "fe80::/10"
      ];
      TemporaryFileSystem = [ "/vault:ro" ];
      BindPaths = [ cfg.vaultDir ];
      # No `-`: a missing folder must fail the unit, not silently leave it
      # writable once created. vault.nix's tmpfiles rules create them.
      BindReadOnlyPaths = map (d: "${cfg.vaultDir}/${d}") [
        ".obsidian"
        "Templates"
        "40-Archive"
      ];
    };

    # OAuth tokens, Telegram state, sessions DB, vault history, raw texts.
    # The Whisper models and Hermes' own caches download again on demand.
    services.restic.backups =
      let
        stateBackup = {
          paths = [ hcfg.stateDir ];
          exclude = [
            "${stateDir}/whisper-models"
            "${hcfg.stateDir}/.cache"
          ];
        };
      in
      lib.mkIf config.modules.backup.enable {
        homelab-local = lib.mkIf config.modules.backup.enableLocalBackup stateBackup;
        homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup stateBackup;
      };
  };
}
