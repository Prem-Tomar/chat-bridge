"""Install one issued identity, optionally registering the local Codex adapter."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import board


def run(*cmd):
    subprocess.run([str(arg) for arg in cmd], check=True)


def register(dest):
    cli = shutil.which("codex") or shutil.which("codex.exe")
    if not cli:
        raise SystemExit("Codex CLI missing from PATH. The CLI-only client is ready.")
    servers = json.loads(subprocess.check_output([cli, "mcp", "list", "--json"]))
    script = str(dest / "mcp_bridge.py")
    installed = False
    for entry in servers:
        if entry["name"] == "chat-bridge":
            if script in entry.get("transport", {}).get("args", []):
                installed = True
                break
            raise SystemExit("Existing chat-bridge registration left unchanged.")
    venv = dest / ".venv"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    uv = shutil.which("uv")
    if uv:
        if not python.exists():
            run(uv, "venv", "--python", sys.executable, venv)
        run(uv, "pip", "install", "--python", python, "mcp==1.30.0", "psutil>=6,<8")
    else:
        if not python.exists():
            run(sys.executable, "-m", "venv", venv)
        run(python, "-m", "pip", "install", "mcp==1.30.0", "psutil>=6,<8")
    run(python, "-c", "from mcp.server.fastmcp import FastMCP")
    if not installed:
        run(cli, "mcp", "add", "chat-bridge", "--", python, script)
    return python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--check", action="store_true", help="Check connectivity only")
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Enable local wake-up for any addressed chat while Codex is open. Uses Codex turns.",
    )
    args = parser.parse_args()
    health = board.request("/health")
    print("Connected as", health["device"])
    if args.check:
        return
    os.umask(0o077)
    src = Path(__file__).resolve().parent
    root = Path.home() / ".chat-bridge"
    dest = root / "client"
    if (root / "owner" / "client.crt").exists() and src != root / "owner":
        raise SystemExit("Owner installation found. Use this kit on the other computer.")
    if src == root / "owner":
        dest = src
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ("client.crt", "ca.crt", "client.key"):
        if (dest / name).exists() and (dest / name).read_bytes() != (src / name).read_bytes():
            raise SystemExit("This computer already has a different identity.")
    for name in (
        "chat.py",
        "watch.py",
        "board.py",
        "mcp_bridge.py",
        "connect.py",
        "CHAT_BRIDGE.md",
        "network.json",
        "ca.crt",
        "client.crt",
        "client.key",
    ):
        if src != dest:
            shutil.copyfile(src / name, dest / name)
    (dest / "client.key").chmod(0o600)
    print("Installed in", dest)
    run(sys.executable, dest / "board.py", "health")
    if args.register or args.desktop:
        runtime = register(dest)
        if args.desktop:
            run(runtime, dest / "watch.py", "enable")


if __name__ == "__main__":
    main()
