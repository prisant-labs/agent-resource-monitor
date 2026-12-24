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
  The python.exe to use. It needs psutil and pywin32. Defaults to the first one on PATH.

.EXAMPLE
  .\scripts\register-task.ps1 -Python C:\Python312\python.exe
  .\scripts\register-task.ps1 -WhatIf
  .\scripts\register-task.ps1 -Unregister
#>
[CmdletBinding(SupportsShouldProcess)]
param([string]$Python, [switch]$Unregister)

$ErrorActionPreference = 'Stop'
$name = 'AgentResourceMonitor-Collector'

if ($Unregister) {
  if ($PSCmdlet.ShouldProcess($name, 'Remove scheduled task')) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    "Removed the task $name. The recorded history was not touched."
  }
  return
}

if (-not $Python) { $Python = 'python.exe' }
$Python = (Get-Command $Python).Source  # a full path, whatever was typed
$pythonw = Join-Path (Split-Path $Python) 'pythonw.exe'
foreach ($file in $Python, $pythonw) { if (-not (Test-Path $file)) { throw "Not found: $file" } }
& $Python -c 'import sys, psutil, win32pdh; sys.exit(sys.version_info < (3, 12))'
if ($LASTEXITCODE -ne 0) { throw "$Python needs to be version 3.12 or later, with psutil and pywin32 installed." }

$root = Split-Path $PSScriptRoot
$action = New-ScheduledTaskAction -Execute $pythonw -Argument '-m agent_resource_monitor collect --if-due' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -Priority 4 `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

if ($PSCmdlet.ShouldProcess($name, "Register scheduled task: $pythonw in $root, every minute")) {
  Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description 'Agent Resource Monitor: records memory, CPU and GPU by owner. Reads only.' | Out-Null
  "Registered the task $name. Check it with: python -m agent_resource_monitor status"
}
