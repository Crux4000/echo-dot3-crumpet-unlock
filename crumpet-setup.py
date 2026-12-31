#!/usr/bin/env python3
"""Echo Dot 3 (crumpet, C78MP8) to Home Assistant voice satellite, one guided command.

    python3 crumpet-setup.py            set up an Echo; run it again to carry on after a stop
    python3 crumpet-setup.py --name kitchen
    python3 crumpet-setup.py --update   put a newer hassmic on a finished Echo, over Wi-Fi
    python3 crumpet-setup.py --status
    python3 crumpet-setup.py --report   make a log with your private details removed, for a bug report

The unlock itself is NOT in this repo. You download echo-mt8167-installer yourself; this checks it is a version
that has been looked at here, then drives it: bootloader check, full backup, dry run, install. After that it does
Wi-Fi and the Home Assistant satellite. Progress, logs and the backup go in ~/crumpet-setups/<name>/ : keep that
folder private. MIT licence, no warranty. This can permanently brick your Echo.
"""
from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import venv
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ADDONS = ROOT / "postroot" / "root-adb-addons"
HOOK = ROOT / "hooks" / "boot_hook.py"
INSTALLER_PAGE = "https://github.com/Devily0204/echo-mt8167-installer/releases"
GOOD_LK = "6f7225e-20230407_002912"
# Bootloader builds echo-mt8167-installer knows: size and SHA-256 of the code inside lk_a / lk_b
LK_BODIES = {
    GOOD_LK: (233532, "088639251451affc04b21b8491fe46b0e315c307d1fb4f14033aeee812be5b41"),
    "0db8914-20221005_064411": (233532, "9c92a5e25f0199cfb793bf89949986eeccb83cf1ba918c4ef660ae34bf7a318a"),
    "24eb7bc-20220827_065252": (233508, "a1c958ad856a44afa61c604862c6c1bd0032eac73c98cef3501c79e2c0b27dd3"),
    "8f885ae-20210414_064357": (232680, "01d3eb98502b483953bda99cef04ff0a81dd7c47442f60d3e66aa3a6c29d664a"),
    "df24712-20210312_072713": (233832, "be7ace2f9cda6686a91014c10a29339efa814dd81c434ec88e6519269c268bcd"),
}
# Release zips read and dry-tested against this repo.
# lks: bootloaders it can unlock. mixed_lk: it also looks in lk_b, for when an Amazon update left lk_a behind.
INSTALLERS = {
    "036289a96404e842e790ed9b215f6d703a6b92794181e4cda15b605cce57f02b":
        {"version": "v1.0.4", "lks": tuple(LK_BODIES), "mixed_lk": True},
    "b2db66150f107bfcbbd8d3f60871a516fb8a10c233f959eeb6a2b59cd798d39b":
        {"version": "v1.0.3", "lks": (GOOD_LK,), "mixed_lk": False},
}
RECOVERY = "0123456789ABCDEF"                 # the RAM recovery's fixed ADB serial
MUST_HAVE = {"brhgptpl_0", "lk_a", "lk_b", "tee1", "boot_a", "boot_b", "idme_nand", "misc"}
H = "/data/local/hassmic"
S = H + "/sys"
BB = "/sbin/root-adb/busybox"
PRYON = "/system/lib/libpryon.so"              # Amazon's wake word library
# What the normal hassmic build needs from it to notice whispering. NS6548's doesn't have these, so hassmic can't start there.
WHISPER = ("backlogWait", "createWhisperDetector", "deleteWhisperDetector", "loadWhisperModelset", "pushAudioEvent",
           "pushEndOfUtterance", "pushSessionEnd", "setEventHandler", "setLogEventHandler")
WPA = "wpa_cli -p /data/misc/wifi/sockets -i wlan0"
STEPS = ("fastboot", "recovery", "backup", "plan", "install", "boot", "wifi", "hassmic", "done")
HUB_TIP = "If USB keeps dropping, or the wires are fine and it still never shows up, try a plain USB 2.0 hub between the PC and the Echo."
ISSUES = "https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues"
RELEASES = "https://github.com/Crux4000/echo-dot3-crumpet-unlock/releases"
UDEV = 'SUBSYSTEM=="usb", ATTR{idVendor}=="0bb4", ATTR{idProduct}=="0c01", MODE="0666"'


class Stop(Exception):
    """A clean stop with a message for the person."""


class Dropped(Stop):
    """The ADB connection went away. Often worth another try."""

    def __init__(self, detail=""):
        super().__init__("The connection to the Echo dropped. Leave it powered, wait a minute, and run the same command again. "
                         + HUB_TIP + (f"\n({detail[:200]})" if detail else ""))


def say(text=""):
    print(text, flush=True)


def ask(text):
    return input(text).strip()


def confirm(text, word="yes"):
    if ask(f"{text}\nType {word} to go on, anything else stops: ").lower() != word.lower():
        raise Stop("Stopped. Run the same command again to carry on from here.")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stamp():
    return f"{datetime.now():%Y%m%d-%H%M%S-%f}"


# ---------------------------------------------------------------- the one step that must not be cut short

@contextlib.contextmanager
def no_interrupts():
    """Ctrl+C and a closed window don't stop this script inside here. Yields a list that grows on each Ctrl+C."""
    pressed, before = [], {}
    # Only counted here: printing from a signal handler can itself fail
    for name, action in (("SIGINT", lambda *_: pressed.append(1)), ("SIGHUP", signal.SIG_IGN)):
        if hasattr(signal, name):
            before[name] = signal.signal(getattr(signal, name), action)
    try:
        yield pressed
    finally:
        for name, action in before.items():
            signal.signal(getattr(signal, name), action)


def own_session():
    """Popen options that put a program out of reach of this window's Ctrl+C and of the window closing."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}


def keep_awake(pid):
    """Stop the computer sleeping for as long as `pid` runs. False if it can't. On Windows boot_hook.py does it."""
    if os.name == "nt":
        return True
    if sys.platform == "darwin":
        choices = [["caffeinate", "-i", "-s", "-w", str(pid)]]
    else:
        choices = [["systemd-inhibit", f"--what={what}", "--who=crumpet-setup", "--why=Writing to an Echo", "--mode=block",
                    "tail", f"--pid={pid}", "-f", "/dev/null"] for what in ("sleep:idle:handle-lid-switch", "sleep:idle")]
    for cmd in choices:
        try:
            helper = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      start_new_session=True)
        except OSError:
            continue
        try:
            helper.wait(0.7)
        except subprocess.TimeoutExpired:
            return True
    return False


def read_events(path):
    """Names of the events in one of the installer's logs. Raises ValueError if any line is damaged."""
    if not path.is_file():
        return set()
    return {json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def install_outcome(work, output, ended):
    """What an install left behind: "installed", "untouched", "restored" or "unknown". Anything unclear is "unknown".

    One verified rollback isn't enough: every part that may have been written needs its own, and the installer has to
    say at the very end that it put everything back. `ended` is False when nobody saw the installer finish.
    """
    try:
        main, chain = read_events(work / "events.jsonl"), read_events(work / "bootchain" / "events.jsonl")
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"
    if "root-adb-complete" in main:
        return "installed"
    needed = set()
    if "write" in chain:                                         # logged before each boot chain write
        needed.add("rollback-bootchain-verified")
    if chain & {"install-complete", "already-installed"}:        # boot_x is next, and isn't logged until it's done
        needed.add("rollback-boot-verified")
    if "slot-activated" in main:
        needed.add("rollback-slot-verified")
    if not needed:
        clean = ended and work.is_dir() and not main & {"boot-verified", "rollback-boot-verified"}
        return "untouched" if clean else "unknown"
    last = (output.strip().splitlines() or [""])[-1]
    if needed <= main and last.endswith("were restored.") and "ROLLBACK INCOMPLETE" not in output:
        return "restored"
    return "unknown"


# ---------------------------------------------------------------- talking to the tools and the Echo

class Screen:
    """Shows a tool's output line by line. A window that has gone away is not an error."""

    def __init__(self):
        self.blocks = 0

    def show(self, line):
        with contextlib.suppress(OSError, ValueError):
            if "block-scratch.bin" in line and "pushed" in line:
                # The installer sends one of these per flash block. Show a counter; the log keeps every line.
                self.blocks += 1
                print(f"\r    writing and checking block {self.blocks} (often around 40)", end="", flush=True)
                return
            self.end()
            print("    " + line.rstrip(), flush=True)

    def end(self):
        if self.blocks:
            self.blocks = 0
            with contextlib.suppress(OSError, ValueError):
                print()


class Rig:
    """Everything that touches the outside world, so the tests can replace it."""

    def __init__(self, log):
        self.log = log
        found = shutil.which("adb")
        self.adb_path = found and os.path.abspath(found)  # Windows can answer ".\\adb.EXE", and the tools run in another folder
        if not self.adb_path:
            raise Stop("adb isn't installed. Get Android platform-tools (Ubuntu: sudo apt install adb) and make sure "
                       "'adb' runs in this window.")
        self.python = None
        self.installer = None

    def note(self, text):
        with open(self.log, "a", encoding="utf-8") as stream:
            stream.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")

    def prepare_python(self):
        """A private Python environment for the installer's libraries."""
        place = Path.home() / "crumpet-setups" / ".venv"
        self.python = str(place / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        # Windows has no libusb of its own, and pyusb sees no Echo without one. libusb-package brings the DLL.
        windows = os.name == "nt"
        needs = ["pyusb", "keystone-engine"] + ["libusb-package"] * windows
        check = [self.python, "-c", "import usb.core, keystone" + ("; import libusb_package as p; print(p.get_library_path())" if windows else "")]

        def ready():
            done = subprocess.run(check, capture_output=True, text=True) if Path(self.python).is_file() else None
            if done is None or done.returncode:
                return False
            if windows:                                 # pyusb looks for the DLL along PATH
                dll = Path(done.stdout.strip())
                if not dll.is_file():
                    return False
                os.environ["PATH"] = str(dll.parent) + os.pathsep + os.environ.get("PATH", "")
            return True

        if ready():
            return
        say(f"Setting up Python libraries ({', '.join(needs)}), once only...")
        try:
            venv.EnvBuilder(with_pip=True, clear=True).create(place)
        except (subprocess.CalledProcessError, SystemExit):
            raise Stop("Couldn't make a Python environment. On Ubuntu/Debian: sudo apt install python3-venv")
        done = subprocess.run([self.python, "-m", "pip", "install", "--quiet", *needs],
                              capture_output=True, text=True)
        if done.returncode or not ready():
            raise Stop(f"Couldn't install {', '.join(needs)}:\n" + done.stderr[-800:])

    def _run(self, cmd, show, private):
        self.note("RUN " + " ".join(cmd))
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                                cwd=self.installer)
        lines, screen = [], Screen()
        for line in proc.stdout:
            lines.append(line)
            if show:
                screen.show(line)
        screen.end()
        proc.stdout.close()
        code = proc.wait()
        self.note(("[output has serials or codes: not logged] " if private else "".join(lines)) + f"(exit {code})")
        return code, "".join(lines)

    def run_apart(self, cmd, output):
        """Run a command that must finish, whatever happens to this script or its window. Returns the exit code.

        It writes to a file, not to a pipe: a pipe would break under it if this script went away.
        """
        self.note("RUN " + " ".join(map(str, cmd)))
        with no_interrupts() as pressed:
            with open(output, "wb") as sink:
                proc = subprocess.Popen(list(map(str, cmd)), stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                                        cwd=self.installer, env={**os.environ, "PYTHONIOENCODING": "utf-8:backslashreplace"},
                                        **own_session())
            screen, told, rest = Screen(), 0, ""
            if not keep_awake(proc.pid):
                screen.show("Couldn't stop this computer going to sleep. Make sure it doesn't until this step is over.")
            with open(output, encoding="utf-8", errors="replace") as stream:
                while True:
                    ended = proc.poll() is not None          # asked before reading, so the last lines aren't missed
                    *lines, rest = (rest + stream.read()).split("\n")
                    for line in lines + ([rest] if ended and rest else []):
                        screen.show(line)
                    if len(pressed) > told:
                        told = len(pressed)
                        screen.show("Ctrl+C is off during this step: stopping halfway could kill the Echo. Please wait.")
                    if ended:
                        break
                    time.sleep(0.2)
            screen.end()
            with contextlib.suppress(OSError):
                self.note(Path(output).read_text(encoding="utf-8", errors="replace") + f"(exit {proc.returncode})")
            return proc.returncode

    def root_install(self, output, *args):
        """root_tool for the step that writes."""
        return self.run_apart([self.python, "-u", HOOK, self.installer, ADDONS, *args], output)

    def tool(self, name, *args, show=False, private=False):
        """Run one of the installer's own tools; return (exit code, output)."""
        return self._run([self.python, "-u", str(self.installer / "tools" / name), *map(str, args)], show, private)

    def root_tool(self, *args, show=False):
        """The installer's root-ADB tool, with this repo's boot scripts added to what it builds."""
        return self._run([self.python, "-u", str(HOOK), str(self.installer), str(ADDONS), *map(str, args)], show, False)

    def adb(self, *args, timeout=120):
        try:
            proc = subprocess.run([self.adb_path, *args], capture_output=True, text=True, errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, "error: timed out"
        return proc.returncode, (proc.stdout + proc.stderr).replace("\r", "").strip()

    def shell(self, dev, command):
        code, out = self.adb("-s", dev, "shell", command)
        shown = re.sub(r"( psk ).*", r"\1<hidden>", command)[:300]    # never log Wi-Fi keys
        self.note(f"[{dev}] {shown} -> {code} {out[:600]}")
        if code and re.match(r"(adb: )?error: (timed out|closed|protocol|device|no devices|more than|connect|failed)", out):
            raise Dropped(out)
        return out

    def push(self, dev, local, remote):
        code, out = self.adb("-s", dev, "push", str(local), remote, timeout=300)
        if code:
            raise Dropped(f"copying {Path(local).name}: {out}")

    def devices(self):
        return re.findall(r"^(\S+)\s+(recovery|device|offline|unauthorized)\b", self.adb("devices")[1], re.M)

    def sleep(self, seconds):
        time.sleep(seconds)


# ---------------------------------------------------------------- small helpers

def load_state(folder):
    path = folder / "state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"done": []}


def save_state(folder, state):
    temp = folder / "state.json.new"
    temp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, folder / "state.json")


def newest(pattern):
    found = {p.resolve() for d in (ROOT, Path.cwd(), Path.home() / "Downloads") if d.is_dir() for p in d.glob(pattern)}
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def safe_extract(archive, folder):
    base = folder.resolve()
    for name in archive.namelist():
        if base not in (base / name).resolve().parents and (base / name).resolve() != base:
            raise Stop(f"That zip has an unsafe path in it ({name}).")
    archive.extractall(folder)


def edited_files(zip_path, folder):
    """Files of the unpacked installer that no longer match the zip they came from."""
    with zipfile.ZipFile(zip_path) as archive:
        return [i.filename for i in archive.infolist() if not i.is_dir()
                and not ((folder / i.filename).is_file() and zlib.crc32((folder / i.filename).read_bytes()) == i.CRC)]


def get_installer(zip_path, allow_untested, base):
    """Check the user's download against the known list and unpack it. Returns (folder, details)."""
    zip_path = Path(zip_path).expanduser() if zip_path else newest("echo-mt8167-installer*.zip")
    if not zip_path or not zip_path.is_file():
        raise Stop(f"Download echo-mt8167-installer.zip from\n  {INSTALLER_PAGE}\nand leave it in Downloads (don't unzip it). "
                   f"Tested here: {', '.join(i['version'] for i in INSTALLERS.values())}.\n"
                   "It's a separate project with its own terms: read its page before you use it.")
    digest = sha256(zip_path)
    details = INSTALLERS.get(digest)
    if details is None:
        if not allow_untested:
            raise Stop(f"{zip_path} isn't a version that has been checked with this tool, so it won't be run.\nSHA-256 {digest}\n"
                       f"Checked: {', '.join(i['version'] for i in INSTALLERS.values())}. "
                       "--allow-untested-installer goes ahead anyway, at your own risk.")
        details = {"version": f"untested ({digest[:12]})", "lks": tuple(LK_BODIES), "mixed_lk": None}
    folder = base / "installers" / digest[:16]
    if not (folder / "unpacked.ok").is_file():
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        with zipfile.ZipFile(zip_path) as archive:
            safe_extract(archive, folder)
        (folder / "unpacked.ok").write_text(digest)
    if not (folder / "tools" / "patch_fireos_root_adb.py").is_file():
        raise Stop(f"{zip_path} isn't the echo-mt8167-installer release zip. Get the zip from the Releases page, not 'Source code'.")
    return folder, {**details, "edited": edited_files(zip_path, folder)}


def unpack_hassmic(zip_path, folder):
    """Unpack and checksum the build; return [(local file, name on the Echo)]."""
    with zipfile.ZipFile(zip_path) as archive:
        safe_extract(archive, folder)
    pkg = folder / "hassmic-crumpet" if (folder / "hassmic-crumpet" / "hassmic").is_file() else folder
    if not (pkg / "SHA256SUMS").is_file():
        raise Stop(f"{zip_path} isn't a hassmic-crumpet build (no SHA256SUMS).")
    for line in (pkg / "SHA256SUMS").read_text().splitlines():
        want, name = line.split(None, 1)
        if sha256(pkg / name.strip().lstrip("*")) != want:
            raise Stop(f"{name.strip()} in {zip_path} is damaged. Download the build again.")
    # crumpet's /system is a read-only squashfs, so nothing that installs into /system goes across
    skip = {"SHA256SUMS", "BUILD-INFO", "CRUMPET-INSTALL.txt", "hassmic.rc", "sepolicy.rules"}
    skip_system = {"boot.sh", "sysinstall.sh", "sepolicy-hassmic.rules"}
    files = [p for p in pkg.iterdir() if p.is_file() and p.name not in skip]
    files += [p for p in (pkg / "wakealign").iterdir() if p.is_file()]
    files += [p for p in (pkg / "system").iterdir() if p.is_file() and p.name not in skip_system]
    return [(p, p.name) for p in sorted(files)]


def lk_in(path):
    """Which known bootloader build a backed-up lk partition holds, or None."""
    data = path.read_bytes()
    for build, (size, want) in LK_BODIES.items():
        if (len(data) > 512 + size and struct.unpack_from("<2I", data) == (0x58881688, size)
                and hashlib.sha256(data[512:512 + size]).hexdigest() == want):
            return build
    return None


def check_backup(folder):
    """Re-read every backup file against its recorded hash. Returns {partition: file}."""
    path = folder / "manifest.json"
    if not path.is_file():
        raise Stop(f"No backup manifest in {folder}.")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    parts = {p["name"]: p for p in manifest.get("partitions", [])}
    if manifest.get("state") != "complete" or not MUST_HAVE <= set(parts):
        raise Stop(f"The backup in {folder} isn't complete.")
    for part in parts.values():
        item = folder / part["file"]
        if not item.is_file() or item.stat().st_size != part["size"] or sha256(item) != part["sha256"]:
            raise Stop(f"Backup file {item} is missing or damaged. Don't go on without a good backup.")
    return {name: folder / p["file"] for name, p in parts.items()}


def in_recovery(rig):
    return (RECOVERY, "recovery") in rig.devices()


def idme_hash(rig):
    index = re.search(r'^mtd(\d+):.*"idme_nand"', rig.shell(RECOVERY, "cat /proc/mtd"), re.M)
    if not index:
        raise Stop("Can't find the Echo's identity partition. Is the recovery running?")
    return rig.shell(RECOVERY, f"sha256sum /dev/mtd/mtd{index.group(1)}").split()[0]


def need_same_echo(rig, state):
    if not in_recovery(rig):
        raise Stop("The recovery isn't running any more. Run the same command again: it will start it first.")
    if idme_hash(rig) != state["idme_sha256"]:
        raise Stop("This isn't the Echo that was backed up under this name. Nothing was written. "
                   "Use a different --name for each Echo.")


def usb_root(rig, state, wait=0):
    """Serial of the one normally booted, rooted crumpet on USB, or None."""
    while True:
        usb = [s for s, mode in rig.devices() if mode == "device" and ":" not in s]
        if state.get("serial"):
            usb = [s for s in usb if s == state["serial"]]
        if len(usb) > 1:
            raise Stop("More than one Android device is on USB. Unplug the others and run this again.")
        try:
            if usb and "uid=0" in rig.shell(usb[0], "id"):
                if rig.shell(usb[0], "getprop ro.product.device") != "crumpet":
                    raise Stop("The device on USB isn't a crumpet. Nothing was changed.")
                return usb[0]
        except Dropped:
            pass
        if wait <= 0:
            return None
        wait -= 5
        rig.sleep(5)


def need_usb(rig, state):
    dev = usb_root(rig, state, wait=30)
    if not dev:
        raise Stop("The Echo isn't answering as root over USB. Power it up normally, wait 3 minutes, run this again.\n" + HUB_TIP)
    return dev


def wifi_root(rig, state):
    """The same Echo's address over Wi-Fi if it answers there as root, or None."""
    if not state.get("ip") or not state.get("ro_serial"):
        return None
    dev = f"{state['ip']}:5555"
    rig.adb("disconnect", dev, timeout=10)
    rig.adb("connect", dev, timeout=15)
    if (dev, "device") not in rig.devices():
        return None
    try:
        # An IP address can move to another device, so check it really is the Echo we just set up
        if rig.shell(dev, "getprop ro.serialno") == state["ro_serial"] and "uid=0" in rig.shell(dev, "id"):
            return dev
    except Dropped:
        pass
    return None


def any_root(rig, state, wait=0):
    """Wi-Fi first, because USB on these is often flaky once Fire OS is running. Then USB."""
    while True:
        dev = wifi_root(rig, state) or usb_root(rig, state)
        if dev or wait <= 0:
            return dev
        wait -= 10
        rig.sleep(5)


def adb_key(rig):
    key = Path.home() / ".android" / "adbkey"
    if not key.is_file():
        key.parent.mkdir(exist_ok=True)
        if rig.adb("keygen", str(key))[0]:
            raise Stop("Couldn't make an ADB key.")
    public = Path(str(key) + ".pub")
    if not public.is_file():
        code, out = rig.adb("pubkey", str(key))
        if code or not out:
            raise Stop(f"{public} is missing and couldn't be rebuilt from {key}.")
        public.write_text(out + "\n")
    return public


# ---------------------------------------------------------------- steps

def preflight(rig, folder):
    if newest("hassmic-crumpet*.zip") is None:
        raise Stop("No hassmic-crumpet.zip found next to this script or in Downloads. See 'Get the two downloads' in the README.")
    if shutil.disk_usage(folder).free < 2 * 1024 ** 3:
        raise Stop(f"Less than 2 GB free where {folder} is. The backup needs the room.")
    rig.prepare_python()
    rig.key = adb_key(rig)
    if rig.tool("patch_fireos_root_adb.py", "--check-assets", "--adb-public-key", rig.key)[0]:
        raise Stop(f"The installer's own file check failed. Download it again. Details: {rig.log}")
    # Signed Amazon files: fetched by the installer from Amazon to this PC, never part of this repo
    cache = rig.installer / "donor-cache"
    for extra in ((), ("--kernel-only",)):
        if rig.tool("donor_ota.py", "--check", cache, *extra)[0]:
            say("The installer is fetching the Amazon files it needs, from Amazon (once only)...")
            if rig.tool("donor_ota.py", "--download", "--out", cache, *extra, show=True)[0]:
                raise Stop("That download failed. Check this PC's internet and run this again.")


def make_recovery(rig, build):
    """Build the recovery image for this Echo's bootloader. Each bootloader needs its own."""
    bundle = rig.installer / f"crumpet-setup-recovery-{build}.bin"
    if not (bundle.is_file() and bundle.with_suffix(".json").is_file()):
        say("Building the recovery image (it only ever runs from the Echo's memory)...")
        # Under another name until both parts are done, so a half-built one is never used
        draft = bundle.with_name("draft-" + bundle.name)
        for_lk = ("--lk-build", build) if (rig.installer / "tools" / "lk_profiles.py").is_file() else ()
        if (rig.tool("build_echo_fastboot.py", "--kernel", rig.installer / "donor-cache" / "zImage-dtb", "--ramdisk",
                     rig.installer / "assets/recovery/crumpet-initramfs.cpio.gz", "--slot", "b", "--board", "crumpet",
                     "--lk-loader", "--output", draft, *for_lk)[0]
                or rig.tool("device_data.py", "--bundle", draft, *for_lk)[0]):
            raise Stop(f"The installer couldn't build its recovery image. Nothing was changed. Details: {rig.log}")
        draft.with_suffix(".json").replace(bundle.with_suffix(".json"))
        draft.replace(bundle)
    rig.bundle = bundle


def step_fastboot(rig, folder, state):
    say("""
Put the Echo into Fastboot (wiring: docs/HARDWARE.md):
  1. USB data cable in, mains unplugged.
  2. Hold the action button (the dot).
  3. Plug mains in, keep holding about 10 seconds, let go.""")
    info = None
    while info is None:
        ask("Press Enter once you've let go of the button: ")
        for _ in range(5):
            code, out = rig.tool("run_echo_fastboot.py", "--getvar-all", private=True)
            if code == 0:
                info = json.loads(out[out.index("{"):])
                break
            if re.search(r"Access denied|insufficient permissions|Errno 13|NotImplementedError|not supported", out, re.I):
                if os.name == "nt":
                    raise Stop("The Echo is there, but Windows has no driver for it. Use Zadig to give 0BB4:0C01 the WinUSB "
                               "driver, then run this again.")
                raise Stop("The Echo is there, but this user may not open it. Run this once, replug, then try again:\n"
                           f"  echo '{UDEV}' | sudo tee /etc/udev/rules.d/61-crumpet.rules && sudo udevadm control --reload")
            rig.sleep(2)
        else:
            say("Not seen yet (USB 0bb4:0c01). Check the wires and try the button again. Ctrl+C stops.\n" + HUB_TIP)
    if info.get("board") != "crumpet":
        raise Stop(f"This is a {info.get('board')}, not a crumpet. Nothing was changed.")
    build = str(info["fastboot"].get("lk_build_desc")).strip().lower()
    if build not in rig.details["lks"]:
        if build in LK_BODIES:
            newer = next(i["version"] for i in INSTALLERS.values() if build in i["lks"])
            raise Stop(f"This Echo's bootloader is {build}. Installer {rig.details['version']} can't unlock that one, but {newer} can.\n"
                       f"Nothing was changed. Download {newer} from\n  {INSTALLER_PAGE}\nand run this again.")
        raise Stop(f"""This Echo's bootloader is {build}, which isn't one this can unlock.
Nothing was changed. Please open an issue with that build number: {ISSUES}
What worked on one Echo with an unsupported bootloader was a single Amazon update:
  1. Power it up normally and set it up in the Alexa app.
  2. Leave it plugged in until it has updated and restarted.
  3. Block its internet access at your router straight away.
  4. Run this same command again.
An update can't be undone.""")
    say(f"Bootloader {build}: supported.")
    make_recovery(rig, build)


def step_recovery(rig, folder, state):
    say("Starting the recovery in memory (nothing is written; a power cycle undoes it)...")
    if rig.tool("run_echo_fastboot.py", "--bundle", rig.bundle, "--adb", rig.adb_path, "--execute", private=True)[0]:
        state["done"] = []
        save_state(folder, state)
        raise Stop("The recovery didn't start. Nothing was written. Unplug mains, then run this again.\n" + HUB_TIP)


def step_backup(rig, folder, state):
    target = folder / f"backup-{stamp()}"
    say(f"Backing up every partition to {target}. Don't unplug anything.")
    if rig.tool("backup_device.py", "--adb", rig.adb_path, "--serial", RECOVERY, "--output", target, show=True)[0]:
        raise Stop("The backup failed. Nothing was written to the Echo. Run this again to retry.")
    check_backup(target)
    state["backup"] = str(target)
    state["idme_sha256"] = idme_hash(rig)
    say("Backup complete, and every file re-checked. Copy that folder somewhere else as well.")


def step_plan(rig, folder, state):
    need_same_echo(rig, state)
    files = check_backup(Path(state["backup"]))
    found = {slot: lk_in(files[slot]) for slot in ("lk_a", "lk_b")}
    say("Bootloaders: " + ", ".join(f"{slot} {build or 'unknown'}" for slot, build in found.items()))
    good = [slot for slot, build in found.items() if build in rig.details["lks"]]
    if not good:
        raise Stop("Neither slot holds the supported bootloader, so this can't go on. Nothing was written.")
    if "lk_a" not in good and rig.details["mixed_lk"] is False:
        raise Stop(f"""One Amazon update leaves the good bootloader in lk_b only, and installer {rig.details['version']} only looks in lk_a.
Nothing was written. Don't use --no-button-fastboot to get past this: it can leave you with no way back in.
v1.0.4 looks in both: download it from {INSTALLER_PAGE}
and run this again. The Echo still works as normal.""")
    common = ["--adb", rig.adb_path, "--serial", RECOVERY]
    cache = rig.installer / "donor-cache"
    code, out = rig.tool("install_bootchain.py", *common, "--work", folder / f"plan-bootchain-{stamp()}", "--donor-dir", cache,
                         "--ensure", "--dummy-meid")
    if code and "requires the qualified stock preloader" in out:
        raise Stop("This Echo's preloader (the first code it runs) isn't one the installer knows, so it can't be unlocked yet.\n"
                   "Nothing was written, and the Echo still works as normal. Only echo-mt8167-installer can add it: run its own "
                   "backup (Mode 0),\nwhich lists the parts it doesn't know, and report those at\n"
                   "  https://github.com/Devily0204/echo-mt8167-installer/issues")
    if code:
        raise Stop(f"The boot chain dry run failed. Nothing was written. Details: {rig.log}")
    code, out = rig.root_tool(*common, "--inspect-json")
    try:
        if code:
            raise ValueError
        info = json.loads(out[out.index("{"):])
    except ValueError:
        raise Stop(f"No slot has a supported Fire OS version. Nothing was written. Details: {rig.log}")
    work = folder / f"plan-root-{stamp()}"
    if (rig.root_tool(*common, "--work", work, "--adb-public-key", rig.key, "--donor-dir", cache, "--slot",
                      info["target_slot"], "--expect-active-slot", info["active_slot"])[0]
            or "plan-ready" not in (work / "events.jsonl").read_text()):
        raise Stop(f"The root dry run failed. Nothing was written. Details: {rig.log}")
    state["target"], state["active"] = info["target_slot"], info["active_slot"]
    say(f"Dry run OK. Active slot {info['active_slot'].upper()}, will patch slot {info['target_slot'].upper()} "
        f"({info.get('fingerprint')}).\n{info.get('reason', '')}")


def step_install(rig, folder, state):
    need_same_echo(rig, state)
    check_backup(Path(state["backup"]))
    say(f"""
This is the step that writes to flash: the boot chain, and boot_{state['target']}.
  - It can brick the Echo for good, especially if power is lost. Most of these have no rescue mode.
  - Backup: {state['backup']}
  - The installer undoes itself if a write fails. If it says ROLLBACK INCOMPLETE, keep the Echo powered.
  - It takes several minutes. At the end the Echo switches itself off, and its lights can freeze first. That's normal:
    don't unplug anything until this says it's installed.
  - On a laptop: plug it in and leave the lid open. Ctrl+C is switched off once this starts.""")
    confirm("Mains and USB both solid?", "WRITE")
    work = folder / f"install-{stamp()}"
    state["install_started"] = str(work)
    save_state(folder, state)
    code = rig.root_install(install_log(work), "--adb", rig.adb_path, "--serial", RECOVERY, "--work", work, "--adb-public-key", rig.key,
                            "--donor-dir", rig.installer / "donor-cache", "--slot", state["target"], "--expect-active-slot",
                            state["active"], "--expect-target-slot", state["target"], "--execute", "--yes")
    state["install_ended"] = True
    save_state(folder, state)
    settle_install(rig, folder, state)
    say("Installed, and every write read back OK.")


def install_log(work):
    return work.with_name(work.name + ".log")


def settle_install(rig, folder, state):
    """Work out what the last install left. Returns if it's installed, otherwise stops with what to do."""
    work = Path(state["install_started"])
    log = install_log(work)
    output = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    outcome = install_outcome(work, output, state.get("install_ended", False))
    rig.note(f"install outcome: {outcome}")
    if outcome == "installed":
        return
    if outcome == "unknown":
        raise Stop("DO NOT UNPLUG THE ECHO, and leave this computer on.\n"
                   "The install didn't finish, and it isn't certain that everything was put back. While the Echo has power it can "
                   "still be saved.\nIf the window was closed during the install, it may still be working: wait 20 minutes and run "
                   f"the same command again.\nOtherwise run this again with --report and open an issue: {ISSUES}\n"
                   f"Logs: {work} and {log}")
    state.pop("install_started")
    state.pop("install_ended", None)
    save_state(folder, state)
    if outcome == "untouched":
        raise Stop(f"The install stopped before it wrote anything. The Echo is as it was, so it's OK to unplug.\nDetails: {log}")
    raise Stop("The install failed, and everything it wrote was put back and read back OK. The Echo is as it was, so it's OK to "
               f"unplug.\nPlease report it before you try again: run this with --report and open an issue: {ISSUES}\nDetails: {log}")


def step_boot(rig, folder, state):
    say("""
  1. If this Echo has ever been on your Wi-Fi, block its internet at the router NOW.
  2. Unplug mains, plug it back in, no button. Leave USB in.""")
    ask("Press Enter once it's powered up: ")
    say("Waiting for it to boot (up to 5 minutes)...")
    serial = usb_root(rig, state, wait=300)
    if not serial:
        raise Stop("No root over USB yet. Give it a few minutes, then run this again.\n" + HUB_TIP)
    state["serial"] = serial
    say(f"Rooted and booted, slot {rig.shell(serial, 'getprop ro.boot.slot_suffix')}.")


def wifi_ip(rig, dev):
    out = rig.shell(dev, "ifconfig wlan0") + rig.shell(dev, WPA + " status")
    found = re.search(r"(?:inet addr:|ip_address=)(\d+\.\d+\.\d+\.\d+)", out)
    return found.group(1) if found else None


def wifi_mac(rig, dev):
    """The Echo's Wi-Fi address. Wi-Fi comes up a while after the rest of Fire OS, so this waits up to 2 minutes."""
    for attempt in range(40):
        found = re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", rig.shell(dev, "cat /sys/class/net/wlan0/address").strip().upper())
        if found and found.group() != "00:00:00:00:00:00":
            return found.group()
        if not attempt:
            say("Waiting for the Echo's Wi-Fi to start...")
        rig.sleep(3)
    raise Stop("The Echo's Wi-Fi hasn't started. Leave it on for a few minutes and run this again.")


def step_wifi(rig, folder, state):
    dev = need_usb(rig, state)
    state["ro_serial"] = rig.shell(dev, "getprop ro.serialno")
    mac = wifi_mac(rig, dev)
    say(f"\nThe Echo's Wi-Fi address (MAC): {mac}\nAt your router: block that MAC from the INTERNET (not from your own network), and "
        "reserve it an IP.\nWithout the block, an Amazon update could undo all of this.")
    confirm("Is the block in place?")
    ip = wifi_ip(rig, dev)
    if ip and ask(f"It's already on Wi-Fi at {ip}. Keep that? [Y/n] ").lower() in ("", "y", "yes"):
        state["ip"] = ip
        return
    if "PONG" not in rig.shell(dev, WPA + " ping"):
        raise Stop("The Echo's Wi-Fi service isn't answering. Wait a minute and run this again.")
    ssid = ask("Wi-Fi name (exactly as it appears; if 5 GHz won't connect, try 2.4 GHz): ")
    password = getpass.getpass("Wi-Fi password (hidden): ")
    if not ssid or not 8 <= len(password) <= 63:
        raise Stop("The name can't be empty and a WPA password is 8 to 63 characters. Nothing was changed.")
    # Only the derived key goes to the Echo, as hex, so there is nothing to escape
    psk = hashlib.pbkdf2_hmac("sha1", password.encode(), ssid.encode(), 4096, 32).hex()
    net = re.findall(r"^\d+$", rig.shell(dev, WPA + " add_network"), re.M)
    if not net:
        raise Stop("The Echo wouldn't add a network. Nothing was saved.")
    for item in (f"ssid {ssid.encode().hex()}", f"psk {psk}", "key_mgmt WPA-PSK", "scan_ssid 1", "priority 10"):
        if "OK" not in rig.shell(dev, f"{WPA} set_network {net[-1]} {item}"):
            rig.shell(dev, f"{WPA} remove_network {net[-1]}")
            raise Stop(f"The Echo refused the Wi-Fi setting '{item.split()[0]}'. Nothing was saved.")
    for command in (f"enable_network {net[-1]}", "save_config", "reassociate"):
        if "OK" not in rig.shell(dev, f"{WPA} {command}"):
            raise Stop(f"Wi-Fi step '{command.split()[0]}' failed. Run this again.")
    for _ in range(30):
        rig.sleep(3)
        ip = wifi_ip(rig, dev)
        if ip:
            break
    if not ip:
        raise Stop("No IP address after 90 seconds. Check the name and the password, or try a 2.4 GHz network, then run this again.")
    state["ip"] = ip
    say(f"On Wi-Fi at {ip}.")


def copy_hassmic(rig, dev, files, conf=None):
    """Copy and check everything. The old copy stays in use until the new one is complete, so this is safe to repeat.

    With `conf` this is a first install. Without it, it's an update: the owner's hassmic.conf is left alone and the
    old version is kept as sys.old, to go back to.
    """
    not_on = "It isn't switched on." if conf else "The old version is still in place."
    rig.shell(dev, "for p in $(pidof hassmic); do kill $p; done")
    rig.shell(dev, f"rm -rf {S}.new; mkdir -p {S}.new")
    for local, name in files:
        rig.push(dev, local, f"{S}.new/{name}")
    rig.shell(dev, f"grep -q ^LED_CUSTOM=0 {S}.new/device.conf || echo LED_CUSTOM=0 >> {S}.new/device.conf")
    # Fire OS's own chmod ignores "chmod 755 ." without saying so; busybox's works
    rig.shell(dev, f"cd {S}.new && chown -R 0:0 . && chmod 0644 * && chmod 0755 hassmic runas plugrun otatool "
                   f"mixcap mixplay pryon_test *.sh && {BB} chmod 755 {S}.new")
    if rig.shell(dev, f"{BB} stat -c %A {S}.new; {BB} find {S}.new -perm -o+w -o -perm -g+w").splitlines() != ["drwxr-xr-x"]:
        raise Stop(f"hassmic's files have the wrong permissions, so the launcher would refuse them. {not_on}")
    if "No such" in rig.shell(dev, f"ls {S}.new/main.sh {S}.new/hassmic {S}.new/device.conf {S}.new/lockdown.sh 2>&1"):
        raise Stop(f"Some hassmic files didn't arrive. {not_on}")
    groups = rig.shell(dev, f"grep ^DAEMON_GROUPS= {S}.new/device.conf").partition("=")[2]
    if "uid=5100" not in rig.shell(dev, f"{S}.new/runas puffin {groups} id"):
        raise Stop(f"hassmic's user check failed. {not_on}")
    if not conf:
        # A retry can land here with the swap half or fully done, so a sys.old that exists is never replaced
        rig.shell(dev, f"{{ [ -d {S}.old ] || mv {S} {S}.old; }} && rm -rf {S} && mv {S}.new {S}; sync")
        return
    rig.shell(dev, f"rm -rf {S}.old; [ -d {S} ] && mv {S} {S}.old; mv {S}.new {S} && rm -rf {S}.old")
    rig.push(dev, conf, f"{H}/hassmic.conf")          # this file is the on switch, so it goes last
    rig.shell(dev, f"chown 0:0 {H} {H}/hassmic.conf; {BB} chmod 755 {H}; {BB} chmod 644 {H}/hassmic.conf")


def hassmic_files(source, temp):
    """Everything that goes in the Echo's hassmic folder, as [(local file, name on the Echo)]."""
    files = unpack_hassmic(source, temp / "pkg")
    boot = temp / "boot.sh"
    boot.write_bytes(b"#!/system/bin/sh\n# hassmic is started from the boot image; main.sh calls back through this\n"
                     b'exec /sbin/root-adb/busybox sh /sbin/root-adb/hassmic.sh "$@"\n')
    return [*files, (boot, "boot.sh")]


def pick_build(rig, dev, files):
    """Leave out whisper detection on a Fire OS that's too old for it. Without this hassmic can't even start there."""
    plain = [f for f in files if f[1] == "hassmic-nowhisper"]
    files = [f for f in files if f[1] != "hassmic-nowhisper"]
    lacks = rig.shell(dev, f"if [ -f {PRYON} ]; then for s in {' '.join(WHISPER)}; do grep -q WhisperApi_$s {PRYON} || echo lacks $s; done; fi")
    if "lacks " not in lacks:
        return files
    if not plain:
        raise Stop("This Echo's Fire OS is too old for this hassmic-crumpet.zip, so it wouldn't start. Nothing was copied.\n"
                   f"Download the newest one and run this again: {RELEASES}")
    say("This Echo has an older Fire OS that can't detect whispering, so it gets the hassmic build without that. "
        "Everything else is the same.")
    return [(plain[0][0], name) if name == "hassmic" else (local, name) for local, name in files]


def copy_with_retries(rig, dev, state, source, files, conf=None):
    for attempt in range(1, 4):
        say(f"Copying hassmic over {'Wi-Fi' if ':' in dev else 'USB'} ({source.name}, {len(files)} files)...")
        try:
            copy_hassmic(rig, dev, files, conf)
            return dev
        except Dropped:
            if attempt == 3:
                raise
            say("The connection dropped. Reconnecting and starting the copy again...")
            dev = any_root(rig, state, wait=120)
            if not dev:
                raise


def is_listening(rig, dev):
    # 0x65C5 = port 26053, state 0A = listening
    return ":65C5" in rig.shell(dev, "grep -E ':65C5 [0-9A-F]+:0000 0A' /proc/net/tcp /proc/net/tcp6")


def comes_up(rig, dev, minutes):
    for _ in range(minutes * 12):
        if is_listening(rig, dev):
            return True
        rig.sleep(5)
    return False


def restart_and_wait(rig, dev, state):
    """Restart the Echo and wait for hassmic. Returns (device or None if it never came back, is hassmic up)."""
    boot_id = "cat /proc/sys/kernel/random/boot_id"
    say("Restarting the Echo and waiting for hassmic (up to 8 minutes)...")
    before = rig.shell(dev, boot_id)
    rig.adb("-s", dev, "reboot")
    rig.sleep(30)
    dev = any_root(rig, state, wait=240)
    if not dev:
        return None, False
    for _ in range(48):
        try:
            # Still the same boot: it hasn't restarted yet, so what's running now says nothing about the new files
            if (not before or rig.shell(dev, boot_id) != before) and is_listening(rig, dev):
                state["ip"] = wifi_ip(rig, dev) or state.get("ip")
                return dev, True
        except Dropped:
            dev = any_root(rig, state, wait=60) or dev
        rig.sleep(5)
    return dev, False


def show_hassmic_log(rig, dev):
    say(rig.shell(dev, f"tail -30 {H}/boot.log; logcat -d -s rootadb-hassmic | tail -10"))


def step_hassmic(rig, folder, state):
    dev = any_root(rig, state, wait=60) or need_usb(rig, state)
    if "No such" in rig.shell(dev, "ls /sbin/root-adb/hassmic.sh 2>&1"):
        raise Stop("This Echo's boot image has no hassmic launcher, so hassmic would never start.")
    source = newest("hassmic-crumpet*.zip")
    if source is None:
        raise Stop("hassmic-crumpet.zip has gone. Put it back in Downloads and run this again.")
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        files, conf = pick_build(rig, dev, hassmic_files(source, temp)), temp / "hassmic.conf"
        conf.write_bytes(b"# Delete this file and reboot = stock Fire OS with Alexa.\n"
                         b"# ADB_WIFI=1: leave ADB over Wi-Fi open (your own network only, key required).\nADB_WIFI=1\n")
        dev = copy_with_retries(rig, dev, state, source, files, conf)
    dev, up = restart_and_wait(rig, dev, state)
    if not dev:
        raise Stop("It hasn't come back over Wi-Fi or USB. Give it a few minutes and run this again.")
    if not up:
        show_hassmic_log(rig, dev)
        raise Stop("hassmic didn't start. Its log is above.")
    say("hassmic is running.")


def step_done(rig, folder, state):
    say(f"""
Finished. In Home Assistant:
  1. Settings > Devices & services > Add integration > ESPHome, host {state.get('ip')}, port 26053.
     Close the Voice Satellite wizard if it pops up.
  2. On the Echo's device page set Wake word to Alexa. It starts on "no wake word" and won't answer until you do.
  3. Leave Assistant on "preferred", and pick its room.
  4. Say "Alexa, what time is it?"
Then the USB cable can come out. Copy {state.get('backup')} somewhere safe, and never share it.""")


def go_back(rig, dev, state):
    """Put the version from before the update back. Returns whether hassmic runs again."""
    rig.shell(dev, f"[ -d {S}.old ] && rm -rf {S} && mv {S}.old {S}; sync")
    return restart_and_wait(rig, dev, state)[1]


def update(name, ip=None, rig=None, base=None):
    """Put the newest downloaded hassmic on an Echo that has been through the setup. The unlock isn't touched."""
    folder = (base or Path.home() / "crumpet-setups") / name
    state = load_state(folder)
    if "hassmic" not in state["done"]:
        raise Stop(f"'{name}' hasn't finished the setup on this computer, so there's nothing to update. Use the --name you gave it then.")
    if ip:
        if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
            raise Stop("--ip needs an address like 192.168.1.50")
        state["ip"] = ip
    rig = rig or Rig(folder / "setup.log")
    source = newest("hassmic-crumpet*.zip")
    if source is None:
        raise Stop(f"Download the new hassmic-crumpet.zip and leave it in Downloads: {RELEASES}")
    dev = any_root(rig, state, wait=30)
    if not dev:
        raise Stop(f"Can't reach '{name}' at {state.get('ip')} or over USB. Is it on? If its address has changed, add --ip and the new one.\n"
                   "It has to be this computer, because the Echo only trusts the one that set it up.")
    # sys.old is only there if an earlier update never got as far as checking itself
    if "yes" in rig.shell(dev, f"[ -d {S}.old ] && echo yes"):
        say("Checking on an earlier update...")
        if "yes" in rig.shell(dev, f"[ -f {S}/main.sh ] && echo yes") and comes_up(rig, dev, 3):
            rig.shell(dev, f"rm -rf {S}.old")
        else:
            say("It didn't finish. Putting the version from before it back first...")
            if not go_back(rig, dev, state):
                raise Stop("hassmic still isn't running. Give it a few minutes and run this again. If that doesn't help, "
                           f"run it with --report and open an issue: {ISSUES}")
            dev = any_root(rig, state, wait=60) or dev
    if "No such" in rig.shell(dev, f"ls {S}/main.sh {H}/hassmic.conf /sbin/root-adb/hassmic.sh 2>&1"):
        raise Stop("hassmic isn't switched on on this Echo, so there's nothing to update.")
    with tempfile.TemporaryDirectory() as temp:
        files = pick_build(rig, dev, hassmic_files(source, Path(temp)))
        there = dict(line.split(None, 1)[::-1] for line in rig.shell(dev, f"cd {S} && {BB} sha256sum *").splitlines()
                     if re.match(r"[0-9a-f]{64}\s", line))
        # device.conf gets a line added on the Echo, so it never matches
        if all(there.get(remote) == sha256(local) for local, remote in files if remote != "device.conf"):
            say(f"'{name}' already has the version in {source}. Nothing to do.")
            save_state(folder, state)
            return
        say(f"This puts {source}\non '{name}'. Your settings and the unlock stay as they are. It won't answer for about 5 minutes.")
        confirm("Update it now?")
        dev = copy_with_retries(rig, dev, state, source, files)
    dev, up = restart_and_wait(rig, dev, state)
    if not dev:
        raise Stop("It hasn't come back over Wi-Fi or USB. Give it a few minutes and run the same command again: it checks the update "
                   "and puts the old version back if it has to.")
    if not up:
        show_hassmic_log(rig, dev)
        back = go_back(rig, dev, state)
        raise Stop("The new version didn't start. Its log is above.\n" + ("The old one is back and running." if back else
                   "The old one was put back but isn't running yet. Give it a few minutes and run this again.")
                   + f"\nPlease run this with --report and open an issue: {ISSUES}")
    rig.shell(dev, f"rm -rf {S}.old")
    save_state(folder, state)
    say("Updated, and hassmic is running.")


def run(name, installer_zip=None, allow_untested=False, rig=None, base=None):
    good_name(name)
    base = base or Path.home() / "crumpet-setups"
    folder = base / name
    folder.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(base, 0o700)
    state = load_state(folder)
    rig = rig or Rig(folder / "setup.log")
    if "install" not in state["done"] and state.get("install_started"):
        # The last run never saw how its install ended. The install carries on without it, so it may well have worked.
        settle_install(rig, folder, state)
        say("The earlier install did finish. Carrying on from there.")
        finished(folder, state, "install")
    if "install" not in state["done"]:
        rig.installer, rig.details = get_installer(installer_zip, allow_untested, base)
        say(f"Using echo-mt8167-installer {rig.details['version']}.")
        state["installer_edited"] = rig.details.get("edited", [])
        if state["installer_edited"]:
            say(f"""
WARNING: these files of the installer have been changed since it was unpacked:
  {', '.join(state['installer_edited'][:10])}
If that wasn't you, or you're not sure it's right, press Ctrl+C now and delete this folder. It's unpacked fresh next time:
  {rig.installer}
Its safety checks are there because a wrong write can kill the Echo.""")
        preflight(rig, folder)
        # The recovery lives in memory only. If it's gone the Echo may have booted, and changed: start over, new backup too.
        if in_recovery(rig):
            state["done"] = sorted({*state["done"], "fastboot", "recovery"} - {"plan"}, key=STEPS.index)
        else:
            state["done"] = []
    for number, step in enumerate(STEPS, 1):
        if step in state["done"] and step != "done":
            say(f"[{number}/{len(STEPS)}] {step}: already done")
            continue
        say(f"\n[{number}/{len(STEPS)}] {step}")
        globals()["step_" + step](rig, folder, state)
        finished(folder, state, step)


def finished(folder, state, step):
    state["done"] = [s for s in STEPS if s in {*state["done"], step}]
    if step == "install":
        state.pop("install_started", None)
        state.pop("install_ended", None)
    save_state(folder, state)


def redact(text, state):
    """Take out what identifies this Echo, this PC's user or their network."""
    home = str(Path.home())
    # Windows paths also turn up with \\\\ (inside JSON) or / in them
    for form in (home.replace("\\", "\\\\"), home.replace("\\", "/")):
        text = re.sub(re.escape(form), "[home]", text, flags=re.I if os.name == "nt" else 0)
    for value, label in ((state.get("serial"), "serial"), (state.get("ro_serial"), "serial"), (state.get("idme_sha256"), "echo-id"), (home, "home")):
        if value:
            text = text.replace(value, f"[{label}]")
    for pattern, label in (
            (r"(?i)([a-z]:[\\/]+Users[\\/]+|/home/|/Users/)[^\\/\s\"']+", r"\1[user]"),
            (r"(?i)\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "[uuid]"),      # wpa_supplicant makes its from the MAC
            (r"(?<=set_network )(\d+ ssid ).*", r"\1[wifi name]"),
            (r"(?m)^(\s*(?:ssid|bssid|id_str|address|p2p_device_address)=).*", r"\1[hidden]"),
            (r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b", "[mac]"),
            (r"\b(?:[0-9A-Fa-f]{1,4}:){3,7}[0-9A-Fa-f]{0,4}\b", "[ipv6]"),
            (r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "[ip]"),
            # not after our own [serial] label, and not on the next line: that hid harmless text
            (r"(?i)(?<!\[)\b(serial(?:no)?|dsn|meid|unlock_code|otu_code|mac_addr)([^\w\n]{1,4})[\w-]{6,}", r"\1\2[hidden]"),
            (r"\bG[0-9A-Z]{13,19}\b", "[serial]")):
        text = re.sub(pattern, label, text)
    return text


def report(name, base=None):
    folder = (base or Path.home() / "crumpet-setups") / name
    log = folder / "setup.log"
    if not log.is_file():
        raise Stop(f"Nothing to report: there's no log for '{name}'.")
    state = load_state(folder)
    if log.stat().st_size > 5_000_000:
        raise Stop(f"{log} is unusually big. Send a short part of it by hand instead.")
    head = (f"crumpet-setup report\nsystem: {sys.platform}, Python {sys.version.split()[0]}\n"
            f"steps done: {', '.join(state['done']) or 'none'}\nslots: active {state.get('active')}, target {state.get('target')}\n"
            f"install left unfinished: {'yes' if state.get('install_started') else 'no'}\n"
            f"installer files changed by hand: {', '.join(state.get('installer_edited', [])) or 'none'}\n\n")
    out = folder / "report-safe-to-share.txt"
    out.write_text(head + redact(log.read_text(encoding="utf-8", errors="replace"), state), encoding="utf-8")
    say(f"Wrote {out}\nRead it through before you post it: look for your Wi-Fi name, serial number or real name.\n"
        "Post only that file. Never post the backup or the rest of that folder.")


def good_name(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
        raise Stop("An Echo's name can only use letters, numbers, - and _ (no spaces).")
    return name


def pick_name(setting_up, base=None):
    """Which Echo is meant when no --name was given, as when Setup-Windows.bat is double-clicked."""
    base = base or Path.home() / "crumpet-setups"
    done = {p.parent.name: load_state(p.parent)["done"] for p in sorted(base.glob("*/state.json"))}
    if not setting_up:
        if len(done) > 1:
            raise Stop("Which Echo? Add --name and one of: " + ", ".join(done))
        return next(iter(done), "echo")
    part_way = [name for name, steps in done.items() if "done" not in steps]
    if len(part_way) > 1:
        raise Stop("More than one Echo is part way through. Add --name and one of: " + ", ".join(part_way))
    if part_way:
        say(f"Carrying on with '{part_way[0]}'. For a different Echo, press Ctrl+C now and add --name and a new name.")
        return part_way[0]
    if done:
        say("Finished already: " + ", ".join(done) + ".\nSetting up another Echo? Give it a new name, so the two don't get mixed up.")
        name = ask("Name for the new Echo, such as kitchen: ")
        if name.lower() in {known.lower() for known in done}:
            raise Stop(f"'{name}' is already finished. Run this again and pick a name you haven't used.")
        return good_name(name)
    return good_name(ask("Name for this Echo, such as kitchen (Enter = echo): ") or "echo")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", help="your name for this Echo; use a new one for each (it asks if you leave this out)")
    parser.add_argument("--installer", help="path to echo-mt8167-installer.zip (default: newest in Downloads)")
    parser.add_argument("--allow-untested-installer", action="store_true")
    parser.add_argument("--update", action="store_true", help="put a newer hassmic-crumpet.zip on a finished Echo, over Wi-Fi")
    parser.add_argument("--ip", help="with --update: the Echo's address, if it has changed")
    parser.add_argument("--report", action="store_true", help="write a log that's safe to share")
    parser.add_argument("--status", action="store_true", help="show how far this Echo has got")
    args = parser.parse_args(argv)
    try:
        if sys.version_info < (3, 10):
            raise Stop(f"Python 3.10 or newer is needed: echo-mt8167-installer doesn't start with older ones. This is {sys.version.split()[0]}.")
        if args.name is None:
            args.name = pick_name(not (args.report or args.update or args.status))
        good_name(args.name)
        if args.report:
            report(args.name)
        elif args.update:
            update(args.name, args.ip)
        elif args.status:
            done = load_state(Path.home() / "crumpet-setups" / args.name)["done"]
            for step in STEPS:
                say(f"{'done' if step in done else '  - '}  {step}")
        else:
            run(args.name, args.installer, args.allow_untested_installer)
    except (Stop, OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        say(f"\nSTOP: {error}")
        return 1
    except (KeyboardInterrupt, EOFError):
        say("\nStopped. Run the same command again to carry on.")
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
