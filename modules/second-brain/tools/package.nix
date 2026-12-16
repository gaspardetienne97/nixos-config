# second-brain-tools: the only way the agent writes the vault. Offline tests
# run in checkPhase, so a failing test cannot deploy.
{
  lib,
  python3Packages,
  yt-dlp,
  deno, # yt-dlp solves YouTube's JS challenges with it (needed for audio formats)
  ffmpeg-headless,
  git,
  # SB_* defaults baked into the wrappers: Hermes strips most of the
  # environment from terminal children, so the wrapper delivers them.
  settings ? { },
  # The transcription engines (faster-whisper, onnx-asr) for sb-stt-serve;
  # only the server's build (stt.nix) sets it.
  withStt ? false,
}:
python3Packages.buildPythonApplication {
  pname = "second-brain-tools";
  version = "0.1.0";
  pyproject = true;
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./second_brain
      ./tests
    ];
  };

  build-system = [ python3Packages.setuptools ];
  dependencies =
    with python3Packages;
    [
      requests
      trafilatura
      readability-lxml
      lxml-html-clean
      pymupdf
      pyyaml
      youtube-transcript-api
      numpy # search index vectors
      caldav # Nextcloud tasks
      icalendar
      mcp # vault-mcp
      uvicorn
      pyjwt
      cryptography # RS256 tokens
    ]
    ++ lib.optionals withStt [
      faster-whisper
      onnx-asr
    ];
  pythonImportsCheck = [
    "second_brain.cli"
  ]
  ++ lib.optionals withStt [
    "faster_whisper"
    "onnx_asr"
  ];
  nativeCheckInputs = [
    python3Packages.pytestCheckHook
    git
  ];

  # One list element per argv element (makeWrapper rejects "--prefix PATH : x"
  # passed as a single string; learned in v1).
  makeWrapperArgs = [
    "--prefix"
    "PATH"
    ":"
    (lib.makeBinPath [
      yt-dlp
      deno
      ffmpeg-headless
      git
    ])
  ]
  ++ lib.concatLists (
    lib.mapAttrsToList (name: value: [
      "--set-default"
      name
      value
    ]) settings
  );

  meta.description = "Vault tools for the second-brain agent";
}
