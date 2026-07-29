# Centralized MCP server configuration via mcp-servers-nix
# Manages MCP servers for Claude Code and Claude Desktop declaratively.
# Add new servers here rather than editing ~/.claude.json manually.
{ config, lib, pkgs, claude-code-nix, nix-agent, ... }:
{
  options.modules.mcp = {
    enable = lib.mkEnableOption "MCP server configuration";
  };

  config = lib.mkIf config.modules.mcp.enable {

    # --- Servers with native mcp-servers-nix modules ---
    mcp-servers.programs = {
      nixos.enable = true;
      memory.enable = true;
      sequential-thinking.enable = true;
      context7.enable = true;
      serena.enable = true;
      playwrigth.enable = true;
    };

    # --- Custom servers not yet packaged in mcp-servers-nix ---
    mcp-servers.settings.servers = {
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
        command = lib.getExe nix-agent.packages.${pkgs.stdenv.hostPlatform.system}.default;
        env = {
          NIX_AGENT_FLAKE = "/home/gaspard/nixos-config#nixos";
        };
      };

      # Cloudflare documentation (remote SSE)
      cloudflare-docs = {
        type = "sse";
        url = "https://docs.mcp.cloudflare.com/sse";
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

      # Cloudflare management (needs CLOUDFLARE_API_TOKEN set in environment)
      # TODO: wire CLOUDFLARE_API_TOKEN via sops secret
      cloudflare = {
        command = "npx";
        args = [
          "-y"
          "@thelord/mcp-cloudflare"
        ];
        env = {
          CLOUDFLARE_API_TOKEN = "$CLOUDFLARE_API_TOKEN";
        };
      };

      # Discord - requires a bot token (discord.com/developers/applications)
      # TODO: wire DISCORD_TOKEN via sops secret
      discord = {
        command = "npx";
        args = [
          "-y"
          "@pasympa/discord-mcp"
        ];
        env = {
          DISCORD_TOKEN = "$DISCORD_TOKEN";
        };
      };
    };

    # Write mcpServers into Claude Code's config
    # (home-manager only supports claude-code for MCP integration, not claude-desktop)
    # Override package: pkgs.claude-code in nixpkgs has a broken npm tarball; use claude-code-nix flake instead
    programs.claude-code = {
      enable = true;
      package = claude-code-nix.packages.${pkgs.stdenv.hostPlatform.system}.default;
      enableMcpIntegration = true;
    };
  };
}
