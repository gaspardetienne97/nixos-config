# Phase 3: read-only Gmail + Calendar, the mail digest, the morning brief and
# the weekly review, as Hermes cron jobs kept in sync with this file.
#
# Google access is two scopes, gmail.readonly and calendar.readonly (see
# tools/knowledge_tools/google.py): nothing can be sent, forwarded or created,
# whatever an email says. Hermes' bundled google-workspace skill is disabled in
# capture.nix because its setup steers towards broader scopes.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.knowledgeAgent;
  bcfg = cfg.briefs;
  hcfg = config.services.hermes-agent;
  hermesHome = "${hcfg.stateDir}/.hermes";
  hermes = lib.getExe' hcfg.package "hermes";

  jobs = [
    {
      name = "mail-digest";
      schedule = bcfg.digestSchedule;
      skill = "mail-digest";
      # Digest entries go to OB1; the morning brief reports them. Failures
      # (e.g. an expired Google token) still reach me.
      deliver = "local";
      failureDeliver = "whatsapp";
      prompt = "Run the mail digest now.";
    }
    {
      name = "morning-brief";
      schedule = bcfg.morningBriefSchedule;
      skill = "morning-brief";
      deliver = "whatsapp";
      failureDeliver = "whatsapp";
      prompt = "Write today's morning brief.";
    }
    {
      name = "weekly-review";
      schedule = bcfg.weeklyReviewSchedule;
      skill = "weekly-review";
      deliver = "whatsapp";
      failureDeliver = "whatsapp";
      prompt = "Write this week's review.";
    }
  ];

  syncJob = j: ''
    id=$(id_of ${lib.escapeShellArg j.name})
    if [ -n "$id" ]; then
      ${hermes} cron edit "$id" \
        --schedule ${lib.escapeShellArg j.schedule} --prompt ${lib.escapeShellArg j.prompt} \
        --deliver ${j.deliver} --failure-deliver ${j.failureDeliver} --skill ${j.skill}
    else
      ${hermes} cron create ${lib.escapeShellArg j.schedule} ${lib.escapeShellArg j.prompt} \
        --name ${lib.escapeShellArg j.name} --skill ${j.skill} \
        --deliver ${j.deliver} --failure-deliver ${j.failureDeliver}
    fi
  '';
in
{
  options.modules.knowledgeAgent.briefs = {
    enable = lib.mkEnableOption "Gmail/Calendar digests, morning brief and weekly review";
    digestSchedule = lib.mkOption {
      type = lib.types.str;
      default = "0 */3 * * *";
    };
    morningBriefSchedule = lib.mkOption {
      type = lib.types.str;
      default = "0 7 * * 1-5";
      description = "Cron expression in the system timezone (Hermes `timezone`).";
    };
    weeklyReviewSchedule = lib.mkOption {
      type = lib.types.str;
      default = "0 18 * * 0";
    };
  };

  config = lib.mkIf (cfg.enable && bcfg.enable) {
    assertions = [
      {
        assertion = cfg.capture.enable && cfg.ob1.enable;
        message = "modules.knowledgeAgent.briefs needs the capture and ob1 components.";
      }
    ];

    services.hermes-agent = {
      # Cron expressions and "today" follow this, not the unit's UTC default.
      settings.timezone = config.time.timeZone;
      # WHATSAPP_HOME_CHANNEL=<my number>@s.whatsapp.net: where "deliver:
      # whatsapp" goes. /sethome cannot persist it (.env is read-only here).
      environmentFiles = [ config.sops.secrets."knowledge-agent/hermes_home_env".path ];
    };

    # Operator entry point: the consent flow, as hermes, with the Desktop OAuth
    # client from sops. The resulting token is runtime state (HERMES_HOME).
    environment.systemPackages = [
      (pkgs.writeShellScriptBin "ka-google-auth" ''
        exec sudo -u ${hcfg.user} -H \
          env KA_GOOGLE_CLIENT_SECRET=${config.sops.secrets."knowledge-agent/google_client_secret".path} \
          ${lib.getExe' cfg.capture.package "ka-google-auth"} "$@"
      '')
    ];

    # Desktop OAuth client JSON ({"installed": …}) from the Google Cloud project.
    sops.secrets."knowledge-agent/google_client_secret" = {
      owner = hcfg.user;
      mode = "0400";
    };

    # Fetched emails (untrusted bodies) are working files: kept a week.
    # state.json is rewritten every digest run, so it never ages out.
    systemd.tmpfiles.rules = [
      "d ${hcfg.stateDir}/workspace/mail 2770 ${hcfg.user} ${hcfg.group} - -"
      "e ${hcfg.stateDir}/workspace/mail - - - 7d"
    ];

    sops.secrets."knowledge-agent/hermes_home_env" = {
      mode = "0400";
      restartUnits = [ "hermes-agent.service" ];
    };

    # Keeps the three jobs in Hermes' job store identical to `jobs` above
    # (matched by name; other jobs are left alone).
    systemd.services.hermes-cron-sync = {
      description = "Sync the knowledge agent's scheduled jobs into Hermes";
      wantedBy = [ "multi-user.target" ];
      after = [ "hermes-agent.service" ];
      wants = [ "hermes-agent.service" ];
      restartTriggers = [ (builtins.toJSON jobs) ];
      path = [ pkgs.jq ];
      environment = {
        HERMES_HOME = hermesHome;
        HOME = hcfg.stateDir;
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = hcfg.user;
        Group = hcfg.group;
        UMask = "0007";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        ReadWritePaths = [ hcfg.stateDir ];
      };
      script = ''
        set -euo pipefail
        jobs_file=${hermesHome}/cron/jobs.json
        id_of() {
          [ -f "$jobs_file" ] || return 0
          jq -r --arg n "$1" '.jobs[] | select(.name == $n) | .id' "$jobs_file" | head -n1
        }
        ${lib.concatMapStrings syncJob jobs}
        ${hermes} cron list
      '';
    };
  };
}
