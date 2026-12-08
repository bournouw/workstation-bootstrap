"""Put this repo's Herdr config into the Herdr home, then install Herdr Power Tools.

    python3 herdr/install.py          (macOS)
    py -3 herdr\\install.py            (Windows)

Run by install.sh and install.ps1 after Herdr itself is installed. Safe to re-run.

1. Copies settings.json, AGENTS.local.md, the layouts in herdr/layouts and the mods in
   herdr/mods into the Herdr home (~/.config/herdr-app). Anything it would replace that
   differs is moved to ~/.config/herdr-app-backups/<timestamp>/ first (outside the home,
   so Herdr never loads a backup as a mod).
2. Installs keys.<platform>.json as keys.json, when the repo has one for this platform.
3. Installs the Claude Code statusline script (herdr/claude/limits.mjs) into
   ~/.claude/statusline/. It writes Claude's weekly and five-hour limits where Power Tools'
   usage widget reads them. It's registered in ~/.claude/settings.json only when that file
   has no statusLine yet.
4. Clones (or fast-forwards) stefanoginella/herdr-powertools into
   ~/.local/share/herdr-powertools and installs it with its own scripts:
   - Windows: docs/install-windows.py (checks Git, Node and ripgrep, copies every mod but
     Spotify Mini, adds its Windows keys where yours are free, runs herdr-app check).
   - macOS: docs/sync-mods.py, then adds its keys.json where yours are free, then
     herdr-app check on each mod.
5. Fixes up the herdr-powertools layout, which the Power Tools sync replaces each time: its
   usage block shows agent-usage-agy (herdr/mods), a copy of Power Tools' agent-usage with
   Antigravity CLI (agy) added to the sidebar widget and the dashboard.
Herdr's own layouts and mods are never touched. Switch layouts with Ctrl/Cmd+Shift+L.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parent
HOME = Path(os.environ.get("HERDR_APP_HOME") or "~/.config/herdr-app").expanduser()
BACKUPS = HOME.parent / "herdr-app-backups" / time.strftime("%Y%m%d%H%M%S")
POWERTOOLS_URL = "https://github.com/stefanoginella/herdr-powertools.git"
POWERTOOLS = Path("~/.local/share/herdr-powertools").expanduser()
WINDOWS = os.name == "nt"
PLATFORM = "windows" if WINDOWS else "macos" if sys.platform == "darwin" else "linux"
# Files Herdr writes into every mod folder itself; never copied either way.
SKIP_NAMES = ("gpui-kit.d.ts", "herdr.d.ts", "jsconfig.json", "__pycache__", ".DS_Store")


def info(msg):
    print(f"==> {msg}", flush=True)


def warn(msg):
    print(f"!! {msg}", file=sys.stderr, flush=True)


def ignore(_folder, names):
    return [n for n in names if n in SKIP_NAMES or ".bak" in n]


def same_tree(a, b):
    """True when folder b holds exactly a's files (ignoring Herdr-written ones) with the same bytes."""
    def files(root):
        out = {}
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in ignore(folder, dirs)]
            for n in names:
                if n not in ignore(folder, [n]):
                    p = Path(folder, n)
                    out[p.relative_to(root).as_posix()] = p.read_bytes()
        return out
    return b.is_dir() and files(a) == files(b)


def with_retry(fn, attempts=5, delay=0.15):
    """Retry brief Windows file-lock PermissionErrors while Herdr is reading assets live."""
    for i in range(attempts):
        try:
            return fn()
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay)


def backup(dst):
    target = BACKUPS / dst.relative_to(HOME)
    target.parent.mkdir(parents=True, exist_ok=True)
    warn(f"backing up {dst} -> {target}")
    with_retry(lambda: shutil.move(str(dst), str(target)))


def put_file(src, dst):
    if dst.is_file() and dst.read_bytes() == src.read_bytes():
        info(f"up to date: {dst}")
        return
    if dst.exists():
        backup(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    stage = dst.with_name(f".install-{dst.name}")
    shutil.copy2(src, stage)
    with_retry(lambda: os.replace(stage, dst))  # Herdr reads files live: give it the whole file at once
    info(f"installed {dst}")


def put_mod(src, dst):
    if same_tree(src, dst):
        info(f"up to date: {dst}")
        return
    if dst.exists():
        backup(dst)
    # Build beside the home's mods, then move in, so Herdr sees the mod only once it's complete.
    stage = dst.parent / f".install-{dst.name}"
    shutil.rmtree(stage, ignore_errors=True)
    shutil.copytree(src, stage, ignore=ignore)
    with_retry(lambda: stage.rename(dst))
    info(f"installed {dst}")


MANAGED_FILE = HOME / ".bootstrap-managed.json"


def install_config():
    prev = {}
    if MANAGED_FILE.is_file():
        try:
            prev = json.loads(MANAGED_FILE.read_text(encoding="utf-8-sig") or "{}")
        except Exception:
            prev = {}

    for name in ("settings.json", "AGENTS.local.md"):
        if (REPO / name).is_file():
            put_file(REPO / name, HOME / name)
    keys = REPO / f"keys.{PLATFORM}.json"
    if keys.is_file():
        put_file(keys, HOME / "keys.json")
    else:
        info(f"no keys.{PLATFORM}.json in the repo: keeping Herdr's keys (run herdr/save.py to capture yours)")

    cur_layouts = sorted(f.name for f in (REPO / "layouts").glob("*") if f.is_file())
    for name in cur_layouts:
        put_file(REPO / "layouts" / name, HOME / "layouts" / name)
    for stale in sorted(set(prev.get("layouts", [])) - set(cur_layouts)):
        dst = HOME / "layouts" / stale
        if dst.exists():
            backup(dst)
            info(f"removed retired layout: {stale}")

    (HOME / "mods").mkdir(exist_ok=True)
    cur_mods = sorted(d.name for d in (REPO / "mods").iterdir() if d.is_dir())
    for name in cur_mods:
        put_mod(REPO / "mods" / name, HOME / "mods" / name)
    for stale in sorted(set(prev.get("mods", [])) - set(cur_mods)):
        dst = HOME / "mods" / stale
        if dst.exists():
            backup(dst)
            info(f"removed retired mod: {stale}")

    stage = MANAGED_FILE.with_name(".install-bootstrap-managed.json")
    stage.write_text(
        json.dumps({"layouts": cur_layouts, "mods": cur_mods}, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    with_retry(lambda: os.replace(stage, MANAGED_FILE))


def prune_backups(keep=10):
    """Keep the newest timestamped backup folders; leave manually named folders alone."""
    root = HOME.parent / "herdr-app-backups"
    if not root.is_dir():
        return
    stamped = sorted(d for d in root.iterdir() if d.is_dir() and len(d.name) == 14 and d.name.isdigit())
    for old in stamped[:-keep] if len(stamped) > keep else []:
        shutil.rmtree(old, ignore_errors=True)


def install_claude_statusline():
    src = REPO / "claude" / "limits.mjs"
    claude = Path("~/.claude").expanduser()
    dst = claude / "statusline" / "limits.mjs"
    if not (dst.is_file() and dst.read_bytes() == src.read_bytes()):
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        info(f"installed {dst}")
    settings = claude / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8-sig") or "{}") if settings.is_file() else {}
    if "statusLine" in data:
        existing = json.dumps(data["statusLine"]).replace("\\\\", "/").replace("~", str(Path.home()).replace("\\", "/"))
        needle = dst.as_posix()
        if WINDOWS:
            existing, needle = existing.lower(), needle.lower()
        if needle not in existing:
            warn(f"{settings} already has a statusLine: add the write from {dst} to it by hand")
        return
    data = {"statusLine": {"type": "command", "command": f'node "{dst.as_posix()}"'}, **data}
    stage = settings.with_name(".install-settings.json")
    stage.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    os.replace(stage, settings)
    info(f"registered the statusline in {settings}")


def git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True)


def fetch_powertools():
    if (POWERTOOLS / ".git").is_dir():
        info(f"updating {POWERTOOLS}")
        try:
            git("fetch", "--quiet", "--depth", "1", "origin", cwd=POWERTOOLS)
            git("reset", "--hard", "--quiet", "FETCH_HEAD", cwd=POWERTOOLS)
        except subprocess.CalledProcessError:
            warn(f"could not update {POWERTOOLS} (offline?); using existing checkout")
    else:
        info(f"cloning Herdr Power Tools into {POWERTOOLS}")
        POWERTOOLS.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "--quiet", "--depth", "1", POWERTOOLS_URL, str(POWERTOOLS))


def merge_keys(ours_path):
    """Add Power Tools' shortcuts to keys.json wherever the key is still free."""
    ours = json.loads(ours_path.read_text(encoding="utf-8-sig"))
    path = HOME / "keys.json"
    theirs = json.loads(path.read_text(encoding="utf-8-sig") or "{}") if path.is_file() else {}
    added = 0
    for section, bindings in ours.items():
        have = theirs.setdefault(section, {})
        for key, action in bindings.items():
            if key not in have:
                have[key] = action
                added += 1
            elif have[key] != action:
                warn(f"keys.json {section}: {key} stays {have[key]!r} (Power Tools wants {action!r})")
    if added:
        stage = path.with_name(".install-keys.json")
        stage.write_text(json.dumps(theirs, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        os.replace(stage, path)
    info(f"keys.json: {added} Power Tools shortcut(s) added")


def install_powertools():
    fetch_powertools()
    py = sys.executable
    if WINDOWS:
        # Its own installer: requirement checks, mods (without macOS-only Spotify Mini), keys, checks.
        subprocess.run([py, "-I", str(POWERTOOLS / "docs" / "install-windows.py"), "--no-switch",
                        "--home", str(HOME)], check=True)
        return
    subprocess.run([py, "-I", str(POWERTOOLS / "docs" / "sync-mods.py"), "--home", str(HOME)], check=True)
    merge_keys(POWERTOOLS / "keys.json")
    if not shutil.which("herdr-app"):
        warn("herdr-app is not on the PATH: skipping `herdr-app check` of the Power Tools mods")
        return
    failed = []
    for manifest in sorted(POWERTOOLS.glob("packages/*/mods/*/mod.json")):
        r = subprocess.run(["herdr-app", "check", str(HOME / "mods" / manifest.parent.name)],
                           capture_output=True, text=True)
        if r.returncode:
            failed.append(manifest.parent.name)
            warn(f"check failed: {manifest.parent.name}\n{r.stdout}{r.stderr}")
    if failed:
        sys.exit(f"{len(failed)} Power Tools mod(s) failed herdr-app check: {', '.join(failed)}")
    info("every Power Tools mod passed herdr-app check")


USAGE_MOD = "agent-usage-agy"


def fix_powertools_layout(home=None):
    """Point the usage block at agent-usage-agy. Idempotent."""
    home = home or HOME
    path = home / "layouts" / "herdr-powertools.json"
    if not path.is_file():
        return
    root = json.loads(path.read_text(encoding="utf-8-sig"))
    changed = []

    def walk(node):
        kids = node.get("children")
        if kids:
            # The old separate agy row, from before agent-usage-agy.
            node["children"] = kids = [c for c in kids if c.get("id") != "usage-agy"]
        if node.get("id") == "usage-side" and (home / "mods" / USAGE_MOD).is_dir():
            content = node.setdefault("content", {})
            if content.get("mod") != USAGE_MOD or node.get("size") != {"px": 80}:
                content["mod"] = USAGE_MOD
                node["size"] = {"px": 80}  # one more line: agy
                changed.append("usage block -> agent-usage-agy")
        for c in kids or []:
            walk(c)

    walk(root)
    if changed:
        stage = path.with_name(".install-herdr-powertools.json")
        stage.write_text(json.dumps(root, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        os.replace(stage, path)
        info("herdr-powertools layout: " + ", ".join(changed))


def fix_usage_keybinding(home=None):
    """Point any mod.open:agent-usage shortcut at agent-usage-agy (covers macOS without keys.macos.json)."""
    home = home or HOME
    path = home / "keys.json"
    if not path.is_file() or not (home / "mods" / USAGE_MOD).is_dir():
        return
    data = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
    changed = 0
    for bindings in data.values():
        if not isinstance(bindings, dict):
            continue
        for key, action in list(bindings.items()):
            if action == "mod.open:agent-usage":
                bindings[key] = f"mod.open:{USAGE_MOD}"
                changed += 1
    if changed:
        stage = path.with_name(".install-keys.json")
        stage.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        os.replace(stage, path)
        info(f"keys.json: {changed} shortcut(s) pointed at {USAGE_MOD}")


def check_own_mods():
    if not shutil.which("herdr-app"):
        warn("herdr-app is not on the PATH: skipping `herdr-app check` of custom mods")
        return
    failed = []
    for d in sorted((REPO / "mods").iterdir()):
        if not d.is_dir():
            continue
        r = subprocess.run(["herdr-app", "check", str(HOME / "mods" / d.name)],
                           capture_output=True, text=True)
        if r.returncode:
            failed.append(d.name)
            warn(f"check failed: {d.name}\n{r.stdout}{r.stderr}")
    if failed:
        sys.exit(f"{len(failed)} custom mod(s) failed herdr-app check: {', '.join(failed)}")
    info("every custom mod passed herdr-app check")


def main():
    parser = argparse.ArgumentParser(description="Install Herdr config and Herdr Power Tools.")
    parser.add_argument("--switch-layout", metavar="NAME",
                        help="switch Herdr to this layout after installing (e.g. brutal-powertools)")
    args = parser.parse_args()
    if not (HOME / "layouts").is_dir():
        sys.exit(f"No Herdr home at {HOME}. Start the Herdr app once, quit it, then run this again.")
    install_config()
    install_claude_statusline()
    install_powertools()
    fix_powertools_layout()
    fix_usage_keybinding()
    check_own_mods()
    prune_backups()
    if args.switch_layout and shutil.which("herdr-app"):
        subprocess.run(["herdr-app", "do", "layout.switch", "--name", args.switch_layout], check=False)
        info(f"switched layout to {args.switch_layout}")
    info("Herdr config installed. Pick a layout in Settings > Look, or press Ctrl/Cmd+Shift+L.")


if __name__ == "__main__":
    main()
