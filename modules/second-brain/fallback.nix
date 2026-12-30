# A local fallback model for Hermes, used when the ChatGPT/Codex subscription
# is rate-limited (HTTP 429) or down: Qwen 3.5 4B on the P2000 through Ollama.
#
# Hermes refuses windows under 64K, and Ollama would otherwise allocate the
# model's full 256K, so a derived model `hermes-local` pins num_ctx to 65536.
# Speed on this GPU (2026-12-18): ~5 min for a fresh ~29K-token prompt (a new
# conversation), ~30 s per follow-up turn (Ollama reuses the cached prefix).
#
# Hermes otherwise has no loopback access (SSRF guard: its terminal tool has
# curl), so it reaches Ollama through a Caddy listener that passes only the
# read and chat endpoints (no pull, delete, create or push), and an iptables
# rule limits the Hermes user on loopback to this port and the APIs used by
# sba-mcp, which runs as the same user.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;
  hcfg = config.services.hermes-agent;
  ollama = "127.0.0.1:${toString config.services.ollama.port}";
  proxyPort = 11435;
  baseModel = "qwen3.5:4b";
  model = "hermes-local";
  numCtx = 65536;
  changedetectionPort = config.services.changedetection-io.port or 5000;
  mcpPorts = lib.optional (config.modules.paperless.enable or false) config.services.paperless.port
    ++ lib.optional (config.modules.tandoor.enable or false) config.services.tandoor-recipes.port
    ++ lib.optional (config.modules.linkwarden.enable or false) config.services.linkwarden.port
    ++ lib.optional config.services.flaresolverr.enable config.services.flaresolverr.port
    ++ lib.optional (config.modules.camofox.enable or false) config.modules.camofox.port;
  chain = "sba-loopback";
  iptables = "${pkgs.iptables}/bin/iptables";
in
lib.mkIf (cfg.enable && (config.modules.ollama.enable or false)) {
  services.hermes-agent.settings.fallback_providers = [
    {
      provider = "custom";
      inherit model;
      base_url = "http://127.0.0.1:${toString proxyPort}/v1";
    }
  ];

  services.ollama.loadModels = [ baseModel ];

  # `hermes-local` = the base model with a 64K window, (re)made after the
  # base is downloaded; retried until the model loader has fetched it.
  systemd.services.ollama-hermes-local = {
    description = "Ollama model for Hermes's fallback (${baseModel}, ${toString numCtx} context)";
    wantedBy = [ "multi-user.target" ];
    after = [
      "ollama.service"
      "ollama-model-loader.service"
    ];
    wants = [ "ollama.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      Restart = "on-failure";
      RestartSec = "2min";
      DynamicUser = true;
      IPAddressAllow = [ "127.0.0.1/32" ];
      IPAddressDeny = "any";
    };
    path = [ pkgs.curl ];
    script = ''
      curl -sf http://${ollama}/api/show -d '{"model":"${baseModel}"}' >/dev/null \
        || { echo "${baseModel} is not downloaded yet"; exit 1; }
      curl -sf http://${ollama}/api/create -d '${
        builtins.toJSON {
          inherit model;
          from = baseModel;
          parameters.num_ctx = numCtx;
          stream = false;
        }
      }'
    '';
  };

  services.caddy.virtualHosts."http://127.0.0.1:${toString proxyPort}" = {
    logFormat = "output discard";
    extraConfig = ''
      bind 127.0.0.1
      @read {
        method GET
        path /api/tags /api/version /v1/models /v1/models/*
      }
      @chat {
        method POST
        path /api/show /v1/chat/completions
      }
      handle @read {
        reverse_proxy ${ollama}
      }
      handle @chat {
        reverse_proxy ${ollama} {
          flush_interval -1
        }
      }
      respond 403
    '';
  };

  # Hermes's own IP filter: loopback allowed again (the deny list keeps the
  # rest of 127.0.0.0/8, ::1, the LAN and the tailnet out)...
  systemd.services.hermes-agent.serviceConfig.IPAddressAllow = [ "127.0.0.1/32" ];

  # ...and here narrowed to the ports the Hermes user needs on loopback.
  # Replies to inbound connections (Caddy -> sba-mcp) are ESTABLISHED.
  networking.firewall.extraCommands = ''
    ${iptables} -N ${chain} 2>/dev/null || true
    ${iptables} -F ${chain}
    ${iptables} -A ${chain} -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    ${iptables} -A ${chain} -p tcp -d 127.0.0.1 --dport ${toString proxyPort} -j ACCEPT
    ${iptables} -A ${chain} -p tcp -d 127.0.0.1 --dport ${toString changedetectionPort} -j ACCEPT
    ${lib.concatMapStrings (port: "${iptables} -A ${chain} -p tcp -d 127.0.0.1 --dport ${toString port} -j ACCEPT\n") mcpPorts}    ${iptables} -A ${chain} -j REJECT
    ${iptables} -C OUTPUT -o lo -m owner --uid-owner ${hcfg.user} -j ${chain} 2>/dev/null \
      || ${iptables} -I OUTPUT -o lo -m owner --uid-owner ${hcfg.user} -j ${chain}
  '';
  networking.firewall.extraStopCommands = ''
    ${iptables} -D OUTPUT -o lo -m owner --uid-owner ${hcfg.user} -j ${chain} 2>/dev/null || true
    ${iptables} -F ${chain} 2>/dev/null || true
    ${iptables} -X ${chain} 2>/dev/null || true
  '';
}
