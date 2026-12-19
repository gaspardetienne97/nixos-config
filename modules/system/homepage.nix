{
  pkgs,
  lib,
  config,
  ...
}:
let
  iconUrl = import ../shared/dashboard-icon-url.nix;
in
{

  options.modules.homepage = {
    enable = lib.mkEnableOption "homepage configuration";
  };

  config = lib.mkIf config.modules.homepage.enable {
    # Register in the homelab service registry (no tile — it IS the dashboard)
    homelab.services.homepage = {
      monitoring.units = [ "homepage-dashboard" ];
      displayName = "Homepage";
      icon = iconUrl "homepage.png";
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
        favicon = iconUrl "homepage.png";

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

      # Service tiles generated from the homelab.services registry.
      # Non-registry tiles (Personal Website) are folded into the generated
      # categories so no category section appears twice.
      # Category display order is attrset-alphabetical (no sort knob).
      services =
        let
          domain = config.homelab.domain;
          tiles = lib.filterAttrs (_: svc: svc.homepage != null) config.homelab.exposedServices;
          tileFor = svc: {
            ${svc.displayName} =
              {
                href = "https://${svc.subdomain}.${domain}";
              }
              // lib.optionalAttrs (svc.icon != null) { icon = iconUrl svc.icon; }
              // lib.optionalAttrs (svc.homepage.description != "") {
                description = svc.homepage.description;
              }
              // lib.optionalAttrs (svc.homepage.widget != null) { widget = svc.homepage.widget; };
          };
          generated = lib.mapAttrs (_: entries: map (e: e.tile) entries) (
            lib.groupBy (e: e.category) (
              lib.mapAttrsToList (_: svc: {
                category = svc.homepage.category;
                tile = tileFor svc;
              }) tiles
            )
          );
          # Hand-written tiles for things not in the registry, prepended to
          # their category's generated list.
          handWritten = {
            "Media & Entertainment" = [
              {
                "Personal Website" = {
                  icon = iconUrl "homepage.png";
                  href = "https://${domain}";
                  description = "Main personal website";
                  server = "localhost";
                  container = "personal-website";
                };
              }
            ];
          };
          merged =
            generated // lib.mapAttrs (category: extra: extra ++ (generated.${category} or [ ])) handWritten;
        in
        lib.mapAttrsToList (category: tileList: { ${category} = tileList; }) merged;

      # Bookmarks for quick access
      bookmarks = [
        {
          "Development" = [
            {
              "GitHub" = [
                {
                  icon = iconUrl "github.png";
                  href = "https://github.com";
                }
              ];
            }
            {
              "NixOS Search" = [
                {
                  icon = iconUrl "nixos.png";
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
                  icon = iconUrl "homepage.png";
                  href = "https://gethomepage.dev";
                }
              ];
            }
            {
              "Cloudflare" = [
                {
                  icon = iconUrl "cloudflare.png";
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
