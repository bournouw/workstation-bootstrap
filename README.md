# workstation-bootstrap

My terminal setup for macOS: **iTerm2**, **Neovim (LazyVim)**, and **zsh (Oh My Zsh)**.

This repo holds the config files and setup steps. Third-party tools are installed from their own sources (Homebrew, installers) and are not bundled here.

## What's in here

| Path | What it is | Where it lives on the machine |
|---|---|---|
| `Brewfile` | Homebrew packages and apps | — |
| `install.sh` | Sets everything up and can be re-run | — |
| `nvim/` | LazyVim config (plugin versions pinned in `lazy-lock.json`) | `~/.config/nvim` (symlink) |
| `iterm2/com.googlecode.iterm2.plist` | iTerm2 settings: profiles, colors, font, hotkey window, gestures | iTerm2 loads it from this folder |
| `zsh/.zshrc`, `zsh/.zprofile` | Shell config | `~/.zshrc`, `~/.zprofile` (symlinks) |

## Quick start

```bash
# 1. Get the repo (clone it, or copy it over if it's not on a remote yet)
git clone <your-remote>/workstation-bootstrap.git ~/Documents/workstation-bootstrap
cd ~/Documents/workstation-bootstrap

# 2. Quit iTerm2 if it's open (run this from Terminal.app), then:
./install.sh

# 3. Open a new iTerm2 window, then:
nvim            # first launch installs the plugins
```

`install.sh` is safe to run more than once. If a file it would replace already exists (for example `~/.zshrc`), the script moves it to `<file>.bak.<timestamp>` first.

## What `install.sh` does

1. Installs **Homebrew** if it's missing.
2. Installs everything in the `Brewfile`: `brew bundle`.
3. Installs **Oh My Zsh** without overwriting `.zshrc`.
4. Downloads the **MesloLGS NF** font to `~/Library/Fonts` (from [romkatv/powerlevel10k-media](https://github.com/romkatv/powerlevel10k-media)).
5. Creates the symlinks for `~/.config/nvim`, `~/.zshrc`, and `~/.zprofile`.
6. Sets iTerm2 to **load its settings from `iterm2/`** in this repo.
7. Creates the `~/notes` vault folders (`daily/`, `templates/`, `attachments/`) that obsidian.nvim expects.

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

### Git identity
Git identity is not managed here. Set it on each machine:
```bash
git config --global user.name  "Your Name"
git config --global user.email "you@example.com"
```

### Machine-specific shell settings
For anything that applies to one machine only (work credentials, extra PATH entries), use `~/.zshrc.local`. The shared `.zshrc` loads it if the file exists, and it is never committed.

## Keeping the repo up to date

Because the configs are symlinked or loaded from the repo, changes you make on the machine happen directly in the repo. To save them:
```bash
cd ~/Documents/workstation-bootstrap
git status && git commit -am "Update config" && git push
```

## Optional: usage dashboard
To get a live view of your Claude Code token usage in an iTerm2 split pane:
```bash
uv tool install claude-monitor && claude-monitor --plan <pro|max5|max20>
```
