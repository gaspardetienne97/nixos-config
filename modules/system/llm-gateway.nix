# LiteLLM in front of the owner's ChatGPT plan, for the homelab's apps (Sure's
# chat, Paperless's tagging, Nextcloud Assistant). Loopback only; every caller
# sends the master key, generated here once.
#
# Model "chatgpt" is the plan through LiteLLM's chatgpt/ provider and falls
# back to the local "hermes-local" (Ollama, fallback.nix) when the plan fails:
# signed out, rate limited, down. The sign-in is LiteLLM's own (separate from
# Hermes's): `sudo chatgpt-login`, once and again whenever LiteLLM logs
# "re-login required". Refresh tokens are single-use, so tokenDir stays
# writable and is used by this one process only.
#
# Whatever an app sends here (financial questions, document text) goes to
# OpenAI.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.llmGateway;
  stateDir = "/var/lib/llm-gateway"; # the master key (root)
  tokenDir = "/var/lib/litellm/chatgpt"; # LiteLLM's StateDirectory (DynamicUser)
  ollamaPort = config.services.ollama.port;
in
{
  options.modules.llmGateway = {
    enable = lib.mkEnableOption "LiteLLM gateway to the owner's ChatGPT plan";
    port = lib.mkOption {
      type = lib.types.port;
      default = 4010;
      readOnly = true;
    };
    chatgptModel = lib.mkOption {
      type = lib.types.str;
      default = "gpt-6-luna"; # same as Hermes (hermes.nix)
    };
    keyFile = lib.mkOption {
      type = lib.types.str;
      readOnly = true;
      default = "${stateDir}/master-key";
      description = "The key callers send (root-only; ready after llm-gateway-key.service).";
    };
    # Callers that take the key from the environment: name -> variable.
    # llm-gateway-key writes /run/llm-gateway/<name>.env (root-only; systemd
    # reads it as EnvironmentFile before dropping privileges).
    envFiles = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.modules.ollama.enable or false;
        message = "modules.llmGateway falls back to the local Ollama (modules.ollama).";
      }
    ];

    systemd.tmpfiles.rules = [ "d ${stateDir} 0700 root root - -" ];

    systemd.services.llm-gateway-key = {
      description = "Make the LLM gateway's master key";
      wantedBy = [ "multi-user.target" ];
      before = [ "litellm.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        UMask = "0077";
        RuntimeDirectory = "llm-gateway";
        RuntimeDirectoryPreserve = true;
      };
      path = [ pkgs.openssl ];
      script = ''
        k=${cfg.keyFile}
        [ -s "$k" ] || { printf 'sk-%s' "$(openssl rand -hex 32)" > "$k.tmp" && mv "$k.tmp" "$k"; }
        printf 'LITELLM_MASTER_KEY=%s\n' "$(cat "$k")" > /run/llm-gateway/litellm.env
      ''
      + lib.concatStrings (
        lib.mapAttrsToList (name: var: ''
          printf '${var}=%s\n' "$(cat "$k")" > /run/llm-gateway/${name}.env
        '') cfg.envFiles
      );
    };

    services.litellm = {
      enable = true;
      host = "127.0.0.1";
      inherit (cfg) port;
      environmentFile = "/run/llm-gateway/litellm.env";
      environment.CHATGPT_TOKEN_DIR = tokenDir;
      settings = {
        model_list = [
          {
            model_name = "chatgpt";
            model_info.mode = "responses";
            litellm_params.model = "chatgpt/${cfg.chatgptModel}";
          }
          {
            model_name = "hermes-local";
            litellm_params = {
              model = "openai/hermes-local";
              api_base = "http://127.0.0.1:${toString ollamaPort}/v1";
              api_key = "ollama-local";
              timeout = 600;
            };
          }
        ];
        router_settings = {
          fallbacks = [ { chatgpt = [ "hermes-local" ]; } ];
          num_retries = 1;
        };
        litellm_settings = {
          # Request, failure, fallback and latency metrics at /metrics/ (unauthenticated, loopback).
          callbacks = [ "prometheus" ];
          require_auth_for_metrics_endpoint = false;
          drop_params = true;
          request_timeout = 600;
        };
        general_settings.master_key = "os.environ/LITELLM_MASTER_KEY";
      };
    };
    systemd.services.litellm = {
      requires = [ "llm-gateway-key.service" ];
      after = [ "llm-gateway-key.service" ];
    };

    # Device-code sign-in as LiteLLM's own (dynamic) user, then a restart:
    # LiteLLM only sets the plan up at startup, so until this has run, model
    # "chatgpt" does not exist and its fallback cannot help either.
    environment.systemPackages = [
      (pkgs.writeShellScriptBin "chatgpt-login" ''
        set -eu
        [ "$(id -u)" = 0 ] || { echo "run as root: sudo chatgpt-login" >&2; exit 1; }
        ${pkgs.systemd}/bin/systemd-run --pty --wait --collect --quiet \
          -p DynamicUser=yes -p User=litellm -p StateDirectory=litellm -p UMask=0077 \
          -E CHATGPT_TOKEN_DIR=${tokenDir} \
          ${pkgs.python3.withPackages (ps: [ ps.litellm ps.mcp ])}/bin/python -c \
          'from litellm.llms.chatgpt.authenticator import Authenticator; Authenticator().get_access_token(); print("Signed in.")'
        ${pkgs.systemd}/bin/systemctl restart litellm.service
        echo "LiteLLM restarted with the new sign-in."
      '')
    ];

    # Internal: monitored like every service, not routed.
    homelab.services.llm-gateway = {
      displayName = "LLM gateway";
      expose = false;
      inherit (cfg) port;
      monitoring = {
        units = [
          "litellm"
          "llm-gateway-key"
        ];
        probe.path = "/health/liveliness";
        metrics = {
          inherit (cfg) port;
          path = "/metrics/";
        };
        rules = [
          {
            # Signed out (refresh failed: "re-login required"), rate limited,
            # or OpenAI down. Requests then fail or crawl on the fallback.
            alert = "ChatGPTFailing";
            expr = ''sum(increase(litellm_deployment_failure_responses_total{requested_model="chatgpt"}[15m])) >= 3 or sum(increase(litellm_proxy_failed_requests_metric_total{requested_model="chatgpt"}[15m])) >= 3'';
            labels.severity = "warning";
            annotations = {
              summary = "ChatGPT requests through the LLM gateway are failing";
              description = "journalctl -u litellm. If it says re-login required: sudo chatgpt-login (over SSH). Otherwise likely a Plus rate limit or an OpenAI outage.";
            };
          }
          {
            alert = "LLMGatewayOnFallback";
            expr = ''sum(increase(litellm_deployment_successful_fallbacks_total{requested_model="chatgpt"}[30m])) >= 5'';
            labels.severity = "warning";
            annotations = {
              summary = "Sure, Paperless and Nextcloud are running on the slow local model";
              description = "ChatGPT keeps failing over to hermes-local. journalctl -u litellm.";
            };
          }
        ];
      };
    };
  };
}
