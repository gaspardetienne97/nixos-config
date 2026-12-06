# Phase 1: capture. Links, PDFs and notes sent on WhatsApp become notes in
# 00-Inbox via the `capture` skill (skills/capture/SKILL.md) and the
# knowledge-tools package (tools/). Classification and tagging run on local
# Ollama inside capture-prepare; Hermes' main model only writes the summary
# (Hermes has no per-skill model routing, so the split lives in the tools).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.knowledgeAgent;
  hcfg = config.services.hermes-agent;
  captureDir = "${hcfg.stateDir}/workspace/captures";
  owner = config.defaultConfigurationOptions.username;

  package = pkgs.callPackage ./tools/package.nix {
    settings = {
      KA_VAULT_DIR = cfg.vaultDir;
      KA_CAPTURE_DIR = captureDir;
      KA_OLLAMA_URL = cfg.ollamaUrl;
      KA_CLASSIFY_MODEL = cfg.models.classify;
      # Same model as Hermes' voice-note STT, so they share one download.
      KA_WHISPER_MODEL = hcfg.settings.stt.local.model or "small";
      KA_WHISPER_MAX_SECONDS = "7200";
      KA_OB1_URL = cfg.ob1.url;
      # hermes-agent's systemd credential (ob1.nix); ka-reconcile overrides it.
      KA_OB1_TOKEN_FILE = "/run/credentials/hermes-agent.service/ob1-token";
      KA_VAULT_NAME = cfg.vaultName;
      # Google token location (google_token.json), shared with ka-google-auth.
      KA_HERMES_HOME = "${hcfg.stateDir}/.hermes";
    };
  };
in
{
  options.modules.knowledgeAgent.capture = {
    enable = lib.mkEnableOption "the capture skill and extraction tools";
    package = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = package;
      description = "The knowledge-tools package (its passthru.networkTests runs the real-URL tests).";
    };
  };

  config = lib.mkIf (cfg.enable && cfg.capture.enable) {
    assertions = [
      {
        assertion = cfg.hermes.enable && cfg.vault.enable;
        message = "modules.knowledgeAgent.capture needs the hermes and vault components.";
      }
    ];

    services.hermes-agent = {
      extraPackages = [ package ];
      # The module requires this to be explicit whenever `documents` is set.
      workingDirectory = "${hcfg.stateDir}/workspace";
      documents."AGENTS.md" = ./agent/AGENTS.md;
      settings.skills = {
        # A store path: read-only, so the agent cannot rewrite its own skills.
        external_dirs = [ "${./skills}" ];
        auto_load = [ "capture" ];
        # Built-ins that compete with ours: youtube-content answered a shared
        # YouTube link with a chat summary instead of saving a note, obsidian
        # writes into a vault directly, and google-workspace's setup treats a
        # read-only token as incomplete and asks for send/Drive scopes.
        disabled = [
          "youtube-content"
          "obsidian"
          "google-workspace"
        ];
      };
    };

    systemd.tmpfiles.rules = [
      "d ${captureDir} 2770 ${hcfg.user} ${hcfg.group} - -"
      # Working files per capture; the note itself lives in the vault.
      "e ${captureDir} - - - 30d"
      # Seed the dashboard once; edits made in Obsidian are kept.
      "C ${cfg.vaultDir}/_dashboards/needs-review.base - - - - ${./vault-seed/needs-review.base}"
      "z ${cfg.vaultDir}/_dashboards/needs-review.base 0660 ${owner} vault - -"
    ];
  };
}
