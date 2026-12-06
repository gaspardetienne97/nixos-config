# Phase 0: Hermes Agent answering on WhatsApp.
# ChatGPT Plus (openai-codex OAuth) as the main model, local Ollama as fallback.
#
# Enforcement is by construction rather than by prompt:
#   - the unit's sandbox decides what the agent (and its terminal tool) can write;
#   - config.yaml and .env are read-only inside the unit, so the agent cannot
#     loosen its own approval policy or allowlist;
#   - the WhatsApp bridge is an immutable store path whose outbound gate only
#     lets messages reach the owner (whatsapp-bridge/outbound_gate.js).
{
  config,
  lib,
  pkgs,
  hermes-agent,
  ...
}:
let
  cfg = config.modules.knowledgeAgent;
  hcfg = config.services.hermes-agent;
  hermesHome = "${hcfg.stateDir}/.hermes";
  inbox = "${cfg.vaultDir}/00-Inbox";

  # Upstream default is 3000, which the personal website already holds; the
  # adapter kills whatever owns its port on startup, so never leave it default.
  bridgePort = 3087;
  whatsappBridge = pkgs.callPackage ./whatsapp-bridge/package.nix { hermesSrc = hermes-agent; };
  # Explicit, so the gateway never falls back to the legacy whatsapp/session.
  whatsappSession = "${hermesHome}/platforms/whatsapp/session";

  # Pairs with the same store-built bridge the gateway runs. `hermes whatsapp`
  # would instead copy the unpatched upstream bridge into $HERMES_HOME, npm
  # install it from the network and rewrite .env.
  whatsappPair = pkgs.writeShellScriptBin "hermes-whatsapp-pair" ''
    set -euo pipefail
    if [ "$(id -un)" != ${hcfg.user} ]; then
      exec sudo -u ${hcfg.user} "$0" "$@"
    fi
    if systemctl is-active --quiet hermes-agent.service; then
      echo "Stop the gateway first (two Baileys clients must not share a session):" >&2
      echo "  sudo systemctl stop hermes-agent" >&2
      exit 1
    fi
    install -d -m 2770 ${whatsappSession}
    cd ${whatsappBridge}
    HOME=${hcfg.stateDir} exec ${lib.getExe pkgs.nodejs} bridge.js --pair-only --session ${whatsappSession}
  '';
in
{
  options.modules.knowledgeAgent.hermes = {
    enable = lib.mkEnableOption "Hermes Agent on WhatsApp";
  };

  config = lib.mkIf (cfg.enable && cfg.hermes.enable) {
    services.hermes-agent = {
      enable = true;
      # Operators run the CLI as the service user: `sudo -u hermes hermes ...`.
      addToSystemPackages = true;

      environment = {
        WHATSAPP_ENABLED = "true";
        WHATSAPP_MODE = "bot";
        # CPU-only Ollama fallback can take minutes to produce a first token.
        HERMES_API_TIMEOUT = "900";
      }
      // lib.optionalAttrs cfg.vault.enable {
        # Hermes' own file tools may only write its state; notes reach the
        # vault solely through capture-finish/write-note, which enforce the
        # note contract. (Terminal commands are bounded by the mounts below.)
        HERMES_WRITE_SAFE_ROOT = hcfg.stateDir;
      };
      # WHATSAPP_ALLOWED_USERS=<owner number>; kept out of git and the store.
      environmentFiles = [ config.sops.secrets."knowledge-agent/hermes_env".path ];

      settings = {
        # config.yaml is Nix-managed, so `hermes model` cannot persist a
        # choice; the model is pinned here (see DEFAULT_CODEX_MODELS upstream).
        model = {
          provider = "openai-codex";
          default = "gpt-6-luna";
        };

        fallback_providers = [
          {
            provider = "custom";
            model = cfg.models.fallback;
            base_url = "${cfg.ollamaUrl}/v1";
          }
        ];

        # Every dangerous command waits for an explicit yes on WhatsApp; nothing
        # headless is ever auto-approved. `deny` is evaluated before any mode.
        approvals = {
          mode = "manual";
          timeout = 300;
          cron_mode = "deny";
          single_query_mode = "deny";
          unattended_mode = "deny";
          deny = [
            "hermes send*"
            "hermes whatsapp*"
            "hermes config*"
            "hermes auth*"
            "hermes gateway*"
            "*127.0.0.1:${toString bridgePort}*"
            "*localhost:${toString bridgePort}*"
            "sudo *"
            "systemctl *"
            # The bundled Google scripts can send mail and create events;
            # only the read-only knowledge-tools commands are meant to be used.
            "*google-workspace/scripts/*"
            "*google_api.py*"
          ];
        };

        # Agent-authored skills (and edits to ours) are staged for review.
        skills = {
          write_approval = true;
          guard_agent_created = true;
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

        # No lingering user manager (see users.users.hermes.linger below), so
        # cron must run as a direct child of the sandboxed gateway.
        cron.require_restart_safe_scope = false;

        # Voice notes: local faster-whisper; `small` is a reasonable CPU tradeoff.
        stt = {
          provider = "local";
          local.model = "small";
        };

        # Keep the instant first-line title; no model call per conversation.
        auxiliary.title_generation.model_upgrade_enabled = false;

        whatsapp = {
          unauthorized_dm_behavior = "ignore";
          reply_prefix = "";
        };
        platforms.whatsapp.extra = {
          bridge_port = bridgePort;
          bridge_script = "${whatsappBridge}/bridge.js";
          session_path = whatsappSession;
        };
      };
    };

    environment.systemPackages = [ whatsappPair ];

    sops.secrets."knowledge-agent/hermes_env" = {
      mode = "0400";
      restartUnits = [ "hermes-agent.service" ];
    };

    # The module lingers the service user so cron can use `systemd-run --user`.
    # A lingering manager is an unsandboxed place to start processes from, so
    # turn it off; cron falls back to direct children (require_restart_safe_scope).
    users.users.${hcfg.user} = {
      linger = false;
      extraGroups = lib.optional cfg.vault.enable "vault";
    };

    # Tighten the module's hardening (it ships ProtectSystem=strict, writable
    # stateDir/workingDirectory, ProtectHome=false). The terminal tool runs in
    # this same sandbox, so these limits bind the agent, not just the gateway.
    systemd.services.hermes-agent.serviceConfig = {
      ProtectHome = lib.mkForce true;
      ReadOnlyPaths = [
        "${hermesHome}/config.yaml"
        "${hermesHome}/.env"
      ];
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
      SystemCallFilter = [ "@system-service" ];
      RestrictAddressFamilies = [
        "AF_UNIX"
        "AF_INET"
        "AF_INET6"
        "AF_NETLINK"
      ];
    }
    // (
      if cfg.vault.enable then
        {
          # /vault (backups, Nextcloud data, ...) is replaced by an empty
          # read-only tmpfs; only the vault is mounted back, read-only, and
          # only 00-Inbox writable. Unix permissions would allow more; the
          # mount namespace is what the agent actually gets.
          TemporaryFileSystem = [ "/vault:ro" ];
          BindReadOnlyPaths = [ cfg.vaultDir ];
          BindPaths = [ inbox ];
        }
      else
        { InaccessiblePaths = [ "-/vault" ]; }
    );

    # The adapter appends bridge output here forever; the file stays open, so
    # rotate by copy+truncate.
    services.logrotate.settings.hermes-whatsapp-bridge = {
      files = "${hermesHome}/platforms/whatsapp/bridge.log";
      su = "${hcfg.user} ${hcfg.group}";
      frequency = "weekly";
      rotate = 8;
      compress = true;
      delaycompress = true;
      copytruncate = true;
      missingok = true;
      notifempty = true;
    };

    # OAuth tokens, the WhatsApp session and sessions DB live here. restic
    # repositories are encrypted; the session is a credential, so it must be.
    services.restic.backups = lib.mkIf config.modules.backup.enable {
      homelab-local = lib.mkIf config.modules.backup.enableLocalBackup { paths = [ hcfg.stateDir ]; };
      homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup { paths = [ hcfg.stateDir ]; };
    };
  };
}
