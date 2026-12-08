# Oh My Zsh
export ZSH="$HOME/.oh-my-zsh"
ZSH_THEME="robbyrussell"
plugins=(git)
source $ZSH/oh-my-zsh.sh

# autojump (`j <dir>` to jump to frequently used directories)
if [ -f /opt/homebrew/etc/profile.d/autojump.sh ]; then
  . /opt/homebrew/etc/profile.d/autojump.sh
elif [ -f /usr/local/etc/profile.d/autojump.sh ]; then
  . /usr/local/etc/profile.d/autojump.sh
fi

# PATH
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) export PATH="$HOME/.local/bin:$PATH" ;;
esac
if [ -d "$HOME/.antigravity/antigravity/bin" ]; then
  case ":$PATH:" in
    *":$HOME/.antigravity/antigravity/bin:"*) ;;
    *) export PATH="$HOME/.antigravity/antigravity/bin:$PATH" ;;
  esac
fi

# Aliases
alias nv='nvim'

# Open the Obsidian vault in Neovim (subshell keeps your current directory)
notes() { (cd ~/notes && nvim "$@") }

# Machine-specific settings that shouldn't be committed
[ -f "$HOME/.zshrc.local" ] && source "$HOME/.zshrc.local"
