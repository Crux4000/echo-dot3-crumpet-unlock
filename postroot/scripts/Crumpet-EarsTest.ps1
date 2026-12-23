# Crumpet-EarsTest.ps1
# Handover step 4a: does echo-dot-assist's audio + wake-word path work on crumpet, before anything is installed?
# Background: see the README. crumpet's libmixerAPI.so and libpryon.so are
# byte-identical to radar's (Echo 2), so echo-dot-assist's radar build of its test tools runs against them as is.
#
# On the PC:
#   - fetches echo-dot-assist's otatool.py, release key and test audio, pinned at commit 17b6380 (sha256 checked)
#   - fetches the newest signed radar bundle (hassmic-radar.bundle + .sig) from echo-dot-assist's GitHub releases,
#     verifies the signature against that pinned release key, and unpacks it (otatool.py install)
#   - takes mixcap, pryon_test and runas out of it
# On the Echo (Wi-Fi root ADB), everything in /data/local/tmp/ears-test only, nothing on flash:
#   1. OTA check (read-only): queued update? update_engine run? otad state and log
#   2. Amazon's wake-word engine on a known recording ("Alexa" in espeak): does libpryon detect it on crumpet?
#   3. stops the Alexa client (puffin, puffinmrmd, dacd, smarthomed) - runtime only
#   4. which mixer stream hassmic can read: micAsr (what hassmic opens) or micMultiChAsr (what PuffinApp opens)
#   5. 12 s live recording of that stream while you talk (beep on the speaker = start talking), then the wake word
#      engine runs over it: does it hear you say "Alexa"?
#   6. starts the Alexa client again - always, also if anything fails or you press Ctrl+C. A power cycle also does it.
#
# Run:     powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-EarsTest.ps1
# Output:  C:\crumpet\ears-test-<date>\ears-test.txt  
#          C:\crumpet\ears-test-<date>\listen\         (the recordings as WAVs)

$ErrorActionPreference = 'Continue'
Remove-Item Function:adb -ErrorAction SilentlyContinue
$adb    = 'adb'
$dev    = '192.168.1.50:5555'
$repo   = 'C:\crumpet\twrp-upstream'
$stamp  = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$out    = "C:\crumpet\ears-test-$stamp"
$sum    = Join-Path $out 'ears-test.txt'
$listen = Join-Path $out 'listen'
$eda    = Join-Path $out 'echo-dot-assist'
$D      = '/data/local/tmp/ears-test'
New-Item -ItemType Directory -Path $listen, $eda -Force | Out-Null
Set-Content -Path $sum -Value "Crumpet ears test - $stamp"

$EdaRepo  = 'Gamer92000/echo-dot-assist'
$PIN  = '17b63803410ad6abf910482696ed9eb7add8cc6a'
$pinned = [ordered]@{
    'scripts/otatool.py'        = '8a1edde7fe1ade1a5e16d8e7e17a1df84753f3bf45a4ff9c5536b1ceddc8f1ea'
    'keys/release.pub'          = '783f548e1c1e38fbd7f903e5343cf719ead0b1d5b3405a80a001eb73beec6767'
    'testdata/alexa_espeak.raw' = '8df28d48563e2794c1ec913784b54849e7cd5d485fd8243a0ed224b0e251fefc'
}
# the stock Alexa client's own ids (ears recon 2026-12-04): user puffin, effective group 2901 (aipc: the mixer only
# records for it) first, then PuffinApp's supplementary groups. Numbers, so name lookups can't get in the way.
$runas  = "$D/runas puffin 2901,1000,1005,1017,1026,1038,2000,2001,3003,5002,5003,5014,5102"
$alexa  = @('puffin', 'puffinmrmd', 'dacd', 'smarthomed')

function Say([string]$text, [string]$color = 'Gray') {
    Write-Host $text -ForegroundColor $color
    Add-Content -Path $sum -Value $text
}
function Log($lines) { foreach ($l in @($lines)) { Add-Content -Path $sum -Value "    $l" } }
# (no double quotes inside adb shell strings: Windows PowerShell mangles them)
function Sh([string]$cmd) {
    @(& $adb -s $dev shell $cmd 2>&1 | ForEach-Object { "$_".TrimEnd("`r") })
}
function Fail([string]$why) { Say $why 'Red'; Write-Host "Output file:  $sum" -ForegroundColor Green; exit 1 }

# ---------------- WAV helpers on the PC ----------------
Add-Type -Language CSharp -TypeDefinition @'
using System;
using System.IO;
using System.Text;
using System.Globalization;

public static class EarsWav {
    static string F(double v) { return double.IsNaN(v) ? "nan" : v.ToString("0.0", CultureInfo.InvariantCulture); }
    static double Db(double v) { return v <= 0 ? -200.0 : 20.0 * Math.Log10(v); }

    // raw s16le interleaved -> one WAV with all channels, plus one raw mono file per channel; returns level lines
    public static string Split(string raw, int ch, int rate, string wavOut, string monoPrefix,
                               double fA, double fB, double tA, double tB, double kA, double kB) {
        byte[] b = File.ReadAllBytes(raw);
        int frames = b.Length / (2 * ch);
        if (frames < 1) return "ERR empty";
        using (FileStream fs = File.Create(wavOut))
        using (BinaryWriter w = new BinaryWriter(fs)) {
            int len = frames * ch * 2;
            w.Write(Encoding.ASCII.GetBytes("RIFF")); w.Write(36 + len);
            w.Write(Encoding.ASCII.GetBytes("WAVEfmt ")); w.Write(16); w.Write((short)1); w.Write((short)ch);
            w.Write(rate); w.Write(rate * ch * 2); w.Write((short)(ch * 2)); w.Write((short)16);
            w.Write(Encoding.ASCII.GetBytes("data")); w.Write(len);
            w.Write(b, 0, len);
        }
        StringBuilder sb = new StringBuilder();
        sb.AppendLine(string.Format(CultureInfo.InvariantCulture, "INFO\t{0}\t{1:0.00}", ch, (double)frames / rate));
        for (int c = 0; c < ch; c++) {
            short[] x = new short[frames];
            double peak = 0; bool zero = true;
            for (int i = 0; i < frames; i++) {
                x[i] = BitConverter.ToInt16(b, (i * ch + c) * 2);
                if (x[i] != 0) zero = false;
                double a = Math.Abs(x[i] / 32768.0); if (a > peak) peak = a;
            }
            if (monoPrefix != null) {
                using (FileStream fs = File.Create(monoPrefix + "-ch" + (c + 1) + ".raw"))
                using (BinaryWriter w = new BinaryWriter(fs)) { foreach (short s in x) w.Write(s); }
            }
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture, "CH\t{0}\t{1}\t{2}\t{3}\t{4}\t{5}",
                c + 1, zero ? 1 : 0, F(Db(peak)), F(Db(Rms(x, rate, fA, fB))), F(Db(Rms(x, rate, tA, tB))), F(Db(Rms(x, rate, kA, kB)))));
        }
        return sb.ToString();
    }

    static double Rms(short[] x, int rate, double a, double b) {
        long s = (long)(a * rate), e = Math.Min(x.LongLength, (long)(b * rate));
        if (e - s < rate / 20) return double.NaN;
        double mean = 0; for (long i = s; i < e; i++) mean += x[i]; mean /= (e - s);
        double acc = 0; for (long i = s; i < e; i++) { double d = (x[i] - mean) / 32768.0; acc += d * d; }
        return Math.Sqrt(acc / (e - s));
    }
}
'@

# beep: 0.6 s, 1 kHz, -14 dBFS, 48 kHz stereo (the start-talking cue; also shows how much echo the front end removes)
function New-Beep([string]$path) {
    $rate = 48000; $ch = 2; $amp = 6554; $secs = 0.6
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

function Show-Levels([string]$name, [string]$res) {
    $lines = @($res -split "`r?`n" | Where-Object { $_ })
    if ($lines[0] -like 'ERR*') { Say "  ${name}: $($lines[0])" 'Yellow'; return }
    foreach ($l in $lines) {
        $f = $l.Split("`t")
        if ($f[0] -eq 'INFO') { Say ("  {0}: {1} ch, {2} s   (dBFS: floor 0-0.9 s, beep 1.0-1.6 s, you 2-12 s)" -f $name, $f[1], $f[2]) }
        else { Say ("     ch{0}  peak {1,6}  floor {2,6}  beep {3,6}  you {4,6}{5}" -f $f[1], $f[3], $f[4], $f[5], $f[6], $(if ($f[2] -eq '1') { '   ALL ZEROS' } else { '' })) }
    }
}

function Pryon([string]$file) {
    $r = Sh "sh $D/wd.sh 60 $D/pryon_test -x 4 $file 2>$D/pryon.log"
    Log $r
    Log (Sh "grep -i -E 'error|fail|-> [1-9]' $D/pryon.log | head -10")
    $acc = @($r | Where-Object { $_ -match '^RESULT .*type=2' })
    $near = @($r | Where-Object { $_ -match '^RESULT .*type=0' })
    foreach ($a in $acc) { if ($a -match 'keyword=(\S+).*\((\S+)s\.\.(\S+)s\)') { Say ("     DETECTED {0} at {1}-{2} s" -f $matches[1], $matches[2], $matches[3]) 'Green' } }
    if ($near.Count) { Say ("     near misses: {0}" -f $near.Count) }
    return $acc.Count
}

# ---------------- PC: fetch and verify echo-dot-assist's radar build ----------------
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ua = @{ 'User-Agent' = 'crumpet-ears-test' }
Say "Fetching echo-dot-assist files pinned at $($PIN.Substring(0,7))..." 'Yellow'
foreach ($p in $pinned.Keys) {
    $dst = Join-Path $eda (Split-Path $p -Leaf)
    try { Invoke-WebRequest -UseBasicParsing -Headers $ua -Uri "https://raw.githubusercontent.com/$EdaRepo/$PIN/$p" -OutFile $dst }
    catch { Fail "Download failed: $p ($($_.Exception.Message))" }
    $h = (Get-FileHash -Algorithm SHA256 $dst).Hash.ToLower()
    if ($h -ne $pinned[$p]) { Fail "$p sha256 mismatch: got $h, expected $($pinned[$p]). Stopping." }
    Say "  $p ok"
}

try { $rels = Invoke-RestMethod -Headers $ua -Uri "https://api.github.com/repos/$EdaRepo/releases?per_page=15" }
catch { Fail "Can't list echo-dot-assist releases: $($_.Exception.Message)" }
$rel = $rels | Where-Object { $_.assets.name -contains 'hassmic-radar.bundle' -and $_.assets.name -contains 'hassmic-radar.bundle.sig' } | Select-Object -First 1
if (-not $rel) { Fail "No release with hassmic-radar.bundle found." }
Say "Release: $($rel.tag_name) ($(if ($rel.prerelease) { 'beta' } else { 'release' }), $($rel.published_at))" 'Green'
$bundle = Join-Path $eda 'hassmic-radar.bundle'
foreach ($n in @('hassmic-radar.bundle', 'hassmic-radar.bundle.sig')) {
    $a = $rel.assets | Where-Object { $_.name -eq $n } | Select-Object -First 1
    try { Invoke-WebRequest -UseBasicParsing -Headers $ua -Uri $a.browser_download_url -OutFile (Join-Path $eda $n) }
    catch { Fail "Download failed: $n ($($_.Exception.Message))" }
}

$Py = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) { $Py = 'python' }
$unpack = Join-Path $eda 'radar'
New-Item -ItemType Directory -Path $unpack -Force | Out-Null
Say "Checking the bundle's signature against the pinned release key (takes a few seconds)..." 'Yellow'
# verify only reads; its unpack ("install") uses os.fchmod, which Windows Python lacks before 3.13
$v = & $Py (Join-Path $eda 'otatool.py') verify (Join-Path $eda 'release.pub') $bundle "$bundle.sig" 2>&1
Log $v
if ($LASTEXITCODE -ne 0) { Fail "Signature check FAILED - nothing pushed to the Echo. ($v)" }
Say "  signature good, version $v" 'Green'
# Bundle: "HMOTA1\n" "version <v>\n", then per file "file <name> <octal mode> <size>\n" + <size> bytes, then "end\n"
$bb = [IO.File]::ReadAllBytes($bundle)
$enc = [Text.Encoding]::ASCII
function NextLine([int]$at) { $nl = [Array]::IndexOf($bb, [byte]10, $at); if ($nl -lt 0) { return $null }; @($enc.GetString($bb, $at, $nl - $at), ($nl + 1)) }
$l = NextLine 0; if ($l[0] -ne 'HMOTA1') { Fail "not a bundle" }
$l = NextLine $l[1]; $p = $l[1]
$want = @('mixcap', 'pryon_test', 'runas')
while ($true) {
    $l = NextLine $p
    if (-not $l -or $l[0] -eq 'end') { break }
    if ($l[0] -notmatch '^file ([A-Za-z0-9._-]{1,64}) ([0-7]+) ([0-9]+)$') { Fail "malformed bundle at byte $p" }
    $fn = $matches[1]; $size = [int]$matches[3]; $start = $l[1]
    if ($start + $size -gt $bb.Length) { Fail "malformed bundle (size)" }
    if ($want -contains $fn) {
        $buf = New-Object byte[] $size; [Array]::Copy($bb, $start, $buf, 0, $size)
        [IO.File]::WriteAllBytes((Join-Path $unpack $fn), $buf)
    }
    $p = $start + $size
}
foreach ($b in $want) {
    if (-not (Test-Path (Join-Path $unpack $b))) { Fail "$b is not in this radar bundle - stopping." }
}

# ---------------- Echo: push ----------------
& $adb connect $dev | Out-Null
if ("$(Sh 'id')" -notmatch 'uid=0') { Fail "Can't reach the Echo as root at $dev." }
Say ""
Say "Echo: $dev  slot $(Sh 'getprop ro.boot.slot_suffix')  build $(Sh 'getprop ro.build.version.incremental')" 'Green'

$wd = @'
#!/system/bin/sh
# wd.sh <secs> <cmd...>: run with a watchdog (a mixer stream can block forever)
s=$1; shift
"$@" &
P=$!; i=0
while kill -0 $P 2>/dev/null && [ $i -lt $s ]; do sleep 1; i=$((i+1)); done
if kill -0 $P 2>/dev/null; then kill -9 $P 2>/dev/null; echo "(wd: killed after ${s} s)" >&2; fi
wait $P 2>/dev/null
'@
$tmp = Join-Path $out '_push'
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
[IO.File]::WriteAllText((Join-Path $tmp 'wd.sh'), ($wd -replace "`r`n", "`n"))
New-Beep (Join-Path $tmp 'beep.wav')
Sh "rm -rf $D; mkdir -p $D" | Out-Null
foreach ($f in @((Join-Path $unpack 'mixcap'), (Join-Path $unpack 'pryon_test'), (Join-Path $unpack 'runas'),
                 (Join-Path $eda 'alexa_espeak.raw'), (Join-Path $tmp 'wd.sh'), (Join-Path $tmp 'beep.wav'))) {
    & $adb -s $dev push $f "$D/" | Out-Null
}
Sh "chmod 755 $D/mixcap $D/pryon_test $D/runas; chmod 711 $D; chmod 644 $D/alexa_espeak.raw $D/beep.wav" | Out-Null
Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue

# ---------------- 1. OTA check (read-only) ----------------
Say ""
Say "===== 1. Queued update? =====" 'Cyan'
$build = "$(Sh 'getprop ro.build.version.incremental')"
$target = "$(Sh 'getprop persist.otad.target_sw_version')"
$pkg = Sh 'ls -la /data/ota_package 2>&1'
$cache = Sh 'ls -la /cache /cache/recovery 2>&1'
$ue = "$(Sh 'getprop init.svc.update_engine')"
Say "  running build: $build   otad target: $(if ($target) { $target } else { '(none)' })   update count: $(Sh 'getprop persist.otad.update_count')"
Say "  update_engine: $(if ($ue) { $ue } else { 'never started this boot' })   otad: $(Sh 'getprop init.svc.otad')   ace_otad: $(Sh 'getprop init.svc.ace_otad')"
Say "  /data/ota_package:"; Log $pkg
Say "  /cache:"; Log $cache
Log (Sh 'getprop | grep -i -E ota')
$otalog = Sh 'logcat -d -v time -s otad ace_otad update_engine 2>&1 | tail -40'
Log $otalog
$files = @($pkg | Where-Object { $_ -match '^-' -and $_ -notmatch ' 0 \d{4}-' })
if ($files.Count -or ($target -and $target -ne $build) -or $ue -eq 'running') {
    Say "  -> something update-shaped is there: see the lines above (nothing was touched)" 'Yellow'
} else {
    Say "  -> nothing downloaded or queued" 'Green'
}

# ---------------- 2. wake word engine on a known recording ----------------
Say ""
Say "===== 2. Amazon's wake-word engine on a test recording (espeak saying Alexa) =====" 'Cyan'
$known = Pryon "$D/alexa_espeak.raw"
if ($known) { Say "  -> libpryon runs on crumpet and detects ALEXA" 'Green' } else { Say "  -> no detection on the test file (log lines above)" 'Yellow' }

# ---------------- 3-5. with the Alexa client stopped ----------------
$stopped = $false
try {
    Say ""
    Say "===== 3. Stopping the Alexa client (runtime only) =====" 'Cyan'
    $stopped = $true
    foreach ($s in $alexa) { Sh "stop $s" | Out-Null }
    $i = 0
    while ("$(Sh 'pidof PuffinApp')" -and $i -lt 20) { Start-Sleep -Milliseconds 500; $i++ }
    Say ("  PuffinApp: {0}   streams left: {1}" -f $(if ("$(Sh 'pidof PuffinApp')") { 'STILL RUNNING' } else { 'stopped' }), ((Sh 'ls /data/mixer_streams') -join ' '))

    Say ""
    Say "===== 4. Which mixer stream can hassmic read? (2 s each) =====" 'Cyan'
    $use = $null
    foreach ($t in @(@('micAsr', 1), @('micMultiChAsr', 1), @('micMultiChAsr', 2))) {
        $name = "probe-$($t[0])-$($t[1])"
        Sh "sh $D/wd.sh 20 $runas $D/mixcap -t $($t[0]) -c $($t[1]) -s 2 > $D/$name.raw 2> $D/$name.log" | Out-Null
        $bytes = [long]("$(Sh "wc -c < $D/$name.raw")".Trim() -replace '\D', '')
        $err = Sh "cat $D/$name.log"
        $chs = [math]::Round($bytes / 64000.0, 2)
        Say ("  {0} -c {1}: {2} bytes (= {3} x 16 kHz mono 16-bit for 2 s)" -f $t[0], $t[1], $bytes, $chs) $(if ($bytes -gt 40000) { 'Green' } else { 'Yellow' })
        Log $err
        if (-not $use -and $bytes -gt 40000) { $use = @($t[0], $t[1], [int][math]::Max(1, [math]::Round($chs))) }
    }
    if (-not $use) { throw "no mixer stream delivered audio - see the log lines above" }
    Say ("  -> using {0} (-c {1}), {2} channel(s) of 16 kHz 16-bit" -f $use[0], $use[1], $use[2]) 'Green'

    Say ""
    Say "===== 5. Live test =====" 'Cyan'
    Write-Host ""
    Write-Host "  Stand 1-3 m from the Echo. After you press Enter there's a beep after ~1 s." -ForegroundColor White
    Write-Host "  Right after the beep, at normal volume:" -ForegroundColor White
    Write-Host "     'Alexa' ... (pause) ... 'Alexa, what time is it?' ... (pause) ... 'Alexa'" -ForegroundColor White
    Write-Host "  The Echo won't answer (Alexa is stopped). Recording runs 12 s." -ForegroundColor White
    Read-Host "  Press Enter to start" | Out-Null
    Sh "( sleep 1; /system/bin/tinyplay $D/beep.wav -D 0 -d 6 >/dev/null 2>&1 ) & sh $D/wd.sh 30 $runas $D/mixcap -t $($use[0]) -c $($use[1]) -s 12 > $D/live.raw 2> $D/live.log; wait" | Out-Null
    Log (Sh "cat $D/live.log")
    & $adb -s $dev pull "$D/live.raw" (Join-Path $out 'live.raw') | Out-Null
    $raw = Join-Path $out 'live.raw'
    if (-not (Test-Path $raw) -or (Get-Item $raw).Length -lt 64000) { throw "live recording came back empty" }
    $res = [EarsWav]::Split($raw, $use[2], 16000, (Join-Path $listen "live-$($use[0]).wav"), (Join-Path $out 'live'), 0.05, 0.9, 1.0, 1.6, 2.0, 12.0)
    Show-Levels "live-$($use[0])" $res

    Say ""
    Say "===== 6. Wake-word engine on your recording =====" 'Cyan'
    $total = 0
    for ($c = 1; $c -le $use[2]; $c++) {
        $mono = Join-Path $out "live-ch$c.raw"
        & $adb -s $dev push $mono "$D/live-ch$c.raw" | Out-Null
        Say "  channel ${c}:"
        $total += Pryon "$D/live-ch$c.raw"
        if ($use[2] -gt 1) {
            $r2 = [EarsWav]::Split($mono, 1, 16000, (Join-Path $listen "live-ch$c.wav"), $null, 0.05, 0.9, 1.0, 1.6, 2.0, 12.0)
        }
    }
    if ($total) { Say "  -> Amazon's front end + wake word work for hassmic on crumpet" 'Green' }
    else { Say "  -> no Alexa detected in your recording (listen to the WAV; levels above)" 'Yellow' }
}
catch { Say "Stopped: $($_.Exception.Message)" 'Red' }
finally {
    if ($stopped) {
        foreach ($s in @('puffinmrmd', 'puffin', 'dacd', 'smarthomed')) { Sh "start $s" | Out-Null }
        Start-Sleep -Seconds 3
        Say ""
        Say ("Alexa client restarted: " + (($alexa | ForEach-Object { "$_=$(Sh "getprop init.svc.$_")" }) -join '  '))
        Say ("rootadb_keeper: {0}   rootadb_amp: {1}   mixer: {2}" -f "$(Sh 'getprop init.svc.rootadb_keeper')", "$(Sh 'getprop init.svc.rootadb_amp')", "$(Sh 'getprop init.svc.mixer')")
    }
}

Write-Host ""
Write-Host "Recordings: $listen" -ForegroundColor Cyan
Write-Host "Output file:" -ForegroundColor Green
Write-Host "  $sum" -ForegroundColor Green
