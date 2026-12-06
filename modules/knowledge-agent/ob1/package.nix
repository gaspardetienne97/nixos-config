# ob1-server: OB1 (Open Brain) on local Postgres + Ollama, with MCP tools,
# the capture REST API and the CalDAV task broker. Offline tests in checkPhase.
{
  lib,
  python3Packages,
}:
python3Packages.buildPythonApplication {
  pname = "ob1-server";
  version = "0.1.0";
  pyproject = true;
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./ob1_server
      ./tests
    ];
  };

  build-system = [ python3Packages.setuptools ];
  dependencies = with python3Packages; [
    anyio
    caldav
    httpx
    icalendar
    # mcp_1, not mcp: nixpkgs default went to 2.x on the 2026-11 bump, where
    # FastMCP was renamed to MCPServer and the tool/route APIs changed.
    # ob1_server/app.py is written against 1.x (FastMCP, the tool and
    # custom_route decorators, streamable_http_app). Switch to mcp_2 only
    # together with migrating app.py.
    mcp_1
    psycopg
    starlette
    uvicorn
  ];
  nativeCheckInputs = [ python3Packages.pytestCheckHook ];

  passthru.schema = ./schema.sql;

  meta.description = "OB1 (Open Brain) server for the knowledge agent";
}
