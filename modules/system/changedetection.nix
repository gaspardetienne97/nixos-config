# changedetection.io: watches web pages (prices, stock, any text) and notifies
# on change. Browser access only, behind Authentik forward auth.
{ config, lib, ... }:
let
  cfg = config.modules.changedetection;
  port = 5000;
  subdomain = "watch";
in
{
  options.modules.changedetection.enable =
    lib.mkEnableOption "changedetection.io, web page and price watches";

  config = lib.mkIf cfg.enable {
    services.changedetection-io = {
      enable = true;
      # 127.0.0.1, not "localhost": Caddy dials it there, and nothing else should.
      listenAddress = "127.0.0.1";
      inherit port;
      baseURL = "https://${subdomain}.${config.homelab.domain}";
      # Caddy sets X-Forwarded-*; changedetection uses them for its links.
      behindProxy = true;
      # Plain HTTP fetcher. For pages that need JavaScript, playwrightSupport
      # runs a Chromium container (browserless) next to it.
    };

    homelab.services.changedetection = {
      monitoring.units = [ "changedetection-io" ];
      displayName = "Changedetection";
      inherit subdomain port;
      auth = "forward";
      groups = [ "homelab-admin" ];
      icon = "changedetection.png";
      homepage = {
        category = "Cloud & Productivity";
        description = "Price and page watches";
      };
    };
  };
}
