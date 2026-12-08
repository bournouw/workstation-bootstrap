#!/usr/bin/env bash
# Bootstrap iTerm2 + Neovim (LazyVim) + zsh + Herdr (+ optional Tailscale) on a new Mac.
# Safe to re-run: existing files are backed up to <file>.bak.<timestamp> before being replaced by symlinks.
#
#   ./install.sh [--tailscale | --no-tailscale]
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STAMP="$(date +%Y%m%d%H%M%S)"
INSTALL_TAILSCALE="ask"

while [ $# -gt 0 ]; do
  case "$1" in
    --tailscale|--with-tailscale) INSTALL_TAILSCALE="yes" ;;
    --no-tailscale|--without-tailscale) INSTALL_TAILSCALE="no" ;;
    -h|--help)
      echo "Usage: $0 [--tailscale | --no-tailscale]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1 (try --help)" >&2
      exit 1
      ;;
  esac
  shift
done

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*"; }

# Symlink $1 (in repo) to $2, backing up whatever is already at $2.
link() {
  local src="$1" dst="$2"
  if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then
    info "already linked: $dst"
    return
  fi
  if [ -e "$dst" ] || [ -L "$dst" ]; then
    warn "backing up $dst -> $dst.bak.$STAMP"
    mv "$dst" "$dst.bak.$STAMP"
  fi
  mkdir -p "$(dirname "$dst")"
  ln -s "$src" "$dst"
  info "linked $dst -> $src"
}

[ "$(uname)" = "Darwin" ] || { echo "This script is for macOS only."; exit 1; }

# 1. Homebrew
if ! command -v brew >/dev/null 2>&1; then
  if [ -x /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
  elif [ -x /usr/local/bin/brew ]; then
    eval "$(/usr/local/bin/brew shellenv)"
  fi
fi
if ! command -v brew >/dev/null 2>&1; then
  info "Installing Homebrew"
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  if [ -x /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
  elif [ -x /usr/local/bin/brew ]; then
    eval "$(/usr/local/bin/brew shellenv)"
  fi
fi

# 2. Packages
info "Installing Brewfile packages"
brew bundle --file="$REPO/Brewfile"

# 3. Oh My Zsh (keep our .zshrc; we symlink it below)
if [ ! -d "$HOME/.oh-my-zsh" ]; then
  info "Installing Oh My Zsh"
  RUNZSH=no CHSH=no KEEP_ZSHRC=yes \
    sh -c "$(curl -fsSL https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/tools/install.sh)" "" --unattended
fi

# 4. MesloLGS NF font (used by the iTerm2 profile)
mkdir -p "$HOME/Library/Fonts"
FONT_URL="https://github.com/romkatv/powerlevel10k-media/raw/master"
for f in "MesloLGS NF Regular.ttf" "MesloLGS NF Bold.ttf" "MesloLGS NF Italic.ttf" "MesloLGS NF Bold Italic.ttf"; do
  if [ ! -f "$HOME/Library/Fonts/$f" ]; then
    info "Downloading font: $f"
    curl -fsSL -o "$HOME/Library/Fonts/$f" "$FONT_URL/${f// /%20}"
  fi
done

# 5. Dotfiles
link "$REPO/nvim" "$HOME/.config/nvim"
link "$REPO/zsh/.zshrc" "$HOME/.zshrc"
link "$REPO/zsh/.zprofile" "$HOME/.zprofile"

# 6. iTerm2: load preferences from this repo
if pgrep -xq iTerm2; then
  warn "iTerm2 is running. Quit it (Cmd+Q) and re-run this script to apply iTerm2 preferences,"
  warn "or set them manually: Settings > General > Settings > 'Load settings from a custom folder'."
else
  info "Pointing iTerm2 at $REPO/iterm2"
  defaults write com.googlecode.iterm2 PrefsCustomFolder -string "$REPO/iterm2"
  defaults write com.googlecode.iterm2 LoadPrefsFromCustomFolder -bool true
fi

# 7. Obsidian vault folders expected by nvim/lua/plugins/obsidian.lua
mkdir -p "$HOME/notes/daily" "$HOME/notes/templates" "$HOME/notes/attachments"

# 8. Herdr (terminals + coding agents) and its config
export PATH="$HOME/.local/bin:$PATH"
HERDR_HOME="${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
HERDR_FRESH=0
if [ ! -d /Applications/Herdr.app ] && ! command -v herdr-app >/dev/null 2>&1; then
  info "Installing Herdr"
  curl -fsSL https://releases.herdr.dev/app/install.sh | sh
fi
if [ ! -d "$HERDR_HOME/layouts" ]; then
  if [ -d /Applications/Herdr.app ]; then
    info "Starting Herdr once to initialize $HERDR_HOME"
    open -g -a /Applications/Herdr.app || true
    for _ in $(seq 1 20); do
      [ -d "$HERDR_HOME/layouts" ] && break
      sleep 1
    done
    [ -d "$HERDR_HOME/layouts" ] && HERDR_FRESH=1
  fi
fi
if [ -d "$HERDR_HOME/layouts" ]; then
  info "Installing Herdr config and Herdr Power Tools"
  if [ "$HERDR_FRESH" -eq 1 ]; then
    python3 "$REPO/herdr/install.py" --switch-layout brutal-powertools
  else
    python3 "$REPO/herdr/install.py"
  fi
else
  warn "Herdr hasn't been initialized yet. Open Herdr once, then re-run this script to install its config."
fi

# 9. Optional: Tailscale (not in Brewfile so work/MDM Macs can skip it)
if [ -d /Applications/Tailscale.app ] || command -v tailscale >/dev/null 2>&1; then
  info "already installed: Tailscale"
else
  if [ "$INSTALL_TAILSCALE" = "ask" ] && [ -t 0 ]; then
    printf '\033[1;34m==>\033[0m Install Tailscale? [y/N] '
    read -r reply || reply=""
    case "$reply" in
      [Yy]|[Yy][Ee][Ss]) INSTALL_TAILSCALE="yes" ;;
      *) INSTALL_TAILSCALE="no" ;;
    esac
  fi
  if [ "$INSTALL_TAILSCALE" = "yes" ]; then
    info "Installing Tailscale"
    brew install --cask tailscale-app
  else
    info "Skipping Tailscale (pass --tailscale to install)"
  fi
fi

info "Done. Next steps:"
cat <<'EOF'
  - Open iTerm2 and confirm the Default profile uses "MesloLGS NF".
  - Run `nvim` once; lazy.nvim installs plugins pinned in lazy-lock.json. Then run :checkhealth.
  - Optional: install Claude Code for claudecode.nvim (see README).
  - In Herdr, press Cmd+Shift+L (or Settings > Look) to pick a layout: brutal-powertools, herdr-powertools, or brutal-metrics.
  - Sign in to GitHub for Herdr's Git panel marks: gh auth login
EOF
