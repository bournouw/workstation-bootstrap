# workstation-bootstrap

My terminal setup for macOS: **iTerm2**, **Neovim (LazyVim)**, **zsh (Oh My Zsh)** and **Herdr**. Herdr also installs on Windows with `install.ps1`.

This repo holds the config files and setup steps. Third-party tools are installed from their own sources (Homebrew, installers) and are not bundled here.

## What's in here

| Path | What it is | Where it lives on the machine |
|---|---|---|
| `Brewfile` | Homebrew packages and apps | — |
| `install.sh` | Sets everything up and can be re-run | — |
| `nvim/` | LazyVim config (plugin versions pinned in `lazy-lock.json`) | `~/.config/nvim` (symlink) |
| `iterm2/com.googlecode.iterm2.plist` | iTerm2 settings: profiles, colors, font, hotkey window, gestures | iTerm2 loads it from this folder |
| `zsh/.zshrc`, `zsh/.zprofile` | Shell config | `~/.zshrc`, `~/.zprofile` (symlinks) |
| `install.ps1` | Windows: installs Herdr, its config, Tailscale (`-SkipTailscale`), and optional Neovim (`-WithNvim`); can be re-run | — |
| `doctor.py` | Cross-platform health check (tools, versions, symlinks, Herdr mods, repo drift) | — |
| `herdr/` | Herdr config: settings, keys per platform, my layouts and mods, `AGENTS.local.md` | `~/.config/herdr-app` (copies) |
| `herdr/claude/limits.mjs` | Claude Code statusline that feeds Herdr's usage widget | `~/.claude/statusline/` (copy) |
| `skills/` | Agent skills (e.g. `cloud-audit` for read-only AWS & Azure audits) | `~/.claude/skills/`, `~/.agents/skills/` (symlinks / junctions) |

## Quick start

```bash
# 1. Get the repo (clone it, or copy it over if it's not on a remote yet)
git clone <your-remote>/workstation-bootstrap.git ~/Documents/workstation-bootstrap
cd ~/Documents/workstation-bootstrap

# 2. Quit iTerm2 if it's open (run this from Terminal.app), then:
./install.sh            # starts Herdr automatically on a fresh machine; pass --tailscale to include Tailscale

# 3. Open a new iTerm2 window, then:
nvim                    # first launch installs the plugins

# 4. Optional: verify everything is healthy:
python3 doctor.py
```

On **Windows** (Herdr + Tailscale, plus optional Neovim with `-WithNvim`), from PowerShell:
```powershell
git clone <your-remote>/workstation-bootstrap.git $HOME\Documents\workstation-bootstrap
cd $HOME\Documents\workstation-bootstrap
powershell -ExecutionPolicy Bypass -File .\install.ps1
# Optional flags: -SkipTailscale, -WithNvim, -NoPull, -NoUpgrade
# Verify setup:
py -3 doctor.py
```

`install.sh` and `install.ps1` are safe to re-run at any time to update an already-bootstrapped machine: when the repo is clean they `git pull --ff-only` and re-exec themselves if a new version landed, install any newly added tools/layouts/mods, upgrade existing packages (unless `--no-upgrade` / `-NoUpgrade`), sync Neovim plugins to `lazy-lock.json`, retire any removed managed Herdr layouts/mods, prune old backups (keeping the latest 10), and run `doctor.py`. If a file they would replace already exists (for example `~/.zshrc`), it is moved to `<file>.bak.<timestamp>` first.

## What `install.sh` does

0. Pulls the latest `workstation-bootstrap` commits if the repo is clean (`--no-pull` to skip) and re-execs itself if updated.
1. Installs **Homebrew** if it's missing.
2. Runs `brew update` and `brew bundle` to install new additions and upgrade existing `Brewfile` packages (`--no-upgrade` to skip upgrades).
3. Installs **Oh My Zsh** without overwriting `.zshrc`.
4. Downloads the **MesloLGS NF** font to `~/Library/Fonts` (from [romkatv/powerlevel10k-media](https://github.com/romkatv/powerlevel10k-media)).
5. Creates the symlinks for `~/.config/nvim`, `~/.zshrc`, and `~/.zprofile`, and syncs Neovim plugins to `lazy-lock.json` on re-runs.
6. Sets iTerm2 to **load its settings from `iterm2/`** in this repo (skips quietly if already configured).
7. Creates the `~/notes` vault folders (`daily/`, `templates/`, `attachments/`) that obsidian.nvim expects.
8. Installs **Herdr** if it's missing (auto-starting it on first install), then runs `herdr/install.py` to install/update its config, custom mods, and Herdr Power Tools (see [Herdr](#herdr)).
9. Optionally installs **Tailscale** (`tailscale-app` cask) — prompts interactively (defaults to No), or pass `--tailscale` / `--no-tailscale`; upgrades it on re-runs if installed via Homebrew.
10. Runs `doctor.py` to verify the machine's setup.

## Manual steps

### Homebrew prerequisite
To install Homebrew you need the Xcode Command Line Tools. If prompted, run `xcode-select --install`.

### iTerm2
- If iTerm2 was running when you ran `install.sh`, the script skips the settings step. Either quit iTerm2 and re-run the script, or set it by hand: **Settings → General → Settings → "Load settings from a custom folder or URL"** and choose `<repo>/iterm2`.
- In the same pane, set **"Save changes" to "Automatically"** so that changes you make in iTerm2 are saved to the repo, where you can commit them.
- Included in the settings:
  - **Default** profile: MesloLGS NF 13 with Powerline glyphs, separate light and dark colors.
  - **Hotkey window** profile: a floating window that drops down and slightly transparent (bound to F13 / key code 105).
  - Three-finger swipes to switch tabs (left/right) and windows (up/down).
  - Middle-click to paste.
- The AI assistant settings are included, but the **API key is not**. It's stored in the macOS Keychain, so enter it again under Settings → General → AI.

### Neovim
- On first launch, lazy.nvim installs LazyVim and the plugins at the versions in `nvim/lazy-lock.json`. Mason then installs the language servers and tools (lua-language-server, bash-language-server, stylua, shellcheck, shfmt, tree-sitter).
- Afterwards, run `:checkhealth` to find anything missing.
- To match plugins exactly to the lockfile, run `:Lazy restore`. To update plugins, run `:Lazy update` and commit the updated `lazy-lock.json`.
- LazyVim extras are turned on in `nvim/lazyvim.json`: claudecode, yanky, dial, inc-rename, neo-tree, neoconf, test.core, util.dot, mini-hipatterns. To change them, run `:LazyExtras`.

### Claude Code (for claudecode.nvim)
The `ai.claudecode` extra needs the `claude` CLI:
```bash
curl -fsSL https://claude.ai/install.sh | bash
```

### Obsidian notes
`nvim/lua/plugins/obsidian.lua` expects a vault at `~/notes`. The script creates empty folders there. To bring over your existing notes, sync or copy the vault into `~/notes` (for example with Obsidian Sync, iCloud, or git). Daily notes use `templates/daily.md`.

Keymaps (`<leader>o…`): `on` new note · `oo` open note · `os` search · `od` today · `oy` yesterday · `ot` tags · `ob` backlinks · `ol` links · `oT` insert template · `op` paste image · `oO` open in Obsidian.

Shell: `notes` opens the vault in Neovim.

### Herdr
[Herdr](https://herdr.dev) is the desktop app for terminals and coding agents. Its installer also sets up herdr-core (`hc`), and the app updates itself after that. On macOS it needs Apple silicon.

- **Start Herdr once before the config step.** The Herdr home (`~/.config/herdr-app`) only exists after the first launch. If it's missing, the install scripts say so; open Herdr, then re-run the script.
- `herdr/install.py` copies the config in `herdr/` into the Herdr home. Anything it replaces that differs is moved to `~/.config/herdr-app-backups/<timestamp>/` first. Herdr's own layouts and mods are never touched.
- **Keys** are kept per platform (`keys.windows.json`, `keys.macos.json`) because Herdr's default shortcuts differ between the two. A platform without a saved file keeps Herdr's defaults plus the Power Tools shortcuts.
- **[Herdr Power Tools](https://github.com/stefanoginella/herdr-powertools)** (file editor, Git panel, project search, usage widget…) is installed from upstream, not copied into this repo. It's cloned into `~/.local/share/herdr-powertools` and updated on each run. Its shortcuts are only added where the key is still free. Spotify Mini is left out on Windows (it's macOS-only).
- **Antigravity (agy) usage** is in the same sidebar widget and dashboard as Claude and Codex. `herdr/mods/agent-usage-agy` is a copy of Power Tools' usage mod with agy added (tokens by day, project, model and session, plus weekly and 5-hour `%` limits from `agy usage --json`). Needs Node 22.5+. After the Power Tools sync, `install.py` points the `herdr-powertools` layout's usage block and `agent-usage` keybinding at it.
- My own mods (`agent-metrics`, `agent-flow`, `agents-metrics`, `files-metrics`, `tabs-metrics`, `agent-usage-agy`) and the `brutal-metrics` and `brutal-powertools` layouts live in `herdr/`. `brutal-powertools` is the everyday one: brutal-metrics' look and Metrics/Flow panels, plus the usage widget, and Power Tools' Git and Search panels. `herdr/AGENTS.local.md` holds notes on them for coding agents.
- **Claude usage** in the sidebar comes from `herdr/claude/limits.mjs`, a Claude Code statusline. The install puts it in `~/.claude/statusline/` and registers it, unless `~/.claude/settings.json` already has a statusline (then add its write to yours by hand). Limits show after Claude Code's next reply.
- **Castlevania: Symphony of the Night avatars & auras**: active agents animate with SotN sprites (`alucard`, `bat`, `bitterfly`, `dark-skull`, `death`, `fire-skull`, `ghost`, `nightmare`, `skeleton`), wrapped in a rising MP-refill blue aura while working and a crimson Dark Metamorphosis aura when completed or waiting for your input (idle agents freeze dimmed on frame 0). To add or swap sprites, drop transparent `.gif` files in `herdr/mods/agent-metrics/sprites/gifs/` and run `uv run --with pillow python herdr/mods/agent-metrics/sprites/build.py`.
- The Git panel's PR and CI marks need `gh auth login`.

### Git identity
Git identity is not managed here. Set it on each machine:
```bash
git config --global user.name  "Your Name"
git config --global user.email "you@example.com"
```

### Machine-specific shell settings
For anything that applies to one machine only (work credentials, extra PATH entries), use `~/.zshrc.local`. The shared `.zshrc` loads it if the file exists, and it is never committed.

## Keeping the repo up to date

Because the configs are symlinked or loaded from the repo, changes you make on the machine happen directly in the repo. Herdr is the exception: it rewrites its files in place, so its config is copied. After changing Herdr, copy its config back into the repo first:
```bash
python3 herdr/save.py      # Windows: py -3 herdr\save.py
```
It saves settings, `keys.json` (as `keys.<platform>.json`), `AGENTS.local.md`, and your own layouts and mods. It leaves out what Herdr ships, Power Tools, and files Herdr writes itself.

To save them:
```bash
cd ~/Documents/workstation-bootstrap
git status && git commit -am "Update config" && git push
```

## Optional: usage dashboard
To get a live view of your Claude Code token usage in an iTerm2 split pane:
```bash
uv tool install claude-monitor && claude-monitor --plan <pro|max5|max20>
```

## Neovim cheat sheet

### How to read this

Your setup is stock LazyVim plus 8 extras, obsidian.nvim and claudecode.nvim, plus two custom keymaps (Alt-Left / Alt-Right to switch windows). Leader is **Space**, so `Space f f` means press Space, then f, then f.

- Press **Space** and pause: which-key pops up and lists every next key.
- **Space s k** searches all keymaps by name, so you never need to memorise the rare ones.
- Keys are normal mode unless marked (V) for visual mode or (I) for insert mode.
- Installed extras: yanky, dial, inc-rename, neo-tree, neoconf, test.core, dot, mini-hipatterns, ai.claudecode.

### Finding things

The three you will use most are `Space Space` (files), `Space /` (text) and `Space e` (file tree). Root Dir means the project root (git repo); cwd means Neovim's current directory.

| Keys | Action |
| --- | --- |
| `Space Space` / `Space f f` | Find files (root dir) |
| `Space f F` | Find files (cwd) |
| `Space f g` | Find git-tracked files |
| `Space f r` / `Space f R` | Recent files (all / cwd) |
| `Space f c` | Find a Neovim config file |
| `Space f n` | New file |
| `Space f p` | Projects |
| `Space /` / `Space s g` | Grep text (root dir) |
| `Space s G` | Grep text (cwd) |
| `Space s w` (also V) | Grep word under cursor or selection |
| `Space s b` | Search lines in this buffer |
| `Space s B` | Grep open buffers |
| `Space s r` | Search and replace across files (grug-far) |
| `Space s R` | Resume last picker |
| `Space s h` / `Space s k` | Help pages / keymaps |
| `Space s C` / `Space :` | Commands / command history |
| `Space s m` / `Space s j` | Marks / jumps |
| `Space s "` | Registers |
| `Space s u` | Undo tree |
| `Space e` / `Space E` | File tree, neo-tree (root dir / cwd) |
| `Space g e` / `Space b e` | Tree of git changes / open buffers |
| `s` | Flash: type 2 letters to jump anywhere on screen |
| `S` | Flash treesitter: select a code block |

Inside any picker: type to filter, `Ctrl-j`/`Ctrl-k` to move, `Enter` to open, `Esc` to close.

### Windows, buffers and tabs

A buffer is an open file; a window is a split showing one. Use `Shift-h`/`Shift-l` to flip between open files and `Ctrl-h/j/k/l` to move between splits; Alt-Left/Alt-Right also work from inside a terminal or the Claude panel.

| Keys | Action |
| --- | --- |
| `Shift-h` / `Shift-l` | Previous / next buffer |
| `Space ,` / `Space f b` | Pick from open buffers |
| `Space b b` / `` Space `  `` | Switch to the last buffer |
| `Space b d` | Close buffer |
| `Space b o` | Close all other buffers |
| `Space b p` / `Space b P` | Pin buffer / close unpinned |
| `Space b l` / `Space b r` | Close buffers to the left / right |
| `[B` / `]B` | Move buffer left / right in the tab bar |
| `Space -` / `Space \|` | Split below / split right |
| `Ctrl-h/j/k/l` | Move to the left/lower/upper/right window |
| `Alt-Left` / `Alt-Right` (also in terminal) | Move to the left / right window, including out of a terminal or the Claude panel |
| `Ctrl-arrows` | Resize window |
| `Space w d` | Close window |
| `Space w m` | Zoom window (toggle) |
| `Ctrl-w Space` | Window mode: repeat window keys without the prefix |
| `Space Tab Tab` | New tab |
| `Space Tab ]` / `Space Tab [` | Next / previous tab |
| `Space Tab d` / `Space Tab o` | Close tab / close other tabs |
| `Space f t` / `Space f T` | Terminal (root dir / cwd) |
| `Space .` / `Space S` | Scratch buffer / pick a scratch buffer |
| `Ctrl-s` (any mode) | Save file |
| `Space q q` | Quit all |

### Code

These work in any file with a language server; `Space c m` (Mason) installs servers and formatters. Completion pops up as you type: `Ctrl-y` or `Enter` accepts, `Ctrl-n`/`Ctrl-p` moves, `Ctrl-Space` opens it by hand.

| Keys | Action |
| --- | --- |
| `gd` / `gr` | Go to definition / list references |
| `gI` / `gy` / `gD` | Go to implementation / type definition / declaration |
| `K` | Hover docs |
| `gai` / `gao` | Incoming / outgoing calls |
| `Space c a` / `Space c A` | Code action / source action |
| `Space c r` | Rename symbol, with live preview (inc-rename) |
| `Space c R` | Rename file |
| `Space c f` (also V) | Format file or selection |
| `Space c d` | Show diagnostics for this line |
| `]d` / `[d` | Next / previous diagnostic |
| `Space x x` / `Space x X` | All diagnostics / this buffer's, in Trouble |
| `Space s d` / `Space s D` | Diagnostics picker (all / buffer) |
| `Space s s` / `Space s S` | Symbols in file / workspace |
| `Space c s` | Symbols outline (Trouble) |
| `]t` / `[t` | Next / previous TODO comment |
| `Space s t` / `Space x t` | Find TODOs (picker / Trouble) |
| `]q` / `[q` | Next / previous quickfix or Trouble item |
| `Ctrl-Space` | Grow selection by syntax node (press again to grow) |
| `Space c m` / `Space c l` | Mason / LSP info |

### Git

`Space g g` opens `lazygit` (installed via `Brewfile`). The GitHub pickers use your logged-in `gh` CLI.

| Keys | Action |
| --- | --- |
| `Space g g` / `Space g G` | Lazygit (repo root / cwd) |
| `Space g s` | Git status |
| `Space g d` / `Space g D` | Diff hunks / diff against origin |
| `Space g l` / `Space g L` | Git log (repo / cwd) |
| `Space g f` | History of this file |
| `Space g b` | Blame this line (log) |
| `Space g S` | Stashes |
| `Space g B` (also V) | Open file or selection on GitHub |
| `Space g Y` (also V) | Copy GitHub link to file or selection |
| `Space g p` / `Space g P` | GitHub PRs (open / all) |
| `Space g i` / `Space g I` | GitHub issues (open / all) |
| `]h` / `[h` | Next / previous changed hunk |
| `Space g h s` / `Space g h r` (also V) | Stage / reset hunk |
| `Space g h S` / `Space g h R` | Stage / reset whole buffer |
| `Space g h u` | Undo stage hunk |
| `Space g h p` | Preview hunk inline |
| `Space g h b` / `Space g h B` | Blame line (full) / blame buffer |
| `Space g h d` | Diff this file |
| `Space u G` | Toggle git signs in the gutter |

### Editing helpers

Yanky keeps a history of everything you copy; dial makes `Ctrl-a`/`Ctrl-x` smart about dates, booleans and more. Brackets and quotes auto-close as you type (mini.pairs).

| Keys | Action |
| --- | --- |
| `Space p` | Open yank (copy) history |
| `[y` / `]y` | Right after a paste: cycle to older / newer yanks |
| `>p` / `<p` | Paste and indent right / left |
| `=p` | Paste and re-indent to fit |
| `Ctrl-a` / `Ctrl-x` (also V) | Increment / decrement: numbers, dates, true/false, and/or |
| `g Ctrl-a` (V) | Increment a column as a sequence: 1, 2, 3 |
| `gcc` | Comment / uncomment line |
| `gc` + motion (also V) | Comment a range, e.g. `gcip` for a paragraph |
| `gco` / `gcO` | Add a comment below / above |
| `Alt-j` / `Alt-k` (also V, I) | Move line or selection down / up |
| `]Space` / `[Space` | Add a blank line below / above |
| `s` + 2 letters | Flash jump |
| `R` (V) | Treesitter search |
| `Space s r` | Find and replace across the project |

Text objects from mini.ai work after `d`, `c`, `y` or `v`: `af`/`if` function, `ac`/`ic` class, `aa`/`ia` argument, `aq`/`iq` quotes, `ab`/`ib` brackets.

### Notes (Obsidian)

Your vault is `~/notes`; the `Space o` keys work from anywhere, even the dashboard. Inside a note, `Enter` is a smart action: it follows a link, opens a tag, or toggles a checkbox.

| Keys | Action |
| --- | --- |
| `Space o o` | Open a note by name |
| `Space o s` | Search text in all notes |
| `Space o n` | New note |
| `Space o d` / `Space o y` | Today's / yesterday's daily note |
| `Space o t` | Search tags |
| `Space o b` / `Space o l` | Backlinks / links in this note |
| `Space o T` | Insert a template |
| `Space o p` | Paste image from clipboard |
| `Space o O` | Open this note in the Obsidian app |
| `Enter` (in a note) | Follow link, or cycle checkbox `[ ]` → `[~]` → `[!]` → `[>]` → `[x]` |
| `]o` / `[o` | Next / previous link |
| `[[` (I) | Start a wikilink; suggestions appear as you type |

- Turn lines into checkboxes: select them with `V`, then `:s/^/- [ ] /`.
- Save under a name: `:w name.md`, or `:w daily/name.md` for a subfolder.

### Claude Code

`Space a c` opens Claude in a side panel that sees your open file and selection. Each panel is a fresh Claude Code session started in Neovim's current directory.

| Keys | Action |
| --- | --- |
| `Space a c` | Open / close the Claude panel |
| `Space a f` | Jump to the Claude panel |
| `Space a s` (V) | Send the selection to Claude |
| `Space a s` (in neo-tree) | Add the file under the cursor |
| `Space a b` | Add the current file |
| `Space a r` / `Space a C` | Resume a past session / continue the last one |
| `Space a a` / `Space a d` | Accept / reject Claude's proposed change |

### Tests, toggles and sessions

Tests run through neotest, but each language needs its adapter added first. Every `Space u` key toggles a setting on or off.

| Keys | Action |
| --- | --- |
| `Space t r` | Run nearest test |
| `Space t t` / `Space t T` | Run this file / all test files |
| `Space t l` | Run last test |
| `Space t s` / `Space t o` | Summary panel / show output |
| `Space t w` / `Space t S` | Watch file / stop |
| `Space u w` / `Space u s` | Wrap / spelling |
| `Space u l` / `Space u L` | Line numbers / relative numbers |
| `Space u f` / `Space u F` | Format on save (global / buffer) |
| `Space u d` / `Space u h` | Diagnostics / inlay hints |
| `Space u c` | Conceal (hides Markdown syntax) |
| `Space u z` / `Space u D` | Zen mode / dim inactive code |
| `Space u b` / `Space u C` | Light-dark background / pick colorscheme |
| `Space u n` / `Space n` | Dismiss / show notifications |
| `Space q s` / `Space q l` | Restore session for this dir / last session |
| `Space q S` / `Space q d` | Pick a session / don't save this one |
| `Space l` | Lazy plugin manager |
| `Space s p` | Search plugin specs |

### Commands and terminal shortcuts

These are typed after `:` in normal mode, or at the shell prompt.

| Command | Action |
| --- | --- |
| `:w name.md` | Save as a new file |
| `:sav name.md` | Save as, and keep editing the new file |
| `:%s/old/new/g` | Replace everywhere in the file |
| `:%s/^\ze./- [ ] /` | Checkbox on every non-blank line |
| `:e path` | Open a file |
| `:LazyExtras` | Turn LazyVim extras on or off |
| `:checkhealth` | Diagnose plugin problems |
| `notes` (shell) | Open Neovim in `~/notes` |
| `notes file.md` (shell) | Open a note directly |
| `k9s` / `k9s --readonly` (shell) | Kubernetes dashboard; `?` lists its keys |
| `AWS_PROFILE=se_devops k9s` (shell) | k9s against the platform-engineering cluster |
