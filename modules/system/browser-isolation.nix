# Shared by the services that drive a real browser to any URL they are given
# (flaresolverr.nix, camofox): the public internet only, never the LAN, the
# tailnet, or this host's other services.
{
  lib,
  pkgs,
  # The unit and its static user share this name.
  name,
  # Loopback TCP ports (iptables syntax) it may open itself; replies are always allowed.
  loopbackPorts,
}:
let
  chain = "${name}-lo";
  # Both address families: FlareSolverr reaches its browser's driver over ::1.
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
{
  # DynamicUser uses a static user of the same name, which gives the firewall
  # rule below a fixed uid to match.
  users.users.${name} = {
    isSystemUser = true;
    group = name;
  };
  users.groups.${name} = { };

  systemd.services.${name} = {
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

  networking.firewall.extraCommands = forBoth (
    { iptables, loopback }:
    ''
      ${iptables} -N ${chain} 2>/dev/null || true
      ${iptables} -F ${chain}
      ${iptables} -A ${chain} -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    ''
    + lib.concatMapStrings (port: ''
      ${iptables} -A ${chain} -p tcp -d ${loopback} --dport ${port} -j ACCEPT
    '') loopbackPorts
    + ''
      ${iptables} -A ${chain} -j REJECT
      ${iptables} -C OUTPUT -o lo -m owner --uid-owner ${name} -j ${chain} 2>/dev/null \
        || ${iptables} -I OUTPUT -o lo -m owner --uid-owner ${name} -j ${chain}
    ''
  );
  networking.firewall.extraStopCommands = forBoth (
    { iptables, ... }:
    ''
      ${iptables} -D OUTPUT -o lo -m owner --uid-owner ${name} -j ${chain} 2>/dev/null || true
      ${iptables} -F ${chain} 2>/dev/null || true
      ${iptables} -X ${chain} 2>/dev/null || true
    ''
  );
}
