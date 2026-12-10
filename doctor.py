"""Cross-platform workstation health check for workstation-bootstrap.

    python3 doctor.py        (macOS)
    py -3 doctor.py          (Windows)
    python3 doctor.py --ci   (repo-only checks: syntax, JSON, shared-file drift)
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

REPO = Path(__file__).resolve().parent
HOME = Path.home()
HERDR_HOME = Path(os.environ.get("HERDR_APP_HOME") or "~/.config/herdr-app").expanduser()
WINDOWS = os.name == "nt"
MACOS = sys.platform == "darwin"

SHARED_MOD_FILES = [
    ("avatar.js", ["agent-metrics", "agents-metrics", "agent-flow"]),
    ("sprites.js", ["agent-metrics", "agents-metrics", "agent-flow"]),
    ("scope.js", ["agent-metrics", "agent-flow"]),
]

fails = 0
warns = 0


def ok(msg):
    print(f"[OK]   {msg}")


def warn(msg):
    global warns
    warns += 1
    print(f"[WARN] {msg}")


def fail(msg):
    global fails
    fails += 1
    print(f"[FAIL] {msg}")


def run_out(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except OSError as e:
        return 127, "", str(e)


def check_repo():
    # 1. Shared mod files must stay identical across mod folders
    mods = REPO / "herdr" / "mods"
    for filename, folders in SHARED_MOD_FILES:
        ref_path = mods / folders[0] / filename
        if not ref_path.is_file():
            fail(f"missing {ref_path.relative_to(REPO)}")
            continue
        ref = ref_path.read_bytes()
        drifted = [f for f in folders[1:] if not (mods / f / filename).is_file() or (mods / f / filename).read_bytes() != ref]
        if drifted:
            fail(f"drift in {filename}: {', '.join(drifted)} differs from {folders[0]}")
        else:
            ok(f"shared mod file in sync: {filename} ({', '.join(folders)})")

    # 2. All JSON files in herdr/ parse cleanly
    bad_json = []
    for p in sorted((REPO / "herdr").rglob("*.json")):
        try:
            json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception as e:
            bad_json.append(f"{p.relative_to(REPO)}: {e}")
    if bad_json:
        for line in bad_json:
            fail(f"invalid JSON: {line}")
    else:
        ok("all JSON files in herdr/ parse cleanly")

    # 3. Every sprite listed in sprites.js has its PNG frames present
    manifest_js = (mods / "agent-metrics" / "sprites.js").read_text(encoding="utf-8")
    entries = re.findall(r'name:\s*"([^"]+)",\s*frames:\s*(\d+)', manifest_js)
    missing_frames = []
    for name, count in entries:
        for i in range(int(count)):
            if not (mods / "agent-metrics" / "sprites" / "frames" / name / f"{i}.png").is_file():
                missing_frames.append(f"{name}/{i}.png")
    if not entries:
        fail("no sprites found in agent-metrics/sprites.js")
    elif missing_frames:
        fail(f"missing sprite frames: {', '.join(missing_frames[:5])}")
    else:
        ok(f"SotN sprites intact ({len(entries)} characters)")

    # 4. Skills under skills/ have valid SKILL.md frontmatter and valid JSON files
    skills_dir = REPO / "skills"
    if skills_dir.is_dir():
        skill_dirs = sorted(d for d in skills_dir.iterdir() if d.is_dir())
        bad_skills = []
        for d in skill_dirs:
            sm = d / "SKILL.md"
            if not sm.is_file():
                bad_skills.append(f"{d.name} (missing SKILL.md)")
                continue
            text = sm.read_text(encoding="utf-8")
            fm = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.S)
            if not fm or not re.search(r"^name:\s*\S+", fm.group(1), re.M) or not re.search(r"^description:\s*\S+", fm.group(1), re.M):
                bad_skills.append(f"{d.name} (invalid frontmatter)")
        if bad_skills:
            fail(f"invalid skills: {', '.join(bad_skills)}")
        elif skill_dirs:
            ok(f"skills valid ({', '.join(d.name for d in skill_dirs)})")

        bad_skill_json = []
        for p in sorted(skills_dir.rglob("*.json")):
            try:
                json.loads(p.read_text(encoding="utf-8-sig"))
            except Exception as e:
                bad_skill_json.append(f"{p.relative_to(REPO)}: {e}")
        if bad_skill_json:
            for line in bad_skill_json:
                fail(f"invalid JSON: {line}")
        else:
            ok("all JSON files in skills/ parse cleanly")


def check_machine():
    # Python version
    v = sys.version_info
    if (v.major, v.minor) >= (3, 11):
        ok(f"Python {v.major}.{v.minor}.{v.micro}")
    else:
        warn(f"Python {v.major}.{v.minor}.{v.micro} (< 3.11: tomllib missing for Codex config in collect.py)")

    # Node version (>= 22.5 for node:sqlite)
    if shutil.which("node"):
        code, out, _ = run_out(["node", "-v"])
        m = re.match(r"v?(\d+)\.(\d+)", out)
        if code == 0 and m and (int(m.group(1)), int(m.group(2))) >= (22, 5):
            ok(f"Node {out}")
        else:
            warn(f"Node {out or '?'} (< 22.5: agent-usage-agy needs node:sqlite)")
    else:
        fail("node not found on PATH")

    # Core CLI tools
    for tool in ("git", "rg", "gh", "uv"):
        if shutil.which(tool):
            ok(f"{tool} on PATH")
        else:
            fail(f"{tool} not found on PATH")

    # Optional CLI tools
    for tool in ("herdr-app", "tailscale", "agy", "claude", "nvim"):
        found = bool(shutil.which(tool))
        if not found and WINDOWS and tool == "tailscale":
            found = Path(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale-ipn.exe").is_file()
        if not found and MACOS and tool == "tailscale":
            found = Path("/Applications/Tailscale.app").is_dir()
        if not found and MACOS and tool == "herdr-app":
            found = Path("/Applications/Herdr.app").is_dir()
        if found:
            ok(f"{tool} installed")
        elif tool == "herdr-app" or (MACOS and tool == "nvim"):
            fail(f"{tool} not installed")
        else:
            warn(f"{tool} not installed (optional)")

    # gh auth status
    if shutil.which("gh"):
        code, _, _ = run_out(["gh", "auth", "status"])
        if code == 0:
            ok("gh authenticated")
        else:
            warn("gh not authenticated (run `gh auth login` for Git panel PR/CI marks)")

    # macOS dotfile symlinks
    if MACOS:
        for dst, src in [
            (HOME / ".zshrc", REPO / "zsh" / ".zshrc"),
            (HOME / ".zprofile", REPO / "zsh" / ".zprofile"),
            (HOME / ".config" / "nvim", REPO / "nvim"),
        ]:
            if dst.is_symlink() and dst.resolve() == src.resolve():
                ok(f"symlink {dst} -> {src}")
            else:
                warn(f"{dst} is not symlinked to {src}")

    # Herdr home & mods
    if (HERDR_HOME / "layouts").is_dir():
        ok(f"Herdr home present: {HERDR_HOME}")
        for layout in ("brutal-powertools.json", "herdr-powertools.json"):
            if (HERDR_HOME / "layouts" / layout).is_file():
                ok(f"layout installed: {layout}")
            else:
                fail(f"layout missing: {layout}")
        if shutil.which("herdr-app"):
            failed = []
            for d in sorted((REPO / "herdr" / "mods").iterdir()):
                if not d.is_dir():
                    continue
                target = HERDR_HOME / "mods" / d.name
                if not target.is_dir():
                    failed.append(f"{d.name} (not installed)")
                    continue
                code, _, _ = run_out(["herdr-app", "check", str(target)])
                if code != 0:
                    failed.append(d.name)
            if failed:
                fail(f"herdr-app check failed: {', '.join(failed)}")
            else:
                ok("all installed custom Herdr mods passed herdr-app check")
    else:
        fail(f"Herdr home not initialized at {HERDR_HOME}")

    # Claude statusline
    sl = HOME / ".claude" / "statusline" / "limits.mjs"
    if sl.is_file():
        ok(f"Claude statusline installed: {sl}")
    else:
        warn(f"Claude statusline missing: {sl}")

    # Agent skills links
    skills_dir = REPO / "skills"
    if skills_dir.is_dir():
        for d in sorted(p for p in skills_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()):
            for root in (HOME / ".claude" / "skills", HOME / ".agents" / "skills"):
                dst = root / d.name
                try:
                    linked = dst.exists() and dst.resolve() == d.resolve()
                except OSError:
                    linked = False
                if linked:
                    ok(f"skill linked: {dst} -> {d}")
                else:
                    warn(f"skill not linked: {dst} (re-run install script)")


def main():
    parser = argparse.ArgumentParser(description="Verify workstation-bootstrap repo and machine state.")
    parser.add_argument("--ci", action="store_true", help="run repo-only checks (no local machine checks)")
    args = parser.parse_args()

    check_repo()
    if not args.ci:
        check_machine()

    print(f"\nSummary: {fails} failed, {warns} warning(s)")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
