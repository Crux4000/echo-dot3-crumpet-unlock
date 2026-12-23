# Crumpet-AmpShim.ps1
# Starts the speaker "amp shim" on the rooted Echo Dot 3 (crumpet, mp-prq) and tests it.
#
# Why: the kernel driver is pointed at an amp address (0x44) that doesn't exist on this board.
# The real amp is at i2c bus 2, 0x34. Round 4 found the working setup (test B): from the amp's
# defaults, set reg 0x07=0x07 and 0x0c=0x32 (stereo downmix, 16-bit word, 32-bit slot), leave 0x0a
# alone, then power on (0x02=0x0c) while audio is playing.
#
# The shim is a small background script on the Echo. Every 0.1 s it checks whether any playback
# stream is running. When one starts, it sets up and powers on the amp, copying the driver's volume
# settings (regs 0x03 and 0x05). When playback stops, it switches the amp off. If the amp drops out
# mid-stream, it brings it back. It only ever writes to the amp chip. Nothing touches flash or bus 1.
#
# This version runs until the Echo reboots. The permanent version goes into the root-ADB boot patch next.
#
# Run:   powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-AmpShim.ps1
# Stop:  powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-AmpShim.ps1 -Stop

param([switch]$Stop)

$ErrorActionPreference = 'Continue'
Remove-Item Function:adb -ErrorAction SilentlyContinue
$adb   = 'adb'
$dev   = '192.168.1.50:5555'
$stamp = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$out   = "C:\crumpet\amp-shim-$stamp"
$log   = "$out\amp-shim-test.txt"
New-Item -ItemType Directory -Path $out -Force | Out-Null

& $adb connect $dev | Out-Null
$who = (& $adb -s $dev shell id) 2>&1
if ("$who" -notmatch 'uid=0') {
    Write-Host "Can't reach the Echo as root at $dev. Got: $who" -ForegroundColor Red
    exit 1
}

# (no double quotes inside adb shell strings: Windows PowerShell mangles them)
$killOld = 'P=$(cat /data/local/tmp/amp-shim.pid 2>/dev/null); [ -z $P ] || kill $P 2>/dev/null; rm -f /data/local/tmp/amp-shim.pid; /system/xbin/i2cset -y -f 2 0x34 0x02 0x0e 2>/dev/null; true'

if ($Stop) {
    & $adb -s $dev shell $killOld | Out-Host
    Write-Host "Amp shim stopped, amp switched off." -ForegroundColor Green
    exit 0
}

# ---------------- the shim (runs on the Echo) ----------------
$shim = @'
#!/system/bin/sh
# crumpet amp shim - drives the real amp at i2c-2 0x34 (TAS2770-family; the pvt DTB points the
# tas2770 driver at 0x44, where nothing answers). Writes go to the amp chip only.
trap '' HUP
X=/system/xbin; BUS=2; AMP=0x34
D=/data/local/tmp
LOG=$D/amp-shim.log
RM=/sys/kernel/debug/regmap/2-0044/registers
echo $$ > $D/amp-shim.pid
g() { $X/i2cget -y -f $BUS $AMP $1 2>/dev/null; }
s() { $X/i2cset -y -f $BUS $AMP $1 $2 2>/dev/null; }
log() { echo "$(date '+%m-%d %H:%M:%S') $*" >> $LOG; }
grep -q debugfs /proc/mounts || mount -t debugfs none /sys/kernel/debug 2>/dev/null
if sleep 0.1 2>/dev/null; then T=0.1; else T=1; fi
cachev() {   # driver's intended value for a reg, or a default
  v=$(grep "^$1:" $RM 2>/dev/null | cut -d' ' -f2)
  case "$v" in [0-9a-f][0-9a-f]) echo 0x$v ;; *) echo $2 ;; esac
}
amp_on() {
  s 0x00 0x00
  s 0x07 0x07          # playback config as the driver sets it
  s 0x0c 0x32          # RX: stereo downmix (L+R)/2, 16-bit word, 32-bit slot
  s 0x02 0x0c          # active, I/V sense off
  s 0x03 $(cachev 03 0x10)   # amp gain    (tinymix "DAC Playback Volume")
  s 0x05 $(cachev 05 0x00)   # digital vol (tinymix "PCM Playback Volume", 0x00 = 0 dB)
}
log "start (pid $$, tick $T)"
s 0x02 0x0e
on=0; n=0
while true; do
  if grep -q RUNNING /proc/asound/card0/pcm*p/sub0/status 2>/dev/null; then
    if [ $on = 0 ]; then
      amp_on; on=1; n=0; log "on"
    else
      n=$((n+1))
      if [ $n -ge 5 ]; then
        n=0
        if [ "$(g 0x02)" != "0x0c" ]; then amp_on; log "re-on (amp had dropped out)"; fi
      fi
    fi
  else
    if [ $on = 1 ]; then s 0x02 0x0e; on=0; log "off"; fi
  fi
  sleep $T
done
'@

# ---------------- test tone: 2 x 1.5 s beeps with a 3 s gap (-14 dBFS) ----------------
$wav = Join-Path $out 'beep.wav'
function New-Beep([string]$path) {
    $rate = 48000; $ch = 2; $amp = 6554; $secs = 1.5
    $n = [int]($rate * $secs); $dataLen = $n * $ch * 2
    $fs = [IO.File]::Create($path); $bw = New-Object IO.BinaryWriter($fs)
    $bw.Write([Text.Encoding]::ASCII.GetBytes('RIFF')); $bw.Write([int](36 + $dataLen))
    $bw.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt ')); $bw.Write([int]16)
    $bw.Write([int16]1); $bw.Write([int16]$ch); $bw.Write([int]$rate)
    $bw.Write([int]($rate * $ch * 2)); $bw.Write([int16]($ch * 2)); $bw.Write([int16]16)
    $bw.Write([Text.Encoding]::ASCII.GetBytes('data')); $bw.Write([int]$dataLen)
    $fade = 2400
    for ($i = 0; $i -lt $n; $i++) {
        $g = 1.0
        if ($i -lt $fade) { $g = $i / $fade } elseif ($i -gt ($n - $fade)) { $g = ($n - $i) / $fade }
        $s = [int16]([math]::Round($amp * $g * [math]::Sin(2 * [math]::PI * 880 * $i / $rate)))
        $bw.Write($s); $bw.Write($s)
    }
    $bw.Close(); $fs.Close()
}
New-Beep $wav

$shimPath = Join-Path $out 'amp-shim.sh'
[IO.File]::WriteAllText($shimPath, ($shim -replace "`r`n", "`n"))

Set-Content -Path $log -Value "Crumpet amp shim test - $stamp"
& $adb -s $dev shell $killOld | Out-Null
& $adb -s $dev push $shimPath /data/local/tmp/amp-shim.sh | Out-Null
& $adb -s $dev push $wav /data/local/tmp/beep.wav | Out-Null
& $adb -s $dev shell 'rm -f /data/local/tmp/amp-shim.log; sh /data/local/tmp/amp-shim.sh </dev/null >/dev/null 2>&1 &' | Out-Null
Start-Sleep -Seconds 2
$alive = & $adb -s $dev shell 'P=$(cat /data/local/tmp/amp-shim.pid 2>/dev/null); kill -0 $P 2>/dev/null && echo running pid $P || echo NOT running'
Add-Content -Path $log -Value "shim after start: $alive"
if ("$alive" -notmatch 'running pid') {
    Write-Host "The shim didn't stay running. See $log." -ForegroundColor Red
    exit 1
}
Write-Host "Amp shim running on the Echo ($alive)." -ForegroundColor Green

Write-Host ""
Write-Host "Test: two short beeps, 3 seconds apart, played the normal way (no amp tricks from this PC)." -ForegroundColor Yellow
Write-Host "The shim on the Echo has to catch both on its own." -ForegroundColor Yellow
Read-Host "Ear near the Echo, then press Enter"
& $adb -s $dev shell '/system/bin/tinyplay /data/local/tmp/beep.wav -D 0 -d 6 >/dev/null 2>&1; sleep 3; /system/bin/tinyplay /data/local/tmp/beep.wav -D 0 -d 6 >/dev/null 2>&1' | Out-Null
$heard = Read-Host "What did you hear? (2 = both beeps, 1 = only one, 0 = nothing, c = clipped/cut short)"
Add-Content -Path $log -Value "===== you heard: $heard ====="

Start-Sleep -Seconds 1
$shimLog = & $adb -s $dev shell 'cat /data/local/tmp/amp-shim.log'
Add-Content -Path $log -Value "----- amp-shim.log -----"
Add-Content -Path $log -Value $shimLog

Write-Host ""
Write-Host "The shim stays running until the Echo reboots, so any FireOS sounds (setup chimes etc.) will now come out of the speaker too." -ForegroundColor Cyan
Write-Host "To stop it: powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-AmpShim.ps1 -Stop" -ForegroundColor Cyan
Write-Host ""
Write-Host "Output file:" -ForegroundColor Green
Write-Host "  $log" -ForegroundColor Green
