#!/sbin/root-adb/busybox sh
# Headless network keeper (WLAN Root-ADB builds only). Runs as root in the su domain
# from boot_completed. Every 15 s it:
#  1. keeps Amazon's out-of-box setup mode (OOBE) stopped - on a never-registered unit
#     it disables every saved Wi-Fi network and opens a setup hotspot instead;
#  2. re-enables the saved wpa_supplicant networks if anything disabled them;
#  3. keeps TCP 5555 (ADB, key auth still required) open from RFC1918 LANs only,
#     because Amazon's firewall.sh drops all unlisted inbound ports.
BB=/sbin/root-adb/busybox
WPA="/system/bin/wpa_cli -p /data/misc/wifi/sockets -i wlan0"
IPT=/system/bin/iptables
log() { /system/bin/log -t rootadb-keeper "$1" 2>/dev/null; }
log "started"
while :; do
    for svc in oobed_on_boot oobed_on_no_nw oobe_setup; do
        if [ "$(/system/bin/getprop init.svc.$svc)" = running ]; then
            /system/bin/setprop ctl.stop "$svc"; log "stopped $svc"
        fi
    done
    if [ "$(/system/bin/getprop lab126.populate.iptables)" = 1 ]; then
        /system/bin/setprop lab126.populate.iptables 0; log "cleared setup-mode firewall"
    fi
    if $WPA list_networks 2>/dev/null | "$BB" grep -q DISABLED; then
        $WPA enable_network all >/dev/null 2>&1
        $WPA reassociate >/dev/null 2>&1
        log "re-enabled saved Wi-Fi networks"
    fi
    # hassmic's firewall (lockdown.sh) must have its own rules first in INPUT and loads them again when they are not:
    # with it, ours go at the end. -w waits for the xtables lock; without it a busy lock looks like "rule missing" and
    # could add a duplicate.
    if [ -f /data/local/hassmic/hassmic.conf ]; then add=-A; else add=-I; fi
    for net in 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12; do
        $IPT -w -C INPUT -i wlan0 -p tcp -s "$net" --dport 5555 -j ACCEPT 2>/dev/null \
            || $IPT -w $add INPUT -i wlan0 -p tcp -s "$net" --dport 5555 -j ACCEPT 2>/dev/null
    done
    "$BB" sleep 15
done
