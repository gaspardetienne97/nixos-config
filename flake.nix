{
  description = "My nix flake config";
  inputs = {
    nixpkgs.url = "nixpkgs/nixos-unstable";

    # Temporary: https://github.com/stablyai/orca/pull/20129
    # After merge, change the URL to github:stablyai/orca and update this input.
    orca = {
      url = "github:stablyai/orca/a2650725f8d4acff5dcc5c1fba118f20dce3c51f";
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
    # Used to deploy my personal website
    # Pinned: 43cf68e (pnpm/vite-plus rewrite) fails to build — its `prepare`
    # step doesn't emit src/lib/paraglide/*, so the vite build errors out.
    # Unpin once the paraglide codegen is fixed upstream in that repo.
    personal-website = {
      url = "github:gaspardetienne97/PersonalWebsite/4cf78f71501910e50706879ec1796d5983cadb2b";
    };
    # Used for vscode extensions
    nix-vscode-extensions = {
      url = "github:nix-community/nix-vscode-extensions";
    };
    # Flake Utils
    flake-utils = {
      url = "github:numtide/flake-utils";
    };
    # OpenAI Codex CLI now comes from nixpkgs via home-manager's programs.codex
    # module (see modules/home/mcp.nix); the codex-cli-nix flake was dropped
    # 2026-09-22. Note the Codex *Desktop* app is still not in nixpkgs, and the
    # nixpkgs `chatgpt` desktop package is aarch64-darwin only.
    # OpenAI Codex Desktop app (auto-fetches + patches official app for Linux)
    codex-nixos = {
      url = "github:ToxicPine/codex-nixos";
    };
    codex-nixos-src = {
      url = "github:ToxicPine/codex-nixos";
      flake = false;
    };
    # Claude Desktop. Repackages the first-party Linux .deb Anthropic began
    # shipping on 2026-06-30; the previous flake (k3d3) predated that and
    # worked by patching the Windows build.
    claude-desktop = {
      url = "github:aaddrick/claude-desktop-debian";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Handy - Offline voice transcription
    # Pinned to working commit due to tauri-runtime dependency issue
    handy = {
      url = "github:cjpais/Handy/86263578dc480aa0ab7a8696575f611b90e5fd91";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Vite Plus CLI tool
    nix-vite-plus = {
      url = "github:ryoppippi/nix-vite-plus";
    };
    # Emdash - parallel coding agents desktop app
    # Pinned: upstream removed flake.nix after this commit
    emdash = {
      url = "github:generalaction/emdash/d137d9c768e766d8cc2804e7d896b03e20ac7e40";
    };
    # Minecraft server management (server jars, whitelist, declarative config)
    nix-minecraft = {
      url = "github:Infinidoge/nix-minecraft";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Centralized MCP server management
    mcp-servers-nix = {
      url = "github:natsukium/mcp-servers-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # nix-agent - MCP server exposing NixOS build/diff/switch/eval ops.
    # Source audited 2026-07-26: no network code, minimal-privilege (only
    # fixed-form `sudo nixos-rebuild {switch,dry-activate,rollback}`).
    nix-agent = {
      url = "github:JEFF7712/nix-agent";
      inputs.nixpkgs.follows = "nixpkgs";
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
