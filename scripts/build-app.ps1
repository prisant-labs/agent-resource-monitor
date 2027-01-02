<#
.SYNOPSIS
  Builds the setup file of the Windows app. It installs nothing and starts nothing of it.

.DESCRIPTION
  Three steps: the folder with the app's own Python (scripts/bundle.py), the app (cargo), and the setup file, which
  Tauri's command-line program makes with NSIS. The result goes into the folder of -Out.

  Needs Rust, Node, and Tauri's program in the version of shell/setup-tools/package-lock.json. Get that one with:
  npm ci --prefix shell/setup-tools

.PARAMETER Copy
  Which copy. "test" has other names for everything in Windows, and is for GitHub's PC.

.PARAMETER Out
  The folder for the setup file. It may exist.

.PARAMETER Tauri
  The file tauri.js of Tauri's command-line program.

.PARAMETER Python
  The python.exe that runs scripts/bundle.py.

.PARAMETER Parts
  A folder with the three packages that scripts/bundle.py needs, when they were downloaded already.

.PARAMETER Version
  A higher version for the setup file than that of the code. Only to test updates, and only for the test copy.

.PARAMETER Offline
  Download nothing, and stop when something is missing.

.EXAMPLE
  .\scripts\build-app.ps1 -Out _local\_exe -Offline
#>
[CmdletBinding()]
param([ValidateSet('installed', 'test')][string]$Copy = 'installed', [string]$Out = 'build\setup-file', [string]$Tauri, [string]$Python = 'python.exe',
  [string]$Parts, [string]$Version, [switch]$Offline)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$shell = Join-Path $root 'shell'
if (-not $Tauri) { $Tauri = Join-Path $shell 'setup-tools\node_modules\@tauri-apps\cli\tauri.js' }
if (-not (Test-Path -LiteralPath $Tauri)) { throw "Tauri's command-line program is missing: $Tauri. Run: npm ci --prefix shell/setup-tools" }
if ($Version -and $Copy -ne 'test') { throw '-Version is for the test copy only. The version of the app is in agent_resource_monitor/__init__.py.' }
$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)

# One line of a program. What came from its error output is an object, and an empty one shows the name of its type.
function Get-Words($Line) { if ($Line -is [Management.Automation.ErrorRecord]) { $Line.Exception.Message } else { "$Line" } }

# Windows PowerShell takes what a program writes to its error output for an error, so only the exit code counts here.
function Invoke-Step([string]$What, [scriptblock]$Do) {
  Write-Host "== $What"
  $before, $ErrorActionPreference = $ErrorActionPreference, 'Continue'
  try { & $Do 2>&1 | ForEach-Object { Get-Words $_ } } finally { $ErrorActionPreference = $before }
  if ($LASTEXITCODE -ne 0) { throw "$What failed with code $LASTEXITCODE." }
}

# The configuration in shell/tauri.setup.conf.json names this folder.
$folder = Join-Path $root 'build\setup'
if (Test-Path -LiteralPath $folder) {
  if (-not (Test-Path -LiteralPath (Join-Path $folder 'app\install.json'))) { throw "$folder is not what this script made. Look at it, and delete it yourself." }
  Remove-Item -LiteralPath $folder -Recurse -Force
}
if ($Parts) {
  $stored = Join-Path $root 'build\parts'
  New-Item -ItemType Directory -Force $stored | Out-Null
  Copy-Item (Join-Path $Parts '*') $stored
}
$words = @((Join-Path $PSScriptRoot 'bundle.py'), 'build', $folder, '--copy', $Copy)
if ($Offline) { $words += '--offline' }
Invoke-Step 'The folder with its own Python' { & $Python @words }
Invoke-Step 'Its size' { & $Python (Join-Path $PSScriptRoot 'bundle.py') size $folder }

Push-Location $shell
try {
  $test = @()
  if ($Copy -eq 'test') { $test = '--features', 'test-copy' }
  $words = @('build', '--release', '--locked', '-j', '4') + $test
  if ($Copy -eq 'test') { $words += '--bin', 'agent-resource-monitor-test' }
  if ($Offline) { $words += '--offline' }
  Invoke-Step 'The app' { & cargo @words }

  $target = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { Join-Path $shell 'target' }
  $made = Join-Path $target 'release\bundle\nsis'
  if (Test-Path -LiteralPath $made) { Get-ChildItem -LiteralPath $made -Filter '*-setup.exe' | Remove-Item }
  $words = @($Tauri, 'bundle', '--ci', '--bundles', 'nsis', '--config', 'tauri.setup.conf.json')
  if ($Copy -eq 'test') { $words += '--config', 'tauri.test.conf.json' }
  if ($Version) {
    $file = Join-Path $root 'build\version.conf.json'
    [IO.File]::WriteAllText($file, (@{ version = $Version } | ConvertTo-Json))
    $words += '--config', $file
  }
  $words += $test
  Invoke-Step 'The setup file' { & node @words 2>&1 | ForEach-Object {
      $line = Get-Words $_
      $line
      if ($Offline -and $line -match 'Downloading') { throw "Tauri's program wants to download something: $line" }
    } }
} finally { Pop-Location }

$setup = @(Get-ChildItem -LiteralPath $made -Filter '*-setup.exe')
if ($setup.Count -ne 1) { throw "Expected one setup file in $made, and found $($setup.Count)." }
New-Item -ItemType Directory -Force $Out | Out-Null
$result = Copy-Item -LiteralPath $setup[0].FullName -Destination $Out -Force -PassThru
'{0}  {1:N1} MB  SHA-256 {2}' -f $result.FullName, ($result.Length / 1MB), (Get-FileHash -LiteralPath $result.FullName).Hash
