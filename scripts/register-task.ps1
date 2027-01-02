<#
.SYNOPSIS
  Registers, or removes, the scheduled task that records samples while nobody is looking.

.DESCRIPTION
  The task starts every minute through pythonw.exe, so no window appears. The collector exits at
  once unless a sample is due, which lets the interval in the tool's settings take effect without
  registering the task again. It only reads this PC and writes the tool's own database.

  It runs at normal priority. Windows gives tasks a priority below normal unless told otherwise, and
  such a task gets no processor time at all while other programs use every thread. That is when its
  samples matter most. Tasks registered before version 0.2.0 need to be registered again.

  It runs as you, without administrator rights, and only while you are signed in.

.PARAMETER Python
  The python.exe to use. It needs psutil and pywin32. Defaults to the first one on PATH. With the Python of
  an installed copy, the task runs that copy and not this project folder.

.PARAMETER Name
  The name of the task. Only a test needs another one than the default.

.PARAMETER HistoryFolder
  Where the recorded history is kept. Defaults to the usual folder. A test needs one of its own.

.PARAMETER TakeOver
  Replace the task also when it runs an installed copy of this tool. Without it, the script refuses.

.EXAMPLE
  .\scripts\register-task.ps1 -Python C:\Python312\python.exe
  .\scripts\register-task.ps1 -WhatIf
  .\scripts\register-task.ps1 -Unregister
#>
[CmdletBinding(SupportsShouldProcess)]
param([string]$Python, [switch]$Unregister, [string]$Name = 'AgentResourceMonitor-Collector', [string]$HistoryFolder, [switch]$TakeOver)

$ErrorActionPreference = 'Stop'
if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9-]*$') { throw "The name of a task may hold letters, digits and hyphens only: $Name" }

# The folder of the installed copy that a python.exe or pythonw.exe belongs to, or nothing.
function Get-InstalledFolder([string]$Program) {
  $file = [Environment]::ExpandEnvironmentVariables($Program).Trim('"')
  if (-not [IO.Path]::IsPathRooted($file)) { return }
  $folder = [IO.Path]::GetDirectoryName([IO.Path]::GetDirectoryName($file))
  if ($folder -and (Test-Path -LiteralPath (Join-Path $folder 'app\install.json'))) { $folder }
}

if ($Unregister) {
  if ($PSCmdlet.ShouldProcess($Name, 'Remove scheduled task')) {
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    "Removed the task $Name. The recorded history was not touched."
  }
  return
}

if (-not $Python) { $Python = 'python.exe' }
$Python = (Get-Command $Python).Source  # a full path, whatever was typed
$pythonw = Join-Path (Split-Path $Python) 'pythonw.exe'
foreach ($file in $Python, $pythonw) { if (-not (Test-Path $file)) { throw "Not found: $file" } }
& $Python -c 'import sys, psutil, win32pdh; sys.exit(sys.version_info < (3, 12))'
if ($LASTEXITCODE -ne 0) { throw "$Python needs to be version 3.12 or later, with psutil and pywin32 installed." }

$there = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
$installed = $there.Actions | ForEach-Object { Get-InstalledFolder $_.Execute } | Select-Object -First 1
if ($installed -and -not $TakeOver) {
  throw "The task $Name runs the installed copy in $installed. Give -TakeOver to replace it, or uninstall that copy first."
}

$words = '-m agent_resource_monitor'
if ($HistoryFolder) {
  $HistoryFolder = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($HistoryFolder).TrimEnd('\')
  $words += " --home `"$HistoryFolder`""
}
$words += ' collect --if-due'
$root = Get-InstalledFolder $Python
if ($root) { $words = "-B $words" }  # an installed copy writes no file into its own folder
else { $root = Split-Path $PSScriptRoot }
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $words -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -Priority 4 `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

if ($PSCmdlet.ShouldProcess($Name, "Register scheduled task: $pythonw in $root, every minute")) {
  Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description 'Agent Resource Monitor: records memory, CPU and GPU by owner. Reads only.' | Out-Null
  "Registered the task $Name. Check it with: python -m agent_resource_monitor status"
}
