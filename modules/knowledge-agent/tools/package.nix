# knowledge-tools: extract-{article,video,pdf}, classify-capture, write-note,
# capture-{prepare,finish}. Offline tests run in checkPhase; the real-URL
# tests are `passthru.networkTests` (the build sandbox has no network).
{
  lib,
  python3Packages,
  writeShellApplication,
  yt-dlp,
  ffmpeg-headless,
  # KA_* defaults baked into the wrappers: Hermes strips most of the
  # environment from terminal children, so the wrapper is what delivers them.
  settings ? { },
}:
let
  pythonDeps = with python3Packages; [
    requests
    trafilatura
    readability-lxml
    lxml-html-clean
    pymupdf
    faster-whisper
    jsonschema
    pyyaml
    google-api-python-client
    google-auth
    google-auth-oauthlib
    google-auth-httplib2
  ];

  tools = python3Packages.buildPythonApplication {
    pname = "knowledge-tools";
    version = "0.1.0";
    pyproject = true;
    src = lib.fileset.toSource {
      root = ./.;
      fileset = lib.fileset.unions [
        ./pyproject.toml
        ./knowledge_tools
        ./tests
      ];
    };

    build-system = [ python3Packages.setuptools ];
    dependencies = pythonDeps;
    nativeCheckInputs = [ python3Packages.pytestCheckHook ];

    # One list entry per argv element. "--prefix PATH : <path>" as a single
    # string arrives as one argument and makeWrapper dies with "doesn't
    # understand the arg"; same for --set-default. The values are passed as
    # argv rather than through a shell, so they must not be shell-escaped.
    makeWrapperArgs = [
      "--prefix"
      "PATH"
      ":"
      (lib.makeBinPath [
        yt-dlp
        ffmpeg-headless
      ])
    ]
    ++ lib.concatLists (
      lib.mapAttrsToList (name: value: [
        "--set-default"
        name
        value
      ]) settings
    );

    passthru.networkTests = writeShellApplication {
      name = "knowledge-tools-network-tests";
      runtimeInputs = [
        (python3Packages.python.withPackages (_: pythonDeps ++ [ python3Packages.pytest ]))
        yt-dlp
        ffmpeg-headless
      ];
      text = ''
        cd ${tools.src}
        PYTHONPATH=${tools.src} exec python -m pytest -p no:cacheprovider -m network "$@" tests
      '';
    };

    meta.description = "Extraction and note-writing tools for the knowledge agent";
  };
in
tools
