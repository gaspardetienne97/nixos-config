{ config, lib, pkgs, ... }:
let
  cfg = config.modules.tandoor;
  stateDir = "/var/lib/tandoor-recipes";
  port = 8785;
  host = "recipes.${config.homelab.domain}";
  gateway = config.modules.llmGateway;
  aiUrl = "http://127.0.0.1:${toString gateway.port}/v1";
  pgPort = toString config.services.postgresql.settings.port;
in
{
  options.modules.tandoor = {
    enable = lib.mkEnableOption "Tandoor Recipes";
    ownerUsername = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Authentik username made Tandoor superuser (Django admin) once it has signed in.";
    };
  };

  config = lib.mkIf cfg.enable {
    homelab.services.tandoor = {
      displayName = "Tandoor Recipes";
      subdomain = "recipes";
      inherit port;
      preserveHost = true;
      icon = "tandoor-recipes.png";
      homepage = {
        category = "Cloud & Productivity";
        description = "Recipes, meal planning and shopping lists";
      };
      monitoring = {
        units = [ "tandoor-recipes" ];
        probe.host = "127.0.0.1";
      };
    };

    services.tandoor-recipes = {
      enable = true;
      address = "127.0.0.1";
      inherit port;
      extraConfig = {
        ALLOWED_HOSTS = "${host},127.0.0.1";
        DB_ENGINE = "django.db.backends.postgresql";
        POSTGRES_HOST = "/run/postgresql";
        POSTGRES_PORT = pgPort;
        POSTGRES_USER = "tandoor_recipes";
        POSTGRES_DB = "tandoor_recipes";
        MEDIA_ROOT = "${stateDir}/media";
        GUNICORN_MEDIA = "1";
        # Sign-in is Authentik's: Caddy's forward auth sets X-authentik-username
        # (and strips a client-sent one), Tandoor trusts it and creates the user on
        # first visit. No setup page, no Tandoor passwords. Anything on this host
        # that can reach 127.0.0.1:8785 could set the header too.
        REMOTE_USER_AUTH = "1";
        PROXY_HEADER = "HTTP_X_AUTHENTIK_USERNAME";
      } // lib.optionalAttrs gateway.enable {
        AI_ALLOWED_URLS = aiUrl;
        GUNICORN_CMD_ARGS = "--bind=127.0.0.1:${toString port} --timeout=600";
        TANDOOR_LITELLM_URL = aiUrl;
      };
      # Use the runtime credential only for the exact local gateway. Tandoor
      # stores each provider's API key in its database.
      package = if gateway.enable then pkgs.tandoor-recipes.overrideAttrs (old: {
        postPatch = (old.postPatch or "") + ''
          substituteInPlace cookbook/helper/ai_helper.py \
            --replace-fail 'import ipaddress' $'import ipaddress\nimport os' \
            --replace-fail "'api_key': ai_provider.api_key," \
              "'api_key': os.environ['TANDOOR_LITELLM_KEY'] if ai_provider.url and ai_provider.url == os.environ.get('TANDOOR_LITELLM_URL') and ai_provider.model_name == 'openai/chatgpt' else ai_provider.api_key,"
        '';
      }) else pkgs.tandoor-recipes;
    };

    # Provision on a live switch too, when the shared PostgreSQL setup may
    # already have completed before Tandoor was enabled.
    systemd.services.tandoor-database = {
      description = "Initialize Tandoor's PostgreSQL database and role";
      requires = [ "postgresql.service" ];
      after = [ "postgresql.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = "postgres";
        Group = "postgres";
      };
      script = ''
        ${config.services.postgresql.package}/bin/psql -X -v ON_ERROR_STOP=1 \
          -h /run/postgresql -p ${pgPort} -d postgres <<'SQL'
        SELECT 'CREATE ROLE tandoor_recipes LOGIN'
          WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'tandoor_recipes') \gexec
        SELECT 'CREATE DATABASE tandoor_recipes OWNER tandoor_recipes'
          WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'tandoor_recipes') \gexec
        SQL
      '';
    };

    systemd.services.tandoor-key = {
      description = "Initialize Tandoor's Django signing key";
      before = [ "tandoor-recipes.service" ];
      path = [ pkgs.openssl ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        UMask = "0077";
        StateDirectory = "tandoor-secrets";
        StateDirectoryMode = "0700";
      };
      script = ''
        key=/var/lib/tandoor-secrets/django.env
        if [ ! -s "$key" ]; then
          secret=$(openssl rand -hex 32)
          printf 'SECRET_KEY=%s\n' "$secret" > "$key.tmp"
          mv "$key.tmp" "$key"
        fi
      '';
    };

    modules.llmGateway.envFiles = lib.mkIf gateway.enable {
      tandoor = "TANDOOR_LITELLM_KEY";
    };

    systemd.services.tandoor-recipes = {
      requires = [ "tandoor-database.service" "tandoor-key.service" ]
        ++ lib.optional gateway.enable "llm-gateway-key.service";
      after = [ "tandoor-database.service" "tandoor-key.service" ]
        ++ lib.optional gateway.enable "llm-gateway-key.service";
      serviceConfig.EnvironmentFile = [ "/var/lib/tandoor-secrets/django.env" ]
        ++ lib.optional gateway.enable "/run/llm-gateway/tandoor.env";
      # The owner's account appears on their first visit through Authentik; the
      # next start makes it superuser and, since remote-user accounts skip
      # Tandoor's sign-up (where a space is made) and every API call needs one,
      # gives it its own space as the setup page would. No-op until then.
      preStart = lib.mkAfter (lib.optionalString (cfg.ownerUsername != null) ''
        ${config.services.tandoor-recipes.package}/bin/tandoor-recipes shell -c ${lib.escapeShellArg ''
          from django.contrib.auth.models import User
          from django_scopes import scopes_disabled
          from cookbook.helper.permission_helper import create_space_for_user

          with scopes_disabled():
              owner = User.objects.filter(username="${cfg.ownerUsername}").first()
              if owner:
                  User.objects.filter(pk=owner.pk).update(is_superuser=True, is_staff=True)
                  if not owner.userspace_set.exists():
                      create_space_for_user(owner, name=None)
                      print("created a space for ${cfg.ownerUsername}")
        ''}
      '' + lib.optionalString gateway.enable ''
        ${config.services.tandoor-recipes.package}/bin/tandoor-recipes shell -c ${lib.escapeShellArg ''
          import os
          from cookbook.models import AiProvider

          AiProvider.objects.get_or_create(
              name="Homelab LiteLLM", space=None,
              defaults=dict(url=os.environ["TANDOOR_LITELLM_URL"],
                            model_name="openai/chatgpt", api_key="managed-by-nixos",
                            log_credit_cost=False),
          )
        ''}
      '');
    };
  };
}
