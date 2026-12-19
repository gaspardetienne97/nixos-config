# Single source of truth for homelab services (exposed or internal).
# Service modules register entries; caddy/cloudflared/homepage/authentik
# consume the merged set. See docs/plans/2026-07-26-declarative-auth-design.md
{ lib, config, ... }:
{
  imports = [ ./config.nix ];

  options.homelab = {
    domain = lib.mkOption {
      type = lib.types.str;
      default = config.defaultConfigurationOptions.websiteHostName;
      description = "Base domain for all exposed services.";
    };

    exposedServices = lib.mkOption {
      readOnly = true;
      default = lib.filterAttrs (_: s: s.expose) config.homelab.services;
      description = "The entries routed through Caddy and the tunnel (expose = true).";
    };

    services = lib.mkOption {
      default = { };
      description = "Every homelab service. Exposed entries (expose = true) generate the Caddy vhost, tunnel ingress, Authentik objects and homepage tile; every entry gets monitoring (probe, unit alerts, metrics scrape, Grafana).";
      type = lib.types.attrsOf (lib.types.submodule ({ name, ... }: {
        options = {
          displayName = lib.mkOption {
            type = lib.types.str;
            default = name;
            description = "Human-readable name (Authentik app tile, homepage).";
          };
          expose = lib.mkOption {
            type = lib.types.bool;
            default = true;
            description = "Reachable at <subdomain>.<domain> through Caddy and the tunnel. false = internal only (monitored, not routed).";
          };
          subdomain = lib.mkOption {
            type = lib.types.nullOr (lib.types.strMatching "[a-z0-9-]+");
            default = null;
            description = "Subdomain under homelab.domain (required when exposed).";
          };
          port = lib.mkOption {
            type = lib.types.nullOr lib.types.port;
            default = null;
            description = "Local HTTP port: what Caddy proxies to and the probe checks (required when exposed).";
          };
          monitoring = {
            units = lib.mkOption {
              type = lib.types.listOf lib.types.str;
              default = [ ];
              example = [ "podman-sure-web" ];
              description = "systemd units (without .service) that make up the service: Telegram alert the moment one fails, unit state and error logs on the Services dashboard.";
            };
            probe = {
              enable = lib.mkOption {
                type = lib.types.bool;
                default = true;
                description = "HTTP check of http://<host>:<port><path> every minute (needs port). Any answer below 500 counts as up: a login page or redirect is still a running app.";
              };
              path = lib.mkOption {
                type = lib.types.str;
                default = "/";
              };
              host = lib.mkOption {
                type = lib.types.str;
                default = "localhost";
                description = "Where the probe connects (the app directly, not through Caddy, so forward auth does not get in the way).";
              };
              slowSeconds = lib.mkOption {
                type = lib.types.number;
                default = 5;
                description = "ServiceSlow fires when the probe averages more than this over 10 minutes.";
              };
            };
            metrics = lib.mkOption {
              default = null;
              description = "The app's own Prometheus endpoint; null = none.";
              type = lib.types.nullOr (lib.types.submodule {
                options = {
                  port = lib.mkOption { type = lib.types.port; };
                  path = lib.mkOption {
                    type = lib.types.str;
                    default = "/metrics";
                  };
                  host = lib.mkOption {
                    type = lib.types.str;
                    default = "127.0.0.1";
                  };
                };
              });
            };
            rules = lib.mkOption {
              type = lib.types.listOf (lib.types.attrsOf lib.types.anything);
              default = [ ];
              description = "Extra Prometheus alerting rules for this service (each an attrset: alert, expr, for, labels, annotations).";
            };
          };
          auth = lib.mkOption {
            type = lib.types.enum [ "forward" "oidc" "public" ];
            default = "forward";
            description = "forward = Caddy forward_auth via Authentik embedded outpost; oidc = service does native OIDC (no forward auth, still gets Authentik app + policies); public = no auth, no Authentik objects.";
          };
          groups = lib.mkOption {
            type = lib.types.listOf lib.types.str;
            default = [ "homelab-admin" ];
            description = "Authentik groups granted access (policy bindings).";
          };
          nativeAuthPaths = lib.mkOption {
            type = lib.types.listOf (lib.types.strMatching "/[A-Za-z0-9_/*.-]*");
            default = [ ];
            description = "Paths authenticated by the application instead of browser forward auth. The upstream must enforce authentication on these paths.";
          };
          icon = lib.mkOption {
            type = lib.types.nullOr lib.types.str;
            default = null;
            description = "Dashboard Icons PNG filename or absolute URL, shared by Homepage and Authentik application tiles.";
          };
          websockets = lib.mkOption {
            type = lib.types.bool;
            default = false;
            # The hand-set header_up Upgrade/Connection lines reached upstreams as
            # literal "{>Connection}" and broke every upgrade (2026-12-19); Caddy
            # proxies WebSockets on its own.
            description = "Marks a service that uses WebSockets. Informational: Caddy proxies upgrades by itself.";
          };
          preserveHost = lib.mkOption {
            type = lib.types.bool;
            default = false;
            description = "Pass the original Host header upstream (Jellyfin needs this for correct redirect URIs) instead of the proxy_headers snippet default.";
          };
          extraCaddyConfig = lib.mkOption {
            type = lib.types.lines;
            default = "";
            description = "Extra Caddyfile lines inside this service's handle block.";
          };
          homepage = lib.mkOption {
            default = null;
            description = "Homepage tile; null = no tile.";
            type = lib.types.nullOr (lib.types.submodule {
              options = {
                category = lib.mkOption {
                  type = lib.types.enum [
                    "Media & Entertainment"
                    "Cloud & Productivity"
                    "Media Management"
                    "System & Monitoring"
                  ];
                  description = "Homepage category the tile is grouped under.";
                };
                description = lib.mkOption {
                  type = lib.types.str;
                  default = "";
                  description = "Short blurb shown on the homepage tile.";
                };
                widget = lib.mkOption {
                  type = lib.types.nullOr (lib.types.attrsOf lib.types.anything);
                  default = null;
                  description = "Verbatim gethomepage widget attrset (API keys via {{HOMEPAGE_VAR_*}}).";
                };
              };
            });
          };
        };
      }));
    };
  };
}
