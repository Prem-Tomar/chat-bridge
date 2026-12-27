"""Owner tool to package a single issued client for private transfer."""

import os
import re
import shutil
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

os.umask(0o077)
root = Path.home() / ".chat-bridge"
project = Path(__file__).resolve().parent
device = sys.argv[1]
if not re.fullmatch(r"peer(?:-[a-z0-9]{1,24})?", device):
    raise SystemExit("Use peer or peer-<device>")
client = root / device
if not (client / "network.json").is_file():
    raise SystemExit("Run provision.py for this device first")
allowed = ["chat.py", "watch.py", "board.py", "connect.py", "mcp_bridge.py", "CHAT_BRIDGE.md"]
for name in allowed:
    shutil.copyfile(project / name, client / name)
target = root / f"Chat-Bridge-{device}.zip"
with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
    for name in [*allowed, "client.crt", "client.key", "ca.crt", "network.json"]:
        archive.write(client / name, name)
with ZipFile(target) as archive:
    assert archive.testzip() is None
    assert len(archive.namelist()) == 10
print("Private device kit:", target)
