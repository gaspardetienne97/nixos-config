{
  pkgs,
  lib,
  config,
  ...
}:
{

  options.modules.homepage = {
    enable = lib.mkEnableOption "homepage configuration";
  };

  config = lib.mkIf config.modules.homepage.enable {
    # Register in the homelab service registry (no tile — it IS the dashboard)
    homelab.services.homepage = {
      displayName = "Homepage";
      subdomain = "services";
      port = 8082;
      auth = "forward";
      groups = [
        "homelab-admin"
        "family"
      ];
    };

    services.homepage-dashboard = {
      enable = true;
      listenPort = 8082;

      # Modern settings configuration
      settings = {
        title = "Gaspard's Homelab Services Dashboard";
        ##TODO: Use custom favicon
        favicon = "https://cdn.jsdelivr.net/gh/walkxcode/dashboard-icons/png/homepage.png";

        # Modern translucent gradient background
        background = {
          blur = "sm"; # sm, md, lg, xl
          saturate = 50;
          brightness = 50;
          opacity = 20;
        };

        # Modern theme configuration
        theme = "dark";
        color = "slate";

        # Header configuration
        headerStyle = "clean";

        # Quick launch search
        quicklaunch = {
          searchDescriptions = true;
          hideInternetSearch = false;
          hideVisitURL = false;
        };

        # Layout options
        layout = {
          "Media & Entertainment" = {
            style = "row";
            columns = 3;
            header = true;
          };
          "Cloud & Productivity" = {
            style = "row";
            columns = 2;
            header = true;
          };
          "Media Management" = {
            style = "row";
            columns = 4;
            header = true;
          };
          "System & Monitoring" = {
            style = "row";
            columns = 3;
            header = true;
          };
        };

        # Hide version and language in footer for cleaner look
        hideVersion = true;
        language = "en";
      };

      # System resource widgets
      widgets = [
        {
          resources = {
            label = "System Resources";
            cpu = true;
            memory = true;
            disk = "/";
            expanded = true;
            units = "bytes";
          };
        }
        {
          resources = {
            label = "Storage";
            disk = [
              "/media"
              "/vault"
            ];
            expanded = true;
            units = "bytes";
          };
        }
        {
          datetime = {
            text_size = "xl";
            format = {
              dateStyle = "long";
              timeStyle = "short";
              hour12 = true;
            };
          };
        }
      ];

      # Modern service configuration with proper icons and widgets
      services = [
        {
          "Media & Entertainment" = [
            {
              "Personal Website" = {
                icon = "homepage.png";
                href = "https://gaspardetienne.com";
                description = "Main personal website";
                server = "localhost";
                container = "personal-website";
              };
            }
            {
              "Jellyfin" = {
                icon = "jellyfin.png";
                href = "https://stream.gaspardetienne.com";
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
            }
            {
              "Immich" = {
                icon = "immich.png";
                href = "https://photos.gaspardetienne.com";
                description = "Photo management & backup";
                widget = {
                  type = "immich";
                  url = "http://localhost:2283";
                  key = "{{HOMEPAGE_VAR_IMMICH_API_KEY}}";
                };
              };
            }
            {
              "Jellyseerr" = {
                icon = "jellyseerr.png";
                href = "https://requests.gaspardetienne.com";
                description = "Media request management";
                widget = {
                  type = "jellyseerr";
                  url = "http://localhost:5055";
                  key = "{{HOMEPAGE_VAR_JELLYSEERR_API_KEY}}";
                };
              };
            }
          ];
        }

        {
          "Cloud & Productivity" = [
            {
              "Nextcloud" = {
                icon = "nextcloud.png";
                href = "https://cloud.gaspardetienne.com";
                description = "Personal cloud storage";
                widget = {
                  type = "nextcloud";
                  url = "https://cloud.gaspardetienne.com";
                  username = "{{HOMEPAGE_VAR_NEXTCLOUD_USERNAME}}";
                  password = "{{HOMEPAGE_VAR_NEXTCLOUD_PASSWORD}}";
                };
              };
            }
            {
              "Firefly III" = {
                icon = "firefly.png";
                href = "https://finance.gaspardetienne.com";
                description = "Personal finance management";
                widget = {
                  type = "firefly";
                  url = "https://finance.gaspardetienne.com";
                  token = "{{HOMEPAGE_VAR_FIREFLY_TOKEN}}";
                };
              };
            }
          ];
        }

        {
          "Media Management" = [
            {
              "Sonarr" = {
                icon = "sonarr.png";
                href = "https://sonarr.gaspardetienne.com";
                description = "TV series management";
                widget = {
                  type = "sonarr";
                  url = "http://localhost:8989";
                  key = "{{HOMEPAGE_VAR_SONARR_API_KEY}}";
                  enableQueue = true;
                };
              };
            }
            {
              "Radarr" = {
                icon = "radarr.png";
                href = "https://radarr.gaspardetienne.com";
                description = "Movie management";
                widget = {
                  type = "radarr";
                  url = "http://localhost:7878";
                  key = "{{HOMEPAGE_VAR_RADARR_API_KEY}}";
                  enableQueue = true;
                };
              };
            }
            {
              "Lidarr" = {
                icon = "lidarr.png";
                href = "https://lidarr.gaspardetienne.com";
                description = "Music management";
                widget = {
                  type = "lidarr";
                  url = "http://localhost:8686";
                  key = "{{HOMEPAGE_VAR_LIDARR_API_KEY}}";
                  enableQueue = true;
                };
              };
            }
            {
              "Prowlarr" = {
                icon = "prowlarr.png";
                href = "https://prowlarr.gaspardetienne.com";
                description = "Indexer management";
                widget = {
                  type = "prowlarr";
                  url = "http://localhost:9696";
                  key = "{{HOMEPAGE_VAR_PROWLARR_API_KEY}}";
                };
              };
            }
            {
              "Transmission" = {
                icon = "transmission.png";
                href = "https://torrents.gaspardetienne.com";
                description = "Torrent client";
                widget = {
                  type = "transmission";
                  url = "http://localhost:9052";
                  username = "{{HOMEPAGE_VAR_TRANSMISSION_USERNAME}}";
                  password = "{{HOMEPAGE_VAR_TRANSMISSION_PASSWORD}}";
                  rpcUrl = "/transmission/";
                };
              };
            }
          ];
        }

        {
          "System & Monitoring" = [
            {
              "Authelia" = {
                icon = "authelia.png";
                href = "https://auth.gaspardetienne.com";
                description = "Authentication & authorization";
              };
            }
            {
              "Grafana" = {
                icon = "grafana.png";
                href = "https://monitoring.gaspardetienne.com";
                description = "Monitoring dashboard";
                widget = {
                  type = "grafana";
                  url = "http://localhost:3001";
                  username = "{{HOMEPAGE_VAR_GRAFANA_USERNAME}}";
                  password = "{{HOMEPAGE_VAR_GRAFANA_PASSWORD}}";
                };
              };
            }
            {
              "Ollama" = {
                icon = "ollama.png";
                href = "https://ai.gaspardetienne.com";
                description = "Local AI/LLM server";
                widget = {
                  type = "ollama";
                  url = "http://localhost:11434";
                };
              };
            }
            {
              "SyncYomi" = {
                icon = "mihon.png";
                href = "https://manga.gaspardetienne.com";
                description = "Manga sync server";
              };
            }
          ];
        }
      ];

      # Bookmarks for quick access
      bookmarks = [
        {
          "Development" = [
            {
              "GitHub" = [
                {
                  icon = "github.png";
                  href = "https://github.com";
                }
              ];
            }
            {
              "NixOS Search" = [
                {
                  icon = "nixos.png";
                  href = "https://search.nixos.org";
                }
              ];
            }
          ];
        }
        {
          "Documentation" = [
            {
              "Homepage Docs" = [
                {
                  icon = "homepage.png";
                  href = "https://gethomepage.dev";
                }
              ];
            }
            {
              "Cloudflare" = [
                {
                  icon = "cloudflare.png";
                  href = "https://dash.cloudflare.com";
                }
              ];
            }
          ];
        }
      ];
    };
  };
}
