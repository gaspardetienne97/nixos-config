# FlareSolverr drives a real browser to any URL it is given, for whoever can
# reach its port (Prowlarr, and the assistant's sba-extract, whose agent has
# curl). So the browser gets the public internet only: not the LAN, the
# tailnet, or this host's other services.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  user = "flaresolverr";
  port = config.services.flaresolverr.port;
  chain = "flaresolverr-lo";
  # Both address families: the browser's driver is reached over ::1.
  forBoth =
    f:
    lib.concatMapStrings f [
      {
        iptables = "${pkgs.iptables}/bin/iptables";
        loopback = "127.0.0.1";
      }
      {
        iptables = "${pkgs.iptables}/bin/ip6tables";
        loopback = "::1";
      }
    ];
in
lib.mkIf config.services.flaresolverr.enable {
  # The unit is DynamicUser: with a static user of the same name systemd uses
  # that one, which gives the firewall rule below a fixed uid to match.
  users.users.${user} = {
    isSystemUser = true;
    group = user;
  };
  users.groups.${user} = { };

  systemd.services.flaresolverr = {
    after = [ "firewall.service" ];
    serviceConfig = {
      # MagicDNS sits inside the denied CGNAT and ULA ranges.
      IPAddressAllow = [
        "127.0.0.1/32"
        "::1/128"
        "100.100.100.100/32"
        "fd7a:115c:a1e0::53/128"
      ];
      IPAddressDeny = [
        "127.0.0.0/8"
        "10.0.0.0/8"
        "172.16.0.0/12"
        "192.168.0.0/16"
        "169.254.0.0/16"
        "100.64.0.0/10"
        "fc00::/7"
        "fe80::/10"
      ];
    };
  };

  # On loopback it reaches only itself and its browser's driver (ephemeral ports).
  networking.firewall.extraCommands = forBoth (
    { iptables, loopback }:
    ''
      ${iptables} -N ${chain} 2>/dev/null || true
      ${iptables} -F ${chain}
      ${iptables} -A ${chain} -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
      ${iptables} -A ${chain} -p tcp -d ${loopback} --dport ${toString port} -j ACCEPT
      ${iptables} -A ${chain} -p tcp -d ${loopback} --dport 32768:60999 -j ACCEPT
      ${iptables} -A ${chain} -j REJECT
      ${iptables} -C OUTPUT -o lo -m owner --uid-owner ${user} -j ${chain} 2>/dev/null \
        || ${iptables} -I OUTPUT -o lo -m owner --uid-owner ${user} -j ${chain}
    ''
  );
  networking.firewall.extraStopCommands = forBoth (
    { iptables, ... }:
    ''
      ${iptables} -D OUTPUT -o lo -m owner --uid-owner ${user} -j ${chain} 2>/dev/null || true
      ${iptables} -F ${chain} 2>/dev/null || true
      ${iptables} -X ${chain} 2>/dev/null || true
    ''
  );
}
