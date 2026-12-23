# Crumpet-EarsRecon.ps1
# Handover step 3 ("ears"): find crumpet's matching pieces for the echo-dot-assist port, over Wi-Fi root ADB.
# Background: see the README.
#
# On donut / radar (echo-dot-assist's models) Amazon's front end (AEC + beamformer) runs INSIDE `mixer` via libasp.so,
# and the wake word (libpryon.so) runs inside PuffinApp, which reads the processed "micAsr" stream from mixer.
# hassmic replaces PuffinApp. This script answers, for crumpet:
#   - are libmixerAPI / libpryon / libasp / mixer / PuffinApp byte-identical to radar's (Fire OS 6572 build 6436,
#     the same build as slot B) or donut's?
#   - which processes load libasp / libpryon / the "Orpheus" and alexaaudio libraries (mixer? PuffinApp?)
#   - does the com.doppler.lasp LIPC source (the front end's controls) exist, and what stream descriptors are open
#   - front-end config, wake word models, earcons, init triggers, the stock services echo-dot-assist stops,
#     board facts (keys, mute latch, BT, thermal, light sensor, LED ring), firewall and ADB state
#
# READ-ONLY. No mixer streams opened, no lipc-set-prop, no services stopped or started, no i2c, nothing written to
# flash. Every LIPC / iptables call has a watchdog (some block for good on this firmware). Files land in
# /data/local/tmp/ears-recon only, plus copies of the five stock binaries for comparing on the PC.
#
# Run:     powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-EarsRecon.ps1
# Output:  C:\crumpet\ears-recon-<date>\ears-recon.txt  
#          C:\crumpet\ears-recon-<date>\ears-recon\      (copied configs, logs, stock libraries)

$ErrorActionPreference = 'Continue'
Remove-Item Function:adb -ErrorAction SilentlyContinue
$adb   = 'adb'
$dev   = '192.168.1.50:5555'
$stamp = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$out   = "C:\crumpet\ears-recon-$stamp"
$sum   = Join-Path $out 'ears-recon.txt'
$T     = '/data/local/tmp'
$R     = "$T/ears-recon"
New-Item -ItemType Directory -Path $out -Force | Out-Null
Set-Content -Path $sum -Value "Crumpet ears recon - $stamp"

function Say([string]$text, [string]$color = 'Gray') {
    Write-Host $text -ForegroundColor $color
    Add-Content -Path $sum -Value $text
}
# (no double quotes inside adb shell strings: Windows PowerShell mangles them)
function Sh([string]$cmd) {
    @(& $adb -s $dev shell $cmd 2>&1 | ForEach-Object { "$_".TrimEnd("`r") })
}

# Checksums of echo-dot-assist's PROBE_FILES in each model's pinned firmware (devices/<model>/probe.md5, repo 17b6380)
$known = [ordered]@{
    'radar (Echo 2, Fire OS 6572 build 6436)' = @{
        'lib/libmixerAPI.so' = 'cacc7b36e3a48bf64478f06ab187086b'
        'lib/libpryon.so'    = '36c2b4c28cf33a8c3a7c5338ed1d2f03'
        'lib/libasp.so'      = '09e89bc1d6a0d9ea14aff4d480d7e6d5'
        'bin/mixer'          = '5599d5004bd97962fcb615a10a1b865d'
        'bin/PuffinApp'      = '9847c558b1442755927d5716bc7a7914'
    }
    'donut (Dot 3 2018, Fire OS 6574.1)' = @{
        'lib/libmixerAPI.so' = '39da481f3dbfaef376cd857268d322cb'
        'lib/libpryon.so'    = '88a4e723f4a1d89a5e0370b411a332b2'
        'lib/libasp.so'      = '33183bec8dffe8cb81d89b0afb74e23a'
        'bin/mixer'          = '045df24047a60a786bc46e21874d84ab'
        'bin/PuffinApp'      = 'd5abf29d3babb54413ed59c0a5f40583'
    }
}

# ---------------- on-device recon (read-only) ----------------
$recon = @'
#!/system/bin/sh
# crumpet ears recon - read-only. Writes only under /data/local/tmp/ears-recon.
O=/data/local/tmp/ears-recon
BB=/sbin/root-adb/busybox
[ -x $BB ] || BB=
if [ -n "$BB" ]; then   # prefer busybox for text tools when it has them (FireOS toolbox varies)
  for a in cut head tail sed sort tr wc grep md5sum uniq od find; do
    $BB --list 2>/dev/null | grep -qx $a && eval "$a() { $BB $a \"\$@\"; }"
  done
fi
rm -rf $O; mkdir -p $O/files $O/libs
h() { echo; echo "===== $* ====="; }
# wd <secs> <cmd...>: run with a watchdog; LIPC tools can block for good when a source isn't there
wd() {
  s=$1; shift
  "$@" > $O/wd.out 2>&1 &
  P=$!; i=0
  while kill -0 $P 2>/dev/null && [ $i -lt $s ]; do sleep 1; i=$((i+1)); done
  if kill -0 $P 2>/dev/null; then kill -9 $P 2>/dev/null; echo "(no answer in ${s} s - killed)"; fi
  cat $O/wd.out
}
RC=$(ls /init*.rc /system/etc/init/*.rc /vendor/etc/init/*.rc /system/vendor/etc/init/*.rc 2>/dev/null)
sos() { grep '\.so' /proc/$1/maps 2>/dev/null | sed 's/.* //' | sort -u; }
ids() { grep -E '^(Uid|Gid|Groups):' /proc/$1/status 2>/dev/null | tr '\t' ' '; }
{
h device
id
for p in ro.product.device ro.product.name ro.product.model ro.build.display.id ro.build.version.incremental ro.build.version.sdk ro.boot.slot_suffix ro.board.platform; do
  echo "$p=$(getprop $p)"
done
echo "selinux enforce: $(cat /sys/fs/selinux/enforce 2>/dev/null)"
echo "uptime: $(cat /proc/uptime)"
echo "busybox: ${BB:-none}"

h "stock files echo-dot-assist checks (PROBE lines are compared on the PC)"
for f in lib/libmixerAPI.so lib/libpryon.so lib/libasp.so bin/mixer bin/PuffinApp; do
  if [ -f /system/$f ]; then
    m=$(md5sum /system/$f | cut -d' ' -f1); s=$(wc -c < /system/$f | tr -d ' ')
    echo "PROBE|$f|$m|$s"
    cp /system/$f $O/libs/ 2>/dev/null
  else
    echo "PROBE|$f|missing|0"
  fi
done

h "Amazon audio / wake word / IPC libraries in /system/lib"
ls -l /system/lib /system/vendor/lib 2>/dev/null | grep -i -E 'asp|pryon|mixer|wakeword|kwd|detector|orpheus|alexaaudio|lasp|afe|aipc|lipc|opus|puffin|audioctrl|tvm_modelops'

h "which processes load the key libraries (KEY lines are summarised on the PC)"
for p in /proc/[0-9]*; do
  pid=${p#/proc/}
  hit=$(grep -o -E 'lib(asp|pryon|WakeWordManager|AmazonKWD|PryonDetector|orpheus[A-Za-z0-9_]*|alexaaudio[A-Za-z0-9_]*|mixerAPI|audioCtrl)\.so' $p/maps 2>/dev/null | sort -u | tr '\n' ' ')
  [ -n "$hit" ] || continue
  comm=$(cat $p/comm 2>/dev/null)
  echo "--- pid $pid ($comm): $hit"
  for l in $hit; do echo "KEY|lib|${l}|${comm}"; done
done

h "mixer process"
MP=$(pidof mixer)
echo "pid: ${MP:-not running}   init.svc.mixer=$(getprop init.svc.mixer)   audio_mixer.init=$(getprop audio_mixer.init)"
if [ -n "$MP" ]; then
  for m in $MP; do
    ids $m
    echo "context: $(cat /proc/$m/attr/current 2>/dev/null)"
    echo "[all .so loaded]"; sos $m | sed 's/^/  /'
    echo "[threads]"; cat /proc/$m/task/*/comm 2>/dev/null | sort | uniq -c | sed 's/^/  /'
  done
fi

h "Alexa client (PuffinApp) and friends"
for n in PuffinApp puffinmrmd dacd smarthomed; do
  P=$(pidof $n)
  echo "--- $n: pid ${P:--}"
  [ -n "$P" ] || continue
  for q in $P; do
    ids $q
    echo "context: $(cat /proc/$q/attr/current 2>/dev/null)"
    sos $q > $O/files/maps-$n-$q.txt
    echo "[audio/wake .so]"; grep -i -E 'asp|pryon|wake|kwd|mixer|orpheus|alexaaudio|audio|avs|opus' $O/files/maps-$n-$q.txt | sed 's/^/  /'
    echo "[threads]"; cat /proc/$q/task/*/comm 2>/dev/null | sort | uniq -c | sed 's/^/  /'
  done
done
echo "KEY|puffin|$(getprop init.svc.puffin)|$(pidof PuffinApp)"

h "mixer stream descriptors (/data/mixer_streams)"
ls -la /data/mixer_streams 2>&1
for f in /data/mixer_streams/*; do
  [ -f "$f" ] || continue
  echo "--- $f"; od -c "$f" 2>/dev/null | head -8
  cp "$f" $O/files/ 2>/dev/null
done
echo "[shared-memory / mixer sockets]"
ls -la /dev/socket 2>/dev/null | grep -i -E 'mixer|audio|shm|lipc|aipc|asp'
ls -la /dev/aipc 2>/dev/null | head -20

h "front-end config (audio-algorithms)"
for d in /system/vendor/etc/audio-algorithms /system/etc/audio-algorithms /vendor/etc/audio-algorithms; do
  [ -d $d ] || continue
  echo "--- $d"; ls -la $d
  for f in $d/*; do [ -f "$f" ] && cp "$f" $O/files/afe_$(basename $f) 2>/dev/null; done
  echo "KEY|afecfg|$d"
done
echo "[other front-end / wake configs]"
ls -la /system/etc /system/vendor/etc 2>/dev/null | grep -i -E 'asp|afe|lasp|beam|aec|wake|kwd|pryon|orpheus|audio_device|mixer'

h "LIPC tools and sources"
ls -l /system/bin 2>/dev/null | grep -E ' (lipc-|aipc-|audio_manager_|ledctrl)'
echo "[lipc-probe -a: list of sources, full in files/lipc-all.txt]"
wd 10 lipc-probe -a > $O/files/lipc-all.txt
grep -i -E 'doppler|lasp|audiod|mixer|puffin|wake|button|led|orpheus|alexa' $O/files/lipc-all.txt | head -60
echo "[com.doppler.lasp]"
wd 6 lipc-probe -v com.doppler.lasp > $O/files/lipc-lasp.txt
head -80 $O/files/lipc-lasp.txt
grep -q -i 'LASP_CMD' $O/files/lipc-lasp.txt && echo "KEY|lasp|yes" || echo "KEY|lasp|no"
for prop in LASP_CMD_GET_ASP_DEBUG_INFO LASP_CMD_GET_USER_EQ_INFO; do
  echo "--- get $prop"; wd 6 lipc-get-prop -s com.doppler.lasp $prop | head -c 3000; echo
done
echo "[com.doppler.audiod]"
wd 6 lipc-probe -v com.doppler.audiod > $O/files/lipc-audiod.txt
head -60 $O/files/lipc-audiod.txt
for prop in MainVolume TTSVolume AlarmVolume Mute AllowMic; do
  echo "$prop = $(wd 5 audio_manager_get_prop $prop | tr '\n' ' ')"
done
echo "[com.doppler.buttond]"
wd 6 lipc-probe -v com.doppler.buttond | head -30

h "wake word models and earcons"
for d in /system/local/models/keyword /system/local/models; do
  [ -d $d ] && { echo "--- $d"; ls -la $d; }
done
for m in /system/local/models/keyword/*/*/pryon.manifest; do [ -f "$m" ] && echo "KEY|model|$m"; done
ls -la /system/local/models/keyword/en-*/ALEXA 2>/dev/null
cp /system/local/models/keyword/en-US/ALEXA/kw.cfg.json $O/files/ 2>/dev/null
cp /system/local/models/keyword/en-US/ALEXA/pryon.manifest $O/files/ 2>/dev/null
echo "[downloaded (DAVS) models]"
wd 10 find /data -name pryon.manifest 2>/dev/null | head -20
echo "[earcons]"
ls /system/local/share/earcon/base 2>/dev/null | head -40

h "init: what starts the Alexa client and the satellite trigger echo-dot-assist uses"
for f in $RC; do
  grep -n -E 'PUFFIN_START|audio_mixer\.init|^service (puffin|puffinmrmd|dacd|smarthomed|mixer|shmd|otad|ace_otad|update_engine|btmanagerd|uxeventd|wifisvc|ledcontroller|def_firewall|avahi|oobed)' $f 2>/dev/null | sed "s|^|$f:|"
done
getprop | grep -i -E 'puffin|audio_mixer|oobe|ledcontroller|lpm'

h "stock services echo-dot-assist stops or keeps (empty = not defined on this firmware)"
for s in puffin puffinmrmd dacd smarthomed otad ace_otad update_engine \
         assetmgrd gadgetsd logmgr ace_metricd minerva_service usagestat_protod aceusagestatd trackerd provisionerd adepd sntpd UdssCampSvc fmonitor ace_messaging ahe shs \
         btmanagerd uxeventd oobed_on_boot oobed_on_press oobed_on_no_nw wifisvc \
         mixer shmd ledcontroller acebuttond netmgrd perfmonitord perfrecoveryd avahi-daemon def_firewall rootadb_keeper rootadb_amp; do
  echo "  $s: $(getprop init.svc.$s)"
done

h "users and groups the daemon would run as (puffin, aipc ...)"
ps > $O/files/ps.txt 2>&1
grep -i -E 'PuffinApp|mixer|shmd|ledcontroller|uxevent|btmanager|wifisvc|otad|avahi' $O/files/ps.txt
grep -E '^(puffin|aipc|audio|ace_otad|ledcontroller|net_bt_stack|drmrpc|keystore|dbus|ace_group|ace_kvstore)[:]' /system/etc/passwd /system/etc/group 2>/dev/null
ls -ln /dev/stpbt /dev/trustzone /persist/dha_certificate.pem 2>&1

h "board facts for board.c"
echo "[input devices]"; cat /proc/bus/input/devices
ls -l /dev/input
echo "[key config]"; cat /system/etc/acebutton_config.json 2>/dev/null | head -60
echo "[mute latch]"
for d in /sys/devices/platform /sys/devices/platform/*/ /sys/devices/soc* /sys/devices/soc*/*/; do
  ls -d ${d}*privacy* 2>/dev/null
done
for f in /sys/devices/platform/gpio-privacy/state /sys/devices/platform/gpio-privacy/enable; do
  [ -f $f ] && echo "$f = $(cat $f)"
done
echo "[thermal zones]"; for z in /sys/class/thermal/thermal_zone*; do echo "${z##*/}: $(cat $z/type 2>/dev/null)"; done
echo "[light sensors]"; ls /sys/bus/i2c/devices/0-0039/ /sys/bus/i2c/devices/0-0039/iio:device*/ /sys/bus/i2c/devices/0-0044/ 2>/dev/null
cat /sys/bus/i2c/devices/0-0039/iio:device*/calibrated_lux 2>/dev/null
echo "[LED ring]"; ls -l /sys/bus/i2c/devices/0-003f/ 2>/dev/null; cat /sys/bus/i2c/devices/0-003f/frame 2>/dev/null
echo "[idme entries (names only)]"; ls /proc/idme 2>/dev/null | tr '\n' ' '; echo
echo "[ALSA controls echo-dot-assist touches]"
tinymix 2>/dev/null | grep -i -E 'DAC Playback Volume|PCM Playback Volume|Playback State Device Select'

h "network, firewall, ADB"
ip addr show wlan0 2>/dev/null | grep -E 'inet|link/'
echo "adb port: $(getprop service.adb.tcp.port)  persist: $(getprop persist.adb.tcp.port)  adbd: $(getprop init.svc.adbd)"
ls -l /system/bin/firewall.sh /system/bin/debug_firewall.sh 2>&1
command -v ip6tables >/dev/null && echo "ip6tables: yes" || echo "ip6tables: no"
echo "[iptables -S]"; wd 8 iptables -S
echo "[listening TCP ports (hex :port, state 0A)]"; grep ' 0A ' /proc/net/tcp /proc/net/tcp6 2>/dev/null | head -40
ls -l /system/bin/avahi-daemon 2>&1; ls -la /data/misc/avahi/services 2>&1 | head

h "logcat: mixer / front end / wake word (last 200; full in files/logcat.txt)"
logcat -d -v time > $O/files/logcat.txt 2>&1
grep -i -E 'Mixer_Record|micAsr|AddNewOutput|mixer_streams|Pryon|WakeWord|wwm|lasp|AFE|GenericAFE|beam|Orpheus|AllowMic|DataTrans' $O/files/logcat.txt | tail -200

getprop > $O/files/getprop.txt 2>&1
for f in $RC; do cp $f $O/files/rc$(echo $f | sed 's|/|_|g') 2>/dev/null; done
} > $O/recon.txt 2>&1
rm -f $O/wd.out
echo recon-done
'@

# ---------------- run ----------------
& $adb connect $dev | Out-Null
$who = Sh 'id'
if ("$who" -notmatch 'uid=0') {
    Write-Host "Can't reach the Echo as root at $dev. Got: $who" -ForegroundColor Red
    exit 1
}
Say "Echo: $dev  $(Sh 'getprop ro.boot.slot_suffix')  build $(Sh 'getprop ro.build.version.incremental')" 'Green'

$tmp = Join-Path $out '_push'
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
[IO.File]::WriteAllText((Join-Path $tmp 'ears-recon.sh'), ($recon -replace "`r`n", "`n"))
& $adb -s $dev push (Join-Path $tmp 'ears-recon.sh') "$T/ears-recon.sh" | Out-Null

Write-Host "Read-only recon on the Echo (about a minute; LIPC calls have watchdogs)..." -ForegroundColor Yellow
$reconOut = Sh "sh $T/ears-recon.sh"
if ("$reconOut" -notmatch 'recon-done') { Say "Recon script didn't finish. Output: $reconOut" 'Red' }

$pull = & $adb -s $dev pull $R $out 2>&1
Add-Content -Path $sum -Value ("pull: " + (@($pull | ForEach-Object { "$_" }) | Select-Object -Last 1))
Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
$devDir = Join-Path $out 'ears-recon'
$rt = Join-Path $devDir 'recon.txt'
$lines = @(); if (Test-Path $rt) { $lines = @(Get-Content $rt) } else { Say "(recon.txt didn't come back)" 'Red' }

# ---------------- summary ----------------
Say ""
Say "===== stock binaries vs echo-dot-assist's supported models =====" 'Cyan'
$probe = @{}
foreach ($l in $lines) { if ($l -like 'PROBE|*') { $f = $l.Split('|'); $probe[$f[1]] = @{ Md5 = $f[2]; Size = $f[3] } } }
foreach ($file in @('lib/libmixerAPI.so', 'lib/libpryon.so', 'lib/libasp.so', 'bin/mixer', 'bin/PuffinApp')) {
    $p = $probe[$file]
    if (-not $p) { Say ("  {0,-20} (no answer)" -f $file) 'Yellow'; continue }
    if ($p.Md5 -eq 'missing') { Say ("  {0,-20} MISSING on crumpet" -f $file) 'Red'; continue }
    $match = @($known.Keys | Where-Object { $known[$_][$file] -eq $p.Md5 })
    if ($match.Count) { Say ("  {0,-20} {1,9} bytes  IDENTICAL to {2}" -f $file, $p.Size, ($match -join ', ')) 'Green' }
    else { Say ("  {0,-20} {1,9} bytes  differs from both (md5 {2})" -f $file, $p.Size, $p.Md5) 'Yellow' }
}

Say ""
Say "===== where the front end and wake word live =====" 'Cyan'
$libs = @{}
foreach ($l in $lines) {
    if ($l -like 'KEY|lib|*') {
        $f = $l.Split('|'); $lib = $f[2]; $proc = $f[3]
        if (-not $libs[$lib]) { $libs[$lib] = New-Object System.Collections.Generic.List[string] }
        if (-not $libs[$lib].Contains($proc)) { $libs[$lib].Add($proc) }
    }
}
foreach ($lib in @('libasp.so', 'libpryon.so', 'libWakeWordManager.so', 'libAmazonKWD.so', 'libPryonDetector.so', 'libmixerAPI.so')) {
    $by = if ($libs[$lib]) { $libs[$lib] -join ', ' } else { '(no process)' }
    $col = if ($libs[$lib]) { 'Gray' } else { 'Yellow' }
    Say ("  {0,-24} loaded by: {1}" -f $lib, $by) $col
}
foreach ($lib in ($libs.Keys | Where-Object { $_ -match 'orpheus|alexaaudio|audioCtrl' } | Sort-Object)) {
    Say ("  {0,-24} loaded by: {1}" -f $lib, ($libs[$lib] -join ', '))
}
$lasp  = ($lines | Where-Object { $_ -like 'KEY|lasp|*' } | Select-Object -First 1) -replace '^KEY\|lasp\|', ''
$afe   = @($lines | Where-Object { $_ -like 'KEY|afecfg|*' } | ForEach-Object { $_ -replace '^KEY\|afecfg\|', '' })
$model = @($lines | Where-Object { $_ -like 'KEY|model|*' } | ForEach-Object { $_ -replace '^KEY\|model\|', '' })
$puf   = (($lines | Where-Object { $_ -like 'KEY|puffin|*' } | Select-Object -First 1) -replace '^KEY\|puffin\|', '').Split('|')
Say ("  com.doppler.lasp (front-end controls): {0}" -f $(if ($lasp -eq 'yes') { 'present' } else { 'NOT found' })) $(if ($lasp -eq 'yes') { 'Green' } else { 'Yellow' })
Say ("  audio-algorithms config:  {0}" -f $(if ($afe.Count) { $afe -join ', ' } else { 'not found' }))
Say ("  wake word models:         {0}" -f $(if ($model.Count) { $model -join ', ' } else { 'none under /system/local/models/keyword' }))
Say ("  Alexa client: init.svc.puffin={0}  PuffinApp pid={1}" -f $puf[0], $(if ($puf.Count -gt 1 -and $puf[1]) { $puf[1] } else { '-' }))

Say ""
Say "Copies of the stock binaries: $devDir\libs" 'Gray'
Add-Content -Path $sum -Value ""
Add-Content -Path $sum -Value "################ full on-device recon (recon.txt) ################"
if ($lines.Count) { $lines | Add-Content -Path $sum }

Write-Host ""
Write-Host "Output file:" -ForegroundColor Green
Write-Host "  $sum" -ForegroundColor Green
