{ config, pkgs, ... }:
{

  imports = [
    ../../modules/home/agent-skills.nix
    ../../modules/home/alacritty.nix
    ../../modules/home/bash.nix
    ../../modules/home/catppuccin.nix
    ../../modules/home/eza.nix
    ../../modules/home/firefox.nix
    ../../modules/home/git.nix
    ../../modules/home/helix.nix
    ../../modules/home/mcp.nix
    ../../modules/home/starship.nix
    ../../modules/home/vscodium.nix
    ../../modules/home/zellij.nix
    ../../modules/home/direnv.nix
    ../../modules/shared/config.nix
  ];
  modules = {
    agent-skills.enable = true;
    alacritty.enable = true;
    bash.enable = true; # zsh.enable = true;
    catppuccin.enable = true;
    eza.enable = true;
    firefox.enable = true;
    git.enable = true;
    helix.enable = true;
    starship.enable = true;
    vscodium.enable = true;
    zellij.enable = true;
    direnv.enable = true;
    mcp.enable = true;
  };

  # Common packages that don't need specific configuration
  home.packages = with pkgs; [
    age
    gh
    bat
    bottom
    deadnix
    fastfetch
    jq
    nerd-fonts.fira-code
    nil
    nixd
    nixfmt
    nixpkgs-fmt
    prettier
    sops
    svelte-language-server
    tailwindcss-language-server
    typescript-language-server
    vscode-langservers-extracted
  ];

  # Home Manager needs a bit of information about you and the paths it should
  # manage.
  home.username = config.defaultConfigurationOptions.username;
  home.homeDirectory = config.defaultConfigurationOptions.homeDirectory;
  # This value determines the Home Manager release that your configuration is
  # compatible with. This helps avoid breakage when a new Home Manager release
  # introduces backwards incompatible changes.
  #
  # You should not change this value, even if you update Home Manager. If you do
  # want to update the value, then make sure to first check the Home Manager
  # release notes.
  home.stateVersion = "24.05"; # Please read the comment before changing.
  home.enableNixpkgsReleaseCheck = false; # home-manager master tracks ahead of nixpkgs unstable

  fonts.fontconfig.enable = true;

  # Nicely reload system units when changing configs
  systemd.user.startServices = "sd-switch";

  systemd.user.services.mbsync.Unit.After = [
    "sops-nix.service"
  ];

  # Let Home Manager install and manage itself.
  programs.home-manager.enable = true;
}
