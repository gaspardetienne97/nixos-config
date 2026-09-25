# Temporary fixes to the pinned nixarr sync scripts. Keep its option schemas,
# generated configuration, credentials, service users and ordering unchanged.
{ nixarr, lib, ... }:
let
  patchModule =
    app: replacements:
    args@{
      config,
      lib,
      pkgs,
      ...
    }:
    import "${nixarr}/nixarr/${app}/settings-sync" (
      args
      // {
        pkgs = pkgs // {
          writers = pkgs.writers // {
            writePython3Bin =
              name: options: source:
              pkgs.writers.writePython3Bin name options (
                lib.foldl' (
                  text: replacement:
                  assert lib.assertMsg (lib.hasInfix replacement.from text)
                    "Review nixarr ${app} compatibility patch after updating its flake input";
                  lib.replaceStrings [ replacement.from ] [ replacement.to ] text
                ) source replacements
              );
          };
        };
      }
    );
in
{
  disabledModules = map (app: "${nixarr}/nixarr/${app}/settings-sync") [
    "bazarr"
    "prowlarr"
  ];
  imports = [
    (patchModule "bazarr" [
      {
        from = "import urllib.error";
        to = "import urllib.error\nimport urllib.parse";
      }
      {
        from = ''"Content-Type": "application/json",'';
        to = ''"Content-Type": "application/x-www-form-urlencoded",'';
      }
      {
        from = ''request_data = json.dumps(data).encode("utf-8") if data else None'';
        to = ''request_data = urllib.parse.urlencode({k: str(v).lower() if isinstance(v, bool) else v for k, v in data.items()}).encode("utf-8") if data else None'';
      }
      {
        from = ''"settings-sonarr-ip": sonarr_config.ip,'';
        to = ''
          "settings-general-use_sonarr": True,
                  "settings-sonarr-sync_only_monitored_series": sonarr_config.sync_only_monitored_series,
                  "settings-sonarr-sync_only_monitored_episodes": sonarr_config.sync_only_monitored_episodes,
                  "settings-sonarr-ip": sonarr_config.ip,'';
      }
      {
        from = ''"settings-radarr-ip": radarr_config.ip,'';
        to = ''
          "settings-general-use_radarr": True,
                  "settings-radarr-sync_only_monitored_movies": radarr_config.sync_only_monitored_movies,
                  "settings-radarr-ip": radarr_config.ip,'';
      }
    ])
    (patchModule "prowlarr" [
      {
        from = "        if insert_or_update == \"insert\":\n            indexer_api.create_indexer";
        to = "        if insert_or_update == \"update\" and indexer == indexers_by_name[user_cfg.name]:\n            continue\n        if insert_or_update == \"insert\":\n            indexer_api.create_indexer";
      }
    ])
  ];
}
