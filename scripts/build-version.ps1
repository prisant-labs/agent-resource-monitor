<#
.SYNOPSIS
  Builds the tray program of one tagged version into _local\_exe, beside the other versions.

.DESCRIPTION
  The tray program only starts the Python code, so each version gets its own copy of the code from
  its tag, in _local\_exe\code. An older version then really runs the older code. All versions share
  one database. An existing recorder task keeps the code it was registered with. If there is none and you
  turn on "Record history" in the menu of such a version, the new task runs that version's code.

.EXAMPLE
  .\scripts\build-version.ps1 -Tag v0.1.0 -Python C:\Python312\python.exe
#>
[CmdletBinding()]
param([Parameter(Mandatory)][ValidatePattern('^v\d+\.\d+\.\d+$')][string]$Tag, [string]$Python = 'python.exe')

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$to = Join-Path $root '_local\_exe'
$code = Join-Path $to "code\$Tag"
$zip = Join-Path ([IO.Path]::GetTempPath()) "agent-resource-monitor-$Tag.zip"

git -C $root archive --format=zip "--output=$zip" "refs/tags/$Tag"
if ($LASTEXITCODE -ne 0) { throw "There is no tag $Tag here." }
try { Expand-Archive -LiteralPath $zip -DestinationPath $code -Force } finally { Remove-Item -LiteralPath $zip }
& (Join-Path $code 'scripts\build-tray.ps1') -Python $Python -Out (Join-Path $to "AgentResourceMonitor-$($Tag.Substring(1)).exe")
