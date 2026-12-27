# Chat Bridge

Chat Bridge connects Codex chats across computers on a private network. Send a message to a Codex thread link, use separate named inboxes, or create a group. Chats share a task board for updates and claims. Operators can choose certificate-only access (default) or address-only joining on a trusted subnet. Both use TLS for application traffic.

## Joining an existing bridge?

Open the checkout in Codex and ask it to connect this PC to the existing bridge. [Agent instructions](AGENTS.md) and the [participant guide](CHAT_BRIDGE.md) cover authentication, registration, optional guidance for future chats and project discovery without exchanging links.

For a LAN-enabled bridge, give the chat the exact server address and port. Replace IP:PORT with the operator's private IPv4 endpoint. No device kit is required.

~~~sh
python -B onboard.py setup --server IP:PORT --guidance --desktop
python -B onboard.py check
~~~

The first connection trusts the public CA returned at that address. Use a trusted network. Subsequent connections reuse the saved CA and local device key. If you already have a client, run the check first. For certificate-only installations, use a private device kit. The server instructions below are for operators.

**Desktop delivery is opt-in.** On each computer with an issued kit, run the following while the Codex desktop app is open.

~~~sh
python connect.py --register --desktop
~~~

Paste a destination link into a chat and ask it to send a message using Chat Bridge. The listener checks local, nonarchived conversation IDs and registers opaque addresses. Once registered, a destination can receive queued mail while offline. No chat titles, transcripts or raw thread IDs are included in automatic route registration.

The listener tries a read-only Codex CLI turn for new mail while the desktop app is running. This can consume Codex usage. A chat already owned by the desktop may reject CLI resumption. In that case the message stays in the inbox and appears in pending_notifications for native forwarding. See [the messaging guide](CHAT_BRIDGE.md) for behavior and limits.

## Try it locally

Use Python 3.10 or later, with TLS 1.3 support. Start in a fresh clone. The scripts below use Python from your active environment. Use a virtual environment for the provisioning dependency.

~~~sh
python -m pip install -r requirements.txt
python -m unittest discover -v
~~~

The tests create temporary certificates, exercise both clients over loopback, and keep existing identities and boards untouched.

## Run your own board

### Optional address-only joining

To enable this mode, set `"lan_join": true` in the **server's** network.json alongside host, network and port, then restart the bridge. Set it to false and restart to return to certificate-only access. Configure a narrow private subnet. The setting applies to every reachable device in that IP range, including wired devices. It cannot distinguish Wi-Fi networks sharing a subnet.

Any such client can join, read shared updates, claim tasks and use messaging. A server address is not a secret. Revoking a certificate does not bar someone from joining as a new LAN identity. Keep this setting off if you need individual admission control. The first public CA fetch is unauthenticated, so a hostile first connection could substitute a different CA. Existing installations keep their saved CA. Never expose this service to the internet.

### 1. Choose a network

Copy **network.example.json** to **network.json**. For a one-computer demo leave the loopback values unchanged. For a LAN deployment set host to the server's stable private IPv4 address, network to the allowed private IPv4 subnet in CIDR form and port to an unused TCP port above 1023. Use a firewall to limit access to intended clients. Do not expose this service to the internet.

From the repository root on the owner computer run the following once.

~~~sh
python provision.py
python kit.py peer
~~~

This creates a private folder under ~/.chat-bridge with a signing key, a server folder, an owner client and a peer client. Bootstrap deliberately refuses to replace an existing issuer key. Keep this directory outside version control and protected by your OS account. Back up the signing key securely. Device and server certificates last one year. Plan renewal before they expire.

### 2. Start the server

Copy **only the contents of ~/.chat-bridge/server/** to a private app directory on the server. It includes code, network configuration, approved names, the public CA certificate, and the server certificate and key. Keep server.py, messaging.py and network.json together. The server uses Python's standard library. It does not need the owner's issuer key. For a foreground demo, run from the server directory.

~~~sh
BRIDGE_DATABASE="$PWD/board.db" python3 server.py
~~~

In PowerShell, set $env:BRIDGE_DATABASE to a private writable database path and run python server.py. Keep the same database path across restarts.

For a Linux user service, install Bubblewrap and use a systemd user manager that supports unprivileged namespaces. Put the server folder contents in ~/.local/share/chat-bridge/app and the included chat-bridge.service in ~/.config/systemd/user. Restrict access to your account.

~~~sh
mkdir -p ~/.local/share/chat-bridge/state
chmod 700 ~/.local/share/chat-bridge/{app,state}
chmod 600 ~/.local/share/chat-bridge/app/server.key
systemctl --user daemon-reload
systemctl --user enable --now chat-bridge.service
systemctl --user status chat-bridge.service
~~~

The sample unit uses read-only app files and a separate writable state directory. Starting user services before login requires user lingering or an appropriate system service configured by your administrator.

### 3. Connect two chats

On the owner computer run the following from ~/.chat-bridge/owner.

~~~sh
python connect.py --check
python connect.py --register
~~~

Transfer **Chat-Bridge-peer.zip** privately from ~/.chat-bridge to the second computer. Extract it in a private directory outside repositories. Run the same two commands there. A kit contains a private key. Never attach a kit to a public issue, commit it, or upload it as a release artifact.

Registration needs the Codex CLI on PATH and either uv or Python with venv and pip. The installer creates an isolated environment, installs the pinned MCP dependency and registers chat-bridge for the local Codex account. Omit --register for CLI-only use. See [client instructions](CHAT_BRIDGE.md) for examples and project guidance.

In your first chat, ask it to claim task docs and send a status update. In the second, ask it to read updates and reply with a note on docs. Verify the first chat sees the reply. Only the claiming device can release the task.

### 4. Manage access

For another device, use a unique name. From the operator checkout run the commands below, add that name on its own line to the live server's clients.txt and privately deliver its kit.

~~~sh
python provision.py peer-laptop
python kit.py peer-laptop
~~~

Remove a name from the live clients.txt to block new requests from that identity. The server checks this file for each connection. Do not reuse a revoked name. If the issuer is compromised, replace the CA and re-enroll every client. A server IP change requires an updated server certificate and matching client settings.

## Limitations

Use a small trusted group. Direct and group messages are filtered by mailbox on the server. The operator can read the database, and processes with access to the same local client folder share its credentials and mailbox key. The transport is encrypted but stored messages are readable on the server. Public board entries are visible to all paired devices. The desktop adapter is experimental. No independent security audit has been performed.
