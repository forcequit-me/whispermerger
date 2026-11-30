"""Every program the server and the CLI start is started without a console window.

A server with no visible console (started in the background by the CLI or the MCP server) that
starts a console program without CREATE_NO_WINDOW opens a black window on the desktop for it."""

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
STARTS = {"run", "Popen", "call", "check_call", "check_output"}


def _sources():
    return [BACKEND / "actions.py", *sorted((BACKEND / "app").rglob("*.py"))]


def test_every_process_start_passes_creationflags():
    missing = []
    for path in _sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            owner = node.func.value.id if isinstance(node.func.value, ast.Name) else None
            if (owner == "subprocess" and node.func.attr in STARTS
                    and not any(k.arg == "creationflags" for k in node.keywords)) \
                    or (owner == "os" and node.func.attr in {"system", "popen"}):
                missing.append(f"{path.relative_to(BACKEND)}:{node.lineno}")
    assert not missing, f"start these with creationflags=NO_WINDOW (app.NO_WINDOW): {missing}"


def test_background_server_gets_a_hidden_console_not_none():
    # DETACHED_PROCESS leaves the server with no console, so each console program it starts
    # (the venv's real interpreter, ffmpeg, ffprobe) would open a visible window of its own.
    tree = ast.parse((BACKEND / "actions.py").read_text(encoding="utf-8"))
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "CREATE_NO_WINDOW" in used and "DETACHED_PROCESS" not in used
