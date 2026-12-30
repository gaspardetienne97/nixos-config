# The assistant's browser: Hermes' browser_* tools (navigate, read, click,
# type, screenshot) drive it over loopback. Camoucat rather than Chromium
# because it opened more ordinary sites, Reddit included (2026-12-30 trial).
# No accounts are signed in and nothing is kept between restarts.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.camofox;
  name = "camofox";
in
{
  options.modules.camofox = {
    enable = lib.mkEnableOption "the assistant's web browser (Camoucat)";
    port = lib.mkOption {
      type = lib.types.port;
      default = 9377;
    };
  };

  config = lib.mkIf cfg.enable (
    lib.mkMerge [
      # What it opens comes from web pages and an agent: public internet only.
      (import ../browser-isolation.nix {
        inherit lib pkgs name;
        # Not even its own port: a page could drive the browser through it.
        loopbackPorts = [ ];
      })
      {
        # Internal: its unit failing alerts on Telegram.
        homelab.services.${name} = {
          displayName = "Assistant's browser";
          expose = false;
          monitoring.units = [ name ];
        };

        systemd.services.${name} = {
          description = "Browser for the assistant (Camoucat)";
          wantedBy = [ "multi-user.target" ];
          environment = {
            CAMOFOX_BIND_HOST = "127.0.0.1";
            CAMOFOX_PORT = toString cfg.port;
            NODE_ENV = "production";
            # On by default: sends crash reports, site names included, to its maker.
            CAMOFOX_CRASH_REPORT_ENABLED = "false";
            # Its default (2000 MB) restarted the browser in the middle of a page.
            BROWSER_RSS_RESTART_THRESHOLD_MB = "3500";
            HOME = "/run/${name}";
            XDG_CACHE_HOME = "/run/${name}/cache";
          };
          serviceConfig = {
            ExecStart = lib.getExe (pkgs.callPackage ./package.nix { });
            Restart = "on-failure";
            RestartSec = 10;
            DynamicUser = true;
            User = name;
            # Cookies and caches: gone on every restart.
            RuntimeDirectory = name;
            RuntimeDirectoryMode = "0700";
            WorkingDirectory = "/run/${name}";
            MemoryMax = "5G";
            TasksMax = 2000;

            # No RestrictNamespaces or SystemCallFilter: Firefox builds its own
            # sandbox around each page out of namespaces and chroot.
            CapabilityBoundingSet = "";
            NoNewPrivileges = true;
            LockPersonality = true;
            PrivateDevices = true;
            PrivateTmp = true;
            ProtectClock = true;
            ProtectControlGroups = true;
            ProtectHome = true;
            ProtectHostname = true;
            ProtectKernelLogs = true;
            ProtectKernelModules = true;
            ProtectKernelTunables = true;
            ProtectProc = "invisible";
            ProtectSystem = "strict";
            RestrictRealtime = true;
            RestrictSUIDSGID = true;
            RestrictAddressFamilies = [
              "AF_UNIX"
              "AF_INET"
              "AF_INET6"
              "AF_NETLINK"
            ];
            InaccessiblePaths = [
              "-/vault"
              "-/run/tailscale"
              "-/run/postgresql"
              "-/run/avahi-daemon"
              "-/run/cups"
              "-/run/sba"
            ];
          };
        };
      }
    ]
  );
}
