{ config, lib, pkgs, ... }:

let
  cfg = config.modules.syncyomi;
in
{
  options.modules.syncyomi = {
    enable = lib.mkEnableOption "SyncYomi manga synchronization service";

    port = lib.mkOption {
      type = lib.types.port;
      default = 8282;
      description = "Port on which SyncYomi listens";
    };

    dataDir = lib.mkOption {
      type = lib.types.str;
      default = "/var/lib/syncyomi";
      description = "Directory to store SyncYomi data";
    };

    user = lib.mkOption {
      type = lib.types.str;
      default = "syncyomi";
      description = "User account under which SyncYomi runs";
    };

    group = lib.mkOption {
      type = lib.types.str;
      default = "syncyomi";
      description = "Group under which SyncYomi runs";
    };
  };

  config = lib.mkIf cfg.enable {
    # Register in the homelab service registry
    homelab.services.syncyomi = {
      monitoring.units = [ "syncyomi" ];
      displayName = "SyncYomi";
      subdomain = "manga";
      port = cfg.port;
      auth = "forward";
      groups = [ "homelab-admin" "family" ];
      icon = "syncyomi.png";
      homepage = {
        category = "System & Monitoring";
        description = "Manga sync server";
      };
    };

    # Create SyncYomi user and group
    users.users.${cfg.user} = {
      isSystemUser = true;
      group = cfg.group;
      home = cfg.dataDir;
      createHome = true;
    };

    users.groups.${cfg.group} = { };

    # Create data directory
    systemd.tmpfiles.rules = [
      "d ${cfg.dataDir} 0755 ${cfg.user} ${cfg.group} -"
      "d ${cfg.dataDir}/config 0755 ${cfg.user} ${cfg.group} -"
    ];

    # SyncYomi systemd service
    systemd.services.syncyomi = {
      description = "SyncYomi manga synchronization service";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];

      serviceConfig = {
        Type = "simple";
        User = cfg.user;
        Group = cfg.group;
        WorkingDirectory = cfg.dataDir;
        ExecStart = "${pkgs.syncyomi}/bin/syncyomi --config=${cfg.dataDir}/config";
        Restart = "on-failure";
        RestartSec = "5s";

        # Security hardening
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ReadWritePaths = [ cfg.dataDir ];
      };

      environment = {
        SYNCYOMI_PORT = toString cfg.port;
        SYNCYOMI_CONFIG_DIR = "${cfg.dataDir}/config";
      };
    };

  };
}
