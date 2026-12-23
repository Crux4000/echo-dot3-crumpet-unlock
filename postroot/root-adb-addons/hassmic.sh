#!/sbin/root-adb/busybox sh
# hassmic: echo-dot-assist's Home Assistant voice satellite (ESPHome), in place of the Alexa client.
# Started by init as root in the su domain, twice: "firewall" at boot (egress lock to the LAN, re-checked every
# 5 s, plus the root side of hassmic's push updates) and "satellite" when FireOS would start the Alexa client
# (PUFFIN_START=1 with the mixer up): it stops the Alexa client, OTA, Bluetooth and setup services and keeps
# hassmic running as the puffin user. Everything it runs lives in /data/local/hassmic/sys
# (crumpet-setup.py puts it there). Without /data/local/hassmic/hassmic.conf it does nothing and
# FireOS stays stock, Alexa included.
BB=/sbin/root-adb/busybox
BASE=/data/local/hassmic
D=$BASE/sys
log() { /system/bin/log -t rootadb-hassmic "$1" 2>/dev/null; }
[ -f $BASE/hassmic.conf ] || exit 0
if [ ! -f $D/main.sh ] || [ ! -f $D/device.conf ]; then log "no $D/main.sh: nothing to start"; exit 0; fi
# Root runs these files: each must be root's, no link, and writable by nobody else.
for f in $BASE $D $D/main.sh $D/device.conf $D/lockdown.sh $D/alexa-off.sh $D/hassmic $D/runas $BASE/hassmic.conf; do
    if [ -L "$f" ] || [ ! -e "$f" ]; then log "$f missing or a link: not starting"; exit 0; fi
    if [ "$("$BB" stat -c %u "$f")" != 0 ]; then log "$f is not root's: not starting"; exit 0; fi
    case "$("$BB" stat -c %A "$f")" in ?????w????|????????w?) log "$f is writable by others: not starting"; exit 0 ;; esac
done
. $D/device.conf
umask 022
"$BB" mkdir -p $BASE/ota $BASE/state
/system/bin/chown "${DAEMON_USER:-root}" $BASE/state && "$BB" chmod 700 $BASE/state
export HASSMIC_DIR=$D HASSMIC_SYS=$D
# Amazon's device attestation HAL (amzn_dha.mt8167.so get_dsn) waits forever on crumpet when hassmic asks it at
# start, so its ports never open. It only serves Amazon model downloads, which the egress lock rules out anyway:
# point hassmic at no HAL and it goes on without attestation.
export HASSMIC_DHA_HAL=/nonexistent/no-dha.so
log "starting main.sh $1"
exec /system/bin/sh $D/main.sh "$1"
