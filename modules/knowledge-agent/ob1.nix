# Phase 2: OB1 (Open Brain) memory + the agent-inbox task loop.
#
#   ob1-migrate.service   pgvector + schema `ob1` in database `ob1` (idempotent)
#   ob1.service           127.0.0.1:<port>: MCP tools for Hermes, REST API for
#                         the capture tools, CalDAV broker for agent-inbox
#   ka-reconcile.timer    every 15 min: completed/deleted proposals -> notes +
#                         outcomes (no LLM)
#
# Credentials are systemd credentials (LoadCredential), so the sops files stay
# root-only. Only ob1.service gets the Nextcloud app password; the agent can
# reach Nextcloud solely through ob1's "create a task in agent-inbox" API.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.knowledgeAgent;
  ocfg = cfg.ob1;
  package = pkgs.callPackage ./ob1/package.nix { };
  tokenSecret = config.sops.secrets."knowledge-agent/ob1_token".path;
  psql = "${config.services.postgresql.package}/bin/psql";

  hardening = {
    NoNewPrivileges = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = true;
    PrivateDevices = true;
    ProtectKernelTunables = true;
    ProtectKernelModules = true;
    ProtectKernelLogs = true;
    ProtectControlGroups = true;
    ProtectClock = true;
    ProtectHostname = true;
    ProtectProc = "invisible";
    RestrictNamespaces = true;
    RestrictRealtime = true;
    RestrictSUIDSGID = true;
    LockPersonality = true;
    MemoryDenyWriteExecute = true;
    CapabilityBoundingSet = "";
    SystemCallArchitectures = "native";
    SystemCallFilter = [ "@system-service" ];
    RestrictAddressFamilies = [
      "AF_UNIX"
      "AF_INET"
      "AF_INET6"
    ];
  };
in
{
  options.modules.knowledgeAgent.ob1 = {
    enable = lib.mkEnableOption "OB1 memory, task proposals and reconciliation";
    port = lib.mkOption {
      type = lib.types.port;
      default = 8098;
    };
    url = lib.mkOption {
      type = lib.types.str;
      readOnly = true;
      default = "http://127.0.0.1:${toString ocfg.port}";
    };
    nextcloudUrl = lib.mkOption {
      type = lib.types.str;
      default = "https://cloud.${config.homelab.domain}";
    };
    nextcloudUser = lib.mkOption {
      type = lib.types.str;
      description = "Nextcloud user owning the agent-inbox calendar (its app password is the sops secret).";
    };
    calendar = lib.mkOption {
      type = lib.types.str;
      default = "agent-inbox";
    };
    package = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = package;
    };
  };

  config = lib.mkIf (cfg.enable && ocfg.enable) {
    assertions = [
      {
        assertion = config.modules.nextcloud.enable && cfg.hermes.enable && cfg.vault.enable;
        message = "modules.knowledgeAgent.ob1 needs Nextcloud, Hermes and the vault.";
      }
    ];

    users.users.ob1 = {
      isSystemUser = true;
      group = "ob1";
    };
    users.groups.ob1 = { };
    users.users.ka-reconcile = {
      isSystemUser = true;
      group = "ka-reconcile";
      extraGroups = [ "vault" ];
    };
    users.groups.ka-reconcile = { };

    # Database `ob1`, owned by role `ob1` (peer auth: only the ob1 unix user).
    services.postgresql = {
      ensureDatabases = [ "ob1" ];
      ensureUsers = [
        {
          name = "ob1";
          ensureDBOwnership = true;
        }
      ];
    };

    systemd.services.ob1-migrate = {
      description = "OB1 schema (pgvector, schema ob1)";
      wantedBy = [ "multi-user.target" ];
      requires = [ "postgresql.target" ];
      after = [ "postgresql.target" ];
      restartTriggers = [ package.schema ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = "postgres";
      };
      # The extension and schema need the superuser; tables are created as
      # ob1 so the service owns them.
      script = ''
        ${psql} -d ob1 -v ON_ERROR_STOP=1 -q \
          -c 'CREATE EXTENSION IF NOT EXISTS vector' \
          -c 'CREATE SCHEMA IF NOT EXISTS ob1 AUTHORIZATION ob1' \
          -c 'SET ROLE ob1' \
          -f ${package.schema}
      '';
    };

    systemd.services.ob1 = {
      description = "OB1 (Open Brain) memory server";
      wantedBy = [ "multi-user.target" ];
      requires = [ "ob1-migrate.service" ];
      after = [
        "ob1-migrate.service"
        "ollama.service"
        "network-online.target"
      ];
      wants = [ "network-online.target" ];
      environment = {
        OB1_HOST = "127.0.0.1";
        OB1_PORT = toString ocfg.port;
        OB1_DSN = "postgresql:///ob1?host=/run/postgresql";
        OB1_TOKEN_FILE = "%d/token";
        OB1_OLLAMA_URL = cfg.ollamaUrl;
        OB1_EMBED_MODEL = cfg.models.embed;
        OB1_META_MODEL = cfg.models.classify;
        OB1_CALDAV_URL = "${ocfg.nextcloudUrl}/remote.php/dav";
        OB1_CALDAV_USER = ocfg.nextcloudUser;
        OB1_CALDAV_PASSWORD_FILE = "%d/caldav-password";
        OB1_CALENDAR_ID = ocfg.calendar;
        OB1_TASKS_WEB_BASE = "${ocfg.nextcloudUrl}/apps/tasks";
      };
      serviceConfig = hardening // {
        User = "ob1";
        Group = "ob1";
        ExecStart = lib.getExe' package "ob1-server";
        LoadCredential = [
          "token:${tokenSecret}"
          "caldav-password:${config.sops.secrets."knowledge-agent/caldav_password".path}"
        ];
        Restart = "on-failure";
        RestartSec = 5;
      };
    };

    # Hermes: MCP client of ob1 (token via .env), and the token as a
    # credential for the capture tools running under its terminal tool.
    services.hermes-agent = {
      environmentFiles = [ config.sops.templates."hermes-ob1.env".path ];
      mcpServers.ob1 = {
        url = "${ocfg.url}/mcp";
        headers.Authorization = "Bearer \${OB1_TOKEN}";
      };
    };
    systemd.services.hermes-agent.serviceConfig.LoadCredential = [ "ob1-token:${tokenSecret}" ];

    systemd.services.ka-reconcile = {
      description = "Reconcile agent-inbox tasks with vault notes and OB1 outcomes";
      after = [ "ob1.service" ];
      requires = [ "ob1.service" ];
      environment = {
        KA_OB1_URL = ocfg.url;
        KA_OB1_TOKEN_FILE = "%d/token";
      };
      serviceConfig = hardening // {
        Type = "oneshot";
        User = "ka-reconcile";
        Group = "ka-reconcile";
        ExecStart = lib.getExe' cfg.capture.package "ka-reconcile";
        LoadCredential = [ "token:${tokenSecret}" ];
        ReadWritePaths = [ cfg.vaultDir ];
        UMask = "0007";
        # Talks to ob1 on localhost and nothing else.
        IPAddressDeny = "any";
        IPAddressAllow = "localhost";
      };
    };
    systemd.timers.ka-reconcile = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:0/15";
        Persistent = true;
      };
    };

    sops.secrets = {
      "knowledge-agent/ob1_token" = {
        mode = "0400";
        restartUnits = [
          "ob1.service"
          "hermes-agent.service"
        ];
      };
      "knowledge-agent/caldav_password" = {
        mode = "0400";
        restartUnits = [ "ob1.service" ];
      };
    };
    sops.templates."hermes-ob1.env" = {
      content = ''
        OB1_TOKEN=${config.sops.placeholder."knowledge-agent/ob1_token"}
      '';
      mode = "0400";
    };
  };
}
