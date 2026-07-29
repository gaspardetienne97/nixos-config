{
  description = "My nix flake config";
  inputs = {
    nixpkgs.url = "nixpkgs/nixos-unstable";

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
    # Used to manage arr suite (dev branch for settings-sync declarative config)
    nixarr = {
      url = "github:rasmus-kirk/nixarr/dev";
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
    # Claude Code (nixpkgs build is currently broken, use dedicated flake)
    claude-code-nix = {
      url = "github:sadjow/claude-code-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # OpenAI Codex CLI (same maintainer as claude-code-nix, hourly updates)
    codex-cli-nix = {
      url = "github:sadjow/codex-cli-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # OpenAI Codex Desktop app (auto-fetches + patches official app for Linux)
    codex-nixos = {
      url = "github:ToxicPine/codex-nixos";
    };
    codex-nixos-src = {
      url = "github:ToxicPine/codex-nixos";
      flake = false;
    };
    # Claude Desktop
    claude-desktop = {
      url = "github:k3d3/claude-desktop-linux-flake";
      inputs.flake-utils.follows = "flake-utils";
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
      claude-code-nix,
      claude-desktop,
      handy,
      ...
    }:
    let
      lib = nixpkgs.lib;
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };

      # nixarr's dev branch lags current nixpkgs in two ways. Patch the source at
      # flake-eval time so modules/system/nixarr.nix can import it directly without
      # hitting the pkgs-in-imports infinite-recursion trap.
      # Drop each sed once upstream nixarr fixes it.
      nixarrSrcPatched = pkgs.runCommand "nixarr-patched" { } ''
        cp -r ${builtins.toString nixarr} $out
        chmod -R u+w $out

        # 1. python-deps.nix has no jellyfin OpenAPI spec hash for 10.11.11.
        sed -i \
          's|"10.11.8" = "sha256-Fqzv/r1ntNn9/wPSD1wRvH9rUyjjBV0lrxw3hdBgrtA=";|"10.11.8" = "sha256-Fqzv/r1ntNn9/wPSD1wRvH9rUyjjBV0lrxw3hdBgrtA=";\n          "10.11.11" = "sha256-4p/DaeyuVGdsrrUMu8AGtcTulZkGwA8eAvb4PbnCJ/s=";|' \
          $out/nixarr/lib/nixarr-py/python-deps.nix

        # 2. pname is "nixarr" but pyproject.toml declares name = "nixarr_py".
        #    nixpkgs' new pythonMetadataCheckPhase requires them to agree.
        sed -i 's|pname = "nixarr";|pname = "nixarr_py";|' \
          $out/nixarr/lib/nixarr-py/default.nix
      '';

    in
    {

      nixosConfigurations = {
        nixos = lib.nixosSystem {
          specialArgs = inputs // { inherit nixarrSrcPatched; };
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
