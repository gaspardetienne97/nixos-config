# Edit this config.uration file to define what should be installed on
# your system.  Help is available in the configuration.nix(5) man page
# and in the NixOS manual (accessible by running ‘nixos-help’).

{
  pkgs,
  config,
  nix-minecraft,
  nix-agent,
  ...
}:

{
  imports = [
    ../base/configuration.nix
    ../../modules/system/caddy.nix
    ../../modules/system/cloudflared.nix
    ../../modules/system/fail2ban.nix
    ../../modules/system/security.nix
    ../../modules/system/monitoring.nix
    ../../modules/system/service-monitoring.nix
    ../../modules/system/backup.nix
    ../../modules/system/firefly.nix
    ../../modules/system/sure.nix
    ../../modules/system/llm-gateway.nix
    ../../modules/system/ollama.nix
    ../../modules/system/nvidia.nix
    ../../modules/system/authentik.nix
    ../../modules/system/nextcloud.nix
    ../../modules/system/nixarr.nix
    ../../modules/system/grimmory.nix
    ../../modules/system/tandoor.nix
    ../../modules/system/flaresolverr.nix
    ../../modules/system/camofox
    ../../modules/system/linkwarden.nix
    ../../modules/system/navidrome.nix
    ../../modules/system/immich.nix
    ../../modules/system/personal-website.nix
    ../../modules/system/homepage.nix
    ../../modules/system/syncyomi.nix
    ../../modules/system/rustdesk.nix
    ../../modules/system/tailscale.nix
    ../../modules/system/minecraft.nix
    ../../modules/system/headscale.nix
    ../../modules/system/changedetection.nix
    ../../modules/system/paperless.nix
    ../../modules/system/telegram-alerts.nix
    ../../modules/second-brain
    ./hardware-configuration.nix
  ];

  modules = # baseModules //
    {
      caddy.enable = true;
      cloudflared.enable = true;
      fail2ban.enable = true;
      security.enable = true;
      camofox.enable = true;
      monitoring.enable = true;
      backup.enable = true;
      #firefly.enable = true;
      # Personal finance at finance.<domain> (Sure; chosen over Firefly III and Actual 2026-12-19).
      sure = {
        enable = true;
        chat = "chatgpt";
      };
      ollama.enable = true;
      # LiteLLM to the ChatGPT plan for Sure, Paperless and Nextcloud Assistant
      # (sign in once: sudo chatgpt-login).
      llmGateway.enable = true;
      changedetection.enable = true;
      # Documents: docs.<domain>, OCR, AI tagging on ChatGPT (gateway), the assistant's docs_* tools.
      paperless = {
        enable = true;
        ownerUsername = "gaspardetienne97";
        ai = "chatgpt";
      };
      # Alerts (Alertmanager, fail2ban bans, these units failing) on Telegram,
      # through the Second Brain Assistant's bot.
      telegramAlerts = {
        enable = true;
        watchUnits = [
          "restic-backups-homelab-local"
          "restic-backups-homelab-remote"
          "hermes-agent"
          "sba-mcp"
          "sba-index"
          "changedetection-io"
        ];
      };
      nvidia.enable = true;
      authentik = {
        enable = true;
        # Public identifier, not a secret. Its client secret lives in sops as
        # GOOGLE_OAUTH_CLIENT_SECRET inside authentik_env.
        googleClientId = "280271144234-dlg3vov266g70c28o9eu97srqbijs77o.apps.googleusercontent.com";
        # RSA 4096, 3650 days, generated under System > Certificates. RS256 is
        # the one algorithm OIDC requires every client to support, and the long
        # validity avoids authentik's built-in certificate quietly lapsing.
        signingCertificate = "homelab-oidc-signing";
        # Off: the JellyfinSecurity plugin covers Jellyfin with OIDC plus device
        # pairing for TV clients, so nothing needs LDAP. The outpost stays
        # implemented for whenever something without OIDC support turns up.
        ldapOutpost = false;
      };
      syncyomi.enable = true;
      rustdesk = {
        enable = true;
        server = {
          enable = true;
          domain = "gaspardetienne.com";
        };
      };
      tailscale.enable = true;
      # Self-hosted coordination server: no user limit, and friends enrol with
      # the Authentik account homelab-invite already gave them.
      headscale.enable = true;
      minecraft = {
        enable = true;
        motd = "Gaspard's server";
        # Minecraft has no OIDC: online-mode verifies players against Microsoft
        # and this list decides who may join. Add friends as username = UUID.
        whitelist = { };
      };
      nextcloud = {
        enable = true;
        assistant.enable = true;
      };
      homepage.enable = true;
      nixarr.enable = true;
      grimmory.enable = true;
      grimmory.settingsSync.enable = true;
      grimmory.oidc.enable = true;
      tandoor = {
        enable = true;
        ownerUsername = "gaspardetienne97";
      };
      # Saved links at links.<domain>; article links sent to the assistant land here too.
      linkwarden = {
        enable = true;
        ownerUsername = "gaspardetienne97";
        ownerEmailSecret = "personal/email";
      };
      navidrome.enable = true;
      immich.enable = true;
      website = {
        enable = true;
        # Sign-in via Authentik (Better Auth). Secrets live in sops as
        # personal-website/{better_auth_secret,oidc_client_secret}; the
        # authentik side reads the same client secret through a rendered
        # EnvironmentFile (see modules/system/personal-website.nix).
        auth.enable = true;
        # Follow GitHub main, so CMS saves go live without a system rebuild.
        # Rollback steps are on the option in personal-website.nix.
        autoUpdate.enable = true;
        # The CMS at /admin. Off until personal-website/cms_github_token is in
        # sops (handoff/homelab-cms.md in the website repo). ownerEmails are
        # the Authentik emails allowed into /admin; empty keeps /admin off.
        cms = {
          enable = true;
          ownerEmailsSecret = "personal/email";
        };
        # Woodshed's MuseScore scores, downloaded here through Orca instead of
        # on the Mac (moved 2026-12-16). The profile is the Orca browser
        # profile "Woodshed MuseScore", signed in once by hand. The Mac's
        # launchd job is disabled (plist kept until a good night here); never
        # run both, they spend the same account's daily limit.
        scores = {
          enable = true;
          nightly = true;
          orcaProfile = "c1774073-0fcc-43ba-be71-b234bcfffab6";
        };
      };
      # Second-brain agent v2: Hermes on Telegram + git-backed vault toolkit;
      # design in docs/plans/2026-12-06-second-brain-agent-design.md.
      secondBrain = {
        enable = true;
        nextcloudUser = "gaspardetienne97";
        mcp.calendarId = "personal";
        mcp.officeAccounts = [ "google" "outlook" "outlook-hotmail" "outlook-personal" ];
        # sba-mcp: the vault for every agent (Phase 2).
        mcp.enable = true;
        # 443 on this name already serves the Woodshed Studio preview.
        phone = {
          enable = true;
          host = "gaspards-nixos-home-server.tail0d0887.ts.net";
          httpsPort = 8443;
        };
        # Never visible to work agents, whatever a note's `access` says.
        privateFolders = [
          "copilot"
          "copilot-custom-prompts"
        ];
      };
      # qbittorrent.enable = true;
    };

  # Bootloader.
  boot.loader.systemd-boot.enable = true;
  boot.loader.efi.canTouchEfiVariables = true;

  boot.initrd.luks.devices."luks-b891f6e5-40bc-4d23-9c91-ea2c5ff10db7".device =
    "/dev/disk/by-uuid/b891f6e5-40bc-4d23-9c91-ea2c5ff10db7";
  networking.hostName = config.defaultConfigurationOptions.hostName; # Define your hostname.
  # networking.wireless.enable = true;  # Enables wireless support via wpa_supplicant.

  # Configure network proxy if necessary
  # networking.proxy.default = "http://user:password@proxy:port/";
  # networking.proxy.noProxy = "127.0.0.1,localhost,internal.domain";

  # Enable networking
  networking.networkmanager.enable = true;

  # Set your time zone.
  time.timeZone = config.defaultConfigurationOptions.timezone;

  # Select internationalisation properties.
  i18n.defaultLocale = config.defaultConfigurationOptions.locale;

  i18n.extraLocaleSettings = {
    LC_ADDRESS = config.defaultConfigurationOptions.locale;
    LC_IDENTIFICATION = config.defaultConfigurationOptions.locale;
    LC_MEASUREMENT = config.defaultConfigurationOptions.locale;
    LC_MONETARY = config.defaultConfigurationOptions.locale;
    LC_NAME = config.defaultConfigurationOptions.locale;
    LC_NUMERIC = config.defaultConfigurationOptions.locale;
    LC_PAPER = config.defaultConfigurationOptions.locale;
    LC_TELEPHONE = config.defaultConfigurationOptions.locale;
    LC_TIME = config.defaultConfigurationOptions.locale;
  };

  # Enable the X11 windowing system
  services.xserver = {
    # Required for DE to launch.
    enable = true;
    # Configure keymap in X11.
    xkb.layout = "us";
    xkb.variant = "";
    # Exclude default X11 packages I don't want.
    excludePackages = with pkgs; [ xterm ];
  };

  # Enable Display Manager
  services.displayManager.gdm = {
    enable = true;
    # wayland = true; removed — no longer supported in GNOME 50 (always on)
  };

  # Enable Desktop Environment
  services.desktopManager.gnome.enable = true;

  # Clipboard manager with GNOME Shell integration
  programs.gpaste.enable = true;

  # Enable CUPS to print documents.
  services.printing.enable = true;

  # trying to make bluetooth dongle more reliable
  hardware.firmware = [ pkgs.rtl8761b-firmware ];

  # Enable sound with pipewire.
  services.pulseaudio.enable = false;
  security.rtkit.enable = true;
  services.pipewire = {
    enable = true;
    alsa.enable = true;
    alsa.support32Bit = true;
    pulse.enable = true;
    # If you want to use JACK applications, uncomment this
    #jack.enable = true;

    # use the example session manager (no others are packaged yet so this is enabled by default,
    # no need to redefine it in your config for now)
    #media-session.enable = true;
  };

  # Enable touchpad support (enabled default in most desktopManager).
  # services.xserver.libinput.enable = true;

  #disable useradd and passwd.
  #users.mutableUsers = false;
  # Define a user account. Don't forget to set a password with ‘passwd’.
  users.users.gaspard = {
    isNormalUser = true;
    description = config.defaultConfigurationOptions.fullName;
    extraGroups = [
      "networkmanager"
      "wheel"
      "docker"
    ];
    # Start user services (e.g. the t3code server in home.nix) at boot and
    # keep them running after logout.
    linger = true;
    # SSH keys allowed to log in as gaspard (passwords are off; see
    # modules/system/security.nix). The key has a non-default name; the Mac's
    # ~/.ssh/config maps `ssh homelab` (and the tailnet IP/names) to it.
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMHOlfXuCsgJI+1XHffnhocm2NuMcaPmy947xRW2gArG work-macbook to nixos-home-server"
    ];
  };

  # nix helper
  programs.nh = {
    enable = true;
    clean.enable = true;
    clean.dates = "weekly";
    clean.extraArgs = "--keep-since 5d --keep 5";
    flake = "/home/gaspard/nixos-config";
  };

  # nix-agent MCP server: installs the `nix-agent` binary system-wide.
  # Source audited 2026-07-26 (see flake input comment). Registered as an MCP
  # server declaratively in modules/home/mcp.nix.
  programs.nix-agent = {
    enable = true;
    # Avoid the upstream default's deprecated pkgs.system lookup.
    package = nix-agent.packages.${pkgs.stdenv.hostPlatform.system}.default;
  };

  # Keep system theme integrations opt-in; Home Manager enables user themes.
  catppuccin = {
    enable = true;
    autoEnable = false;
  };

  # Passwordless sudo for exactly the three nixos-rebuild forms nix-agent
  # shells out to, scoped to gaspard. Lets its switch/dry-activate/rollback
  # tools run non-interactively (the MCP server can't answer a password
  # prompt). NOPASSWD is deliberately narrow: only these command forms.
  # nix-agent invokes sudo with the RESOLVED store path of nixos-rebuild, so
  # the rule matches that path form. If a switch ever hangs on a password,
  # verify pkgs.nixos-rebuild == realpath(command -v nixos-rebuild).
  security.sudo.extraRules = [
    {
      users = [ "gaspard" ];
      commands = [
        {
          command = "${pkgs.nixos-rebuild}/bin/nixos-rebuild dry-activate --flake *";
          options = [ "NOPASSWD" ];
        }
        {
          command = "${pkgs.nixos-rebuild}/bin/nixos-rebuild switch --flake *";
          options = [ "NOPASSWD" ];
        }
        {
          command = "${pkgs.nixos-rebuild}/bin/nixos-rebuild switch --rollback";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];

  # Ensure GNOME picks up .desktop files from home-manager packages
  environment.sessionVariables.XDG_DATA_DIRS = [
    "/etc/profiles/per-user/gaspard/share"
  ];

  # Allow unfree packages
  nixpkgs.config.allowUnfree = true;
  nixpkgs.overlays = [
    nix-minecraft.overlay
    (import ../../overlays/immich-go.nix)
    (import ../../overlays/sudo-mcp.nix)
  ];

  # List packages installed in system profile. To search, run:
  # $ nix search wget
  environment.systemPackages = with pkgs; [
    #  vim # Do not forget to add an editor to edit configuration.nix! The Nano editor is also installed by default.
    uv
    nodejs
    deno
    pnpm
  ];

  virtualisation.docker = {
    enable = true;
    autoPrune.enable = true;
  };

  programs.nix-ld.enable = true;

  programs.nix-ld.libraries = with pkgs; [

    # Add any missing dynamic libraries for unpackaged programs

    # here, NOT in environment.systemPackages

    uv

    # T3 Code's preview browser downloads a prebuilt chrome-headless-shell into
    # ~/.t3-server/tools; `t3 browser setup` would apt-get these, so provide
    # them through nix-ld instead. Verified against Chrome 157 with --dump-dom.
    # T3's "missing libraries" list comes from ldd, which bypasses nix-ld and
    # over-reports; run the binary with the service's env to see the real miss.
    alsa-lib # libasound.so.2, loaded even when headless
    glib
    nspr
    nss
    at-spi2-core # libatk, libatk-bridge, libatspi
    dbus
    expat
    libgbm
    libxkbcommon
    systemd # libudev
    libx11
    libxcb
    libxcomposite
    libxdamage
    libxext
    libxfixes
    libxrandr
    # Playwright's own Chromium (~/.cache/ms-playwright), which the website
    # repo's browser tests launch, needs these on top of the list above.
    cups
    pango
    cairo

  ];

  # Some programs need SUID wrappers, can be configured further or are
  # started in user sessions.
  # programs.mtr.enable = true;
  # programs.gnupg.agent = {
  #   enable = true;
  #   enableSSHSupport = true;
  # };

  # List services that you want to enable:

  # Enable the OpenSSH daemon.
  services.openssh.enable = true;

  # Open ports in the firewall.
  #networking.firewall.allowedTCPPorts = [ ... ];
  # networking.firewall.allowedUDPPorts = [ ... ];
  # Or disable the firewall altogether.
  # networking.firewall.enable = false;

  nix.settings.experimental-features = [
    "nix-command"
    "flakes"
  ];

  # 6-core box. The stock defaults (max-jobs = auto = 6, cores = 0 = all) let 6
  # concurrent jobs each spawn 6 compile threads — 36 runnable threads on 6
  # cores. That oversubscription hurts this config's workload in particular,
  # which is a few very large Rust builds (rustdesk, authentik-rust, sudo-mcp)
  # rather than many small derivations. Keep max-jobs * cores == nproc.
  nix.settings = {
    max-jobs = 3;
    cores = 2;
  };

  # Limit the number of generations to keep
  boot.loader.systemd-boot.configurationLimit = 5;

  # Perform garbage collection weekly to maintain low disk usage
  # nix.gc = {
  #   automatic = true;
  #   dates = "weekly";
  #   options = "--delete-older-than 1w";
  # };

  # Optimize storage
  # You can also manually optimize the store via:
  #    nix-store --optimise
  # Refer to the following link for more details:
  # https://nixos.org/manual/nix/stable/command-ref/conf-file.html#conf-auto-optimise-store
  nix.settings.auto-optimise-store = true;

  # This value determines the NixOS release from which the default
  # settings for stateful data, like file locations and database versions
  # on your system were taken. It‘s perfectly fine and recommended to leave
  # this value at the release version of the first install of this system.
  # Before changing this value read the documentation for this option
  # (e.g. man configuration.nix or on https://nixos.org/nixos/options.html).
  system.stateVersion = "24.05"; # Did you read the comment?

}
