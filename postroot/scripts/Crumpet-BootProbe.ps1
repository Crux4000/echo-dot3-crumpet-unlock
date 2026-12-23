# Crumpet-BootProbe.ps1 - does FireOS actually run under the new loader, or does it halt first?
# READ-ONLY on the Echo: snapshots /data, /cache and /persist file list (mtime/size) from RAM-TWRP,
# has you do one normal power-up, snapshots again, and diffs. If FireOS ran, it will have
# written to /data. Nothing is written to NAND by this script (probe output goes to /tmp = RAM).
# Run:  powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-BootProbe.ps1

$ErrorActionPreference = 'Continue'
$Repo   = 'C:\crumpet\twrp-upstream'
$Adb    = 'adb'
$Bundle = 'C:\crumpet\crumpet-twrp.bin'
$Serial = '0123456789ABCDEF'
$Stamp  = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$Out    = "C:\crumpet\bootprobe-$Stamp"
$Log    = "$Out\bootprobe.log"

if (Test-Path Function:adb) { Remove-Item Function:adb }
New-Item -ItemType Directory -Path $Out -Force | Out-Null
function Log($text) { $text | Tee-Object -FilePath $Log -Append | Out-Host }
function Run($label, $exe, [string[]]$argList) {
    Log "`n===== $label ====="
    & $exe @argList 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $Log -Append | Out-Host
    $code = $LASTEXITCODE
    Log "(exit code $code)"
    return $code
}
foreach ($p in @($Repo, $Adb, $Bundle)) { if (-not (Test-Path $p)) { Log "MISSING: $p - stopping."; exit 1 } }
$Py = Join-Path $Repo '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) { $Py = 'python' }
Set-Location $Repo

# Probe that runs ON the Echo (in RAM-TWRP). Only reads; mounts read-only if not already mounted.
$probe = @'
#!/sbin/sh
out=$1
for pair in "/data userdata" "/cache cache" "/persist persist"; do
  set -- $pair
  if ! grep -q " $1 " /proc/mounts; then
    dev=$(readlink -f /dev/crumpet/ubi/$2 2>/dev/null)
    [ -n "$dev" ] && mkdir -p $1 && mount -t ubifs -o ro "$dev" $1 2>/dev/null
  fi
done
{
  echo "### MOUNTS"
  grep -E " /(data|cache|persist) " /proc/mounts
  echo "### BOOT_COUNT"
  grep -h -o 'name="boot_count" value="[0-9]*"' /data/system/users/0/settings_global.xml 2>/dev/null || echo "none"
  echo "### FILES"
  find /data /cache /persist -xdev -type f -exec stat -c '%Y %s %n' {} + 2>/dev/null | sort -k3
} > "$out"
echo "lines: $(wc -l < "$out")"
'@
$probePath = "$Out\probe.sh"
[IO.File]::WriteAllText($probePath, $probe.Replace("`r`n", "`n"))

function Ensure-Twrp {
    & $Adb kill-server 2>&1 | Out-Null
    & $Adb start-server 2>&1 | Out-Null
    Start-Sleep -Seconds 3
    $state = (& $Adb -s $Serial get-state 2>$null) -join ''
    if ($state.Trim() -eq 'recovery') { Log 'RAM-TWRP already running.'; return $true }
    Write-Host ''
    Write-Host 'Put the Dot into Fastboot:' -ForegroundColor Yellow
    Write-Host '  1. Unplug mains (USB data cable stays connected).'
    Write-Host '  2. Hold the action button.'
    Write-Host '  3. Plug mains back in, keep holding until the LED goes green, then let go.'
    Read-Host 'Press Enter once it is green'
    if ((Run 'Fastboot check' $Py @('tools\run_crumpet_fastboot.py','--bundle',$Bundle,'--adb',$Adb,'--check')) -ne 0) { return $false }
    if ((Run 'RAM-boot TWRP' $Py @('tools\run_crumpet_fastboot.py','--bundle',$Bundle,'--adb',$Adb,'--execute')) -ne 0) { return $false }
    return $true
}
function Snapshot($name) {
    $null = Run "Push probe ($name)" $Adb @('-s',$Serial,'push',$probePath,'/tmp/probe.sh')
    $null = Run "Run probe ($name)"  $Adb @('-s',$Serial,'shell','sh /tmp/probe.sh /tmp/snap.txt')
    $null = Run "Pull snapshot ($name)" $Adb @('-s',$Serial,'pull','/tmp/snap.txt',"$Out\$name.txt")
    return (Test-Path "$Out\$name.txt")
}

Log "Crumpet boot probe $Stamp (python: $Py)"

# ---- 1. BEFORE snapshot ----
if (-not (Ensure-Twrp)) { Log 'Could not reach RAM-TWRP. Nothing written. Send me bootprobe.log.'; exit 1 }
if (-not (Snapshot 'before')) { Log 'Before-snapshot failed. Send me bootprobe.log.'; exit 1 }

# ---- 2. Normal power-up ----
Write-Host ''
Write-Host 'Now a NORMAL power-up (no button):' -ForegroundColor Yellow
Write-Host '  1. Unplug mains.'
Write-Host '  2. Plug mains back in WITHOUT touching any button.'
Write-Host '  3. Leave it for a full 5 minutes. Watch the LED ring and listen - note anything at all.'
$t0 = Get-Date
Read-Host 'Press Enter after 5 minutes'
$mins = [math]::Round(((Get-Date) - $t0).TotalMinutes, 1)
$seen = Read-Host 'What did you see/hear during those minutes? (type it, or just Enter for "dark, nothing")'
if (-not $seen) { $seen = 'dark, nothing' }
Log "`nNormal power-up: waited $mins min. Observed: $seen"

# ---- 3. AFTER snapshot ----
if (-not (Ensure-Twrp)) { Log 'Could not reach RAM-TWRP for the after-snapshot. Nothing written. Send me bootprobe.log.'; exit 1 }
if (-not (Snapshot 'after')) { Log 'After-snapshot failed. Send me bootprobe.log.'; exit 1 }

# ---- 4. Compare ----
function Section($file, $name) {
    $lines = Get-Content $file
    $start = [array]::IndexOf($lines, "### $name")
    if ($start -lt 0) { return @() }
    $rest = $lines[($start + 1)..($lines.Count - 1)]
    $end = [array]::FindIndex([string[]]$rest, [Predicate[string]]{ param($l) $l.StartsWith('### ') })
    if ($end -lt 0) { return $rest } else { if ($end -eq 0) { return @() } return $rest[0..($end - 1)] }
}
$b = "$Out\before.txt"; $a = "$Out\after.txt"
Log "`n===== MOUNTS (after) ====="; Section $a 'MOUNTS' | ForEach-Object { Log $_ }
Log "`n===== BOOT_COUNT  before -> after ====="
Log ("before: " + ((Section $b 'BOOT_COUNT') -join ' '))
Log ("after : " + ((Section $a 'BOOT_COUNT') -join ' '))
$fb = @(Section $b 'FILES'); $fa = @(Section $a 'FILES')
if ($fb.Count -eq 0) { $fb = @('(none)') }; if ($fa.Count -eq 0) { $fa = @('(none)') }
Log "`nFiles: before $($fb.Count), after $($fa.Count)"
$diff = Compare-Object -ReferenceObject $fb -DifferenceObject $fa
$twrpOwn = '/cache/recovery|/TWRP/|\.twrps'
$changed = $diff | Where-Object { $_.SideIndicator -eq '=>' } | ForEach-Object { $_.InputObject }
$gone    = $diff | Where-Object { $_.SideIndicator -eq '<=' } | ForEach-Object { $_.InputObject }
$other   = @($changed | Where-Object { $_ -notmatch $twrpOwn })
Log "`n===== NEW/CHANGED files since the normal power-up (excluding TWRP's own logs): $($other.Count) ====="
$other | Select-Object -First 200 | ForEach-Object { Log $_ }
Log "`n===== TWRP's own new/changed files: $(@($changed | Where-Object { $_ -match $twrpOwn }).Count) ====="
Log "===== Files removed/replaced: $(@($gone).Count) ====="
$gone | Select-Object -First 50 | ForEach-Object { Log "  was: $_" }

if ($other.Count -gt 0) { Log "`nVERDICT HINT: FireOS wrote to storage -> it RAN under the new loader." }
else { Log "`nVERDICT HINT: nothing written -> FireOS never reached its data partition (halt is before/early in boot)." }
Log "`nDone. Nothing was written to the Echo's NAND by this script. Send me: $Log"
Write-Host "`nSaved to $Log" -ForegroundColor Green
