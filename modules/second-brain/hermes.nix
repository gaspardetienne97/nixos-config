# Hermes on Telegram, ChatGPT Plus (openai-codex OAuth).
# Enforcement is by construction: the unit's mounts decide what the agent can
# write, config.yaml/.env are read-only inside the unit, and the sba-* tools
# are the only sanctioned writers (path policy + compare-and-swap + git).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;
  hcfg = config.services.hermes-agent;
  browser = config.modules.camofox;
  hermesHome = "${hcfg.stateDir}/.hermes";
  stateDir = "${hcfg.stateDir}/sba";
  notesDir = "${hcfg.stateDir}/workspace/notes";

  # Official plugins at the revisions Hermes' own catalog (plugin-catalog/*.yaml)
  # pins for the version in flake.nix: update them together.
  officialPlugin =
    name: rev: hash:
    pkgs.runCommand name { } ''
      cp -r ${
        pkgs.fetchFromGitHub {
          owner = "NousResearch";
          repo = "hermes-official-plugins";
          inherit rev hash;
        }
      }/${name} $out
    '';
  # The browser_* tools, which left Hermes itself in 0.23.
  camofoxPlugin =
    officialPlugin "camofox" "29d4315d151fed9cd4c8c4e196f3dc5007ad4167"
      "sha256-gQ2PulqgL9NOmeEW13YcGw/r2NHzUcITyYzFhKXVdF0=";
  # Notifications for the phone app; idle until a phone is paired.
  mobilePlugin =
    officialPlugin "hermes-mobile-app-connector" "104633dfa7e0f3a8e9fe20462ddc7dd3f16c0060"
      "sha256-WxZpnCg/JB0vYRdTt9ApMKxvHQ6d4g6FyDLwe2CIXk8=";
  plugins =
    lib.optional browser.enable camofoxPlugin ++ lib.optional cfg.phone.enable mobilePlugin;

  sandbox = import ./sandbox.nix { inherit lib; };

  tools = pkgs.callPackage ./tools/package.nix {
    settings = {
      SB_VAULT_DIR = cfg.vaultDir;
      SB_STATE_DIR = stateDir;
      # Where the gateway caches Telegram attachments (doc_<hex>_<name>), with
      # HERMES_HOME=<stateDir>/.hermes: the only local files sba-extract reads.
      SB_DOCUMENT_DIR = "${hermesHome}/cache/documents";
      # Cap on audio sent to the transcription service (45 min).
      SB_WHISPER_MAX_SECONDS = "2700";
      SB_STT_SOCKET = "/run/sba/stt.sock";
      # 52 min: see the timeout comment in stt.nix.
      SB_STT_TIMEOUT = "3120";
      SB_PRIVATE_FOLDERS = builtins.toJSON cfg.privateFolders;
    }
    // lib.optionalAttrs config.services.flaresolverr.enable {
      # sba-extract's second try for pages behind a bot check (Medium, ...).
      # Contained to the public internet by modules/system/flaresolverr.nix.
      SB_SOLVER_URL = "http://127.0.0.1:${toString config.services.flaresolverr.port}";
    }
    // lib.optionalAttrs cfg.mcp.enable {
      # Hybrid sba-search, and tasks through sba-mcp (mcp.nix).
      SB_OLLAMA_SOCKET = cfg.mcp.ollamaSocket;
      SB_MCP_SOCKET = cfg.mcp.hermesSocket;
    };
  };
in
{
  options.modules.secondBrain.tools = lib.mkOption {
    type = lib.types.package;
    readOnly = true;
    default = tools;
    description = "The sba-tools package.";
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        # `or false`: keeps working once modules/knowledge-agent is deleted.
        assertion = !(config.modules.knowledgeAgent.enable or false);
        message = "Disable modules.knowledgeAgent before enabling modules.secondBrain (both configure services.hermes-agent).";
      }
    ];

    # Internal: no HTTP port to probe; its unit failing alerts on Telegram.
    homelab.services.hermes = {
      displayName = "Hermes";
      expose = false;
      monitoring.units = [ "hermes-agent" ];
    };

    services.hermes-agent = {
      enable = true;
      addToSystemPackages = true;
      extraPackages = [ tools ];
      extraPlugins = plugins;
      workingDirectory = "${hcfg.stateDir}/workspace";
      documents."AGENTS.md" = ./agent/AGENTS.md;

      environment = {
        # Hermes' own file tools may only write its state; the vault changes
        # only through sba-write.
        HERMES_WRITE_SAFE_ROOT = hcfg.stateDir;
      }
      // lib.optionalAttrs browser.enable {
        CAMOFOX_URL = "http://127.0.0.1:${toString browser.port}";
      };
      # TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_USERS, TELEGRAM_HOME_CHANNEL.
      environmentFiles = [ config.sops.secrets."sba/telegram_env".path ];

      settings = {
        # config.yaml is Nix-managed, so `hermes model` cannot persist a choice.
        model = {
          provider = "openai-codex";
          default = "gpt-6-luna";
        };

        web.search_backend = "openai-native";

        # Only the plugins above: nothing is downloaded or updated at runtime.
        plugins = {
          enabled = map lib.getName plugins;
          auto_update_check_hours = 0;
        };
        security.allow_lazy_installs = false;

        # Remote MCP servers for deal lookups, no account needed. Lookup tools
        # only (an allowlist): neither marks its tools read-only, and PriceWin
        # also offers booking, cancellation and usage tracking, which Hermes
        # never needs. Ongoing watches live in changedetection.io.
        mcp_servers = {
          brickfact = {
            url = "https://mcp.brickfact.com/mcp";
            tools.include = [
              "search_sets"
              "get_set_details"
              "get_set_offers"
              "compare_sets"
              "get_price_history"
              "get_retail_price_history"
              "list_themes"
              "assess_deal"
              "find_alternatives"
              "get_app_handoff"
            ];
          };
          pricewin = {
            url = "https://mcp.price.win/mcp";
            tools.include = [
              "get_flight_fare_calendar"
              "get_flight_price_insight"
              "search_flights_live"
              "poll_flight_results"
              "search_hotels_live"
              "poll_search_results"
              "get_hotel_detail"
              "get_ota_hotel_detail"
              "get_hotel_info"
              "compare_hotel_link"
              "get_cancellation_policy"
            ];
          };
        };

        unauthorized_dm_behavior = "ignore";

        approvals = {
          mode = "manual";
          timeout = 300;
          # /new, /clear, /reset and /undo run without a confirm prompt: "Always approve"
          # can't be saved into this Nix-managed config.yaml, so it asked every time.
          destructive_slash_confirm = false;
          cron_mode = "deny";
          single_query_mode = "deny";
          unattended_mode = "deny";
          deny = [
            "hermes send*"
            "hermes config*"
            "hermes auth*"
            "hermes gateway*"
            "sudo *"
            "systemctl *"
            # History is the undo mechanism; only sba-commit/sba-undo touch it.
            "git *"
            "*vault.git*"
          ];
        };

        skills = {
          write_approval = true;
          guard_agent_created = true;
          # A store path: read-only, so the agent cannot rewrite its skills.
          external_dirs = [ "${./skills}" ];
          auto_load = [ "capture" ];
          # Built-ins that compete with capture (v1 lesson: youtube-content
          # answered links with chat summaries) or write the vault directly.
          disabled = [
            "youtube-content"
            "obsidian"
            "llm-wiki"
            "google-workspace"
          ];
        };

        # The browser_* tools drive modules/system/camofox, which runs apart from
        # Hermes (own user, public internet only, signed in nowhere).
        browser.cloud_provider = lib.optionalString browser.enable "camofox";

        agent.disabled_toolsets = [
          # Hermes' own Chromium; the browser_* tools are the "camofox" toolset.
          "browser"
          # The phone's calendar, health, contacts and location.
          "mobile_device"
          "computer_use"
          "image_gen"
          "video_gen"
          "homeassistant"
          "spotify"
          "kanban"
          "connections"
          "tts"
        ];

        # No lingering user manager (below), so cron runs as a direct child
        # of the sandboxed gateway.
        cron.require_restart_safe_scope = false;

        # Voice notes go through the same local service as videos (Parakeet,
        # Whisper on the P2000 for other languages). No {language}: Hermes
        # defaults it to "en", which would force Parakeet.
        # If sba-transcribe fails (service down), Hermes falls back to its own
        # CPU Whisper (stt.local); final refusals (unusable, too long) exit 0
        # with a note, so they don't fall back.
        stt = {
          provider = "local-asr";
          providers.local-asr = {
            type = "command";
            command = "${tools}/bin/sba-transcribe {input_path} --out {output_path}";
            format = "txt";
            # Hermes' command timeout only resets on output, and sba-transcribe
            # prints nothing until done: 3300 s sits just above the client's
            # SB_STT_TIMEOUT (3120 s), so the client's error wins.
            timeout = 3300;
          };
          local.model = "small";
        };

        # Hermes' self-edits to skills become proposals for review
        # (sba-proposals) instead of changes. fail_closed: a broken hook blocks.
        hooks.pre_tool_call = [
          {
            matcher = "skill_manage";
            command = "${tools}/bin/sba-propose-hook";
            timeout = 10;
            fail_closed = true;
          }
        ];
        # The command is ours (Nix), not the agent's: no first-use prompt.
        hooks_auto_accept = true;

        auxiliary.title_generation.model_upgrade_enabled = false;
      };
    };

    sops.secrets."sba/telegram_env" = {
      mode = "0400";
      restartUnits = [ "hermes-agent.service" ];
    };

    # The module lingers the service user for `systemd-run --user`; a
    # lingering manager is an unsandboxed place to start processes from.
    users.users.${hcfg.user} = {
      linger = false;
      extraGroups = [ "vault" ];
    };

    systemd.tmpfiles.rules = [
      "d ${stateDir} 0750 ${hcfg.user} ${hcfg.group} - -"
      # The capture skill writes a fresh text file here per sba-write and
      # never reuses one; without pruning they pile up (and get backed up).
      # The age field makes systemd-tmpfiles-clean delete files older than 7d.
      "d ${notesDir} 0750 ${hcfg.user} ${hcfg.group} 7d"
    ];

    # Hermes upgrades its databases in place and an older version may not read
    # them again, so the first start of each new version copies its state first.
    # To go back: stop hermes-agent, restore the copy, then roll the system back.
    systemd.services.hermes-snapshot = {
      description = "Copy Hermes' state before a new version touches it";
      requiredBy = [ "hermes-agent.service" ];
      before = [ "hermes-agent.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        StateDirectory = "hermes-snapshots";
        StateDirectoryMode = "0700";
        UMask = "0077";
      };
      script = ''
        cd "$STATE_DIRECTORY"
        new=before-${builtins.substring 11 32 "${hcfg.package}"}
        [ ! -d ${hcfg.stateDir} ] || [ -e "$new" ] || {
          rm -rf partial
          cp -a --reflink=auto ${hcfg.stateDir} partial
          mv partial "$new"
          touch "$new"
          echo "copied to $STATE_DIRECTORY/$new"
        }
        # The two newest are enough.
        ls -1dt before-* | tail -n +3 | xargs -r rm -rf --
      '';
    };

    # Git history + the _meta seed, before the gateway starts. It runs git
    # on a git dir the agent can write (config, attributes), so it gets the
    # agent's sandbox plus no network and a read-only system.
    systemd.services.sba-init = {
      description = "Create the vault's git history";
      wantedBy = [ "multi-user.target" ];
      before = [ "hermes-agent.service" ];
      after = [ "systemd-tmpfiles-setup.service" ];
      serviceConfig = sandbox // {
        Type = "oneshot";
        RemainAfterExit = true;
        User = hcfg.user;
        ExecStart = "${tools}/bin/sba-init";
        PrivateNetwork = true;
        RestrictAddressFamilies = [ "AF_UNIX" ];
        ProtectSystem = "strict";
        ReadWritePaths = [
          stateDir
          cfg.vaultDir
        ];
        PrivateTmp = true;
        NoNewPrivileges = true;
      };
    };

    # The weekly proposals reminder: the script under $HERMES_HOME/scripts
    # (where `--script` must point) and the job, created once. The gateway
    # runs it; `--no-agent` delivers the script's stdout verbatim (empty:
    # nothing sent).
    systemd.services.sba-cron = {
      description = "Second Brain Assistant: Hermes cron jobs";
      wantedBy = [ "multi-user.target" ];
      after = [ "hermes-agent.service" ];
      requires = [ "hermes-agent.service" ];
      environment.HERMES_HOME = hermesHome;
      path = [ hcfg.package ];
      script = ''
        install -D -m 0755 ${pkgs.writeShellScript "proposals-reminder.sh" ''
          exec ${tools}/bin/sba-proposals reminder
        ''} "$HERMES_HOME/scripts/proposals-reminder.sh"
        # Listed first (set -e stops here on error) so a failed list never
        # creates a duplicate job.
        jobs=$(hermes cron list --all)
        # Before the sba rename (2026-12-16) the reminder was "sb-proposals".
        if grep -q 'sb-proposals' <<<"$jobs"; then
          hermes cron remove sb-proposals
        fi
        if ! grep -q 'sba-proposals' <<<"$jobs"; then
          hermes cron create '0 9 * * 6' --name sba-proposals --no-agent \
            --script proposals-reminder.sh --deliver telegram
        fi
      ''
      + lib.optionalString cfg.mcp.enable ''
        # Phase 2. The sweep runs only when the queue's ids change: the
        # monitor script's output is stable, so an unchanged queue skips the
        # agent. Both report only failures to Telegram; for the sweep that
        # includes a link it could not make a note of (its reply).
        install -D -m 0755 ${pkgs.writeShellScript "inbox-queue.sh" ''
          # Links the owner saved in Linkwarden itself join the queue first. A
          # failure must not stop the sweep: the next check catches up.
          ${lib.optionalString (config.modules.linkwarden.enable or false
          ) "timeout 70 ${tools}/bin/sba-links queue-new >/dev/null 2>&1 || true"}
          exec ${tools}/bin/sba-inbox list --kinds link,dump,fact --ids-only
        ''} "$HERMES_HOME/scripts/inbox-queue.sh"
        # Every 5 minutes: links and facts sent from Claude show up in Obsidian
        # soon (facts used to wait for the 03:00 librarian, which still files
        # whatever the sweep left).
        # An unchanged queue costs only the monitor script, not the agent.
        if ! grep -q 'sba-sweep' <<<"$jobs"; then
          hermes cron create '*/5 * * * *' 'Run the sweep skill.' --name sba-sweep \
            --skill sweep --skill capture --skill librarian --monitor-script inbox-queue.sh \
            --deliver telegram --failure-deliver telegram
        else
          hermes cron edit sba-sweep --schedule '*/5 * * * *' \
            --skill sweep --skill capture --skill librarian --deliver telegram >/dev/null
        fi
        # Deal watches. The monitor prints each watch's latest check time
        # (08:00 and 19:00 Eastern unless a watch says otherwise), so the agent
        # wakes once per check time, not every 15 minutes.
        install -D -m 0755 ${pkgs.writeShellScript "deal-slots.sh" ''
          exec ${tools}/bin/sba-deals slots
        ''} "$HERMES_HOME/scripts/deal-slots.sh"
        if ! grep -q 'sba-deals' <<<"$jobs"; then
          hermes cron create '*/15 * * * *' 'Run the deals skill: check the watches that are due.' \
            --name sba-deals --skill deals --monitor-script deal-slots.sh --deliver telegram
        fi
        # Weekdays 07:30, after the librarian's brief. A script, not the agent.
        install -D -m 0755 ${pkgs.writeShellScript "morning.sh" ''
          exec ${tools}/bin/sba-morning
        ''} "$HERMES_HOME/scripts/morning.sh"
        if ! grep -q 'sba-morning' <<<"$jobs"; then
          hermes cron create '30 7 * * 1-5' --name sba-morning --no-agent \
            --script morning.sh --deliver telegram
        fi
        if ! grep -q 'sba-librarian' <<<"$jobs"; then
          hermes cron create '0 3 * * *' 'Run the librarian skill for today.' --name sba-librarian \
            --skill librarian --skill capture --deliver local --failure-deliver telegram
        fi
      ''
      + lib.optionalString (cfg.mcp.enable && (config.modules.sure.enable or false)) ''
        # Sundays after the nightly Sure upkeep (06:30): file what the fixed
        # rules left, ask the owner about the rest. [SILENT] when nothing is left.
        if ! grep -q 'sba-categorize' <<<"$jobs"; then
          hermes cron create '0 10 * * 0' 'Run the categorize skill.' --name sba-categorize \
            --skill categorize --deliver telegram
        fi
      '';
      serviceConfig = sandbox // {
        Type = "oneshot";
        RemainAfterExit = true;
        User = hcfg.user;
        ProtectSystem = "strict";
        ReadWritePaths = [ hcfg.stateDir ];
        PrivateTmp = true;
        NoNewPrivileges = true;
        # Only writes Hermes' cron files; no network needed.
        PrivateNetwork = true;
        RestrictAddressFamilies = [ "AF_UNIX" ];
      };
    };

    # The unit does not name config.yaml or AGENTS.md, and mounts the first
    # read-only: without this a change to them alone never reaches the bot.
    systemd.services.hermes-agent.restartTriggers = [
      (builtins.toJSON hcfg.settings)
      ./agent/AGENTS.md
    ];

    systemd.services.hermes-agent.serviceConfig = sandbox // {
      # sba-mcp runs as the same user: its credentials (the Nextcloud app
      # password) are 0500 and its own, but hide them from the agent anyway.
      InaccessiblePaths = sandbox.InaccessiblePaths ++ [
        "-/run/credentials/sba-mcp.service"
        "-/var/lib/sba-office"
      ];
      ReadOnlyPaths = [
        "${hermesHome}/config.yaml"
        "${hermesHome}/.env"
      ];
      RestrictAddressFamilies = [
        "AF_UNIX"
        "AF_INET"
        "AF_INET6"
        "AF_NETLINK"
      ];
      # /vault (backups, Nextcloud data, ...) becomes an empty read-only
      # tmpfs; only the vault is mounted back, writable, with the folders the
      # agent must never touch mounted read-only on top.
      # No local/LAN/tailnet services for the agent (SSRF via redirects, and
      # its terminal tool has curl). DNS is Tailscale MagicDNS on this host
      # (/etc/resolv.conf: 100.100.100.100 and fd7a:115c:a1e0::53), which sit
      # inside the denied CGNAT/ULA ranges, so they are allowed explicitly.
      # Phase 3's SearXNG on 127.0.0.1 will need its own allow entry.
      # Phase 2's dashboard/api_server needs TCP loopback too (wake.py posts
      # to its own API, cron forwards through it): plan a narrow route then
      # rather than lifting the 127.0.0.0/8 deny.
      # The IP filter only sees sockets with addresses; Unix sockets of local
      # services are closed separately (InaccessiblePaths in `sandbox`).
      IPAddressAllow = [
        "100.100.100.100/32"
        "fd7a:115c:a1e0::53/128"
      ];
      IPAddressDeny = [
        "127.0.0.0/8"
        "::1/128"
        "10.0.0.0/8"
        "172.16.0.0/12"
        "192.168.0.0/16"
        "169.254.0.0/16"
        "100.64.0.0/10"
        "fc00::/7"
        "fe80::/10"
      ];
      TemporaryFileSystem = [ "/vault:ro" ];
      BindPaths = [ cfg.vaultDir ];
      # No `-`: a missing folder must fail the unit, not silently leave it
      # writable once created. vault.nix's tmpfiles rules create them.
      BindReadOnlyPaths = map (d: "${cfg.vaultDir}/${d}") [
        ".obsidian"
        "Templates"
        "40-Archive"
      ];
    };

    # OAuth tokens, Telegram state, sessions DB, vault history, raw texts.
    # Hermes' own caches download again on demand.
    services.restic.backups =
      let
        stateBackup = {
          paths = [ hcfg.stateDir ];
          exclude = [ "${hcfg.stateDir}/.cache" ];
        };
      in
      lib.mkIf config.modules.backup.enable {
        homelab-local = lib.mkIf config.modules.backup.enableLocalBackup stateBackup;
        homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup stateBackup;
      };
  };
}
