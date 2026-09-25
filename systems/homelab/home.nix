{
  pkgs,
  config,
  claude-desktop,
  handy,
  nix-vite-plus,
  orca,
  ...
}:
let
  basePackages = (import ../base/home.nix { inherit config pkgs; }).home.packages;
  emdashIcon = pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/generalaction/emdash/d137d9c768e766d8cc2804e7d896b03e20ac7e40/src/assets/images/emdash/app-icon-beta.png";
    hash = "sha256-bb3sb/xHGkQZJVpMrZvId/xoaCfUMNUlrdeioxhIBNw=";
  };
in
{
  imports = [
    ../base/home.nix
  ];
  modules = # baseModules //
    {
      # alacritty.enable = true;
    };

  xdg.dataFile."icons/hicolor/256x256/apps/emdash.png".source = emdashIcon;

  xdg.desktopEntries.emdash = {
    name = "Emdash";
    exec = "/etc/profiles/per-user/${config.home.username}/bin/emdash";
    icon = "emdash";
    comment = "Run coding agents in parallel";
    categories = [ "Development" ];
    terminal = false;
  };

  # Ensure icon themes are properly linked for GNOME to find them
  gtk.iconTheme.name = "Adwaita";

  # Force icon cache rebuild
  xdg.dataFile."icons/.keep".text = "";

  # OAuth sign-in opens https:// in the default browser and returns via codex://
  xdg.mimeApps.enable = true;
  xdg.mimeApps.defaultApplications = {
    "x-scheme-handler/codex" = "codex.desktop";
    "x-scheme-handler/codex-browser-sidebar" = "codex.desktop";
  };

  home.packages =
    basePackages
    ++ (with pkgs; [
      ardour
      # claude-code and codex are installed by their home-manager modules
      # (programs.claude-code / programs.codex in modules/home/mcp.nix).
      # -fhs variant so MCP servers can run inside it (see modules/home/mcp.nix)
      claude-desktop.packages.${pkgs.stdenv.hostPlatform.system}.claude-desktop-fhs
      pkgs.codex-desktop-with-computer-use
      code-cursor
      emdash
      orca.packages.${pkgs.stdenv.hostPlatform.system}.default
      freecad-wayland
      gimp
      handy.packages.${pkgs.stdenv.hostPlatform.system}.handy
      immich-go
      ipmicfg
      lmms
      mixxx
      musescore
      prettier
      onlyoffice-desktopeditors
      svelte-language-server
      syncyomi
      tailwindcss-language-server
      typescript-language-server
      vscode-langservers-extracted
      zed-editor
      nix-vite-plus.packages.${pkgs.stdenv.hostPlatform.system}.vp
    ]);
}
