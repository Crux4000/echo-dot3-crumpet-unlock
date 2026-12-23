# Crumpet-WiFi.ps1 - put the rooted Echo Dot on one or more Wi-Fi networks and test ADB over Wi-Fi.
# Asks for each SSID + password on THIS PC. Each password is turned into the 64-hex WPA key here
# (PBKDF2, same as wpa_supplicant does), so only hex goes over adb - nothing to escape, and
# the plain password never leaves this window or gets logged.
# Removes the previous owner's saved networks, adds yours (first entered = highest priority),
# saves, waits for an IP, then tries `adb connect <ip>:5555`.
# Run:  powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\crumpet\Crumpet-WiFi.ps1

$ErrorActionPreference = 'Continue'
$Adb    = 'adb'
$Serial = ''   # your Echo's USB serial (adb devices); blank = the only connected device
$Stamp  = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$Out    = "C:\crumpet\wifi-$Stamp"
$Log    = "$Out\wifi.log"
if (Test-Path Function:adb) { Remove-Item Function:adb }
New-Item -ItemType Directory -Path $Out -Force | Out-Null
function Log($text) { $text | Tee-Object -FilePath $Log -Append | Out-Host }
$Sel = if ($Serial) { @('-s', $Serial) } else { @('-d') }
function Sh([string]$cmd) { ((& $Adb @Sel shell $cmd 2>&1) | ForEach-Object { "$_" }) }
$W = 'wpa_cli -p /data/misc/wifi/sockets -i wlan0'

# WPA key = PBKDF2-HMAC-SHA1(password, ssid, 4096 rounds, 32 bytes). Done by hand because .NET's
# Rfc2898DeriveBytes refuses salts (SSIDs) shorter than 8 bytes.
function Get-WpaPsk([string]$passphrase, [byte[]]$salt) {
    $hmac = [Security.Cryptography.HMACSHA1]::new([Text.Encoding]::UTF8.GetBytes($passphrase))
    $key = New-Object byte[] 40
    foreach ($block in 1, 2) {
        $u = $hmac.ComputeHash([byte[]]($salt + [byte[]](0, 0, 0, $block)))
        $t = [byte[]]$u.Clone()
        for ($n = 1; $n -lt 4096; $n++) {
            $u = $hmac.ComputeHash($u)
            for ($j = 0; $j -lt 20; $j++) { $t[$j] = $t[$j] -bxor $u[$j] }
        }
        [Array]::Copy($t, 0, $key, ($block - 1) * 20, 20)
    }
    return ((($key[0..31]) | ForEach-Object { $_.ToString('x2') }) -join '')
}

# 1. Echo reachable over USB as root?
$id = (Sh 'id') -join ' '
if ($id -notmatch 'uid=0\(root\)') { Log "Echo not reachable as root over USB (got: $id). Power it up normally, wait 3 min, run again."; exit 1 }
Log "Echo $Serial reachable as root."

# 2. Can we talk to wpa_supplicant?
$ping = (Sh "$W ping") -join ' '
Log "wpa_cli ping: $ping"
if ($ping -notmatch 'PONG') { Log 'wpa_supplicant control socket not usable from the root shell - stopping, nothing changed. Send me wifi.log.'; exit 1 }

# 3. Ask for your networks (2.4 GHz). First one entered gets the highest priority.
Write-Host ''
Write-Host 'The Echo only does 2.4 GHz. Enter your networks one at a time.' -ForegroundColor Yellow
Write-Host 'Put your main network first (it wins when both are in range), then any fallback hotspot.' -ForegroundColor Yellow
Write-Host 'Press Enter at the name prompt when there are no more to add.' -ForegroundColor Yellow
$entries = @()
while ($true) {
    $ssid = Read-Host ("Wi-Fi name #{0} (exactly as it appears, Enter = done)" -f ($entries.Count + 1))
    if (-not $ssid) { break }
    $sec  = Read-Host "Password for $ssid" -AsSecureString
    $pass = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    if ($pass.Length -lt 8 -or $pass.Length -gt 63) { Write-Host 'WPA passwords are 8-63 characters - enter that network again.' -ForegroundColor Red; continue }
    $entries += ,@($ssid, $pass)
}
if ($entries.Count -eq 0) { Log 'No networks entered. Nothing changed.'; exit 1 }

Write-Host 'Working out the Wi-Fi keys (about 10-30 s each)...'
if ((Get-WpaPsk 'password' ([Text.Encoding]::UTF8.GetBytes('IEEE'))) -ne 'f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e') {
    Log 'WPA key self-test failed - stopping, nothing changed. Send me wifi.log.'; exit 1
}
$networks = @()
foreach ($e in $entries) {
    $ssidBytes = [Text.Encoding]::UTF8.GetBytes($e[0])
    $networks += ,@($e[0], (($ssidBytes | ForEach-Object { $_.ToString('x2') }) -join ''), (Get-WpaPsk $e[1] $ssidBytes))
}
$entries = $null; $pass = $null
Log ("Networks (highest priority first): " + (($networks | ForEach-Object { $_[0] }) -join ', '))

# 4. Back up the current config (contains the previous owner's networks - keep this file private)
$null = & $Adb -s $Serial pull /data/misc/wifi/wpa_supplicant.conf "$Out\wpa_supplicant.conf.before" 2>&1
Log "Backed up old config to $Out\wpa_supplicant.conf.before"
Log '--- networks before ---'; Sh "$W list_networks" | ForEach-Object { Log $_ }

# 5. Remove old networks, add yours. Each is enabled (no select_network - that would disable the others).
Log ("remove_network all: " + ((Sh "$W remove_network all") -join ' '))
$prio = $networks.Count
foreach ($n in $networks) {
    $add = Sh "$W add_network"
    $net = ($add | Where-Object { $_ -match '^\s*\d+\s*$' } | Select-Object -Last 1)
    if ($null -eq $net) { Log "add_network failed: $($add -join ' ')"; exit 1 }
    $net = $net.Trim()
    Log "Adding '$($n[0])' as id $net, priority $prio"
    $steps = @(
        @('ssid',      "set_network $net ssid $($n[1])"),
        @('psk',       "set_network $net psk $($n[2])"),
        @('key_mgmt',  "set_network $net key_mgmt WPA-PSK"),
        @('scan_ssid', "set_network $net scan_ssid 1"),
        @('priority',  "set_network $net priority $prio"),
        @('enable',    "enable_network $net")
    )
    foreach ($s in $steps) {
        $r = (Sh "$W $($s[1])") -join ' '
        Log ("  {0,-10} {1}" -f $s[0], $r)
        if ($r -notmatch 'OK') { Log "Step '$($s[0])' did not return OK - stopping (nothing saved). Send me wifi.log."; exit 1 }
    }
    $prio--
}
$r = (Sh "$W save_config") -join ' '
Log "save_config: $r"
if ($r -notmatch 'OK') { Log 'save_config failed - stopping. Send me wifi.log.'; exit 1 }
Log ("reassociate: " + ((Sh "$W reassociate") -join ' '))
Log '--- networks after ---'; Sh "$W list_networks" | ForEach-Object { Log $_ }

# 6. Wait for connection + IP (up to 90 s)
$ip = $null
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 3
    $st = Sh "$W status"
    $state = ($st | Where-Object { $_ -like 'wpa_state=*' }) -join ''
    $ssidNow = ($st | Where-Object { $_ -like 'ssid=*' }) -join ''
    $ipl   = ($st | Where-Object { $_ -like 'ip_address=*' }) -join ''
    if (-not $ipl) {
        $ifc = (Sh 'ifconfig wlan0') -join ' '
        if ($ifc -match 'inet addr:(\d+\.\d+\.\d+\.\d+)') { $ipl = "ip_address=$($Matches[1])" }
    }
    Write-Host "  $state $ssidNow $ipl"
    if ($ipl -match 'ip_address=(\d+\.\d+\.\d+\.\d+)') { $ip = $Matches[1]; break }
}
Log '--- final status ---'; Sh "$W status" | Where-Object { $_ -notmatch 'psk|passphrase' } | ForEach-Object { Log $_ }
if (-not $ip) { Log 'No IP address after 90 s. If wpa_state is COMPLETED it joined but DHCP has not run; otherwise check the name/password and that the network is 2.4 GHz. Send me wifi.log.'; exit 1 }
Log "Echo IP: $ip"

# 7. ADB over Wi-Fi
Log ("adb connect: " + ((& $Adb connect "${ip}:5555" 2>&1) -join ' '))
Start-Sleep -Seconds 2
Log ("Wi-Fi adb id: " + ((& $Adb -s "${ip}:5555" shell id 2>&1) -join ' '))
Log "`nDone. Send me: $Log"
Write-Host "`nSaved to $Log" -ForegroundColor Green
