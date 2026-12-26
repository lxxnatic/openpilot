<#
.SYNOPSIS
  Pull comma driving logs (/data/media/0/realdata and /data/media/tmux.log) over Tailscale SSH
  into a local Google Drive for Desktop folder (e.g., G:\My Drive\lxxnatic-logs).

.DESCRIPTION
  Uses Windows built-in OpenSSH (ssh.exe) with binary-safe stdout streaming (no PowerShell
  text re-encoding) and stages downloads in $env:TEMP before moving them into $DestDir so
  Google Drive for Desktop never uploads partial files.
  Never deletes archived files in $DestDir even after comma removes old routes.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string]$CommaHost,

  [Parameter(Mandatory = $true)]
  [string]$DestDir,

  [string]$User = "comma",
  [int]$Port = 22,
  [string]$KeyPath = "",
  [switch]$LogsOnly,
  [switch]$NoTmux,
  [switch]$AllowOnroad,
  [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function ConvertTo-PosixSingleQuoted {
  param([string]$Value)
  return "'" + $Value.Replace("'", "'\''") + "'"
}

function Test-AllowedLogsOnly {
  param([string]$RelPath)
  $name = [System.IO.Path]::GetFileName($RelPath).ToLowerInvariant()
  if ($name.EndsWith(".hevc") -or $name.EndsWith(".ts") -or $name.EndsWith(".mp4")) {
    return $false
  }
  return (
    $name.StartsWith("rlog") -or
    $name.StartsWith("qlog") -or
    $name.EndsWith(".json") -or
    $name.EndsWith(".bz2") -or
    $name.EndsWith(".zst")
  )
}

function Test-SafeRelPath {
  param([string]$RelPath)
  if ([string]::IsNullOrWhiteSpace($RelPath)) { return $false }
  if ($RelPath.StartsWith("/") -or $RelPath.StartsWith("\")) { return $false }
  $normalized = "/" + $RelPath.Replace("\", "/") + "/"
  if ($normalized.Contains("/../") -or $normalized.Contains("/./")) { return $false }
  return $true
}

function Build-SshArgs {
  param([string]$RemoteCommand)
  $argsList = New-Object System.Collections.Generic.List[string]
  $argsList.Add("-o")
  $argsList.Add("BatchMode=yes")
  $argsList.Add("-o")
  $argsList.Add("ConnectTimeout=8")
  $argsList.Add("-o")
  $argsList.Add("ServerAliveInterval=15")
  $argsList.Add("-o")
  $argsList.Add("ServerAliveCountMax=3")
  $argsList.Add("-o")
  $argsList.Add("StrictHostKeyChecking=accept-new")
  $argsList.Add("-p")
  $argsList.Add([string]$Port)
  if (-not [string]::IsNullOrWhiteSpace($KeyPath)) {
    $argsList.Add("-i")
    $argsList.Add($KeyPath)
  }
  $argsList.Add("${User}@${CommaHost}")
  $argsList.Add($RemoteCommand)
  return $argsList
}

function Invoke-SshText {
  param([string]$RemoteCommand)
  $sshExe = (Get-Command "ssh.exe" -ErrorAction Stop).Source
  $sshArgs = Build-SshArgs -RemoteCommand $RemoteCommand
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $sshExe
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
  $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
  $quotedArgs = foreach ($arg in $sshArgs) {
    if ($arg -match '[\s"]') {
      '"' + ($arg -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
    } else {
      $arg
    }
  }
  $psi.Arguments = [string]::Join(" ", $quotedArgs)
  $proc = [System.Diagnostics.Process]::Start($psi)
  $stdout = $proc.StandardOutput.ReadToEnd()
  $stderr = $proc.StandardError.ReadToEnd()
  $proc.WaitForExit()
  return [PSCustomObject]@{
    ExitCode = $proc.ExitCode
    StdOut   = $stdout
    StdErr   = $stderr
  }
}

function Save-SshBinaryFile {
  param(
    [string]$RemotePath,
    [string]$TempFile
  )
  $sshExe = (Get-Command "ssh.exe" -ErrorAction Stop).Source
  $remoteCmd = "cat -- " + (ConvertTo-PosixSingleQuoted -Value $RemotePath)
  $sshArgs = Build-SshArgs -RemoteCommand $remoteCmd
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $sshExe
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $quotedArgs = foreach ($arg in $sshArgs) {
    if ($arg -match '[\s"]') {
      '"' + ($arg -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
    } else {
      $arg
    }
  }
  $psi.Arguments = [string]::Join(" ", $quotedArgs)
  $proc = [System.Diagnostics.Process]::Start($psi)
  $errTask = $proc.StandardError.ReadToEndAsync()
  $fs = [System.IO.File]::Create($TempFile)
  try {
    $proc.StandardOutput.BaseStream.CopyTo($fs)
  } finally {
    $fs.Dispose()
  }
  $proc.WaitForExit()
  $null = $errTask.Result
  return $proc.ExitCode
}

$mutex = $null
$hasHandle = $false
try {
  try {
    $mutex = New-Object System.Threading.Mutex($false, "Global\LxxnaticLogSync")
  } catch [System.UnauthorizedAccessException] {
    $mutex = New-Object System.Threading.Mutex($false, "Local\LxxnaticLogSync")
  }
  try {
    $hasHandle = $mutex.WaitOne(0, $false)
  } catch [System.Threading.AbandonedMutexException] {
    $hasHandle = $true
  }
  if (-not $hasHandle) {
    Write-Output "[skip] Another sync instance is already running."
    exit 0
  }

  $probeScript = 'off=$(tr -d "[:space:]" < /data/params/d/IsOffroad 2>/dev/null || true); on=$(tr -d "[:space:]" < /data/params/d/IsOnroad 2>/dev/null || true); has_tmux=0; [ -f /data/media/tmux.log ] && has_tmux=1; printf "OFF=%s ON=%s TMUX=%s\n" "${off:-?}" "${on:-?}" "$has_tmux"'
  $probe = Invoke-SshText -RemoteCommand $probeScript
  if ($probe.ExitCode -ne 0) {
    Write-Output "[skip] Comma is offline or unreachable via SSH (${User}@${CommaHost}:${Port})."
    exit 0
  }

  $isOffroad = "?"
  $isOnroad = "?"
  $hasTmux = "0"
  if ($probe.StdOut -match 'OFF=([^\s]+)') { $isOffroad = $Matches[1] }
  if ($probe.StdOut -match 'ON=([^\s]+)') { $isOnroad = $Matches[1] }
  if ($probe.StdOut -match 'TMUX=([^\s]+)') { $hasTmux = $Matches[1] }

  if (-not $AllowOnroad) {
    if ($isOffroad -ne "1" -or $isOnroad -eq "1") {
      Write-Output "[skip] Comma is onroad or state is indeterminate (IsOffroad=$isOffroad, IsOnroad=$isOnroad). Pass -AllowOnroad to override."
      exit 0
    }
  }

  $manifestCmd = "find /data/media/0/realdata -type f ! -name '*.tmp' ! -name '*.lock' -exec stat -c '%s`t%n' {} + 2>/dev/null"
  $manifestRes = Invoke-SshText -RemoteCommand $manifestCmd
  if ($manifestRes.ExitCode -ne 0) {
    Write-Error "Failed to list /data/media/0/realdata on ${User}@${CommaHost}"
    exit 1
  }

  $destClean = $DestDir.TrimEnd("\", "/")
  $copied = 0
  $skipped = 0
  $failed = 0

  $lines = $manifestRes.StdOut -split "`r?`n"
  foreach ($line in $lines) {
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    $parts = $line -split "`t", 2
    if ($parts.Length -ne 2) { continue }
    $expectedBytes = 0L
    if (-not [long]::TryParse($parts[0], [ref]$expectedBytes)) { continue }
    $remotePath = $parts[1]
    $prefix = "/data/media/0/realdata/"
    if (-not $remotePath.StartsWith($prefix)) { continue }
    $relPath = $remotePath.Substring($prefix.Length)
    if (-not (Test-SafeRelPath -RelPath $relPath)) { continue }
    if ($LogsOnly -and -not (Test-AllowedLogsOnly -RelPath $relPath)) { continue }

    $localRel = $relPath.Replace("/", [System.IO.Path]::DirectorySeparatorChar)
    $localPath = Join-Path (Join-Path $destClean "realdata") $localRel
    if (Test-Path -LiteralPath $localPath -PathType Leaf) {
      $existingSize = (Get-Item -LiteralPath $localPath).Length
      if ($existingSize -eq $expectedBytes) {
        $skipped++
        continue
      }
    }

    if ($DryRun) {
      Write-Output "[dry-run] would download $relPath ($expectedBytes bytes)"
      $copied++
      continue
    }

    $tempFile = Join-Path $env:TEMP ("lxxnatic_dl_" + [System.Guid]::NewGuid().ToString("N") + ".tmp")
    try {
      $exitCode = Save-SshBinaryFile -RemotePath $remotePath -TempFile $tempFile
      if ($exitCode -ne 0) {
        $failed++
        Write-Warning "SSH download failed for $relPath"
        continue
      }
      $actualBytes = (Get-Item -LiteralPath $tempFile).Length
      if ($actualBytes -ne $expectedBytes) {
        $failed++
        Write-Warning "Size mismatch for $relPath (expected $expectedBytes, got $actualBytes)"
        continue
      }
      $parentDir = Split-Path -Parent $localPath
      if (-not (Test-Path -LiteralPath $parentDir)) {
        New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
      }
      Move-Item -LiteralPath $tempFile -Destination $localPath -Force
      $copied++
      Write-Output "[ok] $relPath ($expectedBytes bytes)"
    } finally {
      if (Test-Path -LiteralPath $tempFile) {
        Remove-Item -LiteralPath $tempFile -Force -ErrorAction SilentlyContinue
      }
    }
  }

  if (-not $NoTmux -and $hasTmux -eq "1") {
    $localTmux = Join-Path (Join-Path $destClean "tmux") "tmux.log"
    if ($DryRun) {
      Write-Output "[dry-run] would sync tmux/tmux.log"
    } else {
      $tempTmux = Join-Path $env:TEMP ("lxxnatic_tmux_" + [System.Guid]::NewGuid().ToString("N") + ".tmp")
      try {
        $exitCode = Save-SshBinaryFile -RemotePath "/data/media/tmux.log" -TempFile $tempTmux
        if ($exitCode -ne 0) {
          $failed++
          Write-Warning "Failed to download /data/media/tmux.log"
        } else {
          $same = $false
          if (Test-Path -LiteralPath $localTmux -PathType Leaf) {
            $oldHash = (Get-FileHash -LiteralPath $localTmux -Algorithm SHA256).Hash
            $newHash = (Get-FileHash -LiteralPath $tempTmux -Algorithm SHA256).Hash
            $same = ($oldHash -eq $newHash)
          }
          if ($same) {
            $skipped++
          } else {
            $tmuxDir = Split-Path -Parent $localTmux
            if (-not (Test-Path -LiteralPath $tmuxDir)) {
              New-Item -ItemType Directory -Path $tmuxDir -Force | Out-Null
            }
            Move-Item -LiteralPath $tempTmux -Destination $localTmux -Force
            $copied++
            Write-Output "[ok] tmux/tmux.log"
          }
        }
      } finally {
        if (Test-Path -LiteralPath $tempTmux) {
          Remove-Item -LiteralPath $tempTmux -Force -ErrorAction SilentlyContinue
        }
      }
    }
  }

  Write-Output "[summary] copied=$copied skipped=$skipped failed=$failed dest=$destClean"
  if ($failed -gt 0) { exit 1 }
  exit 0
} finally {
  if ($hasHandle -and $null -ne $mutex) {
    $mutex.ReleaseMutex()
  }
  if ($null -ne $mutex) {
    $mutex.Dispose()
  }
}
