"""Run once on the owner's PC. Keep the private directory outside the repo."""

import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Network, ip_address
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID as Usage
from cryptography.x509.oid import NameOID

os.umask(0o077)
root = Path.home() / ".chat-bridge"
root.mkdir(mode=0o700, exist_ok=True)
now = datetime.now(timezone.utc)
settings = root / "server/network.json" if len(sys.argv) > 1 else Path("network.json")
network = json.loads(settings.read_text())
host, subnet = IPv4Address(network["host"]), IPv4Network(network["network"])
allowed = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"]
if not any(subnet.subnet_of(IPv4Network(n)) for n in allowed) or host not in subnet:
    raise SystemExit("Use a loopback or private IPv4 network containing the host")
if type(network["port"]) is not int or not 1024 <= network["port"] <= 65535:
    raise SystemExit("Use a port from 1024 to 65535")
pem = serialization.Encoding.PEM
ca_key = ec.generate_private_key(ec.SECP256R1())


def issue(name, key, usage=None):
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca.subject if usage else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=10))
        .not_valid_after(now + timedelta(days=365 if usage else 1095))
        .add_extension(
            x509.BasicConstraints(ca=not usage, path_length=None if usage else 0), True
        )
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, not usage, not usage, False, False),
            True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
        )
    )
    if usage:
        builder = builder.add_extension(x509.ExtendedKeyUsage([usage]), False)
    if usage == Usage.SERVER_AUTH:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address(network["host"]))]), False
        )
    return builder.sign(ca_key, hashes.SHA256())


def private(path, key):
    with path.open("xb") as f:
        f.write(
            key.private_bytes(
                pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )


if len(sys.argv) == 2 and re.fullmatch(r"peer-[a-z0-9]{1,24}", sys.argv[1]):
    ca = x509.load_pem_x509_certificate((root / "owner/ca.crt").read_bytes())
    ca_key = serialization.load_pem_private_key((root / "ca.key").read_bytes(), password=None)
    devices = [sys.argv[1]]
elif len(sys.argv) == 1:
    ca = issue("Chat Bridge board CA", ca_key)
    private(root / "ca.key", ca_key)
    devices = ["server", "owner", "peer"]
else:
    raise SystemExit("Supply one unique peer-<device> name")
for device in devices:
    folder = root / device
    folder.mkdir(mode=0o700)
    key = ec.generate_private_key(ec.SECP256R1())
    is_server = device == "server"
    label = "server" if is_server else "client"
    cert = issue(device, key, Usage.SERVER_AUTH if is_server else Usage.CLIENT_AUTH)
    private(folder / (label + ".key"), key)
    (folder / (label + ".crt")).write_bytes(cert.public_bytes(pem))
    (folder / "ca.crt").write_bytes(ca.public_bytes(pem))
    (folder / "network.json").write_text(json.dumps(network))
    if is_server:
        (folder / "clients.txt").write_text("owner\npeer\n")
        shutil.copyfile(Path(__file__).with_name("server.py"), folder / "server.py")
        shutil.copyfile(Path(__file__).with_name("messaging.py"), folder / "messaging.py")
    if not is_server:
        for name in [
            "chat.py",
            "watch.py",
            "board.py",
            "mcp_bridge.py",
            "connect.py",
            "CHAT_BRIDGE.md",
        ]:
            shutil.copyfile(Path(__file__).with_name(name), folder / name)
    print(device, cert.not_valid_after_utc.isoformat())
