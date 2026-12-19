# Enhanced Caddy reverse proxy configuration for homelab services
#
# This configuration provides comprehensive subdomain routing for all homelab services
# with enhanced security headers, automatic HTTPS, and proper service discovery.
#
# Features:
# - Automatic HTTPS with Let's Encrypt certificates
# - Subdomain routing for all services
# - Security headers (HSTS, CSP, X-Frame-Options, etc.)
# - Cloudflare DNS-01 challenge support (when enabled)
# - Forward authentication integration with Authentik
# - Optimized configurations for specific services (Jellyfin, Nextcloud, etc.)
# - Prometheus metrics endpoint

{
  config,
  lib,
  pkgs,
  ...
}:

{
  options.modules.caddy = {
    enable = lib.mkEnableOption "Caddy web server";
  };

  config = lib.mkIf config.modules.caddy.enable {
    assertions =
      let
        reserved = [ "root" "auth" "sso" ];
        clashing = lib.intersectLists reserved (lib.attrNames config.homelab.exposedServices);
        subdomains = lib.mapAttrsToList (_: svc: svc.subdomain) config.homelab.exposedServices;
      in
      [
        {
          assertion = lib.all (svc: svc.subdomain != null && svc.port != null) (lib.attrValues config.homelab.exposedServices);
          message = "exposed homelab.services need a subdomain and a port (set expose = false for internal ones); missing on: ${
            lib.concatStringsSep ", " (lib.attrNames (lib.filterAttrs (_: s: s.subdomain == null || s.port == null) config.homelab.exposedServices))
          }";
        }
        {
          assertion = clashing == [ ];
          message = "homelab.services must not use the reserved names ${lib.concatStringsSep ", " reserved} (used by hand-written Caddy matchers); offending: ${lib.concatStringsSep ", " clashing}";
        }
        {
          assertion = lib.allUnique subdomains;
          message = "homelab.services subdomains must be unique; got: ${lib.concatStringsSep ", " subdomains}";
        }
        {
          assertion = lib.all (svc: svc.nativeAuthPaths == [ ] || svc.auth == "forward") (lib.attrValues config.homelab.exposedServices);
          message = "homelab.services.nativeAuthPaths requires auth = forward";
        }
      ];

    environment.systemPackages = [ pkgs.caddy ];

    # Let NixOS handle caddy user creation automatically via services.caddy
    services.caddy = {
      enable = true;
      package = pkgs.caddy.withPlugins {
        plugins = [ "github.com/caddy-dns/cloudflare@v0.2.3" ];
        # Go module vendor hash; changes whenever the nixpkgs caddy version or
        # the plugin's module graph moves. Re-pinned for caddy 2.11.9 on
        # 2026-11-22 (was sha256-8KwWkxhCyz7c..., before that
        # sha256-to0fhW7LWBoc...).
        hash = "sha256-OIQoJ+Q7rfJkoy/H01L2lEDysOlYzl63s6pOrSj9LlQ=";
      };

      # Global configuration for all sites
      globalConfig = ''
        acme_dns cloudflare {env.CF_API_TOKEN}
        # Request count, latency and status per host (the Services dashboard's
        # Traffic section); without this Caddy publishes no HTTP metrics.
        metrics {
          per_host
        }
      '';

      # HTTP-only server for Cloudflare tunnel on port 8090
      # Per-service blocks are generated from the homelab.services registry
      # (modules/shared/homelab-services.nix); auth = "oidc"/"public" services
      # get no forward auth (e.g. Jellyfin/Immich/Grafana handle SSO natively).
      # One fixed name: Alloy (in the caddy group) tails it into Loki. Caddy
      # creates log files 0600 unless told otherwise.
      virtualHosts.":8090".logFormat = ''
        output file /var/log/caddy/access.log {
          mode 0640
          roll_size 50MiB
          roll_keep 10
          roll_keep_for 720h
        }
      '';
      virtualHosts.":8090".extraConfig =
        let
          domain = config.homelab.domain;
          svcBlock = name: svc: ''
            @${name} host ${svc.subdomain}.${domain}
            handle @${name} {
              ${lib.optionalString (svc.nativeAuthPaths != [ ]) ''
                @${name}_native path ${lib.concatStringsSep " " svc.nativeAuthPaths}
                handle @${name}_native {
                  reverse_proxy 127.0.0.1:${toString svc.port} {
                    import ${if svc.preserveHost then "preserve_host" else "proxy_headers"}
                    # API credentials belong to the application. Never forward
                    # a caller-supplied identity as proxy-authenticated login.
                    header_up -Remote-User
                    header_up -Remote-Groups
                    header_up -Remote-Email
                    header_up -Remote-Name
                    header_up -X-Authentik-*
                    header_up -X-Forwarded-User
                  }
                }
                handle {
              ''}
              ${lib.optionalString (svc.auth == "forward") "import auth_authentik"}
              reverse_proxy localhost:${toString svc.port} {
                import ${if svc.preserveHost then "preserve_host" else "proxy_headers"}
              }
              ${lib.optionalString (svc.nativeAuthPaths != [ ]) "}"}
              ${svc.extraCaddyConfig}
            }
          '';
        in
        ''
          # --- hand-written special cases ---
          @root host ${domain} www.${domain}
          handle @root {
            reverse_proxy localhost:3000 {
              import proxy_headers
            }
          }

          @auth host auth.${domain}
          handle @auth {
            # Authentik - pass original Host header so Authentik knows its domain_url
            # Do NOT use import proxy_headers here - that overrides Host with localhost:9000
            # which causes Authentik to tell the browser to call localhost:9000 directly
            # 127.0.0.1, not localhost: localhost resolves to ::1 first, and
            # AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS (set in the sops
            # environmentFile) lists only IPv4 ranges. From ::1 Authentik treats
            # the proxy as untrusted, ignores X-Forwarded-Proto, and advertises
            # its OIDC issuer as http:// — which go-oidc clients like headscale
            # reject with "issuer URL did not match".
            reverse_proxy 127.0.0.1:9000 {
              import preserve_host
            }
          }

          # Transition alias: Authentik moved auth. <- sso. Keep until stale
          # bookmarks and mobile app configs (Immich, Jellyfin) are updated,
          # then drop this block and the sso. tunnel ingress + DNS record.
          @sso host sso.${domain}
          handle @sso {
            redir https://auth.${domain}{uri} permanent
          }

          # --- generated from homelab.services ---
          ${lib.concatStringsSep "\n" (lib.mapAttrsToList svcBlock config.homelab.exposedServices)}

          # Default fallback
          handle {
            respond "Service not found for host: {http.request.host}" 404
          }
        '';
      extraConfig = ''
        #Snippets
        # Global security headers
        (security_headers) {
          header {
            # Enable HSTS
            Strict-Transport-Security "max-age=31536000; includeSubDomains; preload"
            # Prevent clickjacking
            X-Frame-Options "SAMEORIGIN"
            # Prevent content type sniffing
            X-Content-Type-Options "nosniff"
            # XSS protection
            X-XSS-Protection "1; mode=block"
            # Referrer policy
            Referrer-Policy "strict-origin-when-cross-origin"
            # Content Security Policy (basic)
            Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; font-src 'self' data:; connect-src 'self'; media-src 'self'; object-src 'none'; child-src 'self'; form-action 'self'; base-uri 'self'"
            # Remove server information
            -Server
          }
        }

        # Forward auth with Authentik, imported by every auth = "forward" service.
        # Requires Authentik running on port 9000 with AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS set
        (auth_authentik) {
          forward_auth 127.0.0.1:9000 {
            uri /outpost.goauthentik.io/auth/caddy
            copy_headers X-authentik-username X-authentik-groups X-authentik-email X-authentik-name X-authentik-uid
            header_up X-Forwarded-Proto https
            header_up X-Forwarded-Host {host}
            trusted_proxies private_ranges
          }
        }

        # Common reverse proxy settings
        (proxy_headers) {
          header_up Host {upstream_hostport}
          header_up X-Real-IP {remote_host}
          header_up X-Forwarded-For {remote_host}
          header_up X-Forwarded-Proto {scheme}
          header_up X-Forwarded-Host {host}
        }

        # Preserve the original Host header upstream so the service builds correct
        # public redirect URIs; TLS terminates at Cloudflare, so proto is always https
        (preserve_host) {
          header_up Host {http.request.host}
          header_up X-Real-IP {remote_host}
          header_up X-Forwarded-For {remote_host}
          header_up X-Forwarded-Proto https
          header_up X-Forwarded-Host {http.request.host}
        }
      '';

    };

    # Allows Caddy to serve lower ports (443, 80)
    systemd.services.caddy.serviceConfig = {
      AmbientCapabilities = "CAP_NET_BIND_SERVICE";
      # Restart on failure
      Restart = "on-failure";
      RestartSec = "5s";
      # Load Cloudflare API token from generated environment file
      EnvironmentFile = config.sops.secrets."cloudflare/api_token".path;
    };

    # Required for web traffic to reach this machine
    networking.firewall.allowedTCPPorts = [
      80 # HTTP
      443 # HTTPS
      8090 # HTTP for Cloudflare tunnel
      2019 # Caddy admin API
    ];

    # HTTP/3 QUIC uses UDP
    networking.firewall.allowedUDPPorts = [ 443 ];

    # Caddy rolls its own access log (to access-<time>.log.gz). logrotate
    # must not: it renamed the file under Caddy, which kept writing into
    # access-:8090.log.1 while Alloy tailed the empty new file.
    services.logrotate.settings.caddy.enable = lib.mkForce false;
  };
}
