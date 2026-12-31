# The Hermes phone app: Hermes' own web listener, on loopback, reached only
# through `tailscale serve` (HTTPS, this tailnet only) and behind an Authentik
# sign-in limited to homelab-admin. Whoever signs in can do what Hermes can, so
# it must never get a public subdomain, a tunnel route or `tailscale funnel`.
#
# It runs inside the hermes-agent unit, so hermes.nix's sandbox and
# fallback.nix's loopback rules cover it too.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;
  phone = cfg.phone;
  tailscale = lib.getExe config.services.tailscale.package;
in
{
  options.modules.secondBrain.phone = {
    enable = lib.mkEnableOption "the Hermes phone app, over Tailscale";
    host = lib.mkOption {
      type = lib.types.strMatching "[a-z0-9.-]+\\.ts\\.net";
      description = "This machine's name on the tailnet.";
    };
    httpsPort = lib.mkOption {
      type = lib.types.port;
      default = 443;
      description = "Port `tailscale serve` answers on.";
    };
    listenPort = lib.mkOption {
      type = lib.types.port;
      default = 9120;
      description = "Hermes' listener on 127.0.0.1.";
    };
    url = lib.mkOption {
      type = lib.types.str;
      readOnly = true;
      default = "https://${phone.host}${
        lib.optionalString (phone.httpsPort != 443) ":${toString phone.httpsPort}"
      }";
      description = "The address to enter in the app.";
    };
  };

  config = lib.mkIf (cfg.enable && phone.enable) {
    services.hermes-agent.settings = {
      webapp = {
        enabled = true;
        host = "127.0.0.1";
        port = phone.listenPort;
        # Setting it is what turns the sign-in on; without a working provider
        # Hermes refuses to start the listener.
        public_url = phone.url;
      };
      # Client in modules/system/authentik-blueprints.nix. Hermes lets in every
      # account Authentik lets through, so the group binding there is the lock.
      dashboard.oauth = {
        provider = "self-hosted";
        self_hosted = {
          issuer = "https://auth.${config.homelab.domain}/application/o/hermes-oidc/";
          client_id = "hermes";
          # offline_access: the app stays signed in.
          scopes = "openid profile email offline_access";
        };
      };
    };

    systemd.services.hermes-phone-serve = {
      description = "Serve Hermes to the phone app on the tailnet";
      wantedBy = [ "multi-user.target" ];
      after = [ "tailscaled.service" ];
      requires = [ "tailscaled.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        Restart = "on-failure";
        RestartSec = 30;
        TimeoutStartSec = 60;
        ExecStart = "${tailscale} serve --bg --https=${toString phone.httpsPort} http://127.0.0.1:${toString phone.listenPort}";
        ExecStop = "-${tailscale} serve --https=${toString phone.httpsPort} off";
      };
    };
  };
}
