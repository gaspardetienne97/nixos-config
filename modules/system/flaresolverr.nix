# FlareSolverr drives a real browser to any URL it is given, for whoever can
# reach its port (Prowlarr, and the assistant's sba-extract, whose agent has
# curl). So the browser gets the public internet only.
{
  config,
  lib,
  pkgs,
  ...
}:
lib.mkIf config.services.flaresolverr.enable (
  import ./browser-isolation.nix {
    inherit lib pkgs;
    name = "flaresolverr";
    # Itself, and its browser's driver (ephemeral ports).
    loopbackPorts = [
      (toString config.services.flaresolverr.port)
      "32768:60999"
    ];
  }
)
