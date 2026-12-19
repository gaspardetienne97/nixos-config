{
  pkgs,
  lib,
  nixarr,
  config,
  ...
}:
let
  cfg = config.modules.nixarr;
  qbittorrentHost = if cfg.vpnEnable then "192.168.15.1" else "127.0.0.1";
  qbittorrentPort = config.nixarr.qbittorrent.qui.internalPort;
  mediaManagement = {
    copyUsingHardlinks = true;
    setPermissionsLinux = true;
    chmodFolder = "775";
    chownGroup = "media";
  };
  syncConfig = pkgs.writeText "arr-extra-settings.json" (
    builtins.toJSON {
      urls = {
        sonarr = "http://127.0.0.1:${toString config.nixarr.sonarr.port}/api/v3";
        radarr = "http://127.0.0.1:${toString config.nixarr.radarr.port}/api/v3";
        lidarr = "http://127.0.0.1:${toString config.nixarr.lidarr.port}/api/v1";
        prowlarr = "http://127.0.0.1:${toString config.nixarr.prowlarr.port}/api/v1";
        seerr = "http://127.0.0.1:${toString config.nixarr.seerr.port}/api/v1";
      };
      libraries = {
        sonarr = {
          inherit mediaManagement;
          rootFolder.path = "${cfg.mediaDir}/shows";
        };
        radarr = {
          inherit mediaManagement;
          rootFolder.path = "${cfg.mediaDir}/movies";
        };
        lidarr = {
          inherit mediaManagement;
          rootFolder = {
            path = "${cfg.mediaDir}/music";
            name = "Music";
            qualityProfile = "Any";
            metadataProfile = "Standard";
            defaultMonitorOption = "all";
            defaultNewItemMonitorOption = "all";
          };
          # nixarr has downloadClients options for Sonarr/Radarr, but not Lidarr.
          downloadClient = {
            name = "qBittorrent";
            implementation = "QBittorrent";
            enable = true;
            fields = {
              host = qbittorrentHost;
              port = qbittorrentPort;
              useSsl = false;
              musicCategory = "lidarr";
            };
          };
        };
      };
      qbittorrent = {
        url = "http://${qbittorrentHost}:${toString qbittorrentPort}/api/v2";
        # Preserve the existing paths: changing a category path moves its torrents.
        categories = {
          tv-sonarr.savePath = "";
          radarr.savePath = "";
          lidarr.savePath = "${cfg.dataDir}/qbittorrent/lidarr";
        };
      };
      prowlarrProxy = {
        name = "FlareSolverr";
        implementation = "FlareSolverr";
        tag = "flaresolverr";
        fields = {
          host = "http://localhost:${toString config.services.flaresolverr.port}/";
          requestTimeout = 60;
        };
      };
      seerr = {
        sonarr = {
          name = "Sonarr";
          hostname = "127.0.0.1";
          port = config.nixarr.sonarr.port;
          profile = "WEB-1080p";
          activeDirectory = "${cfg.mediaDir}/shows";
          animeProfile = "HD - 720p/1080p";
          activeAnimeDirectory = "${cfg.mediaDir}/shows";
          animeSeriesType = "anime";
          enableSeasonFolders = true;
          is4k = false;
          isDefault = true;
          syncEnabled = true;
          preventSearch = false;
          tagRequests = true;
          useSsl = false;
          baseUrl = "";
        };
        radarr = {
          name = "Radarr";
          hostname = "127.0.0.1";
          port = config.nixarr.radarr.port;
          profile = "HD Bluray + WEB";
          activeDirectory = "${cfg.mediaDir}/movies";
          minimumAvailability = "released";
          is4k = false;
          isDefault = true;
          syncEnabled = true;
          preventSearch = false;
          tagRequests = true;
          useSsl = false;
          baseUrl = "";
        };
      };
    }
  );
  syncService = phase: apps: {
    description = "Configure media stack (${phase}) through local APIs";
    wantedBy = [ "multi-user.target" ];
    requires = map (app: "${app}-api.service") apps;
    after = map (app: "${app}-api.service") apps;
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      DynamicUser = true;
      LoadCredential = map (app: "${app}.api-key:${cfg.stateDir}/secrets/${app}.api-key") apps;
      ExecStart = "${pkgs.python3}/bin/python3 ${./arr-sync.py} --config ${syncConfig} --credentials %d --phase ${phase}";
      TimeoutStartSec = "5min";
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      RestrictAddressFamilies = [
        "AF_INET"
        "AF_INET6"
      ];
    };
  };
in
{
  imports = [
    nixarr.nixosModules.default
    ./nixarr-sync-fixes.nix
  ];

  options.modules.nixarr = {
    enable = lib.mkEnableOption "NixArr media management suite";

    shelfmarkHardcoverApiKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Runtime file containing the Hardcover API token (for example a sops secret path). Null preserves the token saved in Shelfmark's UI.";
    };

    # Trash-guides compliant structure: all under one root for hardlinks to work
    # https://trash-guides.info/File-and-Folder-Structure/
    dataDir = lib.mkOption {
      type = lib.types.str;
      default = "/data";
      description = "Root data directory (torrents and media must share this filesystem for hardlinks)";
    };

    mediaDir = lib.mkOption {
      type = lib.types.str;
      default = "${config.modules.nixarr.dataDir}/library";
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
    sops.secrets."hardcover/api_key" = lib.mkIf config.nixarr.shelfmark.enable {
      mode = "0400";
      restartUnits = [ "shelfmark.service" ];
    };
    modules.nixarr.shelfmarkHardcoverApiKeyFile = lib.mkIf config.nixarr.shelfmark.enable (
      lib.mkDefault config.sops.secrets."hardcover/api_key".path
    );

    assertions = [
      {
        assertion = cfg.mediaDir == "${cfg.dataDir}/library";
        message = "nixarr library paths must match its managed dataDir/library layout";
      }
    ];

    # Register enabled nixarr sub-services in the homelab service registry.
    # Each entry is guarded by its own nixarr enable flag so disabling a
    # sub-service removes its registration. Readarr is not registered
    # (removed from the nixarr dev branch, no enable flag exists).
    homelab.services = {
      shelfmark = lib.mkIf config.nixarr.shelfmark.enable {
        monitoring.units = [ "shelfmark" ];
        displayName = "Shelfmark";
        subdomain = "shelfmark";
        port = config.nixarr.shelfmark.port;
        auth = "forward";
        groups = [ "homelab-admin" ];
        websockets = true;
        icon = "shelfmark.png";
        homepage = {
          category = "Media Management";
          description = "Book and audiobook search and downloads";
        };
      };
      jellyfin = lib.mkIf config.nixarr.jellyfin.enable {
        monitoring = {
          units = [ "jellyfin" ];
          probe.path = "/health";
        };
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

      jellyseerr = lib.mkIf config.nixarr.seerr.enable {
        monitoring = {
          units = [ "seerr" ];
          probe.path = "/api/v1/status";
        };
        displayName = "Seerr";
        subdomain = "requests";
        port = 5055;
        auth = "oidc";
        preserveHost = true;
        groups = [
          "homelab-admin"
          "family"
          "friends"
        ];
        icon = "seerr.png";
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
        monitoring = {
          units = [ "sonarr" ];
          probe.path = "/ping";
        };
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
        monitoring = {
          units = [ "radarr" ];
          probe.path = "/ping";
        };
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
        monitoring = {
          units = [ "lidarr" ];
          probe.path = "/ping";
        };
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
        monitoring = {
          units = [ "prowlarr" ];
          probe.path = "/ping";
        };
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
        monitoring.units = [ "bazarr" ];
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
        monitoring.units = [ "qbittorrent" "qui" ] ++ lib.optional cfg.vpnEnable "wg";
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
    # Exporters nixarr enables, on loopback: the systemd exporter defaults to
    # 0.0.0.0, and NixOS's exportarr module ignores listenAddress (exportarr
    # binds to $INTERFACE, default 0.0.0.0).
    services.prometheus.exporters =
      lib.genAttrs [
        "exportarr-sonarr"
        "exportarr-radarr"
        "exportarr-lidarr"
        "exportarr-prowlarr"
      ] (_: { environment.INTERFACE = "127.0.0.1"; })
      // {
        systemd.listenAddress = "127.0.0.1";
      };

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
      audiobookshelf.enable = false; # Grimmory serves ebooks and audiobooks.
      shelfmark.enable = true;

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
              host = qbittorrentHost;
              port = qbittorrentPort;
              useSsl = false;
              tvCategory = "tv-sonarr"; # Preserve the category used by existing downloads.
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
              host = qbittorrentHost;
              port = qbittorrentPort;
              useSsl = false;
              movieCategory = "radarr";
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

      # Readarr is gone from nixarr; Shelfmark handles book acquisition.

      # Media request management - Jellyseerr, renamed to Seerr upstream.
      # The homelab.services key above stays `jellyseerr`: it feeds the Caddy
      # subdomain, Authentik provider and homepage widget type, none of which
      # renamed.
      seerr.enable = true;
      seerr.package = import ./seerr-preview.nix { inherit pkgs; };

      # Prometheus exporters for all services, scraped by monitoring.nix.
      # Loopback only: nixarr defaults them to 0.0.0.0.
      exporters.enable = true;
      sonarr.exporter.listenAddr = "127.0.0.1";
      radarr.exporter.listenAddr = "127.0.0.1";
      lidarr.exporter.listenAddr = "127.0.0.1";
      prowlarr.exporter.listenAddr = "127.0.0.1";
      # Not the WireGuard exporter: it runs inside the "wg" namespace, reached
      # through VPN-Confinement's port forward, so it must listen on all of
      # the namespace's addresses (127.0.0.1 there broke the scrape with 502).

      # Quality management - Recyclarr (trash-guides defaults)
      # API keys are injected automatically via SONARR_API_KEY / RADARR_API_KEY env vars.
      # Recyclarr creates and maintains the profiles used by Seerr.
      recyclarr = {
        enable = true;
        schedule = "daily";
        configuration = {
          sonarr = {
            series = {
              base_url = "http://localhost:8989";
              api_key = "!env_var SONARR_API_KEY";
              quality_definition.type = "series";
              quality_profiles = [
                {
                  name = "WEB-1080p";
                  min_format_score = 0;
                  upgrade = {
                    allowed = true;
                    until_quality = "WEB 1080p";
                    until_score = 10000;
                  };
                  qualities = [
                    {
                      name = "WEB 1080p";
                      qualities = [
                        "WEBDL-1080p"
                        "WEBRip-1080p"
                      ];
                    }
                  ];
                }
              ];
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
                    {
                      name = "WEB-1080p";
                      score = -10000;
                    }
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
              quality_profiles =
                map
                  (profile: {
                    inherit (profile) name;
                    min_format_score = 0;
                    upgrade = {
                      allowed = true;
                      until_quality = profile.quality;
                      until_score = 10000;
                    };
                    qualities = [
                      {
                        name = profile.quality;
                        qualities = profile.qualities;
                      }
                    ];
                  })
                  [
                    {
                      name = "HD Bluray + WEB";
                      quality = "HD 1080p";
                      qualities = [
                        "Bluray-1080p"
                        "WEBDL-1080p"
                        "WEBRip-1080p"
                      ];
                    }
                    {
                      name = "UHD Bluray + WEB";
                      quality = "UHD 2160p";
                      qualities = [
                        "Bluray-2160p"
                        "WEBDL-2160p"
                        "WEBRip-2160p"
                      ];
                    }
                  ];
              delete_old_custom_formats = true;
              custom_formats = [
                # Block bad releases
                {
                  trash_ids = [
                    "ed38b889b31be83fda192888e2286d83" # BR-DISK
                    "90a6f9a284dff5103f6346090e6280c8" # LQ
                    "dc98083864ea246d05a42df0d05f81cc" # x265 (HD)
                  ];
                  assign_scores_to = [
                    {
                      name = "HD Bluray + WEB";
                      score = -10000;
                    }
                    {
                      name = "UHD Bluray + WEB";
                      score = -10000;
                    }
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
      shelfmark.extraGroups = lib.mkIf config.nixarr.shelfmark.enable [ "media" ];
    };

    services.shelfmark.environment = lib.mkIf config.nixarr.shelfmark.enable {
      SEARCH_MODE = "universal";
      HARDCOVER_ENABLED = "true";
      METADATA_PROVIDER = "hardcover";
      METADATA_PROVIDER_AUDIOBOOK = "hardcover";
      METADATA_PROVIDER_COMBINED = "hardcover";
      PROWLARR_ENABLED = "true";
      PROWLARR_URL = "http://127.0.0.1:${toString config.nixarr.prowlarr.port}";
      DEFAULT_RELEASE_SOURCE = "prowlarr";
      DEFAULT_RELEASE_SOURCE_AUDIOBOOK = "prowlarr";
      PROWLARR_TORRENT_CLIENT = "qbittorrent";
      QBITTORRENT_URL = "http://${qbittorrentHost}:${toString qbittorrentPort}";
      QBITTORRENT_CATEGORY = "shelfmark";
      QBITTORRENT_CATEGORY_AUDIOBOOK = "shelfmark";
      QBITTORRENT_DOWNLOAD_DIR = "${cfg.dataDir}/qbittorrent/shelfmark";
      INGEST_DIR = lib.mkDefault "${cfg.mediaDir}/books";
      DESTINATION_AUDIOBOOK = lib.mkDefault "${cfg.mediaDir}/books";
      FILE_ORGANIZATION_AUDIOBOOK = "organize";
      SESSION_COOKIE_SECURE = "true";
    };

    # Service dependencies and ordering
    # The initial OIDC rollout used narrow persistent overrides to avoid
    # activating unrelated pending changes. Retire them on the next switch,
    # when this configuration supplies the same package and proxy route.
    system.activationScripts.seerr-oidc-rollout-cleanup.text = ''
      rm -f /etc/systemd/system.control/seerr.service.d/oidc-preview.conf
      rm -f /etc/systemd/system.control/caddy.service.d/seerr-oidc.conf
      rm -f /nix/var/nix/gcroots/seerr-oidc-preview
    '';

    systemd.services = {
      shelfmark = lib.mkIf config.nixarr.shelfmark.enable {
        requires = [ "prowlarr-api.service" ];
        after = [
          "prowlarr-api.service"
          "qbittorrent.service"
        ];
        serviceConfig = {
          LoadCredential = [
            "prowlarr.api-key:${cfg.stateDir}/secrets/prowlarr.api-key"
          ]
          ++ lib.optional (
            cfg.shelfmarkHardcoverApiKeyFile != null
          ) "hardcover.api-key:${cfg.shelfmarkHardcoverApiKeyFile}";
          ExecStart = lib.mkForce (
            pkgs.writeShellScript "shelfmark-start" ''
              set -eu
              PROWLARR_API_KEY="$(cat "$CREDENTIALS_DIRECTORY/prowlarr.api-key")"
              export PROWLARR_API_KEY
              ${lib.optionalString (cfg.shelfmarkHardcoverApiKeyFile != null) ''
                HARDCOVER_API_KEY="$(cat "$CREDENTIALS_DIRECTORY/hardcover.api-key")"
                export HARDCOVER_API_KEY
              ''}
              exec ${lib.getExe config.services.shelfmark.package} -b ${config.services.shelfmark.environment.FLASK_HOST}:${config.services.shelfmark.environment.FLASK_PORT}
            ''
          );
        };
      };
      arr-library-sync =
        lib.recursiveUpdate
          (syncService "core" [
            "sonarr"
            "radarr"
            "lidarr"
            "prowlarr"
          ])
          {
            requires =
              (map (app: "${app}-api.service") [
                "sonarr"
                "radarr"
                "lidarr"
                "prowlarr"
              ])
              ++ [
                "qbittorrent.service"
                "flaresolverr.service"
              ];
            after =
              (map (app: "${app}-api.service") [
                "sonarr"
                "radarr"
                "lidarr"
                "prowlarr"
              ])
              ++ [
                "qbittorrent.service"
                "flaresolverr.service"
                "sonarr-sync-config.service"
                "radarr-sync-config.service"
              ];
            before = [ "prowlarr-sync-config.service" ];
          };
      arr-seerr-sync =
        lib.recursiveUpdate
          (syncService "seerr" [
            "sonarr"
            "radarr"
            "seerr"
          ])
          {
            requires = [
              "sonarr-api.service"
              "radarr-api.service"
              "seerr-api.service"
              "recyclarr.service"
              "arr-library-sync.service"
            ];
            after = [
              "sonarr-api.service"
              "radarr-api.service"
              "seerr-api.service"
              "recyclarr.service"
              "arr-library-sync.service"
            ];
          };
      # Ensure media directories exist before services start
      sonarr.after = [ "systemd-tmpfiles-setup.service" ];
      radarr.after = [ "systemd-tmpfiles-setup.service" ];
      lidarr.after = [ "systemd-tmpfiles-setup.service" ];
      bazarr.after = [ "systemd-tmpfiles-setup.service" ];
      jellyfin.after = [ "systemd-tmpfiles-setup.service" ];
      # qbittorrent's sandbox binds /run/nscd; order after nscd so the mount source exists
      qbittorrent.after = [
        "systemd-tmpfiles-setup.service"
        "nscd.service"
      ];

      # Set proper umask for file permissions
      jellyfin.serviceConfig.UMask = lib.mkForce "0002";
      qbittorrent.serviceConfig.UMask = lib.mkForce "0002";
    };
  };
}
