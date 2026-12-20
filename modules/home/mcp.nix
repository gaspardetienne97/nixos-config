# Centralized MCP server configuration via mcp-servers-nix
# Manages MCP servers for Claude Code and Codex declaratively.
# Add new servers here rather than editing ~/.claude.json manually.
{ config, lib, pkgs, nix-agent, osConfig ? { }, ... }:
let
  # The Second Brain Assistant, where this machine runs it (the homelab):
  # sba-mcp over a socket only this user can open (second-brain/mcp.nix),
  # bridged to stdio. Elsewhere agents use https://sba.<domain>/mcp with an
  # Authentik sign-in (second-brain/clients/README.md).
  sbaLocal = osConfig.modules.secondBrain.mcp.enable or false;
  sbaSkill = ../second-brain/clients/second-brain-assistant;
in
{
  options.modules.mcp = {
    enable = lib.mkEnableOption "MCP server configuration";
  };

  config = lib.mkIf config.modules.mcp.enable {

    # --- Servers with native mcp-servers-nix modules ---
    mcp-servers.programs = {
      nixos.enable = true;
      # memory.enable: broken upstream. mcp-server-memory fails to compile
      # ("Cannot find name 'process'" — @types/node missing from its npm deps)
      # on both the 2026-07 and 2026-09 mcp-servers-nix revs. This went unnoticed
      # because programs.mcp.enable was unset, so nothing ever forced the build.
      # Re-enable once upstream ships a working build.
      # memory.enable = true;
      # sequential-thinking: same upstream breakage as memory above.
      # sequential-thinking.enable = true;
      context7.enable = true;
      serena.enable = true;
      playwright.enable = true;
    };

    # --- Custom servers not yet packaged in mcp-servers-nix ---
    mcp-servers.settings.servers = {
      dashboard-icons = {
        command = lib.getExe' pkgs.nodejs "npx";
        args = [
          "-y"
          "mcp-remote"
          "https://dashboardicons.com/api/mcp"
        ];
      };

      # sudo-mcp: run root commands via a native OS password dialog. Source
      # audited (see overlays/sudo-mcp.nix). Grants the agent arbitrary root
      # command execution, gated by the password dialog + sudo timestamp cache.
      # Paired with the Bash(sudo *) deny below to steer the agent here.
      sudo-mcp = {
        command = lib.getExe pkgs.sudo-mcp;
      };

      # nix-agent: composable NixOS build/diff/switch/eval/locate/check ops.
      # Source audited 2026-07-26 (see flake input). NIX_AGENT_FLAKE pins the
      # target to this config so tools don't mis-resolve from the caller's cwd.
      # Passwordless-sudo rule for switch/dry-activate/rollback lives in
      # systems/homelab/configuration.nix.
      nix-agent = {
        command = lib.getExe' nix-agent.packages.${pkgs.stdenv.hostPlatform.system}.default "nix-agent";
        env = {
          NIX_AGENT_FLAKE = "/home/gaspard/nixos-config#nixos";
        };
      };

      # Cloudflare analytics (remote SSE) — disabled by default
      # cloudflare-analytics = {
      #   type = "sse";
      #   url = "https://dns-analytics.mcp.cloudflare.com/sse";
      # };

      # MCP Compass - server discovery
      compass = {
        command = "npx";
        args = [
          "-y"
          "@liuyoshio/mcp-compass"
        ];
      };
    }
    // lib.optionalAttrs sbaLocal {
      sba.command = "/run/current-system/sw/bin/sba-mcp-stdio";
    };

    # mcp-servers-nix does not generate agent config itself: it only feeds
    # home-manager's shared programs.mcp.servers. Each consumer then opts in via
    # enableMcpIntegration, which is gated on programs.mcp.enable — so without
    # the line below the whole chain is silently inert and no server reaches any
    # agent.
    programs.mcp.enable = true;

    # Write mcpServers into the agents' own configs. Both modules install their
    # package themselves, so neither belongs in home.packages.
    # claude-desktop has no home-manager MCP integration and is not wired here.
    programs.claude-code = {
      enable = true;
      enableMcpIntegration = true;
      # How to use the sba server: briefing first, save what is learned.
      skills = lib.mkIf sbaLocal { second-brain-assistant = sbaSkill; };
    };

    programs.codex = {
      enable = true;
      enableMcpIntegration = true;
      skills = lib.mkIf sbaLocal { second-brain-assistant = sbaSkill; };
    };
  };
}
