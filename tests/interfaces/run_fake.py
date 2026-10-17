"""Run an interface over the fake workspace in its own process: run_fake.py {mcp|cli|serve} ROOT [ARGS]."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fakes

import helix
from helix.workspace import ClientConfig, WorkspaceConfig

sys.modules["helix.workspace"] = type(sys)("helix.workspace")
sys.modules["helix.workspace"].Workspace = fakes.workspace
sys.modules["helix.workspace"].ClientConfig = ClientConfig
sys.modules["helix.workspace"].WorkspaceConfig = WorkspaceConfig
helix.workspace = sys.modules["helix.workspace"]

mode, root, *args = sys.argv[1:]
if mode == "mcp":
    from helix.mcp.server import run

    run(root)
elif mode == "serve":
    from helix.server.app import serve

    serve(root, int(args[0]))
else:
    from helix.cli.main import app

    app(["-C", root, *args], prog_name="helix")
