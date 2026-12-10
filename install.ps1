# Bootstrap & update Herdr (terminals + coding agents), Tailscale, and Herdr config on Windows.
# Safe to re-run at any time: pulls the latest repo (if clean), installs new additions,
# upgrades existing tools/configs, and backs up anything replaced (see herdr/install.py).
#
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 [-SkipTailscale] [-WithNvim] [-NoPull] [-NoUpgrade]
#
# iTerm2 and zsh are macOS-only (see install.sh); pass -WithNvim to also set up Neovim on Windows.
param(
  [switch]$SkipTailscale,
  [switch]$WithNvim,
  [switch]$NoPull,
  [switch]$NoUpgrade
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

# 0. Self-update repo when clean so re-runs pick up new versions and additions automatically.
if (-not $NoPull -and $env:BOOTSTRAP_REEXEC -ne '1' -and (Test-Path (Join-Path $Repo '.git')) -and (Get-Command git -ErrorAction SilentlyContinue)) {
  $dirty = git -C $Repo status --porcelain 2>$null
  if ($dirty) {
    Info 'local changes in repo: skipping git pull'
  } else {
    $before = (git -C $Repo rev-parse HEAD 2>$null)
    Info 'Checking for workstation-bootstrap updates'
    git -C $Repo pull --ff-only --quiet 2>$null
    if ($LASTEXITCODE -ne 0) {
      Warn 'git pull failed (offline or diverged); continuing with local files'
    } else {
      $after = (git -C $Repo rev-parse HEAD 2>$null)
      if ($before -and $after -and $before -ne $after) {
        Info "Updated repo ($($before.Substring(0,7)) -> $($after.Substring(0,7))); re-running updated script"
        $env:BOOTSTRAP_REEXEC = '1'
        & $PSCommandPath @PSBoundParameters
        exit $LASTEXITCODE
      }
    }
  }
}

# 1. Tools Herdr Power Tools needs: Git for Windows (its sh.exe runs the mods' scripts),
#    Node (Agent Usage, 22.5+ for agy), ripgrep (Search, Go to File), GitHub CLI (Git panel marks),
#    Python (herdr/install.py, agent-metrics/collect.py), uv, plus Tailscale (unless -SkipTailscale).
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
  @{ Cmd = 'py';   Id = 'Python.Python.3.12' },
  @{ Cmd = 'uv';   Id = 'astral-sh.uv' }
)
if (-not $SkipTailscale) {
  $packages += @{ Cmd = 'tailscale'; Id = 'Tailscale.Tailscale'; Path = (Join-Path $env:ProgramFiles 'Tailscale\tailscale-ipn.exe') }
}
if ($WithNvim) {
  $packages += @(
    @{ Cmd = 'nvim';    Id = 'Neovim.Neovim' },
    @{ Cmd = 'fd';      Id = 'sharkdp.fd' },
    @{ Cmd = 'fzf';     Id = 'junegunn.fzf' },
    @{ Cmd = 'lazygit'; Id = 'JesseDuffield.lazygit' }
  )
}
$hasWinget = [bool](Get-Command winget -ErrorAction SilentlyContinue)
$missing = @($packages | Where-Object { -not (Test-PackageInstalled $_) })
if ($missing.Count -gt 0 -and -not $hasWinget) {
  throw "winget is required to install missing tools ($($missing.Cmd -join ', ')). Install App Installer from the Microsoft Store and re-run."
}
foreach ($p in $packages) {
  if (Test-PackageInstalled $p) {
    if ($NoUpgrade -or -not $hasWinget) {
      Info "already installed: $($p.Cmd)"
    } else {
      Info "Checking updates for $($p.Id)"
      winget upgrade --id $p.Id --exact --silent --accept-package-agreements --accept-source-agreements
      # 0 = upgraded, -1978335189 (0x8A15002B) = already up to date, -1978335212 (0x8A150014) = installed outside winget
      if ($LASTEXITCODE -eq 0) {
        Info "upgraded: $($p.Id)"
      } elseif ($LASTEXITCODE -eq -1978335189) {
        Info "up to date: $($p.Id)"
      } elseif ($LASTEXITCODE -eq -1978335212) {
        Info "already installed (not managed by winget): $($p.Cmd)"
      } else {
        Warn "winget upgrade $($p.Id) skipped (exit code $LASTEXITCODE; app may be in use)"
      }
    }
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
$herdrFresh = $false
if (-not (Test-Path (Join-Path $herdrHome 'layouts'))) {
  if (Get-Command herdr-app -ErrorAction SilentlyContinue) {
    Info "Starting Herdr once to initialize $herdrHome"
    Start-Process herdr-app
    for ($i = 0; $i -lt 20; $i++) {
      if (Test-Path (Join-Path $herdrHome 'layouts')) { $herdrFresh = $true; break }
      Start-Sleep -Seconds 1
    }
  }
}
if (-not (Test-Path (Join-Path $herdrHome 'layouts'))) {
  Warn "Herdr hasn't been initialized yet. Start it once from the Start menu, then re-run this script."
  exit 1
}
Info 'Installing Herdr config and Herdr Power Tools'
$installArgs = @('-3', '-I', (Join-Path $Repo 'herdr\install.py'))
if ($herdrFresh) { $installArgs += @('--switch-layout', 'brutal-powertools') }
& py @installArgs
if ($LASTEXITCODE -ne 0) { throw "herdr/install.py failed ($LASTEXITCODE)" }

# 3b. Agent skills (junction each skills/<name>/ into Claude Code and generic agent skill roots)
$skillsDir = Join-Path $Repo 'skills'
if (Test-Path $skillsDir) {
  foreach ($skill in (Get-ChildItem -Path $skillsDir -Directory)) {
    if (-not (Test-Path (Join-Path $skill.FullName 'SKILL.md'))) { continue }
    $src = [IO.Path]::GetFullPath($skill.FullName).TrimEnd('\')
    foreach ($root in @((Join-Path $HOME '.claude\skills'), (Join-Path $HOME '.agents\skills'))) {
      New-Item -ItemType Directory -Force -Path $root | Out-Null
      $dst = Join-Path $root $skill.Name
      $alreadyLinked = $false
      if (Test-Path $dst) {
        $item = Get-Item $dst -Force
        $targets = @($item.Target | Where-Object { $_ } | ForEach-Object { [IO.Path]::GetFullPath($_).TrimEnd('\') })
        if ($item.LinkType -and ($targets | Where-Object { $_ -ieq $src })) {
          $alreadyLinked = $true
          Info "already linked: $dst"
        } else {
          $stamp = Get-Date -Format 'yyyyMMddHHmmss'
          Warn "backing up $dst -> $dst.bak.$stamp"
          Move-Item $dst "$dst.bak.$stamp"
        }
      }
      if (-not $alreadyLinked) {
        New-Item -ItemType Junction -Path $dst -Target $src | Out-Null
        Info "linked $dst -> $src"
      }
    }
  }
}

# 4. Optional: Neovim (LazyVim) + Obsidian vault folders on Windows
if ($WithNvim) {
  $nvimSrc = [IO.Path]::GetFullPath((Join-Path $Repo 'nvim')).TrimEnd('\')
  $nvimDst = Join-Path $env:LOCALAPPDATA 'nvim'
  $alreadyLinked = $false
  if (Test-Path $nvimDst) {
    $item = Get-Item $nvimDst -Force
    $targets = @($item.Target | Where-Object { $_ } | ForEach-Object { [IO.Path]::GetFullPath($_).TrimEnd('\') })
    if ($item.LinkType -and ($targets | Where-Object { $_ -ieq $nvimSrc })) {
      $alreadyLinked = $true
      Info "already linked: $nvimDst"
    } else {
      $stamp = Get-Date -Format 'yyyyMMddHHmmss'
      Warn "backing up $nvimDst -> $nvimDst.bak.$stamp"
      Move-Item $nvimDst "$nvimDst.bak.$stamp"
    }
  }
  if (-not $alreadyLinked) {
    New-Item -ItemType Junction -Path $nvimDst -Target $nvimSrc | Out-Null
    Info "linked $nvimDst -> $nvimSrc"
  }
  foreach ($sub in @('daily', 'templates', 'attachments')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $HOME "notes\$sub") | Out-Null
  }
  if (-not $NoUpgrade -and (Get-Command nvim -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $env:LOCALAPPDATA 'nvim-data\lazy\lazy.nvim'))) {
    Info 'Syncing Neovim plugins to lazy-lock.json'
    & nvim --headless '+Lazy! restore' +qa
    if ($LASTEXITCODE -ne 0) { Warn 'nvim Lazy restore failed (offline?); run :Lazy restore inside nvim' }
  }
}

# 5. Health check
$doctor = Join-Path $Repo 'doctor.py'
if ((Test-Path $doctor) -and (Get-Command py -ErrorAction SilentlyContinue)) {
  Info 'Running workstation health check (doctor.py)'
  & py -3 $doctor
  if ($LASTEXITCODE -ne 0) { Warn 'doctor.py reported issues above' }
}

Info 'Done. Next steps:'
Write-Host @'
  - In Herdr, press Ctrl+Shift+L (or Settings > Look) to pick a layout: brutal-powertools, herdr-powertools, or brutal-metrics.
  - Sign in to GitHub for the Git panel's PR and CI marks: gh auth login
  - Claude usage in the sidebar fills in after your next Claude Code reply.
'@
