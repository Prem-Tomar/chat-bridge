# Optional Windows setup packager

Participants using the source checkout can use [onboard.py](../CHAT_BRIDGE.md) directly. They do not need to build this package.

This directory contains the Rust setup utility for operators who already distribute a trusted **native Chat Bridge Windows x64 executable**. Supply that executable separately. Its bytes are embedded at compile time. The public checkout contains neither the executable nor any bridge identity. The executable must support the native CLI commands for provisioning test identities, serving, board health, chat, desktop notifications and stdio MCP. Do not substitute the Python interpreter or an untrusted download.

1. Use a private operator workspace with Rust, PowerShell 7, Python 3.10+, the repository test dependencies and the Codex CLI. Set `CHAT_BRIDGE_CLIENT_EXE` to the absolute path of the trusted client build outside the repository.
2. Run the following in this directory.

~~~powershell
cargo build --release --locked
cargo clippy --locked --all-targets -- -D warnings
python -B test_setup.py -v
.\Package.ps1 -PublicCA "PATH_TO_PUBLIC_CA_CERTIFICATE"
~~~

3. Distribute the resulting setup ZIP privately. The setup ZIP includes the executable and the public CA fingerprint, without credentials or network settings. For LAN joining the embedded client must support `connect --server IP:PORT`. Run `.\bridge-setup.exe check --server IP:PORT` followed by `.\bridge-setup.exe install --server IP:PORT`. Use `named-only` instead of `install` to skip automatic desktop notifications. Certificate-only bridges require a separate assigned device ZIP. Never commit either archive or a generated fingerprint. See [START HERE.txt](START%20HERE.txt) for end-user instructions.

Setup checks the expected certificate authority, authenticates the device, preserves compatible MCP registrations and adds marked guidance for future chats. It reads only fixed data entries from an assigned kit. It does not execute code from the kit. The tests use disposable Codex profiles and a loopback server. They do not start desktop notifications.
