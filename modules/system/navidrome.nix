{ config, lib, ... }:
let
  cfg = config.modules.navidrome;
  backupDir = "/var/lib/navidrome/backups";
in
{
  options.modules.navidrome.enable = lib.mkEnableOption "Navidrome alongside Jellyfin for music";

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.modules.nixarr.enable;
        message = "Navidrome shares the nixarr music library and media group.";
      }
    ];

    services.navidrome = {
      enable = true;
      openFirewall = false;
      settings = {
        Address = "127.0.0.1";
        Port = 4533;
        MusicFolder = "${config.modules.nixarr.mediaDir}/music";
        EnableSharing = false;
        EnableInsightsCollector = false;
        Plugins.Enabled = false;
        Scanner.Schedule = "@every 15m";
        # Browser access has an Authentik gate; Navidrome accounts authenticate
        # both its UI and native apps. No client-supplied header grants access.
        ExtAuth.TrustedSources = "";
        Backup = {
          Path = backupDir;
          Schedule = "0 1 * * *";
          Count = 7;
        };
      };
    };

    users.users.navidrome.extraGroups = [ "media" ];
    systemd.services.navidrome.after = [ "systemd-tmpfiles-setup.service" ];
    systemd.tmpfiles.rules = [ "d ${backupDir} 0700 navidrome navidrome - -" ];

    homelab.services.navidrome = {
      monitoring = {
        units = [ "navidrome" ];
        probe.path = "/ping";
      };
      displayName = "Navidrome";
      subdomain = "music";
      port = config.services.navidrome.settings.Port;
      auth = "forward";
      nativeAuthPaths = [ "/rest/*" ];
      groups = [ "homelab-admin" ];
      preserveHost = true;
      icon = "navidrome.png";
      homepage = {
        category = "Media & Entertainment";
        description = "Music streaming — compare with Jellyfin";
      };
    };

    # Archive Navidrome's consistent built-in backups, not its live SQLite DB.
    services.restic.backups = lib.mkIf config.modules.backup.enable {
      homelab-local = lib.mkIf config.modules.backup.enableLocalBackup {
        paths = [ backupDir ];
      };
      homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup {
        paths = [ backupDir ];
      };
    };
  };
}
