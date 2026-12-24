<#
.SYNOPSIS
  Builds the tray program, dist\AgentResourceMonitor.exe.

.DESCRIPTION
  Uses the C# compiler that is part of Windows, so there is nothing to install. The program is made
  for this PC: it holds the path to this folder and to your Python. Build it again if either moves.

  It changes nothing else. It does not start with Windows unless you put a shortcut to it, with
  --quiet after the path, in the folder that opens with: explorer shell:startup

.PARAMETER Python
  The python.exe to use. It needs psutil and pywin32. Defaults to the first one on PATH.

.EXAMPLE
  .\scripts\build-tray.ps1 -Python C:\Python312\python.exe
#>
[CmdletBinding()]
param([string]$Python = 'python.exe', [string]$Out)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
if (-not $Out) { $Out = Join-Path $root 'dist\AgentResourceMonitor.exe' }
$Out = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($Out)

$Python = (Get-Command $Python).Source  # a full path, whatever was typed
& $Python -c 'import sys, psutil, win32pdh; sys.exit(sys.version_info < (3, 12))'
if ($LASTEXITCODE -ne 0) { throw "$Python needs to be version 3.12 or later, with psutil and pywin32 installed." }

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw "Not found: $csc. It is part of .NET Framework 4.8, a Windows feature." }

New-Item -ItemType Directory -Force (Split-Path $Out) | Out-Null
$config = [IO.Path]::GetTempFileName()
Push-Location -LiteralPath $root  # the compiler splits a resource's path at a comma, so that path has to be short
try {
  $version = (& $Python -c 'import agent_resource_monitor as a; print(a.__version__)').Trim()
  $number = $version -replace '[^\d.].*' -replace '\.$'  # Windows takes digits only
  $quote = { param($text) '@"' + $text.Replace('"', '""') + '"' }
  ("[assembly: System.Reflection.AssemblyTitle(`"Agent Resource Monitor`"), System.Reflection.AssemblyVersion(`"$number`"), " +
    "System.Reflection.AssemblyInformationalVersion(`"$version`")]`n" +
    "static class Config { public const string Version = `"$version`", Python = $(& $quote $Python), Folder = $(& $quote $root); }") |
    Set-Content -Encoding utf8 $config
  & $csc /nologo /target:winexe /optimize /warnaserror "/out:$Out" /win32icon:tray\tray.ico '/resource:tray\tray.ico,tray.ico' `
    /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll tray\Tray.cs $config
  if ($LASTEXITCODE -ne 0) { throw 'The compiler reported an error. If the program is running, exit it from the tray first.' }
}
finally {
  Pop-Location
  Remove-Item $config
}
"Built $Out, version $version"
