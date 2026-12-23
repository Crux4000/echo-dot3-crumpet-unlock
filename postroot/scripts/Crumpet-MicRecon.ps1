# Crumpet-MicRecon.ps1
# Mic ("ears") recon for the rooted Echo Dot 3 (crumpet, mp-prq), over Wi-Fi root ADB.
#
# Part 1 - read-only. Which capture PCMs exist, which are busy, which FireOS process / init
#          service holds them and in what format (channels / rate / bits), what audio libraries
#          that process has loaded, ASoC DAPM routing that is switched on, the mic ADC
#          (tlv320aic3101) registers from the kernel's regmap cache, a tinymix listing, audio
#          config files and logs. No mixer changes, no i2c commands, no services touched,
#          nothing written to flash. Files land in /data/local/tmp/mic-recon only.
# Part 2 - test recordings you can listen to (each plays a short 1 kHz beep on the speaker
#          0.5 s in, so an echo-reference channel - hears the beep, not your voice - stands out):
#   A) from capture PCMs nobody is using (FireOS keeps running).
#   B) ONLY if you answer y: stops the FireOS init service that holds the mics for ~15 s,
#      records them exactly the way FireOS opens them, then starts the service again (also if
#      anything goes wrong). Runtime only, nothing on flash changes. If anything looks stuck
#      afterwards, power-cycling the Echo puts everything back the way it was.
#
# Pcm 3 (AWB_Record) is skipped: recording it while FireOS's mixer uses the write-back path
# (pcm 7) rebooted the Echo on 2026-12-04. In 2B only the mic PCM (TDM) is recorded.
# The script stops if the Echo drops off the network mid-run.
#
# Run:     powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-MicRecon.ps1
# Analyse WAVs already pulled into an earlier run folder (no Echo needed):
#          powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-MicRecon.ps1 -AnalyseDir C:\crumpet\mic-recon-<date>
# Output: C:\crumpet\mic-recon-<date>\mic-recon.txt 
#         C:\crumpet\mic-recon-<date>\listen\        (one WAV per channel, boosted so quiet ones are audible)

param([string]$AnalyseDir)

$ErrorActionPreference = 'Continue'
Remove-Item Function:adb -ErrorAction SilentlyContinue
$adb    = 'adb'
$dev    = '192.168.1.50:5555'
$stamp  = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$out    = "C:\crumpet\mic-recon-$stamp"
$sumName = 'mic-recon.txt'
if ($AnalyseDir) { $out = $AnalyseDir.TrimEnd('\'); $sumName = "mic-analyse-$stamp.txt" }
$listen = Join-Path $out 'listen'
$sum    = Join-Path $out $sumName
$T      = '/data/local/tmp'
$R      = "$T/mic-recon"
New-Item -ItemType Directory -Path $listen -Force | Out-Null
Set-Content -Path $sum -Value "Crumpet mic recon - $stamp $(if ($AnalyseDir) { '(analyse only: ' + $AnalyseDir + ')' })"

function Say([string]$text, [string]$color = 'Gray') {
    Write-Host $text -ForegroundColor $color
    Add-Content -Path $sum -Value $text
}
# (no double quotes inside adb shell strings: Windows PowerShell mangles them)
function Sh([string]$cmd) {
    @(& $adb -s $dev shell $cmd 2>&1 | ForEach-Object { "$_".TrimEnd("`r") })
}

# ---------------- WAV analysis on the PC (fast, compiled) ----------------
Add-Type -Language CSharp -TypeDefinition @'
using System;
using System.IO;
using System.Text;
using System.Globalization;

public static class MicWav {
    static string F(double v) { return double.IsNaN(v) ? "nan" : v.ToString("0.0", CultureInfo.InvariantCulture); }
    static double Db(double v) { return v <= 0 ? -200.0 : 20.0 * Math.Log10(v); }

    // Windows in seconds: f = noise floor (before the beep), t = beep, k = talking.
    public static string Analyze(string path, string outDir, string prefix,
                                 double fA, double fB, double tA, double tB, double kA, double kB) {
        byte[] b = File.ReadAllBytes(path);
        if (b.Length < 44 || Encoding.ASCII.GetString(b, 0, 4) != "RIFF") return "ERR not a WAV (" + b.Length + " bytes)";
        int pos = 12, ch = 0, rate = 0, bits = 0, dataOff = -1; long dataLen = 0;
        while (pos + 8 <= b.Length) {
            string id = Encoding.ASCII.GetString(b, pos, 4);
            long len = BitConverter.ToUInt32(b, pos + 4);
            if (id == "fmt " && pos + 24 <= b.Length) {
                ch = BitConverter.ToInt16(b, pos + 10); rate = BitConverter.ToInt32(b, pos + 12); bits = BitConverter.ToInt16(b, pos + 22);
            } else if (id == "data") {
                dataOff = pos + 8; long rem = b.Length - dataOff;
                dataLen = (len == 0 || len > rem) ? rem : len;   // tinycap killed early leaves size 0
                break;
            }
            if (len > b.Length) break;
            pos += 8 + (int)len + (int)(len & 1);
        }
        if (dataOff < 0 || ch <= 0 || rate <= 0 || (bits != 16 && bits != 24 && bits != 32))
            return "ERR bad header ch=" + ch + " rate=" + rate + " bits=" + bits;
        int bps = bits == 16 ? 2 : 4;   // tinycap keeps 24-bit samples in 4-byte slots
        long frames = dataLen / (bps * ch);
        if (frames < 1) return "ERR no audio frames";
        StringBuilder sb = new StringBuilder();
        sb.AppendLine(string.Format(CultureInfo.InvariantCulture, "INFO\t{0}\t{1}\t{2}\t{3:0.00}", ch, rate, bits, (double)frames / rate));
        double[] x = new double[frames];
        for (int c = 0; c < ch; c++) {
            double peak = 0, sum = 0; bool zero = true;
            for (long i = 0; i < frames; i++) {
                int o = (int)(dataOff + (i * ch + c) * bps);
                double v;
                if (bits == 16) v = BitConverter.ToInt16(b, o) / 32768.0;
                else if (bits == 24) { int r = BitConverter.ToInt32(b, o); r = (r << 8) >> 8; v = r / 8388608.0; }
                else v = BitConverter.ToInt32(b, o) / 2147483648.0;
                x[i] = v; sum += v; if (v != 0) zero = false;
                double a = Math.Abs(v); if (a > peak) peak = a;
            }
            double mean = sum / frames, peakAc = 0;
            for (long i = 0; i < frames; i++) { double a = Math.Abs(x[i] - mean); if (a > peakAc) peakAc = a; }
            double floor = Rms(x, mean, rate, fA, fB), tone = Rms(x, mean, rate, tA, tB), talk = Rms(x, mean, rate, kA, kB);
            double gain = (zero || peakAc <= 0) ? 1.0 : Math.Min(0.5 / peakAc, 1000.0);
            string file = Path.Combine(outDir, string.Format("{0}_ch{1}.wav", prefix, c + 1));
            WriteMono16(file, x, mean, gain, rate);
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture, "CH\t{0}\t{1}\t{2}\t{3}\t{4}\t{5}\t{6}\t{7}\t{8}",
                c + 1, zero ? 1 : 0, F(Db(peak)), F(Db(Math.Abs(mean))), F(Db(floor)), F(Db(tone)), F(Db(talk)), F(Db(gain)), file));
        }
        return sb.ToString();
    }

    static double Rms(double[] x, double mean, int rate, double a, double b) {
        long s = (long)(a * rate), e = Math.Min(x.LongLength, (long)(b * rate));
        if (e - s < rate / 20) return double.NaN;
        double acc = 0;
        for (long i = s; i < e; i++) { double d = x[i] - mean; acc += d * d; }
        return Math.Sqrt(acc / (e - s));
    }

    static void WriteMono16(string path, double[] x, double mean, double gain, int rate) {
        int n = x.Length;
        using (FileStream fs = File.Create(path))
        using (BinaryWriter w = new BinaryWriter(fs)) {
            w.Write(Encoding.ASCII.GetBytes("RIFF")); w.Write(36 + n * 2);
            w.Write(Encoding.ASCII.GetBytes("WAVEfmt ")); w.Write(16); w.Write((short)1); w.Write((short)1);
            w.Write(rate); w.Write(rate * 2); w.Write((short)2); w.Write((short)16);
            w.Write(Encoding.ASCII.GetBytes("data")); w.Write(n * 2);
            for (int i = 0; i < n; i++) {
                double v = (x[i] - mean) * gain * 32767.0;
                if (v > 32767) v = 32767; if (v < -32768) v = -32768;
                w.Write((short)Math.Round(v));
            }
        }
    }
}
'@

function D([string]$s) { if ($s -eq 'nan') { [double]::NaN } else { [double]::Parse($s, [Globalization.CultureInfo]::InvariantCulture) } }
function Kind($zero, $peak, $floor, $tone, $talk) {
    if ($zero -eq '1') { return 'all zeros - empty slot' }
    if ([double]::IsNaN($floor)) { return '? (recording too short)' }
    $dt = $tone - $floor; $dk = $talk - $floor
    if ($dt -ge 15 -and $dk -lt 6) { return 'beep only, not your voice -> echo reference?' }
    if ($dk -ge 6) { return 'LIVE MIC - hears your voice' }
    if ($dt -ge 6) { return 'hears the beep, voice unclear' }
    if ($peak -lt -70) { return 'near silent' }
    return 'noise only'
}

function Show-Recordings([string]$devDir, $names) {
    if ($names.Count) {
        Say ""
        Say "===== recordings (dBFS; floor = before the beep, beep = 0.85-1.55 s, voice = 2.3-6.6 s) =====" 'Cyan'
    }
    foreach ($name in $names) {
        $wav = Join-Path $devDir "wav\$name.wav"
        if (-not (Test-Path $wav)) { Say "  ${name}: no WAV came back"; continue }
        $res = [MicWav]::Analyze($wav, $listen, $name, 0.05, 0.45, 0.85, 1.55, 2.3, 6.6)
        $lines = @($res -split "`r?`n" | Where-Object { $_ })
        if ($lines[0] -like 'ERR*') { Say "  ${name}: $($lines[0])"; continue }
        foreach ($l in $lines) {
            $f = $l.Split("`t")
            if ($f[0] -eq 'INFO') {
                Say ("  {0}: {1} ch, {2} Hz, {3}-bit, {4} s" -f $name, $f[1], $f[2], $f[3], $f[4]) 'Green'
                Say "     ch    peak   floor    beep   voice   verdict"
            } elseif ($f[0] -eq 'CH') {
                $k = Kind $f[2] (D $f[3]) (D $f[5]) (D $f[6]) (D $f[7])
                Say ("     {0,-3} {1,6}  {2,6}  {3,6}  {4,6}   {5}" -f $f[1], $f[3], $f[5], $f[6], $f[7], $k)
            }
        }
    }
}

if ($AnalyseDir) {
    $devDir = Join-Path $out 'mic-recon'
    if (-not (Test-Path (Join-Path $devDir 'wav'))) { $devDir = $out }
    $names = @(Get-ChildItem (Join-Path $devDir 'wav\*.wav') -ErrorAction SilentlyContinue |
               Where-Object { $_.BaseName -notlike 'probe-*' } | ForEach-Object { $_.BaseName })
    if (-not $names.Count) { Say "No recordings found under $devDir\wav" 'Red'; exit 1 }
    Show-Recordings $devDir $names
    Write-Host ""
    Write-Host "Have a listen: one WAV per channel in" -ForegroundColor Cyan
    Write-Host "  $listen" -ForegroundColor Cyan
    Write-Host "Output file:" -ForegroundColor Green
    Write-Host "  $sum" -ForegroundColor Green
    exit 0
}

function Alive { "$(Sh 'echo crumpet-alive')" -match 'crumpet-alive' }
$dead = $false

& $adb connect $dev | Out-Null
$who = Sh 'id'
if ("$who" -notmatch 'uid=0') {
    Write-Host "Can't reach the Echo as root at $dev. Got: $who" -ForegroundColor Red
    exit 1
}

# ---------------- on-device recon (read-only) ----------------
$recon = @'
#!/system/bin/sh
# crumpet mic recon - reads /proc, /sys, debugfs, config files and logs.
# Writes only under /data/local/tmp/mic-recon. No mixer changes, no i2c, no services touched.
O=/data/local/tmp/mic-recon
BB=/sbin/root-adb/busybox
[ -x $BB ] || BB=
if [ -n "$BB" ]; then   # prefer busybox for text tools when it has them (FireOS toolbox varies)
  for a in cut head tail sed sort tr wc tee grep; do
    $BB --list 2>/dev/null | grep -qx $a && eval "$a() { $BB $a \"\$@\"; }"
  done
fi
rm -rf $O; mkdir -p $O/files $O/wav
h() { echo; echo "===== $* ====="; }
grep -q ' /sys/kernel/debug ' /proc/mounts || mount -t debugfs none /sys/kernel/debug 2>/dev/null
RC=$(ls /init*.rc /system/etc/init/*.rc /vendor/etc/init/*.rc /system/vendor/etc/init/*.rc 2>/dev/null)
exe_of() { ls -l /proc/$1/exe 2>/dev/null | sed 's/.*-> //'; }
svc_of() {   # binary path -> init service name; shells / app_process can't be mapped this way
  case "$1" in ''|*/sh|*/mksh|*/busybox|*app_process*) return ;; esac
  for f in $RC; do grep -E "^service [^ ]+ $1( |\$)" $f 2>/dev/null; done | head -1 | cut -d' ' -f2
}
cmd_of() {
  if [ -n "$BB" ]; then $BB tr '\000' ' ' < /proc/$1/cmdline 2>/dev/null; else cat /proc/$1/cmdline 2>/dev/null; fi
}
{
h device
id
echo "slot: $(getprop ro.boot.slot_suffix)   build: $(getprop ro.build.version.incremental)"
echo "uptime: $(cat /proc/uptime)"
echo "busybox: ${BB:-none}"
for t in tinycap tinymix tinypcminfo tinyplay; do echo "$t: $(ls /system/bin/$t /system/xbin/$t 2>/dev/null | head -1)"; done

h sound cards and PCMs
cat /proc/asound/cards
cat /proc/asound/pcm
h /dev/snd
ls -l /dev/snd

h capture PCMs
: > $O/capture.txt
for d in /proc/asound/card0/pcm*c; do
  n=${d#/proc/asound/card0/pcm}; n=${n%c}
  id=$(grep '^id:' $d/info | cut -d' ' -f2-)
  st=$(head -1 $d/sub0/status); st=${st#state: }
  hw=$d/sub0/hw_params
  fmt=$(grep '^format:' $hw | cut -d' ' -f2)
  chn=$(grep '^channels:' $hw | cut -d' ' -f2)
  rt=$(grep '^rate:' $hw | cut -d' ' -f2)
  echo "$n|$id|$st|$chn|$rt|$fmt" >> $O/capture.txt
  echo "--- pcm $n ($id): $st  ${chn:--} ch  ${rt:--} Hz  ${fmt:--}"
  echo "[info]"; cat $d/info
  echo "[status]"; cat $d/sub0/status
  echo "[hw_params]"; cat $hw
  echo "[sw_params]"; cat $d/sub0/sw_params
done
h playback PCM states
for d in /proc/asound/card0/pcm*p; do echo "$d: $(grep '^id:' $d/info | cut -d' ' -f2-) - $(head -1 $d/sub0/status)"; done

h "tinypcminfo (capture side, free PCMs only; 3 s watchdog)"
# Opening a PCM someone else holds doesn't fail on this kernel, it waits forever.
# So only ask about free ones, and kill it if it still blocks.
for n in $(grep '|closed|' $O/capture.txt | cut -d'|' -f1); do
  echo "--- pcm $n"
  tinypcminfo -D 0 -d $n > $O/tpi.txt 2>&1 &
  P=$!; i=0
  while kill -0 $P 2>/dev/null && [ $i -lt 3 ]; do sleep 1; i=$((i+1)); done
  kill -9 $P 2>/dev/null && echo "(blocked - something holds this device; skipped)"
  sed -n '/PCM in/,$p' $O/tpi.txt
done

h processes holding sound devices
: > $O/holders.txt
for p in /proc/[0-9]*; do
  pid=${p#/proc/}
  nodes=$(ls -l $p/fd 2>/dev/null | grep /dev/snd/ | sed 's/.*-> //' | sort -u)
  [ -n "$nodes" ] || continue
  comm=$(cat $p/comm 2>/dev/null); exe=$(exe_of $pid)
  ppid=$(grep '^PPid:' $p/status | sed 's/[^0-9]//g')
  svc=$(svc_of "$exe"); via=own-binary
  if [ -z "$svc" ] && [ -n "$ppid" ] && [ "$ppid" != 1 ]; then
    svc=$(svc_of "$(exe_of $ppid)"); [ -n "$svc" ] && via=parent-$ppid
  fi
  echo "--- pid $pid ($comm)  exe $exe  ppid $ppid ($(cat /proc/$ppid/comm 2>/dev/null))"
  echo "    init service: ${svc:-not found} ($via)  state: $(getprop init.svc.$svc)"
  echo "    cmdline: $(cmd_of $pid)"
  echo "    context: $(cat $p/attr/current 2>/dev/null)"
  for nd in $nodes; do echo "    holds $nd"; echo "$pid|$comm|$exe|$nd|$svc" >> $O/holders.txt; done
  echo "    audio-ish libraries loaded:"
  grep '\.so' $p/maps 2>/dev/null | sed 's/.* //' | sort -u \
    | grep -i -E 'audio|alsa|mic|aec|beam|wake|pryon|sensory|far|front|dsp|voice|puffin|mixer|avs|spot|vad|kws' | sed 's/^/      /'
done

h init services
getprop | grep 'init.svc.'
h service definitions in rc files
for f in $RC; do grep -n '^service ' $f | sed "s|^|$f:|"; cp $f $O/files/rc$(echo $f | sed 's|/|_|g') 2>/dev/null; done

h ASoC dais / codecs / platforms
for f in dais codecs platforms; do echo "[$f]"; cat /sys/kernel/debug/asoc/$f 2>/dev/null; done
h DAPM widgets switched ON right now
for f in /sys/kernel/debug/asoc/*/dapm/* /sys/kernel/debug/asoc/*/*/dapm/*; do
  [ -f "$f" ] || continue
  case "$(head -1 "$f")" in *": On"*) echo "--- ${f#/sys/kernel/debug/asoc/}"; cat "$f";; esac
done
for f in /sys/kernel/debug/asoc/*/dapm/* /sys/kernel/debug/asoc/*/*/dapm/*; do
  [ -f "$f" ] && echo "$(head -1 "$f")    [${f#/sys/kernel/debug/asoc/}]"
done > $O/files/dapm-all.txt

h i2c devices
for d in /sys/bus/i2c/devices/*; do echo "${d##*/}: $(cat $d/name 2>/dev/null)"; done
h "regmap caches (mic ADCs inline; audio front end to files)"
ls /sys/kernel/debug/regmap
for r in /sys/kernel/debug/regmap/*; do
  b=${r##*/}
  case $b in 1-*) continue ;; esac   # bus 1 = CPU core regulator: leave it alone, even for reads
  case $b in
    0-0018*|0-001a*) echo "--- $b ($(cat $r/name 2>/dev/null))"; cat $r/registers 2>/dev/null | tee $O/files/regmap_$b.txt ;;
    *audio*|*afe*|*AFE*|*codec*) echo "--- $b ($(cat $r/name 2>/dev/null)) -> files/regmap_$b.txt"; cat $r/registers > $O/files/regmap_$b.txt 2>&1 ;;
  esac
done

h "tinymix (read-only listing; capture-related lines here, full list in files/tinymix.txt)"
tinymix > $O/files/tinymix.txt 2>&1
grep -i -E 'tdm|mic|adc|pga|capture|record|awb|vul|ul[0-9]|adda|aic|i2s' $O/files/tinymix.txt

h "audio-related config files (copied to files/)"
ls -l /system/etc /system/vendor/etc 2>/dev/null | grep -i -E 'audio|mic|wake|avs|pryon|aec|beam|far|mixer'
for f in /system/etc/* /system/vendor/etc/*; do
  [ -f "$f" ] || continue
  case "$f" in *.conf|*.xml|*.json|*.cfg|*.ini|*.txt) ;; *) continue ;; esac
  if grep -q -i -E 'tdm|mic|capture|beam|aec|audio|wakeword|frontend' "$f" 2>/dev/null; then
    cp "$f" "$O/files/cfg$(echo $f | sed 's|/|_|g')" 2>/dev/null && echo "$f"
  fi
done

h "logcat, audio-related (last 200 lines; full log in files/logcat.txt)"
logcat -d -v time > $O/files/logcat.txt 2>&1
grep -i -E 'audio|mic|capture|pcm|tinyalsa|AudioMixer|puffin|wakeword|aec|beam|tdm' $O/files/logcat.txt | tail -200
h "dmesg, audio-related (last 150 lines; full in files/dmesg.txt)"
dmesg > $O/files/dmesg.txt 2>&1
grep -i -E 'aic3|tdm|capture|pcm|asoc|afe|mic' $O/files/dmesg.txt | tail -150

h loose end: rootadb-amp lines in logcat
echo "oldest main-log line: $(head -2 $O/files/logcat.txt | tail -1)"
echo "uptime s: $(cut -d' ' -f1 /proc/uptime)"
logcat -d -b all -v time -s rootadb-amp 2>&1 | tail -20
echo "init.svc.rootadb_amp=$(getprop init.svc.rootadb_amp)  init.svc.rootadb_keeper=$(getprop init.svc.rootadb_keeper)"

ps > $O/files/ps.txt 2>&1
getprop > $O/files/getprop.txt 2>&1
} > $O/recon.txt 2>&1
echo recon-done
'@

# ---------------- on-device capture helper ----------------
$capSh = @'
#!/system/bin/sh
# mic-cap.sh <out.wav> <pcm device> <channels> <rate> <bits> <seconds> [beep|-]
# Records card 0 with tinycap for <seconds>. With "beep", plays mic-beep.wav on the speaker
# (card 0 / device 6, the amp shim switches the amp on) 0.5 s in.
W=$1; D=$2; C=$3; R=$4; B=$5; S=$6
L=${W%.wav}.log
BB=/sbin/root-adb/busybox
if [ -x $BB ]; then SL="$BB sleep"; else SL=sleep; fi
rm -f $W $L
/system/bin/tinycap $W -D 0 -d $D -c $C -r $R -b $B > $L 2>&1 &
P=$!
if [ "$7" = beep ]; then
  ( $SL 0.5; /system/bin/tinyplay /data/local/tmp/mic-beep.wav -D 0 -d 6 >/dev/null 2>&1 ) &
fi
$SL $S
kill -INT $P 2>/dev/null
n=0
while kill -0 $P 2>/dev/null && [ $n -lt 20 ]; do $SL 0.1 2>/dev/null || sleep 1; n=$((n+1)); done
if kill -0 $P 2>/dev/null; then kill -9 $P; echo "tinycap had to be killed (WAV header may be incomplete)" >> $L; fi
wait
echo "bytes: $(cat $W 2>/dev/null | wc -c)" >> $L
'@

# ---------------- beep: 1.2 s, 1 kHz, -14 dBFS, 48 kHz stereo ----------------
function New-Beep([string]$path) {
    $rate = 48000; $ch = 2; $amp = 6554; $secs = 1.2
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
        $s = [int16]([math]::Round($amp * $g * [math]::Sin(2 * [math]::PI * 1000 * $i / $rate)))
        $bw.Write($s); $bw.Write($s)
    }
    $bw.Close(); $fs.Close()
}


function Bits([string]$fmt) { switch -regex ($fmt) { '^S16' { 16 } '^S24' { 24 } '^S32' { 32 } default { 0 } } }
function SafeName([string]$s) { $s -replace '[^A-Za-z0-9_-]', '_' }
function CapCmd([string]$name, $n, $ch, $rate, $bits, $secs, [bool]$beep) {
    $flag = '-'; if ($beep) { $flag = 'beep' }
    "sh $T/mic-cap.sh $R/wav/$name.wav $n $ch $rate $bits $secs $flag"
}
function CapLog([string]$name) { Sh "cat $R/wav/$name.log" }
function CapBytes($log) {
    $b = 0; foreach ($l in $log) { if ($l -match '^bytes:\s*(\d+)') { $b = [long]$matches[1] } }; $b
}
function CapErr($log) { ($log | Where-Object { $_ -and $_ -notmatch '^(bytes|file):' } | Select-Object -Last 1) }

# ---------------- Part 1: read-only recon ----------------
$tmp = Join-Path $out '_push'
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
[IO.File]::WriteAllText((Join-Path $tmp 'mic-recon.sh'), ($recon -replace "`r`n", "`n"))
[IO.File]::WriteAllText((Join-Path $tmp 'mic-cap.sh'), ($capSh -replace "`r`n", "`n"))
New-Beep (Join-Path $tmp 'mic-beep.wav')
& $adb -s $dev push (Join-Path $tmp 'mic-recon.sh') "$T/mic-recon.sh" | Out-Null
& $adb -s $dev push (Join-Path $tmp 'mic-cap.sh') "$T/mic-cap.sh" | Out-Null
& $adb -s $dev push (Join-Path $tmp 'mic-beep.wav') "$T/mic-beep.wav" | Out-Null

Write-Host "Part 1: read-only recon on the Echo (about 30 s)..." -ForegroundColor Yellow
$reconOut = Sh "sh $T/mic-recon.sh"
Add-Content -Path $sum -Value ("recon script output: " + ($reconOut -join ' / '))
Add-Content -Path $sum -Value ("on the Echo: " + ((Sh "ls -l $R $R/capture.txt $R/recon.txt") -join ' / '))
if ("$reconOut" -notmatch 'recon-done') {
    Say "Recon script didn't finish. Output: $reconOut" 'Red'
}

$caps = @()
foreach ($l in (Sh "cat $R/capture.txt")) {
    $f = $l.Split('|'); if ($f.Count -lt 6) { continue }
    $n = $f[0] -as [int]; if ($null -eq $n) { continue }
    $caps += [pscustomobject]@{ N = $n; Id = $f[1]; State = $f[2]; Ch = $f[3]; Rate = $f[4]; Fmt = $f[5] }
}
$holders = @()
foreach ($l in (Sh "cat $R/holders.txt")) {
    $f = $l.Split('|'); if ($f.Count -lt 5) { continue }
    $holders += [pscustomobject]@{ Pid = $f[0]; Comm = $f[1]; Exe = $f[2]; Node = $f[3]; Svc = $f[4] }
}

Say ""
Say "===== capture PCMs (card 0) =====" 'Cyan'
foreach ($c in $caps) {
    $node = "/dev/snd/pcmC0D$($c.N)c"
    $h = @($holders | Where-Object { $_.Node -eq $node } | ForEach-Object {
        $s = $_.Svc; if (-not $s) { $s = 'no init service found' }
        "$($_.Comm) pid $($_.Pid) [$s]" })
    $line = '  pcm {0,-2} {1,-24} {2,-9}' -f $c.N, $c.Id, $c.State
    if ($c.State -ne 'closed') { $line += ' {0} ch, {1} Hz, {2}' -f $c.Ch, $c.Rate, $c.Fmt }
    if ($h.Count) { $line += '  <- held by ' + ($h -join ', ') }
    Say $line
}
$otherSnd = @($holders | Where-Object { $_.Node -notmatch 'c$' } | Select-Object -ExpandProperty Comm -Unique)
if ($otherSnd.Count) { Say ("  (also holding playback/control nodes: " + ($otherSnd -join ', ') + ')') }

$hasCap = "$(Sh '[ -x /system/bin/tinycap ] && echo has-tinycap')" -match 'has-tinycap'
if (-not $hasCap) {
    Say "No /system/bin/tinycap on the Echo, so no test recordings this round." 'Red'
}

# ---------------- Part 2A: free capture PCMs ----------------
$recorded = @()
if ($hasCap) {
    $free = @($caps | Where-Object { $_.State -eq 'closed' -and $_.Id -notmatch 'BT|AWB' })
    $combos = '8 16000 32', '4 16000 32', '4 16000 16', '2 16000 16', '8 48000 32', '4 48000 32', '2 48000 16', '1 16000 16'
    $workA = @()
    if ($free.Count) {
        Say ""
        Say "===== Part 2A: probing capture PCMs nobody is using =====" 'Cyan'
        foreach ($c in $free) {
            if ($dead) { break }
            $hit = $null; $last = ''
            foreach ($combo in $combos) {
                $p = $combo.Split(' ')
                Sh (CapCmd "probe-d$($c.N)" $c.N $p[0] $p[1] $p[2] 1 $false) | Out-Null
                $log = CapLog "probe-d$($c.N)"
                $bytes = CapBytes $log
                Add-Content -Path $sum -Value ("    probe pcm {0} {1} ch {2} Hz {3}-bit: {4} bytes {5}" -f $c.N, $p[0], $p[1], $p[2], $bytes, (CapErr $log))
                if (-not (Alive)) { $dead = $true; Say "  The Echo dropped off the network during that probe - stopping here." 'Red'; break }
                if ($bytes -gt 4000) { $hit = $p; break }
                if ($bytes -gt 0) { $last = 'opens but no audio arrives (nothing routed to it)' } else { $last = CapErr $log }
            }
            if ($hit) {
                Say ("  pcm {0} {1}: records at {2} ch, {3} Hz, {4}-bit" -f $c.N, $c.Id, $hit[0], $hit[1], $hit[2]) 'Green'
                $workA += [pscustomobject]@{ N = $c.N; Id = $c.Id; Ch = $hit[0]; Rate = $hit[1]; Bits = $hit[2] }
            } else {
                Say ("  pcm {0} {1}: no format worked ({2})" -f $c.N, $c.Id, $last)
            }
        }
    }
    foreach ($w in $workA) {
        if ($dead) { break }
        $name = SafeName "A-pcm$($w.N)-$($w.Id)"
        Write-Host ""
        Write-Host "Recording pcm $($w.N) ($($w.Id)) for 7 s. A beep plays first." -ForegroundColor Yellow
        Write-Host "Stay quiet during the beep, then count to five out loud, normal voice, about 1 m from the Echo." -ForegroundColor Yellow
        Read-Host "Press Enter to start" | Out-Null
        Sh (CapCmd $name $w.N $w.Ch $w.Rate $w.Bits 7 $true) | Out-Null
        $log = CapLog $name
        Add-Content -Path $sum -Value ("  {0}: {1} bytes {2}" -f $name, (CapBytes $log), (CapErr $log))
        $recorded += $name
        if (-not (Alive)) { $dead = $true; Say "  The Echo dropped off the network during $name - stopping here." 'Red' }
    }
}

# ---------------- Part 2B: the mics FireOS holds (only with a yes) ----------------
if ($hasCap -and -not $dead) {
    $busy = @($caps | Where-Object { $_.State -ne 'closed' -and $_.Id -notmatch 'BT|AWB' -and (Bits $_.Fmt) -gt 0 -and ($_.Ch -as [int]) -gt 0 })
    if ($busy.Count) {
        Say ""
        Say "===== Part 2B: the capture PCMs FireOS is holding =====" 'Cyan'
        $nodes = @($busy | ForEach-Object { "/dev/snd/pcmC0D$($_.N)c" })
        $hb = @($holders | Where-Object { $nodes -contains $_.Node })
        $deny = '^(adbd|rootadb_\w+|netd|wpa_supplicant|p2p_supplicant|dhcpcd\w*|zygote\w*|servicemanager|surfaceflinger|vold|logd|ueventd|healthd|lmkd|keystore|installd|debuggerd\w*|console|ril-daemon|bluetoothd?)$'
        $svcs = @($hb | ForEach-Object { $_.Svc } | Where-Object { $_ } | Sort-Object -Unique)
        $why = ''
        if (-not $hb.Count) { $why = 'the PCMs are open but no process holding them was found' }
        elseif (@($hb | Where-Object { -not $_.Svc }).Count) { $why = 'a holder (' + (($hb | Where-Object { -not $_.Svc } | ForEach-Object { "$($_.Comm) pid $($_.Pid)" }) -join ', ') + ') is not a plain init service' }
        elseif (@($svcs | Where-Object { $_ -match $deny }).Count) { $why = 'the holder is a core service (' + (($svcs | Where-Object { $_ -match $deny }) -join ', ') + ') that is not safe to stop' }

        if ($why) {
            Say "  Skipping the FireOS-mic recording: $why. The recon file has the details for next round." 'Yellow'
        } else {
            $svcList = $svcs -join ', '
            Write-Host ""
            Write-Host "FireOS init service(s) [$svcList] hold the mic PCM(s): $(($busy | ForEach-Object { "pcm $($_.N) $($_.Id)" }) -join ', ')." -ForegroundColor Yellow
            Write-Host "To record them I'd stop [$svcList] for about 15 s, record 7 s, then start it again." -ForegroundColor Yellow
            Write-Host "Runtime only, nothing on flash changes. Worst case, power-cycle the Echo." -ForegroundColor Yellow
            $ans = Read-Host "Do it? (y/n)"
            Add-Content -Path $sum -Value "  Stop [$svcList] for a recording: user answered '$ans'"
            if ($ans -match '^[yY]') {
                Write-Host "Same drill: stay quiet during the beep, then count to five out loud." -ForegroundColor Yellow
                Read-Host "Press Enter to start" | Out-Null
                $first = $busy | Sort-Object { [int]$_.Ch } -Descending | Select-Object -First 1
                try {
                    foreach ($s in $svcs) { Sh "stop $s" | Out-Null }
                    if (-not (Alive)) { $dead = $true; Say "  The Echo dropped off the network as soon as [$svcList] stopped - FireOS treats it as essential." 'Red' }
                    if (-not $dead) {
                    $statusCmd = ($busy | ForEach-Object { "head -1 /proc/asound/card0/pcm$($_.N)c/sub0/status" }) -join '; '
                    $deadline = (Get-Date).AddSeconds(8)
                    do {
                        Start-Sleep -Milliseconds 500
                        $st = @(Sh $statusCmd | Where-Object { $_ })
                        $allClosed = -not @($st | Where-Object { $_ -ne 'closed' }).Count
                    } until ($allClosed -or (Get-Date) -gt $deadline)
                    Say ("  after stop, PCM states: " + ($st -join ', '))
                    $jobs = @()
                    foreach ($b in $busy) {
                        $name = SafeName "B-pcm$($b.N)-$($b.Id)"
                        $jobs += (CapCmd $name $b.N $b.Ch $b.Rate (Bits $b.Fmt) 7 ($b.N -eq $first.N)) + ' &'
                        $recorded += $name
                    }
                    Sh (($jobs -join ' ') + ' wait') | Out-Null
                    foreach ($b in $busy) {
                        $name = SafeName "B-pcm$($b.N)-$($b.Id)"
                        $log = CapLog $name
                        Add-Content -Path $sum -Value ("  {0}: {1} bytes {2}" -f $name, (CapBytes $log), (CapErr $log))
                    }
                    }
                } finally {
                    foreach ($s in $svcs) { Sh "start $s" | Out-Null }
                }
                Start-Sleep -Seconds 3
                foreach ($s in $svcs) { Say ("  {0} after restart: {1}" -f $s, "$(Sh "getprop init.svc.$s")") }
                Say ("  rootadb_keeper: {0}   rootadb_amp: {1}" -f "$(Sh 'getprop init.svc.rootadb_keeper')", "$(Sh 'getprop init.svc.rootadb_amp')")
            }
        }
    }
}

# ---------------- pull everything and analyse ----------------
if ($dead) { Say "The Echo went offline. Once it's back, pull with:  & '$adb' -s $dev pull $R $out   then run this script with -AnalyseDir $out" 'Yellow' }
$pull = & $adb -s $dev pull $R $out 2>&1
Add-Content -Path $sum -Value ("pull: " + (@($pull | ForEach-Object { "$_" }) -join ' / '))
$devDir = Join-Path $out 'mic-recon'
if (-not (Test-Path (Join-Path $devDir 'recon.txt'))) { $devDir = $out }
Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue

Show-Recordings $devDir $recorded

Add-Content -Path $sum -Value ""
Add-Content -Path $sum -Value "################ full on-device recon (recon.txt) ################"
$rt = Join-Path $devDir 'recon.txt'
if (Test-Path $rt) { Get-Content $rt | Add-Content -Path $sum } else { Add-Content -Path $sum -Value "(recon.txt didn't come back)" }

Write-Host ""
if ($recorded.Count) {
    Write-Host "Have a listen: one WAV per channel in" -ForegroundColor Cyan
    Write-Host "  $listen" -ForegroundColor Cyan
    Write-Host "(each is boosted so quiet channels are audible; the table above has the real levels)" -ForegroundColor Cyan
}
Write-Host "Output file:" -ForegroundColor Green
Write-Host "  $sum" -ForegroundColor Green
