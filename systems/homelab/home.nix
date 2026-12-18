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

  # GSConnect: KDE Connect for GNOME (clipboard, files, notifications with the
  # phone). Not programs.kdeconnect, which opens 1714-1764 on every interface;
  # tailscale0 is already trusted, so pair over the tailnet by adding
  # the server's tailnet IP (`tailscale ip -4`) in the phone's KDE Connect app. Declaring enabled-extensions
  # makes the list Nix-managed: add extensions here, not in the Extensions app.
  dconf.settings."org/gnome/shell" = {
    disable-user-extensions = false;
    enabled-extensions = [
      "user-theme@gnome-shell-extensions.gcampax.github.com"
      pkgs.gnomeExtensions.gsconnect.extensionUuid
    ];
  };

  # OAuth sign-in opens https:// in the default browser and returns via codex://
  xdg.mimeApps.enable = true;
  xdg.mimeApps.defaultApplications = {
    "x-scheme-handler/codex" = "codex.desktop";
    "x-scheme-handler/codex-browser-sidebar" = "codex.desktop";
  };

  home.packages =
    basePackages
    ++ (with pkgs; [
      gnomeExtensions.gsconnect
      ardour
      # claude-code and codex are installed by their home-manager modules
      # (programs.claude-code / programs.codex in modules/home/mcp.nix).
      # -fhs variant so MCP servers can run inside it (see modules/home/mcp.nix)
      claude-desktop.packages.${pkgs.stdenv.hostPlatform.system}.claude-desktop-fhs
      # The official Codex/ChatGPT desktop app. Replaced the codex-nixos
      # overlay on 2026-11-22: that repacked the macOS .dmg, which p7zip can
      # no longer extract. Note this drops the Computer Use plugin and its
      # GNOME extension, which only existed in that flake.
      pkgs.chatgpt
      code-cursor
      emdash
      # t3.codes -- minimal web GUI for coding agents. Provides two binaries,
      # `t3` (CLI) and `t3code-desktop` (the electron app), plus a desktop
      # entry. Note `t3` collides with the unrelated nixpkgs `t3` package, a
      # colorizing tee -- do not install both.
      pkgs.t3code
      orca.packages.${pkgs.stdenv.hostPlatform.system}.default
      freecad-wayland
      gimp
      # sqlite added here, not upstream: handy's own buildInputs omit it, and
      # on current nixpkgs it no longer arrives transitively, so the Rust
      # link fails with "cannot find -lsqlite3". Drop the override once the
      # pinned commit moves or upstream adds it.
      (handy.packages.${pkgs.stdenv.hostPlatform.system}.handy.overrideAttrs (old: {
        buildInputs = (old.buildInputs or [ ]) ++ [ pkgs.sqlite ];
      }))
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

  # Headless T3 Code server, so T3 clients on other machines can drive agents
  # here. Pair a client with `T3CODE_HOME=~/.t3-server t3 pair --label <name>`
  # and add http://<server tailnet IP>:3774 as a remote environment.
  #
  # Declared here instead of `t3 up`/`t3 service install`: those write a unit
  # with an absolute /nix/store ExecStart that goes stale (then GC'd) after
  # the next flake update. This one is re-rendered on every switch.
  #
  # Own data dir and port: the desktop app already serves ~/.t3 on
  # 127.0.0.1:3773, and two servers on one database would fight.
  #
  # Binds 0.0.0.0, but the firewall only opens 22/80/443 publicly and trusts
  # tailscale0, so 3774 is reachable from loopback and the tailnet only.
  # Binding the tailnet IP instead would race tailscaled at boot.
  systemd.user.services.t3code-server = {
    Unit = {
      Description = "T3 Code server (tailnet)";
      StartLimitIntervalSec = 300;
      StartLimitBurst = 5;
    };
    Service = {
      Type = "simple";
      WorkingDirectory = "%h";
      Environment = [
        "T3CODE_HOME=%h/.t3-server"
        # User units don't get the login PATH; agents need claude/codex/git/nix.
        "PATH=/run/wrappers/bin:%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/nix/var/nix/profiles/default/bin:/run/current-system/sw/bin"
      ];
      ExecStart = "${pkgs.t3code}/bin/t3 serve --no-browser --host 0.0.0.0 --port 3774";
      KillMode = "mixed";
      Restart = "always";
      RestartSec = 5;
      MemoryLow = "1536M";
    };
    Install.WantedBy = [ "default.target" ];
  };
}
