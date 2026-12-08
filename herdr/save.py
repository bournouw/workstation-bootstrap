"""Copy this machine's Herdr config into the repo, ready to commit.

    python3 herdr/save.py          (macOS)
    py -3 herdr\\save.py            (Windows)

Herdr writes its files in place (and replaces some whole), so the repo holds copies rather than
symlinks: change things in Herdr, then run this and commit. It saves:

- settings.json and AGENTS.local.md
- keys.json as keys.<platform>.json (Herdr's default keys differ between macOS and Windows)
- your own layouts and mods: everything in the Herdr home that isn't shipped with Herdr
  (installed.json lists those) and isn't Herdr Power Tools (install.py installs it from
  upstream)

It leaves out what Herdr writes itself: the .d.ts type files, jsconfig.json, state, caches,
and *.bak* backups. Mods and layouts you deleted from Herdr are removed from the repo too.
"""

import json
import os
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parent
HOME = Path(os.environ.get("HERDR_APP_HOME") or "~/.config/herdr-app").expanduser()
POWERTOOLS = Path("~/.local/share/herdr-powertools").expanduser()
PLATFORM = "windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux"
SKIP_NAMES = ("gpui-kit.d.ts", "herdr.d.ts", "jsconfig.json", "__pycache__", ".DS_Store")
# Power Tools' mods and layout, for when no checkout is around to list them.
POWERTOOLS_MODS = {
    "agent-usage", "back-and-forward", "editor-links", "file-editor", "file-explorer", "git-diff",
    "git-panel", "go-to-file", "hide-names", "pane-names", "side-names", "tabs-names", "toast-names",
    "mark-agents-unread", "powertools-settings", "project-search", "quick-actions",
    "spaces-sidebar", "spotify-mini",
}
POWERTOOLS_LAYOUTS = {"herdr-powertools"}
# Mods install.py installs from upstream instead (none at the moment).
UPSTREAM_MODS = set()


def ignore(_folder, names):
    return [n for n in names if n in SKIP_NAMES or ".bak" in n or n.startswith(".")]


def powertools_mods():
    found = {p.parent.name for p in POWERTOOLS.glob("packages/*/mods/*/mod.json")}
    return POWERTOOLS_MODS | found


def shipped():
    """Mod names and layout names that come with Herdr itself."""
    data = json.loads((HOME / "installed.json").read_text(encoding="utf-8"))
    mods = {k for k in data if not k.startswith("layout:")}
    layouts = {k.split(":", 1)[1] for k in data if k.startswith("layout:")}
    return mods, layouts


def copy_file(src, dst):
    if dst.is_file() and dst.read_bytes() == src.read_bytes():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    print(f"saved {dst.relative_to(REPO.parent)}")


def main():
    if not (HOME / "installed.json").is_file():
        sys.exit(f"No Herdr home at {HOME}")
    shipped_mods, shipped_layouts = shipped()

    for name in ("settings.json", "AGENTS.local.md"):
        if (HOME / name).is_file():
            copy_file(HOME / name, REPO / name)
    if (HOME / "keys.json").is_file():
        copy_file(HOME / "keys.json", REPO / f"keys.{PLATFORM}.json")

    skip_layouts = shipped_layouts | POWERTOOLS_LAYOUTS
    layouts = [f for f in (HOME / "layouts").iterdir()
               if f.is_file() and not f.name.startswith(".") and ".bak" not in f.name
               and ".reset-" not in f.name and not f.name.endswith(".error")
               and f.stem not in skip_layouts]
    (REPO / "layouts").mkdir(exist_ok=True)
    for f in layouts:
        copy_file(f, REPO / "layouts" / f.name)
    for f in (REPO / "layouts").iterdir():
        if f.name not in {x.name for x in layouts}:
            f.unlink()
            print(f"removed {f.relative_to(REPO.parent)}")

    skip_mods = shipped_mods | powertools_mods() | UPSTREAM_MODS
    mods = sorted(d for d in (HOME / "mods").iterdir()
                  if d.is_dir() and not d.name.startswith(".") and d.name not in skip_mods)
    (REPO / "mods").mkdir(exist_ok=True)
    for d in mods:
        dst = REPO / "mods" / d.name
        stage = REPO / "mods" / f".save-{d.name}"
        shutil.rmtree(stage, ignore_errors=True)
        shutil.copytree(d, stage, ignore=ignore)
        shutil.rmtree(dst, ignore_errors=True)
        stage.rename(dst)
    for d in (REPO / "mods").iterdir():
        if d.is_dir() and d.name not in {m.name for m in mods}:
            shutil.rmtree(d)
            print(f"removed {d.relative_to(REPO.parent)}")
    print(f"saved mods: {', '.join(m.name for m in mods) or 'none'}")
    print("Review with `git status` / `git diff`, then commit.")


if __name__ == "__main__":
    main()
