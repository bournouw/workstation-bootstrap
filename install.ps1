# Bootstrap Herdr (terminals + coding agents) and its config on Windows.
# Safe to re-run: anything it replaces is backed up first (see herdr/install.py).
#
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#
# The rest of this repo (iTerm2, zsh, Neovim) is macOS-only: see install.sh.
$ErrorActionPreference = 'Stop'
$Repo = $PSScriptRoot

function Info($msg) { Write-Host "==> $msg" -ForegroundColor Blue }
function Warn($msg) { Write-Host "!! $msg" -ForegroundColor Yellow }

# Pick up PATH changes from installers that ran in this session.
function Update-SessionPath {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
              [Environment]::GetEnvironmentVariable('Path', 'User')
}

# 1. Tools Herdr Power Tools needs: Git for Windows (its sh.exe runs the mods' scripts),
#    Node (Agent Usage), ripgrep (Search, Go to File), GitHub CLI (Git panel marks),
#    Python (herdr/install.py).
$packages = @(
  @{ Cmd = 'git';  Id = 'Git.Git' },
  @{ Cmd = 'node'; Id = 'OpenJS.NodeJS.LTS' },
  @{ Cmd = 'rg';   Id = 'BurntSushi.ripgrep.MSVC' },
  @{ Cmd = 'gh';   Id = 'GitHub.cli' },
  @{ Cmd = 'py';   Id = 'Python.Python.3.12' }
)
foreach ($p in $packages) {
  if (Get-Command $p.Cmd -ErrorAction SilentlyContinue) {
    Info "already installed: $($p.Cmd)"
  } else {
    Info "Installing $($p.Id)"
    winget install --id $p.Id --exact --silent --accept-package-agreements --accept-source-agreements
  }
}
Update-SessionPath

# 2. Herdr app (it sets up herdr-core, hc, and updates itself afterwards)
if (Get-Command herdr-app -ErrorAction SilentlyContinue) {
  Info 'already installed: herdr-app'
} else {
  Info 'Installing Herdr'
  Invoke-RestMethod https://releases.herdr.dev/app/install.ps1 | Invoke-Expression
  Update-SessionPath
}

# 3. Herdr config: needs the Herdr home, which the app creates on its first start.
$herdrHome = if ($env:HERDR_APP_HOME) { $env:HERDR_APP_HOME } else { Join-Path $HOME '.config\herdr-app' }
if (-not (Test-Path (Join-Path $herdrHome 'layouts'))) {
  Warn "Herdr hasn't been started yet. Start it once from the Start menu, then re-run this script."
  exit 1
}
Info 'Installing Herdr config and Herdr Power Tools'
py -3 -I (Join-Path $Repo 'herdr\install.py')
if ($LASTEXITCODE -ne 0) { throw "herdr/install.py failed ($LASTEXITCODE)" }

Info 'Done. Next steps:'
Write-Host @'
  - In Herdr, press Ctrl+Shift+L (or Settings > Look) to pick a layout: herdr-powertools or brutal-metrics.
  - Sign in to GitHub for the Git panel's PR and CI marks: gh auth login
  - Claude usage in the sidebar fills in after your next Claude Code reply.
'@
