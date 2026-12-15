# Local models for the knowledge agent, on the existing Ollama service
# (modules/system/ollama.nix). On the P2000 through Vulkan
# (modules/system/nvidia.nix).
{ config, lib, ... }:
let
  cfg = config.modules.knowledgeAgent;
in
{
  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.modules.ollama.enable;
        message = "modules.knowledgeAgent needs modules.ollama.enable (it reuses the existing Ollama).";
      }
    ];

    # Pulled by ollama-model-loader.service after Ollama starts; already-present
    # models are skipped. Voice is not here: Ollama serves no Whisper models,
    # so speech-to-text is Hermes' local faster-whisper (stt in hermes.nix).
    services.ollama.loadModels = lib.unique (
      [
        cfg.models.fallback
        cfg.models.classify
        cfg.models.embed
      ]
      ++ cfg.models.extra
    );

    # Hermes rejects any model serving under 64K tokens, and Ollama's default
    # window is far smaller. Applies to every model this Ollama serves.
    services.ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH = "65536";
  };
}
