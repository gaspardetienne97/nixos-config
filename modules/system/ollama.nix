# Ollama module - Local LLM runner
# Provides configuration for running large language models locally
# Features:
# - CPU/GPU acceleration support
# - Local model management
# - API endpoint for model interaction
{
  config,
  lib,
  pkgs,
  ...
}:

let
  ollamaPort = 11434; # ollama's default listen port
in
{
  options.modules.ollama = {
    enable = lib.mkEnableOption "Ollama support";
  };

  config = lib.mkIf config.modules.ollama.enable {
    # Register in the homelab service registry
    homelab.services.ollama = {
      displayName = "Ollama";
      subdomain = "ai";
      port = ollamaPort;
      auth = "forward";
      groups = [ "homelab-admin" ];
      icon = "ollama.png";
      homepage = {
        category = "System & Monitoring";
        description = "Local AI/LLM server";
        widget = {
          type = "ollama";
          url = "http://localhost:${toString ollamaPort}";
        };
      };
    };

    environment.systemPackages = [ pkgs.ollama ];
    # Enable Ollama support
    services.ollama = {
      enable = true;
      #acceleration = "cuda";
    };
  };
}
