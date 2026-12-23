#!/sbin/root-adb/busybox sh
# Speaker amp shim for crumpet-mp-prq. Runs as root in the su domain from boot_completed.
# The bootchain hands the kernel a crumpet-pvt DTB, so the tas2770 driver drives an amp at
# i2c-2 0x44 that only pvt boards have. mp-prq boards have a TAS2770-family amp (TAS5770) at
# i2c-2 0x34 that nothing configures, so the speaker stays silent. While any ALSA playback
# stream is RUNNING this keeps the real amp configured and active, and shuts it down after.
# Writes go to the amp chip at i2c-2 0x34 only. Proven recipe (2026-12-04):
#   0x07=0x07, 0x0c=0x32 (RX stereo downmix, 16-bit word, 32-bit slot), keep 0x0a at its
#   default 0x07 (the pvt driver value 0xd6 causes a TDM clock error), then 0x02=0x0c.
BB=/sbin/root-adb/busybox
GET="/system/xbin/i2cget -y -f 2 0x34"
SET="/system/xbin/i2cset -y -f 2 0x34"
CACHE=/sys/kernel/debug/regmap/2-0044/registers
log() { /system/bin/log -t rootadb-amp "$1" 2>/dev/null; }
if [ ! -x /system/xbin/i2cget ] || [ ! -x /system/xbin/i2cset ]; then
    log "no i2c tools; exiting"; exit 0
fi
if /system/xbin/i2cget -y -f 2 0x44 0x02 >/dev/null 2>&1; then
    log "amp answers at 0x44 (pvt board, driver handles it); exiting"; exit 0
fi
if [ -e /sys/bus/i2c/devices/2-0034/driver ]; then
    log "the kernel drives the amp at 0x34 itself; exiting"; exit 0
fi
if ! $GET 0x02 >/dev/null 2>&1; then
    log "no amp at i2c-2 0x34; exiting"; exit 0
fi
"$BB" grep -q " /sys/kernel/debug " /proc/mounts \
    || "$BB" mount -t debugfs none /sys/kernel/debug 2>/dev/null
cachev() {
    v=$("$BB" grep "^$1:" "$CACHE" 2>/dev/null | "$BB" cut -d' ' -f2)
    case "$v" in [0-9a-f][0-9a-f]) echo "0x$v" ;; *) echo "$2" ;; esac
}
amp_on() {
    $SET 0x00 0x00; $SET 0x07 0x07; $SET 0x0c 0x32; $SET 0x02 0x0c
    $SET 0x03 "$(cachev 03 0x10)"; $SET 0x05 "$(cachev 05 0x00)"
}
log "started (mp-prq amp at i2c-2 0x34)"
$SET 0x02 0x0e
on=0; n=0
while :; do
    if "$BB" grep -q RUNNING /proc/asound/card0/pcm*p/sub0/status 2>/dev/null; then
        if [ "$on" = 0 ]; then
            amp_on; on=1; n=0
        else
            n=$((n + 1))
            if [ "$n" -ge 5 ]; then
                n=0
                [ "$($GET 0x02 2>/dev/null)" = 0x0c ] || { amp_on; log "re-armed amp"; }
            fi
        fi
    elif [ "$on" = 1 ]; then
        $SET 0x02 0x0e; on=0
    fi
    "$BB" sleep 0.1
done
