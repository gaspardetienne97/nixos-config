# Ollama module - Local LLM runner
# Provides configuration for running large language models locally
# Features:
# - Vulkan on the P2000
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
      # Slow by nature on the P2000; the probe only lists models.
      monitoring = {
        units = [ "ollama" ];
        probe.path = "/api/version";
      };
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

    # Vulkan on the P2000: from the public cache (a CUDA build would need
    # CUDA 12.x for Pascal, compiled locally). The iGPU also exposes Vulkan, but
    # no device pin: Mesa lists the boot-VGA iGPU first (index 0), and Ollama
    # already skips Vulkan iGPUs and prefers discrete cards.
    environment.systemPackages = [ config.services.ollama.package ];
    services.ollama = {
      enable = true;
      package = pkgs.ollama-vulkan;
    };
  };
}
