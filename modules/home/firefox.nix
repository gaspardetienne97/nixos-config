# Firefox module
# Configures the Firefox web browser
# Features:
# - Minimal and fast prompt configuration
# - Disabled AWS and GCloud integrations for better performance
# - Custom prompt styling and behavior
{ config, lib, pkgs, ... }:

{
  options.modules.firefox = {
    enable = lib.mkEnableOption "Firefox web browser configuration";
  };

  config = lib.mkIf config.modules.firefox.enable {
    programs.firefox.enable = true;
    programs.firefox.configPath = ".mozilla/firefox"; # keep legacy path (stateVersion < 26.05)
    programs.firefox.profiles.default.extensions.force = true;

    # Home Manager owns mimeapps.list, so browser defaults must be set here.
    xdg.mimeApps = {
      enable = true;
      defaultApplications = {
        "text/html" = "firefox.desktop";
        "application/xhtml+xml" = "firefox.desktop";
        "x-scheme-handler/http" = "firefox.desktop";
        "x-scheme-handler/https" = "firefox.desktop";
      };
    };
  };
}
