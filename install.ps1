# Bootstrap Herdr (terminals + coding agents), Tailscale, and Herdr config on Windows.
# Safe to re-run: anything it replaces is backed up first (see herdr/install.py).
#
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 [-SkipTailscale]
#
# The rest of this repo (iTerm2, zsh, Neovim) is macOS-only: see install.sh.
param(
  [switch]$SkipTailscale
)

$ErrorActionPreference = 'Stop'
$Repo = $PSScriptRoot

function Info($msg) { Write-Host "==> $msg" -ForegroundColor Blue }
function Warn($msg) { Write-Host "!! $msg" -ForegroundColor Yellow }

# Pick up PATH changes from installers that ran in this session.
function Update-SessionPath {
  $parts = @(
    [Environment]::GetEnvironmentVariable('Path', 'Machine'),
    [Environment]::GetEnvironmentVariable('Path', 'User')
  ) | Where-Object { $_ }
  $env:Path = $parts -join ';'
}

# 1. Tools Herdr Power Tools needs: Git for Windows (its sh.exe runs the mods' scripts),
#    Node (Agent Usage, 22.5+ for agy), ripgrep (Search, Go to File), GitHub CLI (Git panel marks),
#    Python (herdr/install.py, agent-metrics/collect.py), plus Tailscale (unless -SkipTailscale).
function Test-PackageInstalled($p) {
  if (Get-Command $p.Cmd -ErrorAction SilentlyContinue) { return $true }
  if ($p.Path -and (Test-Path $p.Path)) { return $true }
  return $false
}

$packages = @(
  @{ Cmd = 'git';  Id = 'Git.Git' },
  @{ Cmd = 'node'; Id = 'OpenJS.NodeJS.LTS' },
  @{ Cmd = 'rg';   Id = 'BurntSushi.ripgrep.MSVC' },
  @{ Cmd = 'gh';   Id = 'GitHub.cli' },
  @{ Cmd = 'py';   Id = 'Python.Python.3.12' }
)
if (-not $SkipTailscale) {
  $packages += @{ Cmd = 'tailscale'; Id = 'Tailscale.Tailscale'; Path = (Join-Path $env:ProgramFiles 'Tailscale\tailscale-ipn.exe') }
}
$missing = @($packages | Where-Object { -not (Test-PackageInstalled $_) })
if ($missing.Count -gt 0 -and -not (Get-Command winget -ErrorAction SilentlyContinue)) {
  throw "winget is required to install missing tools ($($missing.Cmd -join ', ')). Install App Installer from the Microsoft Store and re-run."
}
foreach ($p in $packages) {
  if (Test-PackageInstalled $p) {
    Info "already installed: $($p.Cmd)"
  } else {
    Info "Installing $($p.Id)"
    winget install --id $p.Id --exact --silent --accept-package-agreements --accept-source-agreements
    # -1978335189 (0x8A15002B) = already installed with no applicable update
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189) {
      throw "winget install $($p.Id) failed (exit code $LASTEXITCODE)"
    }
  }
}
Update-SessionPath

# agent-usage-agy uses node:sqlite (Node 22.5+); warn if an older Node was already installed.
if (Get-Command node -ErrorAction SilentlyContinue) {
  $nodeVer = (node -v 2>$null).Trim().TrimStart('v')
  if ($nodeVer -match '^(\d+)\.(\d+)' -and (([int]$Matches[1] -lt 22) -or ([int]$Matches[1] -eq 22 -and [int]$Matches[2] -lt 5))) {
    Warn "Node v$nodeVer is installed; agent-usage-agy needs Node 22.5+ (for node:sqlite). Upgrade Node for agy usage."
  }
}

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
  - In Herdr, press Ctrl+Shift+L (or Settings > Look) to pick a layout: brutal-powertools, herdr-powertools, or brutal-metrics.
  - Sign in to GitHub for the Git panel's PR and CI marks: gh auth login
  - Claude usage in the sidebar fills in after your next Claude Code reply.
'@
