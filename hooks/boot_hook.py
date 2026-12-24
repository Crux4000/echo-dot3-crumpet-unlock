#!/usr/bin/env python3
"""Add this repo's boot scripts to the root-ADB boot image that echo-mt8167-installer builds.

    python boot_hook.py <installer folder> <boot-addons folder> <patch_fireos_root_adb.py arguments...>

Runs the installer's own tools/patch_fireos_root_adb.py from the user's download. Nothing in that download is
changed: while it builds the boot image in memory, the files below are added to the ramdisk and their services
to its init script. If they don't end up in the finished image, it stops before anything is written.
"""
from __future__ import annotations

import gzip
import struct
import sys
from pathlib import Path

SCRIPTS = ("net-keeper.sh", "amp-shim.sh", "hassmic.sh")
RC = """
# --- added by echo-dot3-crumpet-unlock ---
service crp_amp /sbin/root-adb/busybox sh /sbin/root-adb/amp-shim.sh
    class late_start
    user root
    group root audio system shell
    disabled
    oneshot
    seclabel u:r:su:s0

service crp_keeper /sbin/root-adb/busybox sh /sbin/root-adb/net-keeper.sh
    class late_start
    user root
    group root inet wifi system shell
    disabled
    seclabel u:r:su:s0

service crp_hmfw /sbin/root-adb/busybox sh /sbin/root-adb/hassmic.sh firewall
    class late_start
    user root
    group root
    disabled
    oneshot
    seclabel u:r:su:s0

service crp_hassmic /sbin/root-adb/busybox sh /sbin/root-adb/hassmic.sh satellite
    class late_start
    user root
    group root
    disabled
    oneshot
    seclabel u:r:su:s0

on boot
    start crp_hmfw

on property:sys.boot_completed=1
    start crp_amp
    start crp_keeper

on property:com.amazon.puffin.PUFFIN_START=1 && property:audio_mixer.init=true
    start crp_hassmic
"""


def cpio_names(archive: bytes) -> dict:
    """Names and contents in a newc cpio archive."""
    found, at = {}, 0
    while archive[at:at + 6] == b"070701":
        size, name_size = (int(archive[at + 6 + 8 * n:at + 14 + 8 * n], 16) for n in (6, 11))
        name = archive[at + 110:at + 110 + name_size - 1].decode()
        data = (at + 110 + name_size + 3) & ~3
        if name == "TRAILER!!!":
            break
        found[name] = archive[data:data + size]
        at = (data + size + 3) & ~3
    return found


def ramdisk(image: bytes) -> bytes:
    kernel, _, size, _, _, _, _, page = struct.unpack_from("<8I", image, 8)
    start = page + (kernel + page - 1) // page * page
    return gzip.decompress(image[start:start + size])


def attach(tool, addons: Path) -> None:
    """Wrap the installer's image builder. `tool` is its imported patch_fireos_root_adb module."""
    scripts = {name: (addons / name).read_bytes().replace(b"\r\n", b"\n") for name in SCRIPTS}
    build, make_rc, record = tool.build_root_adb_boot_image, tool._make_init_root_adb_rc, tool.boot_util.newc_record

    def rc_with_services(*args, **kwargs):
        return make_rc(*args, **kwargs) + RC.encode("ascii")

    def record_with_scripts(name, data, mode):
        extra = b""
        if name == "TRAILER!!!":
            extra = b"".join(record(f"root-adb/{n}", body, 0o100700) for n, body in scripts.items())
        return extra + record(name, data, mode)

    def build_with_scripts(*args, **kwargs):
        if kwargs.get("ota_only"):
            raise RuntimeError("The boot scripts need root ADB")
        tool._make_init_root_adb_rc, tool.boot_util.newc_record = rc_with_services, record_with_scripts
        try:
            image, report = build(*args, **kwargs)
        finally:
            tool._make_init_root_adb_rc, tool.boot_util.newc_record = make_rc, record
        inside = cpio_names(ramdisk(image))
        if (any(inside.get(f"root-adb/{n}") != body for n, body in scripts.items())
                or RC.encode("ascii") not in inside.get("root-adb/init.root-adb.rc", b"")):
            raise RuntimeError("The boot scripts did not make it into the new boot image. Nothing was written.")
        report["crumpet_unlock_boot_scripts"] = sorted(scripts)
        return image, report

    tool.build_root_adb_boot_image = build_with_scripts


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    installer, addons = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    sys.path.insert(0, str(installer / "tools"))
    import patch_fireos_root_adb as tool
    attach(tool, addons)
    if sys.platform == "win32" and "--execute" in sys.argv:
        import ctypes
        # ES_CONTINUOUS | ES_SYSTEM_REQUIRED: Windows stays awake until this process ends
        if not ctypes.windll.kernel32.SetThreadExecutionState(0x80000001):
            print("Couldn't stop this computer going to sleep. Make sure it doesn't until this step is over.", flush=True)
    sys.argv = [str(installer / "tools" / "patch_fireos_root_adb.py"), *sys.argv[3:]]
    tool.main()


if __name__ == "__main__":
    main()
