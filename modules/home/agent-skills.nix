{
  config,
  lib,
  cloudflare-skills,
  ...
}:
let
  # Explicit selection: updating the source does not silently enroll new skills.
  names = [
    "agents-sdk"
    "cloudflare-email-service"
    "cloudflare-one-migrations"
    "cloudflare-one"
    "cloudflare"
    "durable-objects"
    "nextjs-on-cloudflare"
    "sandbox-migrate-to-next"
    "sandbox-next"
    "sandbox-stable"
    "turnstile-spin"
    "web-perf"
    "workers-best-practices"
    "wrangler"
  ];
  skills = lib.genAttrs names (name: cloudflare-skills + "/skills/${name}");
in
{
  options.modules.agent-skills.enable = lib.mkEnableOption "declarative agent skills";

  config = lib.mkIf config.modules.agent-skills.enable {
    programs.codex.skills = lib.mkIf config.programs.codex.enable skills;
    programs.claude-code.skills = lib.mkIf config.programs.claude-code.enable skills;
  };
}
