{
  description = "My nix flake config";
  inputs = {
    nixpkgs.url = "nixpkgs/nixos-unstable";

    # Temporary: the flake only exists in https://github.com/stablyai/orca/pull/20129,
    # so follow the PR's branch on its fork (a pinned commit vanished when the PR was
    # force-pushed). `nix flake update orca` picks up new pushes.
    # After merge, change the URL to github:stablyai/orca and update this input.
    orca = {
      url = "github:dcieslak19973/orca?ref=dcieslak19973/nix-flake";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # Agent skill content; revision and hash are pinned in flake.lock.
    cloudflare-skills = {
      url = "github:cloudflare/skills";
      flake = false;
    };

    catppuccin.url = "github:catppuccin/nix";
    # used for macOS configuration
    darwin = {
      url = "github:lnl7/nix-darwin";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Used for home-manager
    home-manager = {
      url = "github:nix-community/home-manager/master";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Used for sops
    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Used for caddy plugins
    nixpkgs-caddy.url = "github:jpds/nixpkgs/caddy-external-plugins";
    # Used to manage arr suite. Tracked `dev` until 2026-09-22 for the
    # settings-sync declarative config; that has since landed on main, which is
    # the only branch still moving (dev's last commit is from 2026-04-29).
    nixarr = {
      url = "github:rasmus-kirk/nixarr";
    };
    # Used to manage authentik identity provider
    authentik-nix = {
      url = "github:nix-community/authentik-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Used to deploy my personal website.
    # Tracks main again as of 2026-11-22. The pnpm/vite-plus rewrite had not
    # built under Nix since June; b15c62b there fixes it (stale pnpmDeps hash,
    # pnpm self-installing its `packageManager` pin over the network, and an
    # installPhase that copied one of the four workspace packages).
    personal-website = {
      url = "github:gaspardetienne97/PersonalWebsite";
    };
    # Used for vscode extensions
    nix-vscode-extensions = {
      url = "github:nix-community/nix-vscode-extensions";
    };
    # Flake Utils
    flake-utils = {
      url = "github:numtide/flake-utils";
    };
    # Both the OpenAI Codex CLI and the Codex desktop app now come from
    # nixpkgs: the CLI via home-manager's programs.codex (see
    # modules/home/mcp.nix), the app as pkgs.chatgpt, which supports
    # x86_64-linux since OpenAI started shipping Linux builds in 2026-08.
    # The codex-cli-nix flake went 2026-09-22; codex-nixos and its overlay
    # went 2026-11-22, having repacked the macOS .dmg and patched the app's
    # minified JS -- both of which broke once the dmg format changed.
    # Claude Desktop. Repackages the first-party Linux .deb Anthropic began
    # shipping on 2026-06-30; the previous flake (k3d3) predated that and
    # worked by patching the Windows build.
    claude-desktop = {
      url = "github:aaddrick/claude-desktop-debian";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Handy - Offline voice transcription
    # Pinned to working commit due to tauri-runtime dependency issue.
    handy = {
      url = "github:cjpais/Handy/86263578dc480aa0ab7a8696575f611b90e5fd91";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # NectarLink: Android phone and desktop (notifications, messages, clipboard,
    # files). Built from source at a stable release; bump the tag to update.
    nectarlink = {
      url = "github:thtbee/nectarlink/v0.1.7";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-utils.follows = "flake-utils";
    };
    # Vite Plus CLI tool
    nix-vite-plus = {
      url = "github:ryoppippi/nix-vite-plus";
    };
    # Minecraft server management (server jars, whitelist, declarative config)
    nix-minecraft = {
      url = "github:Infinidoge/nix-minecraft";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Hermes Agent (Nous Research): the personal knowledge agent, configured in
    # modules/second-brain. Pinned to a reviewed revision (v1.1.2).
    # Deliberately not following our nixpkgs: its uv2nix venv is built and
    # tested against the nixpkgs it locks.
    hermes-agent = {
      url = "github:NousResearch/hermes-agent/d8778557d325ba4ad5c7da02ec9717c7e7b72e66";
    };
    # Centralized MCP server management
    mcp-servers-nix = {
      url = "github:natsukium/mcp-servers-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # nix-agent - MCP server exposing NixOS build/diff/switch/eval ops.
    # Source audited 2026-07-26: no network code, minimal-privilege (only
    # fixed-form `sudo nixos-rebuild {switch,dry-activate,rollback}`).
    # Pinned nixpkgs rather than following ours: nix-agent is a fastmcp app,
    # and both our bumped nixpkgs and nix-agent's own now carry python mcp
    # 2.x, which marks fastmcp-slim broken and makes the whole system config
    # refuse to evaluate. 1927682e is the nixpkgs this config last built
    # against. Drop the pin once fastmcp-slim supports mcp 2.x.
    nix-agent = {
      url = "github:JEFF7712/nix-agent";
      inputs.nixpkgs.url = "github:NixOS/nixpkgs/1927682e0d808b4a695910f76562b11e2ddecab4";
    };

  };

  outputs =
    inputs@{
      self,
      nixpkgs,
      darwin,
      catppuccin,
      home-manager,
      sops-nix,
      nixarr,
      authentik-nix,
      nix-vscode-extensions,
      personal-website,
      claude-desktop,
      handy,
      ...
    }:
    let
      lib = nixpkgs.lib;
      system = "x86_64-linux";
    in
    {

      nixosConfigurations = {
        nixos = lib.nixosSystem {
          specialArgs = inputs;
          modules = [
            { nixpkgs.hostPlatform = system; }

            ./systems/homelab/configuration.nix

            catppuccin.nixosModules.catppuccin
            sops-nix.nixosModules.sops
            authentik-nix.nixosModules.default
            inputs.nix-agent.nixosModules.default
            inputs.nix-minecraft.nixosModules.minecraft-servers
            inputs.hermes-agent.nixosModules.default
            #nixarr.nixosModules.default

            # make home-manager as a module of nixos
            # so that home-manager configuration will be deployed automatically when executing `nixos-rebuild switch`
            home-manager.nixosModules.home-manager
            {
              home-manager = {
                useGlobalPkgs = true;
                useUserPackages = true;
                backupFileExtension = "backup";

                extraSpecialArgs = inputs;

                users.gaspard = {

                  imports = [
                    ./systems/homelab/home.nix
                    catppuccin.homeModules.catppuccin
                    sops-nix.homeManagerModules.sops
                    inputs.mcp-servers-nix.homeManagerModules.default
                  ];
                };
              };
            }
          ];
        };
      };
    };
}
