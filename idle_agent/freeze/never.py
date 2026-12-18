"""The never-freeze list, from three sources:

builtin   below; cannot be switched off
config    `freeze_never` in the configuration: patterns
app list  <data_dir>/freeze-never.json, written by the menu bar app (docs/contract.md); read only

A pattern is a shell-style glob, case-insensitive. Without a "/" it is compared with the app's name,
its bundle id and the name of each of its processes; with a "/" it is compared with the bundle path
and the executable paths."""
from __future__ import annotations

import dataclasses
import fnmatch
import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

APP_LIST_FILE = "freeze-never.json"

# display name -> patterns. Most system programs live outside the application folders and are never
# candidates anyway; they are listed so that the rule is written down in one place.
BUILTIN: dict[str, tuple[str, ...]] = {
    "mac-idle-llm-agent (agent, menu bar app, model server, harness)": (
        "IdleAgent", "io.github.mac-idle-llm-agent*", "idle-agent", "llama-server", "*/openhands/venv/*"),
    "macOS (WindowServer, loginwindow, Dock, Finder, Control Center, Spotlight, audio)": (
        "launchd", "WindowServer", "loginwindow", "Dock", "Finder", "SystemUIServer", "ControlCenter",
        "Control Center", "Spotlight", "coreaudiod", "NotificationCenter", "com.apple.dock*",
        "com.apple.finder", "com.apple.loginwindow", "com.apple.controlcenter", "com.apple.Spotlight"),
    "Screen saver": ("ScreenSaverEngine", "legacyScreenSaver*", "com.apple.ScreenSaver*"),
    "Docker, containers and virtual machines": (
        "Docker*", "com.docker.*", "qemu*", "vpnkit*", "OrbStack*", "dev.kdrag0n.MacVirt*", "colima*",
        "lima*", "Podman*", "Rancher Desktop*", "UTM", "com.utmapp.*", "Parallels*", "prl_*",
        "com.parallels.*", "VMware*", "com.vmware.*", "VirtualBox*", "VBox*", "Multipass*"),
    "Terminal emulators and shells": (
        "Terminal", "com.apple.Terminal", "iTerm*", "com.googlecode.iterm2", "Ghostty", "com.mitchellh.ghostty",
        "Warp*", "dev.warp.*", "WezTerm*", "wezterm*", "kitty", "net.kovidgoyal.kitty", "Alacritty",
        "org.alacritty", "Hyper", "Tabby", "Rio", "tmux*", "screen", "zsh", "-zsh", "bash", "-bash",
        "fish", "-fish", "sh", "login", "sshd*", "mosh*"),
    "Claude and Claude Code": (
        "Claude", "Claude Helper*", "claude", "claude *", "com.anthropic.*", "*/claude/*", "*/.claude/*",
        "*/Claude/*", "*/ClaudeCode.app/*", "*/claude.app/*"),
    "OpenCode": ("opencode*", "OpenCode*", "ai.opencode.*", "*/.opencode/*"),
    "Code editors that host terminals": (
        "Code", "Code - Insiders", "Code Helper*", "Visual Studio Code*", "com.microsoft.VSCode*",
        "VSCodium*", "com.vscodium*", "Cursor", "Cursor Helper*", "com.todesktop.230313mzl4w4u92",
        "Zed", "Zed Preview", "dev.zed.*", "Windsurf*", "com.exafunction.windsurf*", "Xcode",
        "com.apple.dt.Xcode", "IntelliJ IDEA*", "PyCharm*", "WebStorm*", "GoLand*", "CLion*",
        "RustRover*", "PhpStorm*", "DataGrip*", "Rider*", "Fleet", "com.jetbrains.*", "Android Studio*",
        "com.google.android.studio*", "Nova", "com.panic.Nova"),
    "Password managers": (
        "1Password*", "com.1password.*", "com.agilebits.*", "Bitwarden", "com.bitwarden.*", "KeePassXC",
        "org.keepassxc.*", "KeePassium*", "Keychain Access", "com.apple.keychainaccess", "Passwords",
        "com.apple.Passwords*", "Dashlane*", "LastPass*", "Enpass*", "Proton Pass*", "Strongbox*",
        "NordPass*", "Keeper Password Manager*", "Secrets*"),
    "Fan control and keep-awake tools": (
        "Macs Fan Control", "com.crystalidea.macsfancontrol", "TG Pro", "smcFanControl", "Amphetamine",
        "com.if.Amphetamine", "Caffeine", "KeepingYouAwake", "Lungo"),
    "VPN and remote access": (
        "ProtonVPN", "ch.protonvpn.*", "Mullvad VPN", "Tailscale", "io.tailscale.*", "WireGuard",
        "NordVPN", "ExpressVPN", "Tunnelblick", "Viscosity", "Cloudflare WARP", "TeamViewer*", "AnyDesk",
        "RustDesk", "Screen Sharing", "Jump Desktop*", "Parsec"),
}


@dataclasses.dataclass(frozen=True)
class Rule:
    source: str                 # "builtin" | "config" | "app list"
    label: str                  # what the user sees
    patterns: tuple = ()        # builtin and config
    bundle_id: str = ""         # app list entries: any of bundle id, bundle path, name is enough
    path: str = ""
    name: str = ""

    def match(self, names: set[str], paths: set[str], bundle_id: str = "", bundle: str = "") -> str:
        """What the rule matched (a name, a bundle id, a path), "" when it does not apply."""
        if self.source == "app list":
            # any field is enough: the bundle id may be unreadable, the app may have been moved
            if self.bundle_id and bundle_id and self.bundle_id.lower() == bundle_id.lower():
                return bundle_id
            if self.path:
                inside = self.path.rstrip("/").lower() + "/"
                hit = next((p for p in sorted({bundle + "/" if bundle else "", *paths})
                            if p and p.lower().startswith(inside)), "")
                if hit:
                    return hit
            return next((n for n in sorted(names) if n and self.name and n.lower() == self.name.lower()), "")
        for pattern in self.patterns:
            pool = paths if "/" in pattern else names
            wanted = pattern.lower()
            for x in sorted(pool):
                if x and fnmatch.fnmatchcase(x.lower(), wanted):
                    return x
        return ""

    def matches(self, names: set[str], paths: set[str], bundle_id: str = "", bundle: str = "") -> bool:
        return bool(self.match(names, paths, bundle_id, bundle))

    def __str__(self) -> str:
        return f"{self.source}: {self.label}"


def builtin_rules() -> list[Rule]:
    return [Rule("builtin", label, patterns) for label, patterns in BUILTIN.items()]


def config_rules(entries) -> list[Rule]:
    return [Rule("config", str(e), (str(e),)) for e in entries or [] if str(e).strip()]


def read_app_list(data_dir: Path) -> list[dict]:
    """Entries of the menu bar app's list. A missing file is an empty list; so is an invalid one,
    with a warning. The agent never writes this file."""
    f = Path(data_dir) / APP_LIST_FILE
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        log.warning("%s cannot be read, ignored: %s", f, e)
        return []
    apps = data.get("apps") if isinstance(data, dict) else None
    if not isinstance(apps, list):
        log.warning("%s is not {\"apps\": [...]}, ignored", f)
        return []
    out = []
    for a in apps:
        if not isinstance(a, dict):
            log.warning("%s: entry %r is not an object, skipped", f, a)
            continue
        entry = {k: (a.get(k) if isinstance(a.get(k), str) else "").strip() for k in ("name", "bundle_id", "path")}
        if not any(entry.values()):
            log.warning("%s: an entry without name, bundle_id and path, skipped", f)
            continue
        out.append(entry)
    return out


def app_list_rules(entries: list[dict]) -> list[Rule]:
    return [Rule("app list", e["name"] or e["bundle_id"] or e["path"], bundle_id=e["bundle_id"],
                 path=e["path"], name=e["name"]) for e in entries]


def all_rules(cfg) -> list[Rule]:
    """Built in first, then the configuration, then the menu bar app's list."""
    return (builtin_rules() + config_rules(getattr(cfg, "freeze_never", []))
            + app_list_rules(read_app_list(cfg.data_dir)))
