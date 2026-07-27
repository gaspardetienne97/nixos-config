{
  pkgs,
  lib,
  nixarr,
  nixarrSrcPatched,
  config,
  ...
}:
{
  imports = [
    # nixarrSrcPatched is the nixarr source with jellyfin 10.11.11 hash added
    # (patched at flake-eval time to avoid pkgs-in-imports infinite recursion)
    "${nixarrSrcPatched}/nixarr"
    # vpnconfinement — second element of the original nixarr module's imports
    (builtins.elemAt nixarr.nixosModules.default.imports 1)
  ];

  options.modules.nixarr = {
    enable = lib.mkEnableOption "NixArr media management suite";

    # Trash-guides compliant structure: all under one root for hardlinks to work
    # https://trash-guides.info/File-and-Folder-Structure/
    dataDir = lib.mkOption {
      type = lib.types.str;
      default = "/data";
      description = "Root data directory (torrents and media must share this filesystem for hardlinks)";
    };

    mediaDir = lib.mkOption {
      type = lib.types.str;
      default = "/data/media";
      description = "Final media library directory (Jellyfin reads from here)";
    };

    stateDir = lib.mkOption {
      type = lib.types.str;
      default = "/data/.state/nixarr";
      description = "Directory for service state data";
    };

    vpnEnable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable VPN for download clients";
    };
  };

  config = lib.mkIf config.modules.nixarr.enable {

    # Register enabled nixarr sub-services in the homelab service registry.
    # Each entry is guarded by its own nixarr enable flag so disabling a
    # sub-service removes its registration. Readarr is not registered
    # (removed from the nixarr dev branch, no enable flag exists).
    homelab.services = {
      jellyfin = lib.mkIf config.nixarr.jellyfin.enable {
        displayName = "Jellyfin";
        subdomain = "stream";
        port = 8096;
        auth = "oidc";
        groups = [
          "homelab-admin"
          "family"
          "friends"
        ];
        websockets = true;
        preserveHost = true;
        icon = "jellyfin.png";
        homepage = {
          category = "Media & Entertainment";
          description = "Media streaming server";
          widget = {
            type = "jellyfin";
            url = "http://localhost:8096";
            key = "{{HOMEPAGE_VAR_JELLYFIN_API_KEY}}";
            enableBlocks = true;
            enableNowPlaying = true;
            enableUser = false;
            showEpisodeNumber = true;
            expandOneStreamToTwoRows = false;
          };
        };
      };

      jellyseerr = lib.mkIf config.nixarr.jellyseerr.enable {
        displayName = "Jellyseerr";
        subdomain = "requests";
        port = 5055;
        auth = "forward";
        groups = [
          "homelab-admin"
          "family"
        ];
        icon = "jellyseerr.png";
        homepage = {
          category = "Media & Entertainment";
          description = "Media request management";
          widget = {
            type = "jellyseerr";
            url = "http://localhost:5055";
            key = "{{HOMEPAGE_VAR_JELLYSEERR_API_KEY}}";
          };
        };
      };

      sonarr = lib.mkIf config.nixarr.sonarr.enable {
        displayName = "Sonarr";
        subdomain = "sonarr";
        port = 8989;
        auth = "forward";
        groups = [ "homelab-admin" ];
        icon = "sonarr.png";
        homepage = {
          category = "Media Management";
          description = "TV series management";
          widget = {
            type = "sonarr";
            url = "http://localhost:8989";
            key = "{{HOMEPAGE_VAR_SONARR_API_KEY}}";
            enableQueue = true;
          };
        };
      };

      radarr = lib.mkIf config.nixarr.radarr.enable {
        displayName = "Radarr";
        subdomain = "radarr";
        port = 7878;
        auth = "forward";
        groups = [ "homelab-admin" ];
        icon = "radarr.png";
        homepage = {
          category = "Media Management";
          description = "Movie management";
          widget = {
            type = "radarr";
            url = "http://localhost:7878";
            key = "{{HOMEPAGE_VAR_RADARR_API_KEY}}";
            enableQueue = true;
          };
        };
      };

      lidarr = lib.mkIf config.nixarr.lidarr.enable {
        displayName = "Lidarr";
        subdomain = "lidarr";
        port = 8686;
        auth = "forward";
        groups = [ "homelab-admin" ];
        icon = "lidarr.png";
        homepage = {
          category = "Media Management";
          description = "Music management";
          widget = {
            type = "lidarr";
            url = "http://localhost:8686";
            key = "{{HOMEPAGE_VAR_LIDARR_API_KEY}}";
            enableQueue = true;
          };
        };
      };

      prowlarr = lib.mkIf config.nixarr.prowlarr.enable {
        displayName = "Prowlarr";
        subdomain = "prowlarr";
        port = 9696;
        auth = "forward";
        groups = [ "homelab-admin" ];
        icon = "prowlarr.png";
        homepage = {
          category = "Media Management";
          description = "Indexer management";
          widget = {
            type = "prowlarr";
            url = "http://localhost:9696";
            key = "{{HOMEPAGE_VAR_PROWLARR_API_KEY}}";
          };
        };
      };

      bazarr = lib.mkIf config.nixarr.bazarr.enable {
        displayName = "Bazarr";
        subdomain = "bazarr";
        port = 6767;
        auth = "forward";
        groups = [ "homelab-admin" ];
        icon = "bazarr.png";
        homepage = {
          category = "Media Management";
          description = "Subtitle management";
        };
      };

      torrents = lib.mkIf config.nixarr.qbittorrent.enable {
        displayName = "qBittorrent";
        subdomain = "torrents";
        port = config.nixarr.qbittorrent.webuiPort; # qui WebUI — single source, don't hardcode
        auth = "forward";
        groups = [ "homelab-admin" ];
        icon = "qbittorrent.png";
        homepage = {
          category = "Media Management";
          description = "Torrent client (qui WebUI)";
        };
      };
    };

    # Enable VA-API hardware acceleration for Jellyfin
    hardware.graphics = {
      enable = true;
      extraPackages = with pkgs; [
        intel-media-driver # Intel iGPU
        intel-vaapi-driver # Intel legacy
        libva-vdpau-driver
        libvdpau-va-gl
        nvidia-vaapi-driver # NVIDIA (if applicable)
      ];
    };

    # Hardware acceleration environment variables
    environment.variables = {
      VDPAU_DRIVER = "radeonsi";
      LIBVA_DRIVER_NAME = "radeonsi";
      LIBVA_DRIVERS_PATH = "${pkgs.libva}/lib/dri";
    };

    # System packages for media management
    environment.systemPackages = with pkgs; [
      libva-utils
      ffmpeg-full
      mediainfo
    ];

    # NixArr main configuration
    nixarr = {
      enable = true;

      # Media directories configuration.
      # nixarr.mediaDir = /data means nixarr manages:
      #   library:   /data/library/{movies,shows,music,...}
      #   downloads: /data/qbittorrent/{radarr,sonarr,...}
      mediaDir = config.modules.nixarr.dataDir;
      stateDir = config.modules.nixarr.stateDir;

      # VPN configuration for download clients
      vpn = lib.mkIf config.modules.nixarr.vpnEnable {
        enable = true;
        # VPN configuration file from SOPS secrets
        wgConf = config.sops.secrets."nixarr_wg_conf".path;
      };

      # Media server - Jellyfin
      jellyfin.enable = true;

      # Download client - qBittorrent (routes through VPN)
      # First-time setup: open :5252 in browser; point qui to http://192.168.15.1:8085 (VPN) or http://127.0.0.1:8085
      # See: https://github.com/nix-media-server/nixarr/blob/dev/docs/wiki/examples/example-4/index.md
      qbittorrent = {
        enable = true;
        vpn.enable = config.modules.nixarr.vpnEnable;
        # Should match your VPN provider's forwarded port
        peerPort = 50000;
        # Port for the qui WebUI (proxies to qBittorrent's internal API at :8085)
        webuiPort = 5252;

        extraConfig = {
          BitTorrent = {
            "Session\\MaxActiveDownloads" = 5;
            "Session\\MaxActiveTorrents" = 10;
            "Session\\MaxActiveUploads" = 5;
            # Pause when ratio reached (0=Pause, not 1=Remove — required for Sonarr/Radarr CDH)
            "Session\\GlobalMaxRatio" = 2.0;
            "Session\\MaxRatioAction" = 0;
          };
        };
      };

      # Indexer management - Prowlarr
      prowlarr = {
        enable = true;
        settings-sync = {
          # Automatically push all indexers to every enabled arr app
          enable-nixarr-apps = true;

          # Tags for organizing indexers by privacy level
          tags = [
            "public"
            "private"
            "flaresolverr"
          ];

          # Declarative indexers: Prowlarr validates connectivity on every API save.
          # Most public trackers are Cloudflare-protected — uncomment only once
          # FlareSolverr is configured in Prowlarr UI and assigned to the indexer.
          # To re-enable: Settings → Indexers → Add Proxy → FlareSolverr (http://localhost:8191)
          indexers = [
            {
              sort_name = "1337x";
              tags = [
                "public"
                "flaresolverr"
              ];
            }
            {
              sort_name = "eztv";
              tags = [
                "public"
                "flaresolverr"
              ];
            }
            # Internet Archive: occasionally times out — re-enable when stable
            # { sort_name = "internet archive"; tags = [ "public" ]; }
            {
              sort_name = "limetorrents";
              tags = [
                "public"
                "flaresolverr"
              ];
            }
            {
              sort_name = "nyaa si";
              tags = [ "public" ];
            }
            {
              sort_name = "pirate bay";
              tags = [
                "public"
                "flaresolverr"
              ];
            }
            {
              sort_name = "subsplease";
              tags = [ "public" ];
            }
            {
              sort_name = "yts";
              tags = [
                "public"
                "flaresolverr"
              ];
            }
            # DigitalCore — needs sops secret first:
            #   1. sops secrets/secrets.yaml → add: digitalcore_api_key: <your-key>
            #   2. uncomment in secrets.nix
            # {
            #   sort_name = "digitalcore";
            #   tags = [ "private" ];
            #   fields.apiKey.secret = config.sops.secrets."digitalcore_api_key".path;
            # }
          ];
        };
      };

      # TV show management - Sonarr
      sonarr = {
        enable = true;
        # Declaratively add qBittorrent as the download client.
        # nixarr only special-cases Transmission; for qBittorrent we use the generic list.
        # With VPN, qBittorrent runs in a network namespace reachable at 192.168.15.1:8085.
        settings-sync.downloadClients = [
          {
            name = "qBittorrent";
            implementation = "QBittorrent";
            fields = {
              host = if config.modules.nixarr.vpnEnable then "192.168.15.1" else "localhost";
              port = 8085; # qBittorrent internal API port (qui proxies webuiPort → 8085)
              useSsl = false;
            };
          }
        ];
      };

      # Movie management - Radarr
      radarr = {
        enable = true;
        settings-sync.downloadClients = [
          {
            name = "qBittorrent";
            implementation = "QBittorrent";
            fields = {
              host = if config.modules.nixarr.vpnEnable then "192.168.15.1" else "localhost";
              port = 8085; # qBittorrent internal API port
              useSsl = false;
            };
          }
        ];
      };

      # Music management - Lidarr
      lidarr.enable = true;

      # Subtitle management - Bazarr
      bazarr = {
        enable = true;
        settings-sync = {
          sonarr = {
            enable = true;
            config = {
              sync_only_monitored_series = true;
              sync_only_monitored_episodes = true;
            };
          };
          radarr = {
            enable = true;
            config.sync_only_monitored_movies = true;
          };
        };
      };

      # Book management - Readarr removed from nixarr dev branch

      # Media request management - Jellyseerr
      jellyseerr.enable = true;

      # Prometheus exporters for all services
      exporters.enable = true;

      # Quality management - Recyclarr (trash-guides defaults)
      # API keys are injected automatically via SONARR_API_KEY / RADARR_API_KEY env vars.
      # assign_scores_to profile names must match profiles you've created in Radarr/Sonarr.
      recyclarr = {
        enable = true;
        schedule = "daily";
        configuration = {
          sonarr = {
            series = {
              base_url = "http://localhost:8989";
              api_key = "!env_var SONARR_API_KEY";
              quality_definition.type = "series";
              delete_old_custom_formats = true;
              custom_formats = [
                # Block bad releases (apply to all profiles by assigning large negative scores)
                {
                  trash_ids = [
                    "47435ece6b99a0b477caf360e79ba0bb" # x265 (HD)
                    "fbcb31d8dabd2a319072b84fc0b7249c" # Extras
                    "9b64dff695c2115facf1b6ea59c9bd07" # x265 (no HDR/DV)
                  ];
                  assign_scores_to = [
                    { name = "WEB-1080p"; score = -10000; }
                  ];
                }
                # WEB release tiers
                {
                  trash_ids = [
                    "e6258996055b9fbab7e9cb2f75819294" # WEB Tier 01
                    "58790d4e2fdcd9733aa7ae68ba2bb503" # WEB Tier 02
                    "d84935abd3f8556dcd51d4f27e22d0a6" # WEB Tier 03
                  ];
                  assign_scores_to = [
                    { name = "WEB-1080p"; }
                  ];
                }
                # Audio formats
                {
                  trash_ids = [
                    "0d7824bb924701997f874e7ff7d4844a" # TrueHD ATMOS
                    "1808e4b9cee74e064dfae3f1db99dbfe" # TrueHD
                    "9d00418ba386a083fbf4d58235fc37ef" # DTS X
                    "c429417a57ea8c41d57e6990a8b0033f" # DTS-HD MA
                    "4232a509ce60c4e208d13825b7c06264" # DD+ ATMOS
                    "63487786a8b01b7f20dd2bc90dd4a477" # DD+
                  ];
                  assign_scores_to = [
                    { name = "WEB-1080p"; }
                  ];
                }
              ];
            };
          };
          radarr = {
            movies = {
              base_url = "http://localhost:7878";
              api_key = "!env_var RADARR_API_KEY";
              quality_definition.type = "movie";
              delete_old_custom_formats = true;
              custom_formats = [
                # Block bad releases
                {
                  trash_ids = [
                    "85c61753df5da1fb2aab6f2a47426b09" # BR-DISK
                    "9c11cd3f07101cdba90a2d81cf0e56b4" # LQ
                    "e2315f990da2e2cbfc9fa5b7a6fcfe48" # x265 (HD)
                  ];
                  assign_scores_to = [
                    { name = "HD Bluray + WEB"; score = -10000; }
                    { name = "UHD Bluray + WEB"; score = -10000; }
                  ];
                }
                # WEB release tiers
                {
                  trash_ids = [
                    "c20f169ef63c5f40c2def54abaf4438e" # WEB Tier 01
                    "403816d65392c79236dcb6dd591aeda4" # WEB Tier 02
                    "af94e0fe497124d1f9ce732069ec8c3b" # WEB Tier 03
                  ];
                  assign_scores_to = [
                    { name = "HD Bluray + WEB"; }
                    { name = "UHD Bluray + WEB"; }
                  ];
                }
                # Audio formats
                {
                  trash_ids = [
                    "496f355514737f7d83bf7aa4d24f8169" # TrueHD ATMOS
                    "3cafb66171b47f226146a0770576870f" # TrueHD
                    "2f22d89048b01681dde8afe203bf2e95" # DTS X
                    "dcf3ec6938fa32445f590a4da84256cd" # DTS-HD MA
                    "1af239278386be2919e1bcee0bde047e" # DD+ ATMOS
                    "185f1dd7264c4562b9022d963ac37424" # DD+
                  ];
                  assign_scores_to = [
                    { name = "HD Bluray + WEB"; }
                    { name = "UHD Bluray + WEB"; }
                  ];
                }
              ];
            };
          };
        };
      };
    };

    # Auth delegated to Caddy+Authentik — services trust the reverse proxy
    services.prowlarr.settings.auth.required = "External";
    services.sonarr.settings.auth.required = "External";
    services.radarr.settings.auth.required = "External";
    services.lidarr.settings.auth.required = "External";

    # FlareSolverr - Cloudflare bypass proxy for Prowlarr indexers
    services.flaresolverr = {
      enable = true;
      port = 8191;
    };

    # Create media directories with proper permissions
    # Structure follows trash-guides.info/File-and-Folder-Structure/
    systemd.tmpfiles.rules = [
      # Root data directory
      "d ${config.modules.nixarr.dataDir} 0775 root media"

      # State directory
      "d ${config.modules.nixarr.stateDir} 0755 root media"
    ];

    # User and group management
    users.groups.media = { };

    # Add service users to media group for file access
    users.users = {
      jellyfin.extraGroups = [
        "media"
        "render"
        "video"
      ];
      sonarr.extraGroups = [ "media" ];
      radarr.extraGroups = [ "media" ];
      lidarr.extraGroups = [ "media" ];
      bazarr.extraGroups = [ "media" ];
      prowlarr.extraGroups = [ "media" ];
      qbittorrent.extraGroups = [ "media" ];
    };

    # Service dependencies and ordering
    systemd.services = {
      # Ensure media directories exist before services start
      sonarr.after = [ "systemd-tmpfiles-setup.service" ];
      radarr.after = [ "systemd-tmpfiles-setup.service" ];
      lidarr.after = [ "systemd-tmpfiles-setup.service" ];
      bazarr.after = [ "systemd-tmpfiles-setup.service" ];
      jellyfin.after = [ "systemd-tmpfiles-setup.service" ];
      # qbittorrent's sandbox binds /run/nscd; order after nscd so the mount source exists
      qbittorrent.after = [ "systemd-tmpfiles-setup.service" "nscd.service" ];

      # Set proper umask for file permissions
      jellyfin.serviceConfig.UMask = lib.mkForce "0002";
      qbittorrent.serviceConfig.UMask = lib.mkForce "0002";
    };
  };
}
