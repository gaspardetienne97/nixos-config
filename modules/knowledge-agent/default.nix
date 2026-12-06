# Personal knowledge agent: Hermes on WhatsApp, an Obsidian vault, OB1 memory,
# CalDAV tasks and read-only mail/calendar digests. One file per component,
# each behind its own enable option. Runbook: docs/knowledge-agent.md
{ lib, ... }:
{
  imports = [
    ./hermes.nix
    ./ollama-models.nix
    ./vault.nix
    ./syncthing.nix
    ./capture.nix
    ./ob1.nix
    ./briefs.nix
  ];

  options.modules.knowledgeAgent = {
    enable = lib.mkEnableOption "the personal knowledge agent stack";

    vaultDir = lib.mkOption {
      type = lib.types.strMatching "/[^ ]*[^/]";
      # Personal data lives under /vault/datastorage (restic-backed, root-only
      # parent). Moving the vault = change this + `mv`; see the runbook.
      default = "/vault/datastorage/obsidian";
      description = "Obsidian vault on the server; everything else derives its paths from this.";
    };

    vaultName = lib.mkOption {
      type = lib.types.str;
      default = "obsidian";
      description = "Vault name as Obsidian sees it (used in obsidian:// links); the folder name on devices.";
    };

    ollamaUrl = lib.mkOption {
      type = lib.types.str;
      default = "http://127.0.0.1:11434";
      description = "Local Ollama endpoint (no /v1 suffix).";
    };

    models = {
      fallback = lib.mkOption {
        type = lib.types.str;
        # Hermes refuses models serving < 64K context; gemma4:e4b has 128K,
        # native tool calling and image input, and is small enough for CPU.
        default = "gemma4:e4b";
        description = "Ollama model Hermes falls back to when the ChatGPT provider fails.";
      };
      classify = lib.mkOption {
        type = lib.types.str;
        default = "qwen3:4b";
        description = "Cheap Ollama model scripts call directly for classification and tagging.";
      };
      embed = lib.mkOption {
        type = lib.types.str;
        default = "nomic-embed-text";
        description = "Ollama embedding model (768 dimensions) for OB1 and the vault index.";
      };
      extra = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [
          "qwen3:8b" # better classification when the 4B is not enough (40K ctx: not an agent model)
          "qwen3.5:4b" # fast local vision
        ];
        description = "Additional Ollama models to keep pulled.";
      };
    };
  };
}
