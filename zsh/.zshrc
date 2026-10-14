# Oh My Zsh
export ZSH="$HOME/.oh-my-zsh"
ZSH_THEME="robbyrussell"
plugins=(git)
source $ZSH/oh-my-zsh.sh

# autojump (`j <dir>` to jump to frequently used directories)
[ -f /opt/homebrew/etc/profile.d/autojump.sh ] && . /opt/homebrew/etc/profile.d/autojump.sh

# PATH
export PATH="$HOME/.local/bin:$PATH"
[ -d "$HOME/.antigravity/antigravity/bin" ] && export PATH="$HOME/.antigravity/antigravity/bin:$PATH"

# Aliases
alias nv='nvim'

# Open the Obsidian vault in Neovim (subshell keeps your current directory)
notes() { (cd ~/notes && nvim "$@") }

# Machine-specific settings that shouldn't be committed
[ -f "$HOME/.zshrc.local" ] && source "$HOME/.zshrc.local"
