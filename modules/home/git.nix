# Git version control module
# Configures Git with user-specific settings and common configurations
# Uses personalConfig values for user identity
# Can be extended with additional Git configurations as needed
{ config, lib, pkgs, ... }:

{
  options.modules.git = {
    enable = lib.mkEnableOption "Git configuration";
  };

  config = lib.mkIf config.modules.git.enable {
    home.packages = [ pkgs.git ];

    programs.git = {
      enable = true;
      settings = {
        user.name = config.defaultConfigurationOptions.fullName;
        user.email = config.defaultConfigurationOptions.email;
        alias = {
          ci = "commit";
          co = "checkout";
          s = "status";
        };
        push.autoSetupRemote = true;
      };
    };

    # git signs in to GitHub through gh. `gh auth setup-git` writes the helper
    # into ~/.gitconfig with a store path that a garbage collection deletes,
    # after which every push hangs; declared here, it follows the current gh.
    programs.gh = {
      enable = true;
      gitCredentialHelper.enable = true;
      settings.git_protocol = "https";
    };
  };
}
