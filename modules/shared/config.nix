{ pkgs, ... }:
{

  # Define personal configuration options
  options.defaultConfigurationOptions = {
    username = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      default = "gaspard";
    };
    fullName = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      # A handle, not a legal name: this repository is public.
      default = "gaspardetienne97";
    };
    email = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      # GitHub's noreply alias (commits still link to the account). The real
      # address is in sops (`personal/email`) for the services that mail me.
      default = "gaspardetienne97@users.noreply.github.com";
    };
    homeDirectory = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      default = "/home/gaspard";
    };
    hostName = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      default = "nixos";
    };
    websiteHostName = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      default = "gaspardetienne.com";
    };
    timezone = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      default = "America/New_York";
    };
    locale = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      default = "en_US.UTF-8";
    };
    editor = pkgs.lib.mkOption {
      type = pkgs.lib.types.str;
      default = "hx";
    };
  };

}
