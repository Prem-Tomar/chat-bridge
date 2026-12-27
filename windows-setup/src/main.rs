//! One-time Windows bootstrap. Never run code from an onboarding archive.
use anyhow::{Context, Result, bail, ensure};
use rustls_pki_types::{CertificateDer, pem::PemObject};
use serde_json::{Value as V, json};
use sha2::{Digest, Sha256};
use std::{
    env,
    fs::{self, File},
    io::{Read, Write},
    path::{Path, PathBuf},
    process::{self, Command, Output},
};
use zip::ZipArchive;

const START: &str = "<!-- chat-bridge-coordination:start -->";
const END: &str = "<!-- chat-bridge-coordination:end -->";
const FILES: [&str; 4] = ["ca.crt", "client.crt", "client.key", "network.json"];
const PROGRAM: &[u8] = include_bytes!(env!(
    "CHAT_BRIDGE_CLIENT_EXE",
    "Set CHAT_BRIDGE_CLIENT_EXE to the absolute path of the trusted native client"
));
const GUIDE: &str = include_str!("../COORDINATION.md");
const RULES: &str = include_str!("../RULES.md");

fn path_var(name: &str) -> Result<PathBuf> {
    Ok(PathBuf::from(
        env::var_os(name).with_context(|| format!("Missing {name}"))?,
    ))
}
fn base() -> Result<PathBuf> {
    Ok(path_var("USERPROFILE")?.join(".chat-bridge"))
}
fn codex_home() -> Result<PathBuf> {
    Ok(env::var_os("CODEX_HOME")
        .map(PathBuf::from)
        .unwrap_or(path_var("USERPROFILE")?.join(".codex")))
}
fn output(o: Output) -> Result<String> {
    if !o.status.success() {
        bail!("{}", String::from_utf8_lossy(&o.stderr).trim());
    }
    Ok(String::from_utf8(o.stdout)?)
}
fn run(exe: &Path, dir: &Path, args: &[&str]) -> Result<String> {
    output(
        Command::new(exe)
            .arg("--dir")
            .arg(dir)
            .args(args)
            .output()?,
    )
}
fn call(exe: &Path, dir: &Path, args: &[&str]) -> Result<V> {
    Ok(serde_json::from_str(&run(exe, dir, args)?)?)
}
fn write_new(path: &Path, bytes: &[u8]) -> Result<()> {
    let mut file = File::create_new(path)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    Ok(())
}
fn ensure_file(path: &Path, data: &[u8]) -> Result<()> {
    if path.exists() {
        ensure!(
            fs::read(path)? == data,
            "Different file at {}. Existing version preserved.",
            path.display()
        );
    } else {
        write_new(path, data)?;
    }
    Ok(())
}
struct Scratch(PathBuf);
impl Scratch {
    fn new() -> Result<Self> {
        let p = env::temp_dir().join(format!(
            "bridge-setup-{}-{}",
            process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_nanos()
        ));
        fs::create_dir(&p)?;
        Ok(Self(p))
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        for name in FILES.into_iter().chain(["chat-bridge.exe"]) {
            let _ = fs::remove_file(self.0.join(name));
        }
        let _ = fs::remove_dir(&self.0);
    }
}
fn extract(path: &Path, temp: &Path) -> Result<()> {
    let mut zip =
        ZipArchive::new(File::open(path).context("Cannot open the assigned device ZIP")?)?;
    for name in FILES {
        let f=zip.by_name(name).with_context(||format!("Missing {name}. A source ZIP cannot pair a device. Use the private kit assigned to this PC."))?;
        ensure!(f.is_file() && f.size() <= 65536, "Invalid kit entry {name}");
        let mut bytes = vec![];
        f.take(65537).read_to_end(&mut bytes)?;
        ensure!(
            !bytes.is_empty() && bytes.len() <= 65536,
            "Invalid kit data"
        );
        write_new(&temp.join(name), &bytes)?;
    }
    Ok(())
}
fn trust(dir: &Path, pin: &str) -> Result<()> {
    let ca = CertificateDer::from_pem_file(dir.join("ca.crt"))
        .context("Missing or invalid CA certificate in client directory")?;
    ensure!(
        hex::encode(Sha256::digest(ca.as_ref())) == pin,
        "This identity belongs to a different certificate authority. A local bootstrap cannot join the intended server. Keep the existing identity and obtain this PC's assigned kit."
    );
    Ok(())
}
fn instructions() -> Result<(PathBuf, String)> {
    let home = codex_home()?;
    let over = home.join("AGENTS.override.md");
    let path = if over.exists() && !fs::read_to_string(&over)?.trim().is_empty() {
        over
    } else {
        home.join("AGENTS.md")
    };
    let mut old = if path.exists() {
        fs::read_to_string(&path)?
    } else {
        String::new()
    };
    let block = format!("{START}\n{}\n{END}", RULES.trim());
    if !old.contains(&block) {
        ensure!(
            !old.contains(START) && !old.contains(END),
            "Existing instructions block has local edits. Preserve it and review the difference."
        );
        if !old.is_empty() {
            old.push_str("\n\n");
        }
        old.push_str(&block);
        old.push('\n');
    }
    ensure!(
        old.len() < 32768,
        "Existing global instructions are large. Review the Codex instruction budget first."
    );
    Ok((path, old))
}
fn install_rules(path: &Path, new: &str) -> Result<()> {
    fs::create_dir_all(path.parent().context("invalid instructions path")?)?;
    if path.exists() {
        let old = fs::read_to_string(path)?;
        if old == new {
            return Ok(());
        }
        ensure!(
            new.starts_with(&old),
            "Instructions changed while setting up. Retry."
        );
        let backup = path.with_extension("md.before-chat-bridge");
        ensure_file(&backup, old.as_bytes())?;
        let mut f = File::options().append(true).open(path)?;
        f.write_all(&new.as_bytes()[old.len()..])?;
        f.sync_all()?;
    } else {
        write_new(path, new.as_bytes())?;
    }
    Ok(())
}
fn registration(dir: &Path, exe: &Path) -> Result<bool> {
    let out = Command::new("codex.exe")
        .args(["mcp", "list", "--json"])
        .output()
        .context("Put Codex CLI on PATH and retry")?;
    let entries: V = serde_json::from_str(&output(out)?)?;
    for e in entries.as_array().context("Unexpected Codex MCP list")? {
        if e["name"] != "chat-bridge" {
            continue;
        }
        let transport = &e["transport"];
        let args = transport["args"]
            .as_array()
            .context("Unknown existing registration. Left unchanged.")?;
        let same = |arg: &V, path: &Path| -> bool {
            let Some(s) = arg.as_str() else { return false };
            let p = Path::new(s);
            p == path || matches!((p.canonicalize(),path.canonicalize()),(Ok(a),Ok(b)) if a==b)
        };
        let legacy = args.iter().any(|a| same(a, &dir.join("mcp_bridge.py")));
        let native = args.len() == 3
            && args[0] == "--dir"
            && same(&args[1], dir)
            && args[2] == "mcp"
            && same(&transport["command"], exe);
        ensure!(
            e["enabled"] != false && (legacy || native),
            "Conflicting or disabled chat-bridge registration. No registration was replaced. Check codex mcp get chat-bridge."
        );
        return Ok(true);
    }
    Ok(false)
}
fn setup(kit: Option<PathBuf>, desktop: bool, check_only: bool) -> Result<()> {
    let folder = env::current_exe()?
        .parent()
        .context("No package folder")?
        .to_path_buf();
    let pin = fs::read_to_string(folder.join("trusted-ca.sha256"))
        .context("Extract the whole setup package first")?;
    let pin = pin.trim();
    ensure!(pin.len() == 64, "Invalid expected public CA fingerprint");
    let temp = Scratch::new()?;
    let root = base()?;
    let installed = ["client", "windows", "owner"]
        .into_iter()
        .map(|s| root.join(s))
        .filter(|p| p.join("client.crt").is_file())
        .collect::<Vec<_>>();
    ensure!(
        installed.len() <= 1,
        "Multiple existing client identities. Keep them intact and verify the active MCP registration."
    );
    let dir = installed.first().cloned().unwrap_or(root.join("client"));
    let src = if let Some(path) = kit {
        extract(&path, &temp.0)?;
        CertificateDer::from_pem_file(temp.0.join("client.crt"))
            .context("Invalid kit certificate")?;
        &temp.0
    } else {
        ensure!(
            !installed.is_empty(),
            "No paired client found. The repository contains code only. Drag this PC's assigned Chat-Bridge-peer ZIP onto Set up Chat Bridge.cmd. If you do not have a kit, ask the owner to issue one for this PC."
        );
        &dir
    };
    trust(src, pin)?;
    if src != &dir {
        for name in FILES {
            let path = dir.join(name);
            if path.exists() {
                ensure!(
                    fs::read(path)? == fs::read(src.join(name))?,
                    "Existing {name} differs. Stopped without replacing the installation."
                );
            }
        }
        ensure!(
            installed.is_empty() || dir == root.join("client"),
            "Keep operator credentials here. Use the peer kit on its intended PC."
        );
        ensure!(
            !root.join("ca.key").exists(),
            "An operator bootstrap exists. Do not mix it with a peer kit."
        );
    }
    let stage = temp.0.join("chat-bridge.exe");
    write_new(&stage, PROGRAM)?;
    let health = call(&stage,src,&["board","health"]).context(
        "Could not authenticate. Check Windows date/time, private LAN, certificate dates and the server's approved device names"
    )?;
    let device = health["device"].as_str().context("No device identity")?;
    ensure!(health["ok"] == true, "Health check failed");
    if src != &dir {
        ensure!(
            device == "peer" || device.starts_with("peer-"),
            "The selected kit is not a peer identity"
        );
    }
    println!("Authenticated as {device}");
    if check_only {
        println!("Connection check passed. No settings changed.");
        return Ok(());
    }
    let helpers = root.join("coordination");
    let exe = helpers.join("chat-bridge.exe");
    let already = registration(&dir, &exe)?;
    let (file, rules) = instructions()?;
    let me = env::current_exe()?;
    let local = helpers.join("bridge-setup.exe");
    if local.exists() {
        ensure!(
            fs::read(&local)? == fs::read(&me)?,
            "A different coordination helper is installed. Existing version preserved."
        );
    }
    fs::create_dir_all(&helpers)?;
    ensure_file(&exe, PROGRAM)?;
    ensure_file(&helpers.join("COORDINATION.md"), GUIDE.as_bytes())?;
    ensure_file(&helpers.join("trusted-ca.sha256"), pin.as_bytes())?;
    ensure_file(
        &helpers.join("client-path.txt"),
        dir.to_str().context("invalid client folder")?.as_bytes(),
    )?;
    ensure_file(&local, &fs::read(me)?)?;
    if src != &dir {
        fs::create_dir_all(&dir)?;
        for name in FILES {
            ensure_file(&dir.join(name), &fs::read(src.join(name))?)?;
        }
    }
    if !already {
        output(
            Command::new("codex.exe")
                .args(["mcp", "add", "chat-bridge", "--"])
                .arg(&exe)
                .arg("--dir")
                .arg(&dir)
                .arg("mcp")
                .output()?,
        )?;
    }
    ensure!(registration(&dir, &exe)?, "MCP registration unavailable");
    install_rules(&file, &rules)?;
    println!(
        "MCP verified. Coordination instructions installed in {}",
        file.display()
    );
    if desktop {
        let state = call(&exe,&dir,&["watch","enable"]).context(
            "Basic pairing succeeded. Open Codex Desktop and rerun setup for automatic notifications."
        )?;
        ensure!(state["enabled"] == true, "Desktop listener disabled");
        println!("Desktop delivery enabled. Allow 45 seconds for indexing.");
    }
    println!("Ready. Open a fresh Codex chat. No messages or board updates were sent.");
    Ok(())
}
fn peers(project: &str, join: bool) -> Result<()> {
    ensure!(
        (1..=7).contains(&project.len())
            && project
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit()),
        "Use a project code of 1-7 lowercase letters or digits"
    );
    let helper = base()?.join("coordination");
    let dir = PathBuf::from(fs::read_to_string(helper.join("client-path.txt"))?);
    let exe = helper.join("chat-bridge.exe");
    trust(&dir, &fs::read_to_string(helper.join("trusted-ca.sha256"))?)?;
    let data=call(&exe,&dir,&["chat","self","directory"]).context("Use a local Codex shell after desktop indexing. If this is a named-only client, use chat_directory with a named inbox.")?;
    let me = data["address"].as_str().context("Unknown local route")?;
    let (_, suffix) = me.split_once("/t-").context("Expected a desktop address")?;
    let prefix = format!("{project}-");
    if join {
        call(
            &exe,
            &dir,
            &["chat", &format!("{prefix}{suffix}"), "register"],
        )?;
    }
    let mut peers = vec![];
    for item in data["chats"].as_array().context("Bad chat directory")? {
        let Some((device, label)) = item["address"].as_str().and_then(|a| a.split_once('/')) else {
            continue;
        };
        let Some(id) = label.strip_prefix(&prefix) else {
            continue;
        };
        if id.len() != 40 || !id.bytes().all(|c| c.is_ascii_hexdigit()) {
            continue;
        }
        let target = format!("{device}/t-{id}");
        if target == me {
            continue;
        }
        if let Ok(peer) = call(&exe, &dir, &["chat", "self", "presence", &target])
            && peer["address"] == target
        {
            peers.push(peer);
        }
    }
    println!(
        "{}",
        json!({"local":me,"project":project,"joined":join,"peers":peers})
    );
    Ok(())
}
fn main() -> Result<()> {
    let mut args = env::args().skip(1);
    let action = args.next().unwrap_or_default();
    match action.as_str() {
        "install" | "named-only" | "check" => setup(
            args.next().map(PathBuf::from),
            action == "install",
            action == "check",
        ),
        "join" | "peers" => peers(
            &args.next().context("Missing project code")?,
            action == "join",
        ),
        _ => bail!(
            "Use check [device.zip], install [device.zip], named-only [device.zip], join PROJECT or peers PROJECT"
        ),
    }
}
