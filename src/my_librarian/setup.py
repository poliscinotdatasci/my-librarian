"""`lit setup`: create the library and connect it to this Mac: inbox watcher, AI apps, and the app window."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from . import config

SERVER = "my-librarian"
LABEL = "io.github.my-librarian.inbox"
AGENT = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
APP = Path.home() / "Applications" / "My Librarian.app"
APP_ID = "io.github.my-librarian.app"
DESKTOP_CONFIG = Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"
MAC = sys.platform == "darwin"


def _env() -> dict:
    """Passed on only when the settings folder is not the default one."""
    return {"MY_LIBRARIAN_HOME": str(config.HOME)} if os.environ.get("MY_LIBRARIAN_HOME") else {}


def system_language() -> str:
    if not MAC:
        return "en"
    out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True).stdout
    first = next((l.strip(' ",') for l in out.splitlines() if l.strip(' ",()')), "")
    return "zh" if first.startswith("zh") else "en"


def write_config(**settings) -> None:
    """Save the given settings; those already in the config and not given again stay as they are."""
    c = config.load()
    c.update({k: v for k, v in settings.items() if v})
    c.setdefault("language", system_language())
    c.setdefault("library_dir", str(config.ROOT))   # written out, so every process agrees on it
    config.HOME.mkdir(parents=True, exist_ok=True)
    config.CONFIG.write_text(json.dumps(c, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def create_folders() -> None:
    for d in (config.PAPERS, config.OCR_RAW, config.REPORTS, config.PDF_DIR, config.INBOX, config.TEXT_RAW):
        d.mkdir(parents=True, exist_ok=True)
    rules = config.ROOT / "AGENTS.md"      # for agents that work in the folder directly
    if not rules.exists():
        rules.write_text((Path(__file__).parent / "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8")
        (config.ROOT / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")


# ------------------------------------------------------------------ inbox watcher (launchd)

def agent_plist() -> dict:
    d = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "my_librarian.cli", "ingest"],
        "WatchPaths": [str(config.INBOX)],
        "RunAtLoad": True,          # PDFs that arrived while it was not watching
        "StartInterval": 86400,
        "ThrottleInterval": 10,
        "StandardOutPath": str(config.HOME / "ingest.out"),
        "StandardErrorPath": str(config.HOME / "ingest.err"),
    }
    return d | ({"EnvironmentVariables": _env()} if _env() else {})


def install_agent() -> None:
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    AGENT.write_bytes(plistlib.dumps(agent_plist()))
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
    r = subprocess.run(["launchctl", "bootstrap", domain, str(AGENT)], capture_output=True, text=True)
    if r.returncode:
        raise OSError(r.stderr.strip() or "launchctl failed")


def remove_agent() -> None:
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    AGENT.unlink(missing_ok=True)


# ------------------------------------------------------------------ app window

def install_app() -> None:
    if APP.exists():
        _check_own_app()
        shutil.rmtree(APP)
    (APP / "Contents/MacOS").mkdir(parents=True)
    (APP / "Contents/Resources").mkdir()
    shutil.copy(Path(__file__).parent / "ui/icon.icns", APP / "Contents/Resources/AppIcon.icns")
    (APP / "Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "My Librarian", "CFBundleDisplayName": "My Librarian", "CFBundleIdentifier": APP_ID,
        "CFBundleExecutable": "my-librarian", "CFBundleIconFile": "AppIcon", "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "0.1", "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True}))
    exe = APP / "Contents/MacOS/my-librarian"
    quote = lambda s: "'" + str(s).replace("'", "'\\''") + "'"
    env = "".join(f"export {k}={quote(v)}\n" for k, v in _env().items())
    exe.write_text(f"#!/bin/bash\n{env}exec {quote(sys.executable)} -m my_librarian.app >> {quote(config.HOME / 'app.log')} 2>&1\n")
    exe.chmod(0o755)


def _check_own_app() -> None:
    info = APP / "Contents/Info.plist"
    if not info.exists() or plistlib.loads(info.read_bytes()).get("CFBundleIdentifier") != APP_ID:
        raise OSError(f"{APP} belongs to something else; left alone")


# ------------------------------------------------------------------ AI apps

def mcp_entry() -> dict:
    return {"command": sys.executable, "args": ["-m", "my_librarian.mcp_server"]} | ({"env": _env()} if _env() else {})


def _edit_desktop_config(entry: dict | None) -> str:
    """Add (or, with None, remove) our server in Claude Desktop's config. The previous file is kept as .bak."""
    if not DESKTOP_CONFIG.parent.is_dir():
        return "not installed"
    c = json.loads(DESKTOP_CONFIG.read_text(encoding="utf-8") or "{}") if DESKTOP_CONFIG.exists() else {}
    servers = c.setdefault("mcpServers", {})
    current = servers.get(SERVER)
    if current and "my_librarian.mcp_server" not in current.get("args", []):
        return f"left alone: it already has another server named {SERVER!r}"
    if current == entry:
        return "already connected" if entry else "nothing to remove"
    if entry:
        servers[SERVER] = entry
    else:
        servers.pop(SERVER)
    if DESKTOP_CONFIG.exists():
        shutil.copy(DESKTOP_CONFIG, DESKTOP_CONFIG.with_suffix(".json.bak"))
    tmp = DESKTOP_CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(DESKTOP_CONFIG)
    return "connected (restart Claude Desktop)" if entry else "removed"


def _cli(*args: str) -> tuple[bool, str]:
    r = subprocess.run(args, capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else ""


def _connected(exe: str) -> bool:
    r = subprocess.run([exe, "mcp", "get", SERVER], capture_output=True, text=True)
    return r.returncode == 0 and "my_librarian.mcp_server" in r.stdout


def connect_clients() -> dict[str, str]:
    e = mcp_entry()
    out = {"Claude Desktop": _edit_desktop_config(e)}
    env = [f"{k}={v}" for k, v in _env().items()]
    for name, exe, add in (
            ("Claude Code", "claude", ["mcp", "add", "--scope", "user", SERVER, *(x for v in env for x in ("-e", v))]),
            ("Codex", "codex", ["mcp", "add", SERVER, *(x for v in env for x in ("--env", v))])):
        if not shutil.which(exe):
            out[name] = "not installed"
        elif _connected(exe):
            out[name] = "already connected"
        elif _cli(exe, "mcp", "get", SERVER)[0]:
            out[name] = f"left alone: it already has another server named {SERVER!r}"
        else:
            ok, msg = _cli(exe, *add, "--", e["command"], *e["args"])
            out[name] = "connected" if ok else f"could not connect: {msg}"
    return out


def mcp_json() -> str:
    """For any other MCP client."""
    return json.dumps({"mcpServers": {SERVER: mcp_entry()}}, indent=2)


# ------------------------------------------------------------------ commands

def _step(name: str, fn) -> None:
    try:
        fn()
        print(f"  ✓ {name}")
    except Exception as e:   # one step failing must not hide the rest
        print(f"  ✗ {name}: {e}")


def run(connect: bool = True, watch: bool = True, app: bool = True) -> None:
    create_folders()
    print(f"Library:    {config.ROOT}\nPDFs:       {config.PDF_DIR}\nInbox:      {config.INBOX}\nSettings:   {config.CONFIG}")
    if MAC and watch:
        _step("inbox watcher: PDFs dropped into the inbox are added by themselves", install_agent)
    if MAC and app:
        _step(f"app window: {APP}", install_app)
    if connect:
        for name, status in connect_clients().items():
            print(f"  {name}: {status}")
    print("\nNext: drop a PDF into the inbox folder, or bring in an existing collection with `lit import --help`.")


def uninstall() -> None:
    """Undo everything `run` connected. The library and the settings stay."""
    if MAC:
        _step("inbox watcher removed", remove_agent)
        if APP.exists():
            _step("app window removed", lambda: (_check_own_app(), shutil.rmtree(APP)))
        print(f"  Claude Desktop: {_edit_desktop_config(None)}")
    for name, exe in (("Claude Code", "claude"), ("Codex", "codex")):
        if shutil.which(exe) and _connected(exe):
            print(f"  {name}: {'removed' if _cli(exe, 'mcp', 'remove', SERVER)[0] else 'could not remove'}")
    print(f"Your library is untouched: {config.ROOT}\nTo remove the program itself: uv tool uninstall my-librarian")
