/* Echo Dot 3rd gen refresh (crumpet, C78MP8), Fire OS 6572 (NS6572 build 6436N on slot B).
 * Every path below was read on the crumpet unit with Crumpet-EarsRecon.ps1 (2026-12-04, C:\crumpet\ears-recon-2026-12-04_20-34-13):
 * they are the same as donut's, so the values are donut's (echo-dot-assist devices/donut/board.c @ 17b6380, MIT).
 * Left out until measured on crumpet: speaker gain (the amp answers at i2c 2-0x34, the kernel's tas2770 driver at 0x44,
 * so "DAC Playback Volume" never reaches it: crumpet-speaker.md), Amazon's call microphone and Bluetooth phone calls
 * (donut's values are for its MT7668 wiring), the music latency. */
#include "board.h"
#include <stddef.h>

const struct board board = {
    .model = "Echo Dot 3 refresh (crumpet)",
    .project = "hassmic.echo-dot-3",
    .product = "Echo Dot 3 (hassmic)",
    .default_name = "Echo Dot 3",
    .codename = "crumpet",

    .keypad = "/dev/input/event3",                                  /* gpio-keys: volume 115/114, action 138, mute 113 */
    .privacy_state = "/sys/devices/platform/gpio-privacy/state",
    .privacy_input = "/dev/input/event1",                           /* gpio-privacy driver, not the keypad */
    .privacy_latch = 1,

    .bt_dev = "/dev/stpbt",                                         /* bluetooth:net_bt_stack 0660 */
    .bt_service = "btmanagerd",
    .bt_mac = "/proc/idme/bt_mac_addr",

    .wake_id = "alexa",
    .wake_manifest = "/system/local/models/keyword/en-US/ALEXA/pryon.manifest",   /* accepted a spoken "Alexa" 3/3, 2026-12-04 */
    .earcon_dir = "/system/local/share/earcon/base/",
    .thermal_type = "mtktscpu",                                     /* thermal_zone5 */
    .light_sensor = { "/sys/bus/i2c/devices/0-0039/iio:device0/calibrated_lux" },  /* TSL2572 (IIO), as donut */
    .volume_steps = 30,
    .ring_frame = "/sys/bus/i2c/devices/0-003f/frame",              /* is31fl3236, 12 x RRGGBB */
    /* volume curve not measured on this model yet: the Echo Dot 2's stands in (devices/README.md: how to measure) */
    .volume_curve = board_vol_dot2,
    .speaker_gain = NULL,
};
