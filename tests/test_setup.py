"""crumpet-setup.py against a pretend Echo: order, stops and resume. No hardware, no installer needed."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("crumpet_setup", ROOT / "crumpet-setup.py")
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)

IDME, USB, WIFI = "a" * 64, "G0TESTSERIAL", "10.0.0.9:5555"
MARCH = "df24712-20210312_072713"
BODIES = {build: f"code of {build}".encode() for build in cs.LK_BODIES}


def image(build):
    return struct.pack("<2I", 0x58881688, len(BODIES[build])).ljust(512, b"\0") + BODIES[build] + b"\xff"


GOOD = image(cs.GOOD_LK)


def events(*names): return "".join(json.dumps(dict(event=n)) + "\n" for n in names)


LAST = "Traceback:\nRuntimeError: Root-ADB installation failed (x). Original boot_b and slot B were restored.\n"
HALF = (events("write-failed"), events("write", "rollback-verified"), LAST)        # one block put back, no word on the rest
RESTORED = (events("write-failed", "rollback-bootchain-verified"), events("write", "rollback-verified"), LAST)
UNTOUCHED = (events("plan-ready", "write-failed"), "", LAST)


class FakeRig:
    def __init__(self, log):
        self.log, self.mode, self.build, self.board = log, "fastboot", cs.GOOD_LK, "crumpet"
        self.adb_path, self.calls, self.pushed, self.commands = "adb", [], [], []
        self.idme, self.install_ok, self.hassmic_up = IDME, True, True
        self.failure, self.window_closed, self.half_built = HALF, False, False
        self.odd_preloader = False
        self.mac, self.lacks = ["aa:bb:cc:dd:ee:ff"], ""
        self.wifi = self.usb = True; self.joined = False; self.wifi_serial = USB; self.drops = 0; self.pushed_to = []
        self.lk = {"lk_a": GOOD, "lk_b": GOOD}
        self.key = self.bundle = self.installer = Path("x")
        self.details = {}

    def sleep(self, _): pass
    def adb(self, *args, **_):
        if args[0] == "connect": self.joined = self.wifi
        if args[0] == "disconnect": self.joined = False
        return 0, ""

    def push(self, dev, local, remote):
        if self.drops:
            self.drops -= 1
            raise cs.Dropped("error: closed")
        self.pushed.append(remote); self.pushed_to.append(dev)

    def devices(self):
        if self.mode == "normal":
            return [(USB, "device")] * self.usb + [(WIFI, "device")] * self.joined
        return {"recovery": [(cs.RECOVERY, "recovery")], "normal": [(USB, "device")]}.get(self.mode, [])

    def tool(self, name, *args, **_):
        args = [str(a) for a in args]
        self.calls.append((name, args))
        if "--getvar-all" in args:
            return 0, json.dumps(dict(board=self.board, fastboot=dict(lk_build_desc=self.build)))
        if name == "build_echo_fastboot.py":
            out = Path(args[args.index("--output") + 1]); out.write_text("bundle"); out.with_suffix(".json").write_text("{}")
        if name == "install_bootchain.py" and self.odd_preloader:
            return 1, "ValueError: installation requires the qualified stock preloader and TEE1"
        if name == "device_data.py" and self.half_built:
            return 1, ""
        if name == "run_echo_fastboot.py":
            self.mode = "recovery"
        if name == "backup_device.py":
            out = Path(args[args.index("--output") + 1]); out.mkdir()
            parts = []
            for n in sorted(cs.MUST_HAVE):
                data = self.lk.get(n, n.encode())
                (out / f"{n}.bin").write_bytes(data)
                parts.append(dict(name=n, file=f"{n}.bin", size=len(data), sha256=hashlib.sha256(data).hexdigest()))
            (out / "manifest.json").write_text(json.dumps(dict(state="complete", partitions=parts)))
        return 0, ""

    def root_tool(self, *args, **_):
        args = [str(a) for a in args]
        self.calls.append(("root", args))
        if "--inspect-json" in args:
            return 0, json.dumps(dict(active_slot="b", target_slot="b", fingerprint="NS65751"))
        work = Path(args[args.index("--work") + 1]); work.mkdir()
        (work / "events.jsonl").write_text(events("plan-ready"))
        return 0, ""

    def note(self, text): pass

    def root_install(self, output, *args):
        args = [str(a) for a in args]
        self.calls.append(("root", args))
        work = Path(args[args.index("--work") + 1]); (work / "bootchain").mkdir(parents=True)
        main, chain, last = (events("root-adb-complete"), "", "") if self.install_ok else self.failure
        (work / "events.jsonl").write_text(main); (work / "bootchain" / "events.jsonl").write_text(chain)
        Path(output).write_text(last)
        if self.window_closed:
            raise KeyboardInterrupt
        self.mode = "normal" if self.install_ok else self.mode
        return 0 if self.install_ok else 1

    def shell(self, dev, cmd):
        self.commands.append(cmd)
        if "libpryon" in cmd: return self.lacks
        if "ro.serialno" in cmd: return self.wifi_serial if dev == WIFI else USB
        for key, answer in (("/proc/mtd", 'mtd6: 00040000 00040000 "idme_nand"'), ("sha256sum /dev", self.idme + "  x"),
                            ("ro.product.device", "crumpet"), ("wlan0/address", self.mac.pop(0) if len(self.mac) > 1 else self.mac[0]), ("runas puffin", "uid=5100"),
                            ("DAEMON_GROUPS", "DAEMON_GROUPS=1"), ("stat -c %A", "drwxr-xr-x"),
                            ("65C5", ":65C5" if self.hassmic_up else ""), ("ifconfig", "inet addr:10.0.0.9")):
            if key in cmd:
                return answer
        return "uid=0(root)" if cmd == "id" else ""

    def writes(self): return [a for n, a in self.calls if "--execute" in a and n == "root"]


class Setup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.rig, self.typed = FakeRig(self.base / "log"), "WRITE"
        self.version, self.up = "v1.0.3", self.base / "up"
        (self.up / "tools").mkdir(parents=True)
        self.build = self.base / "hassmic-crumpet.zip"
        with zipfile.ZipFile(self.build, "w") as z:
            for n in ("hassmic", "main.sh", "device.conf", "hassmic.rc", "wakealign/x.wa", "system/lockdown.sh", "system/sysinstall.sh"):
                z.writestr(n, n)
            z.writestr("SHA256SUMS", hashlib.sha256(b"hassmic").hexdigest() + "  hassmic\n")
        for name, value in (("newest", lambda p: self.build), ("preflight", lambda r, f: None), ("say", lambda *a: None),
                            ("LK_BODIES", {b: (len(d), hashlib.sha256(d).hexdigest()) for b, d in BODIES.items()}),
                            ("get_installer", lambda *a: (self.up, next(i for i in cs.INSTALLERS.values() if i["version"] == self.version))),
                            ("ask", lambda t: self.typed if "WRITE" in t else "yes")):
            patch = mock.patch.object(cs, name, value); patch.start(); self.addCleanup(patch.stop)

    def go(self, stop=None):
        if stop is None:
            return cs.run("e", rig=self.rig, base=self.base)
        with self.assertRaisesRegex(cs.Stop, stop):
            cs.run("e", rig=self.rig, base=self.base)

    def count(self, tool): return [n for n, _ in self.rig.calls].count(tool)

    def test_whole_run(self):
        self.go()
        state = cs.load_state(self.base / "e")
        self.assertEqual(state["done"], list(cs.STEPS))
        self.assertNotIn("install_started", state)
        self.assertEqual(len(self.rig.writes()), 1)
        first_write = next(i for i, (_, a) in enumerate(self.rig.calls) if "--yes" in a)
        order = [n for n, _ in self.rig.calls]
        self.assertLess(order.index("backup_device.py"), order.index("install_bootchain.py"))
        self.assertLess(order.index("install_bootchain.py"), first_write)
        self.assertNotIn("--execute", self.rig.calls[order.index("install_bootchain.py")][1])
        self.assertTrue(self.rig.pushed[-1].endswith("/hassmic.conf"))
        self.assertFalse([p for p in self.rig.pushed if "sysinstall" in p or p.endswith("hassmic.rc")])
        self.assertFalse([a for _, a in self.rig.calls if "--no-button-fastboot" in a or "--skip-bootchain" in a])

    def test_old_bootloader_or_other_board_stops_first(self):
        self.rig.build = MARCH
        self.go("but v1.0.4 can")
        self.rig.build = "daaf8c4-20210730_062616"
        self.go("single Amazon update")
        self.rig.build, self.rig.board = cs.GOOD_LK, "doebrite"
        self.go("not a crumpet")
        self.assertEqual(len(self.rig.calls), 3)

    def test_mixed_slots(self):
        for old in (b"never seen", image(MARCH)):
            self.rig = FakeRig(self.base / "log")
            self.rig.lk["lk_a"], self.version = old, "v1.0.3"
            self.go("only looks in lk_a")
            self.assertFalse(self.rig.writes())
            self.version = "v1.0.4"
            self.go()
            self.assertEqual(len(self.rig.writes()), 1)
            (self.base / "e" / "state.json").unlink()

    def test_unknown_preloader_is_named(self):
        self.rig.odd_preloader = True
        self.go("preloader .* isn't one the installer knows")
        self.assertFalse(self.rig.writes())

    def test_unknown_bootloader_in_both_slots(self):
        self.version, self.rig.lk = "v1.0.4", {"lk_a": b"x", "lk_b": b"y"}
        self.go("Neither slot")
        self.assertFalse(self.rig.writes())

    def test_recovery_is_built_for_the_bootloader(self):
        self.version, self.rig.build, self.rig.lk = "v1.0.4", MARCH, {"lk_a": image(MARCH), "lk_b": image(MARCH)}
        (self.up / "tools" / "lk_profiles.py").write_text("")
        self.rig.half_built = True
        self.go("couldn't build")
        self.rig.half_built = False
        self.go()
        self.assertEqual(self.count("build_echo_fastboot.py"), 2)                       # the half-built one wasn't used
        for name in ("build_echo_fastboot.py", "device_data.py"):
            args = next(a for n, a in self.rig.calls if n == name)
            self.assertEqual(args[args.index("--lk-build") + 1], MARCH)
        self.assertIn(MARCH, self.rig.bundle.name)
        cs.run("second", rig=FakeRig(self.base / "log"), base=self.base)                # another Echo, another bootloader
        self.assertEqual(len(list(self.up.glob("crumpet-setup-recovery-*.bin"))), 2)

    def test_v103_isnt_given_an_option_it_doesnt_have(self):
        self.go()
        self.assertFalse([a for _, a in self.rig.calls if "--lk-build" in a])

    def test_hassmic_goes_over_wifi_and_falls_back_to_usb(self):
        self.go()
        self.assertEqual(set(self.rig.pushed_to), {WIFI})
        for change in (dict(wifi=False), dict(wifi_serial="SOMEONE-ELSE")):     # no Wi-Fi route, or the IP is another device
            self.rig = FakeRig(self.base / "log")
            vars(self.rig).update(change)
            cs.run("e" + str(len(change)) + next(iter(change)), rig=self.rig, base=self.base)
            self.assertEqual(set(self.rig.pushed_to), {USB})

    def test_waits_for_wifi_before_showing_the_mac(self):
        shown, late = [], "/system/bin/sh: cat: /sys/class/net/wlan0/address: No such file or directory"
        with mock.patch.object(cs, "say", lambda text="": shown.append(text)):
            self.rig.mac = [late, late, "00:00:00:00:00:00", "aa:bb:cc:dd:ee:ff"]
            self.go()
            self.assertIn("AA:BB:CC:DD:EE:FF", "".join(shown)); self.assertNotIn("NO SUCH", "".join(shown).upper())
            self.rig = FakeRig(self.base / "log"); self.rig.mac = [late]
            with self.assertRaisesRegex(cs.Stop, "Wi-Fi hasn't started"):
                cs.run("late", rig=self.rig, base=self.base)

    def test_old_fire_os_gets_the_build_without_whisper(self):
        self.rig.lacks = "lacks setLogEventHandler"
        self.go("too old for this hassmic-crumpet.zip")                       # an older zip, without the second build
        self.assertFalse(self.rig.pushed)
        with zipfile.ZipFile(self.build, "a") as z:
            z.writestr("hassmic-nowhisper", "plain")
        for lacks, want in (("lacks setLogEventHandler", b"plain"), ("", b"hassmic")):
            rig = FakeRig(self.base / "log"); rig.lacks = lacks; sent = {}
            rig.push = lambda dev, local, remote: sent.update({Path(remote).name: Path(local).read_bytes()})
            cs.run("w" + str(len(lacks)), rig=rig, base=self.base)
            self.assertEqual(sent["hassmic"], want); self.assertNotIn("hassmic-nowhisper", sent)

    def test_usb_may_vanish_once_wifi_is_up(self):
        real = cs.step_wifi
        with mock.patch.object(cs, "step_wifi", lambda *a: (real(*a), setattr(self.rig, "usb", False))):
            self.go()
        self.assertEqual(set(self.rig.pushed_to), {WIFI})

    def test_dropped_copy_starts_again_and_never_switches_on_half_a_copy(self):
        self.rig.drops = 2
        self.go()
        self.assertEqual(sum(p.endswith("hassmic.conf") for p in self.rig.pushed), 1)
        self.assertEqual(len(self.rig.writes()), 1)
        self.rig = FakeRig(self.base / "log"); self.rig.drops = 99
        with self.assertRaisesRegex(cs.Stop, "dropped"):
            cs.run("f", rig=self.rig, base=self.base)
        self.assertFalse(self.rig.pushed)
        self.rig.drops = 0
        cs.run("f", rig=self.rig, base=self.base)
        self.assertEqual(len(self.rig.writes()), 1)

    def test_needs_the_typed_word(self):
        self.typed = "yes"
        self.go("Stopped")
        self.assertFalse(self.rig.writes())
        self.assertNotIn("install_started", cs.load_state(self.base / "e"))

    def test_failed_install_blocks_a_blind_retry(self):
        self.rig.install_ok = False
        self.go("DO NOT UNPLUG")
        self.rig.install_ok = True
        for self.rig.mode in ("recovery", "fastboot"):
            self.go("DO NOT UNPLUG")
        self.assertEqual(len(self.rig.writes()), 1)

    def test_install_that_was_fully_undone_may_be_tried_again(self):
        for self.rig.failure, says in ((RESTORED, "put back and read back OK"), (UNTOUCHED, "before it wrote anything")):
            self.rig.install_ok = False
            self.go(says)
            self.assertNotIn("install_started", cs.load_state(self.base / "e"))
        self.rig.install_ok = True
        self.go()
        self.assertEqual(len(self.rig.writes()), 3)

    def test_window_closed_during_the_install(self):
        self.rig.window_closed = True
        with self.assertRaises(KeyboardInterrupt):
            cs.run("e", rig=self.rig, base=self.base)
        self.rig.mode, self.rig.window_closed = "normal", False        # the install carried on, and worked
        self.go()
        self.assertEqual(len(self.rig.writes()), 1)
        self.rig = FakeRig(self.base / "log")
        self.rig.install_ok, self.rig.window_closed, self.rig.failure = False, True, UNTOUCHED
        with self.assertRaises(KeyboardInterrupt):
            cs.run("f", rig=self.rig, base=self.base)
        with self.assertRaisesRegex(cs.Stop, "DO NOT UNPLUG"):         # nothing written yet, but it may still be going
            cs.run("f", rig=self.rig, base=self.base)

    def test_other_echo_or_damaged_backup_never_writes(self):
        real = cs.step_plan
        with mock.patch.object(cs, "step_plan", lambda *a: (real(*a), setattr(self.rig, "idme", "b" * 64))):
            self.go("isn't the Echo")
        self.rig.idme = IDME
        def damage(r, f, s): real(r, f, s); (Path(s["backup"]) / "tee1.bin").write_bytes(b"x")
        with mock.patch.object(cs, "step_plan", damage):
            self.go("damaged")
        self.assertFalse(self.rig.writes())

    def test_new_backup_once_the_recovery_is_gone(self):
        self.typed = "no"
        self.go("Stopped"); self.go("Stopped")
        self.assertEqual(self.count("backup_device.py"), 1)
        self.rig.mode = "fastboot"
        self.go("Stopped")
        self.assertEqual(self.count("backup_device.py"), 2)

    def test_hassmic_failure_resumes_without_reflashing(self):
        self.rig.hassmic_up = False
        self.go("didn't start")
        self.rig.hassmic_up = True
        self.go()
        self.assertEqual(len(self.rig.writes()), 1)


class Outcome(unittest.TestCase):
    def outcome(self, main, chain="", last=LAST, ended=True):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp); (work / "bootchain").mkdir()
            (work / "events.jsonl").write_text(main); (work / "bootchain" / "events.jsonl").write_text(chain)
            return cs.install_outcome(work, last, ended)

    def test_only_certain_when_everything_written_was_put_back(self):
        chain_back, boot_back = "rollback-bootchain-verified", "rollback-boot-verified"
        both = events("write", "install-complete")
        for expected, args in (
                ("installed", (events("root-adb-complete"), both, "")),
                ("restored", (events(chain_back), events("write"))),
                ("restored", (events(chain_back, boot_back), both)),
                ("restored", (events(boot_back), events("already-installed"))),
                ("unknown", (events(chain_back), both)),                              # boot_x has no word
                ("unknown", (events(boot_back), both)),                               # the boot chain has no word
                ("unknown", (events(chain_back, boot_back, "slot-activated"), both)),
                ("unknown", (events(), events("write", "rollback-verified", "rollback-verified"))),
                ("unknown", (events(chain_back), events("write"), "")),               # killed before its last line
                ("unknown", (events(chain_back), events("write"), "(slot: ROLLBACK INCOMPLETE) x were restored.")),
                ("unknown", (events(chain_back), events("write") + '{"event": "wri')),
                ("untouched", (events("plan-ready"), events("plan-ready"))),
                ("unknown", (events("plan-ready"), "", LAST, False))):
            with self.subTest(args):
                self.assertEqual(self.outcome(*args), expected)
        self.assertEqual(cs.install_outcome(Path("/no/such/place"), "", True), "unknown")


STEADY = "import sys, time\nfor n in range(8): print('line', n, flush=True); time.sleep(.25)\nopen(sys.argv[1], 'w').write('whole')"
PARENT = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("cs", sys.argv[1]); cs = importlib.util.module_from_spec(spec); spec.loader.exec_module(cs)
rig = cs.Rig.__new__(cs.Rig); rig.log = sys.argv[2] + "/log"; rig.installer = sys.argv[2]
print("exit", rig.run_apart([sys.executable, "-c", sys.argv[3], sys.argv[2] + "/done"], sys.argv[2] + "/out"), flush=True)
"""


class RealProcesses(unittest.TestCase):
    def start(self, temp):
        proc = subprocess.Popen([sys.executable, "-c", PARENT, str(ROOT / "crumpet-setup.py"), temp, STEADY],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **cs.own_session())
        out = Path(temp) / "out"
        for _ in range(200):
            if out.is_file() and "line 1" in out.read_text(): return proc
            time.sleep(.05)
        proc.kill(); self.fail(proc.communicate()[0])

    def wait_for(self, path):
        for _ in range(200):
            if path.is_file() and path.read_text(): return path.read_text()
            time.sleep(.05)

    def test_it_runs_and_reports_the_exit_code(self):
        with tempfile.TemporaryDirectory() as temp:
            text = self.start(temp).communicate(timeout=30)[0]
            self.assertIn("line 7", text); self.assertIn("exit 0", text)
            self.assertIn("line 7", (Path(temp) / "log").read_text())

    @unittest.skipIf(os.name == "nt", "needs POSIX signals")
    def test_ctrl_c_and_hangup_dont_stop_it(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = self.start(temp)
            for sent in (signal.SIGINT, signal.SIGINT, signal.SIGHUP): os.killpg(proc.pid, sent); time.sleep(.1)
            text = proc.communicate(timeout=30)[0]
            self.assertIn("Ctrl+C is off", text); self.assertIn("exit 0", text)
            self.assertEqual((Path(temp) / "done").read_text(), "whole")

    def test_the_install_outlives_this_script(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = self.start(temp)
            proc.kill() if os.name == "nt" else os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(); proc.stdout.close()
            self.assertFalse((Path(temp) / "done").exists())
            self.assertEqual(self.wait_for(Path(temp) / "done"), "whole")
            time.sleep(.5)

    @unittest.skipUnless(sys.platform == "linux", "Linux only")
    def test_staying_awake_lasts_as_long_as_the_install(self):
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / "systemd-inhibit"
            fake.write_text(f"#!/bin/sh\necho $$ $1 >> {temp}/used\n[ $1 = --what=sleep:idle ] || exit 1\nshift 4\nexec \"$@\"\n")
            fake.chmod(0o755)
            job = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
            with mock.patch.dict(os.environ, PATH=temp + os.pathsep + os.environ["PATH"]):
                self.assertTrue(cs.keep_awake(job.pid))              # the lid lock was refused, so it asked for less
            helper = int((Path(temp) / "used").read_text().split()[-2])
            os.kill(helper, 0)
            job.communicate(b"\n")
            self.assertEqual(os.waitpid(helper, 0)[1], 0)
            with mock.patch.dict(os.environ, PATH=temp + "/nothing"):
                self.assertFalse(cs.keep_awake(os.getpid()))

    def test_ctrl_c_works_again_afterwards(self):
        before = signal.getsignal(signal.SIGINT)
        with cs.no_interrupts():
            self.assertNotEqual(signal.getsignal(signal.SIGINT), before)
        self.assertEqual(signal.getsignal(signal.SIGINT), before)


@unittest.skipUnless(sys.platform == "linux", "runs the Echo's shell commands for real")
class Update(unittest.TestCase):
    """A pretend Echo whose files are real, so the copy, swap and way back run as written."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.base = Path(temp.name); self.echo = self.base / "echo"; self.sys = self.echo / "sys"
        (self.base / "e").mkdir(); self.sys.mkdir(parents=True)
        cs.save_state(self.base / "e", dict(done=list(cs.STEPS), ip="10.0.0.9", ro_serial=USB))
        (self.echo / "launcher").write_text(""); (self.echo / "hassmic.conf").write_text("mine")
        self.fill(self.sys, "old"); self.zip("new")
        self.boots = 0; self.broken = (); self.cut = None; self.count = 0; self.online = True; self.said = []; self.answer = "yes"
        for name, value in (("H", str(self.echo)), ("S", str(self.sys)), ("BB", ""), ("newest", lambda p: self.source),
                            ("say", self.said.append), ("ask", lambda t: self.answer)):
            patch = mock.patch.object(cs, name, value); patch.start(); self.addCleanup(patch.stop)

    FILES = {"main.sh": "main ", "hassmic": "bin ", "lockdown.sh": "lock ", "device.conf": "DAEMON_GROUPS=1\n#",
             "runas": "#!/bin/sh\necho uid=5100 #", "plugrun": "", "otatool": "", "mixcap": "", "mixplay": "", "pryon_test": ""}

    def fill(self, folder, version):
        for name, text in self.FILES.items():
            (folder / name).write_text(text + version)

    def zip(self, version):
        self.source = self.base / f"hassmic-crumpet-{version}.zip"
        with zipfile.ZipFile(self.source, "w") as z:
            for name, text in self.FILES.items():
                z.writestr(("system/" if name == "lockdown.sh" else "") + name, text + version)
            z.writestr("wakealign/x.wa", version)
            z.writestr("SHA256SUMS", hashlib.sha256(("bin " + version).encode()).hexdigest() + "  hassmic\n")

    def version(self): return (self.sys / "hassmic").read_text().split()[1]

    def step(self):
        self.count += 1
        if self.count == self.cut:
            raise cs.Dropped("error: closed")

    # the parts of Rig that update() uses
    def sleep(self, _): pass
    def note(self, _): pass
    def devices(self): return [(WIFI, "device")] if self.online else []
    def adb(self, *args, **_):
        self.boots += "reboot" in args
        return 0, ""

    def push(self, dev, local, remote):
        self.step(); Path(remote).write_bytes(Path(local).read_bytes())

    def shell(self, dev, cmd):
        if "serialno" in cmd: return USB
        if cmd == "id": return "uid=0(root)"
        if "boot_id" in cmd: return f"boot {self.boots}"
        if "65C5" in cmd: return ":65C5" if self.sys.is_dir() and self.version() not in self.broken else ""
        if "wlan0" in cmd: return "inet addr:10.0.0.9"
        if "boot.log" in cmd or "pidof" in cmd: return ""
        cmd = cmd.replace("chown -R 0:0 .", "true").replace("/sbin/root-adb/hassmic.sh", str(self.echo / "launcher"))
        half = self.count + 1 == -(self.cut or 0)                 # the command ran, but its answer never arrived
        self.step()
        out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
        if half: raise cs.Dropped("error: closed")
        return (out.stdout + out.stderr).strip()

    def go(self, stop=None, **options):
        if stop is None:
            return cs.update("e", rig=self, base=self.base, **options)
        with self.assertRaisesRegex(cs.Stop, stop):
            cs.update("e", rig=self, base=self.base, **options)

    def left(self): return sorted(p.name for p in self.echo.iterdir())

    CLEAN = ["hassmic.conf", "launcher", "sys"]

    def test_update_keeps_settings_and_cleans_up(self):
        self.go()
        self.assertEqual((self.version(), self.left(), self.boots), ("new", self.CLEAN, 1))
        self.assertEqual((self.echo / "hassmic.conf").read_text(), "mine")
        self.assertIn("LED_CUSTOM=0", (self.sys / "device.conf").read_text())
        self.go()                                                          # the same zip again
        self.assertIn("already has", self.said[-1]); self.assertEqual(self.boots, 1)

    def test_the_whisper_check_reads_the_echos_own_library(self):
        with zipfile.ZipFile(self.source, "a") as z:
            z.writestr("hassmic-nowhisper", "bin plain")
        lib = self.base / "libpryon.so"
        lib.write_bytes(b"\x7fELF\0" + b"\0".join(b"WhisperApi_" + s.encode() for s in cs.WHISPER) + b"\0")
        with mock.patch.object(cs, "PRYON", str(lib)):
            self.go()
            self.assertEqual(self.version(), "new")
            lib.write_bytes(b"\x7fELF\0PryonApi_x\0")
            self.go()
            self.assertEqual(self.version(), "plain")

    def test_a_version_that_wont_start_is_replaced_by_the_old_one(self):
        self.broken = ("new",)
        self.go("The old one is back and running")
        self.assertEqual((self.version(), self.left(), self.boots), ("old", self.CLEAN, 2))

    def test_a_dropped_connection_at_any_point_never_loses_the_old_version(self):
        self.go(); total = self.count
        self.assertGreater(total, 15)
        for sign in (1, -1):                                               # before the command, or after it ran
            for at in range(1, total + 1):
                for broken in ((), ("new",)):
                    with self.subTest(at=sign * at, broken=broken):
                        for path in self.echo.glob("sys*"):
                            cs.shutil.rmtree(path)
                        self.sys.mkdir(); self.fill(self.sys, "old")
                        self.count, self.cut, self.broken = 0, sign * at, broken
                        with contextlib.suppress(cs.Stop):
                            self.go()
                        self.cut = None
                        held = {(p / "hassmic").read_text().split()[1] for p in self.echo.glob("sys*") if (p / "hassmic").is_file()}
                        self.assertTrue(self.sys.is_dir() or (self.echo / "sys.old").is_dir())
                        self.assertTrue("old" in held or not broken)
                        with contextlib.suppress(cs.Stop):
                            self.go()                                      # the same command again
                        self.assertEqual(self.version(), "old" if broken else "new")
                        self.assertEqual(self.left(), self.CLEAN)

    def test_echo_that_vanishes_is_sorted_out_next_time(self):
        for self.broken, ends in (((), "new"), (("new",), "old")):
            real, self.online = cs.restart_and_wait, True
            with mock.patch.object(cs, "restart_and_wait", lambda *a: (None, False)):
                self.go("checks the update")
            self.assertIn("sys.old", self.left())
            with contextlib.suppress(cs.Stop):
                self.go()
            self.assertEqual((self.version(), self.left()), (ends, self.CLEAN))
            self.fill(self.sys, "old")

    def test_refusals_change_nothing(self):
        self.go("--ip needs", ip="kitchen")
        self.online = False; self.go("add --ip"); self.online = True
        self.answer = "no"; self.go("Stopped"); self.answer = "yes"
        (self.echo / "hassmic.conf").unlink(); self.go("isn't switched on")
        cs.save_state(self.base / "e", dict(done=["fastboot"])); self.go("hasn't finished")
        self.source = None
        self.assertEqual((self.version(), self.boots), ("old", 0))


class Names(unittest.TestCase):
    def pick(self, echos, answer=None, setting_up=True):
        with tempfile.TemporaryDirectory() as temp:
            for name, steps in echos.items():
                (Path(temp) / name).mkdir(); cs.save_state(Path(temp) / name, dict(done=list(steps)))
            asked = []
            with mock.patch.object(cs, "ask", lambda t: asked.append(t) or answer), mock.patch.object(cs, "say"):
                return cs.pick_name(setting_up, Path(temp)), len(asked)

    def test_it_asks_only_when_it_has_to(self):
        whole, part = cs.STEPS, cs.STEPS[:2]
        for expected, args in ((("kitchen", 1), ({}, "kitchen")), (("echo", 1), ({}, "")),
                               (("shed", 1), ({"echo": whole}, "shed")),                      # a second Echo
                               (("echo", 0), ({"echo": part},)), (("shed", 0), ({"echo": whole, "shed": part},)),
                               (("shed", 0), ({"shed": whole}, None, False)), (("echo", 0), ({}, None, False))):
            with self.subTest(args):
                self.assertEqual(self.pick(*args), expected)
        for says, args in (("already finished", ({"echo": whole}, "Echo")), ("no spaces", ({"echo": whole}, "")),
                           ("no spaces", ({}, "my shed")), ("no spaces", ({}, "../x")), ("Which Echo", ({"a": whole, "b": whole}, None, False)),
                           ("part way", ({"a": part, "b": part},))):
            with self.subTest(args), self.assertRaisesRegex(cs.Stop, says):
                self.pick(*args)

    def test_a_name_that_leaves_the_folder_is_refused_everywhere(self):
        for option in ("--status", "--report", "--update"):
            with contextlib.redirect_stdout(io.StringIO()) as screen:
                self.assertEqual(cs.main([option, "--name", "../../x"]), 1)
            self.assertIn("can only use", screen.getvalue())


class Pieces(unittest.TestCase):
    def test_unknown_installer_is_refused_and_paths_are_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp); bad = temp / "echo-mt8167-installer.zip"
            with zipfile.ZipFile(bad, "w") as z:
                z.writestr("../evil", "x")
            with self.assertRaisesRegex(cs.Stop, "won't be run"):
                cs.get_installer(bad, False, temp)
            with self.assertRaisesRegex(cs.Stop, "unsafe path"):
                cs.get_installer(bad, True, temp)
            self.assertFalse((temp / "evil").exists())

    def test_edited_installer_is_noticed(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp); source = temp / "echo-mt8167-installer.zip"
            with zipfile.ZipFile(source, "w") as z:
                z.writestr("tools/patch_fireos_root_adb.py", "x"); z.writestr("manifest.json", "{}")
            folder, details = cs.get_installer(source, True, temp)
            (folder / "donor-cache").mkdir()                                  # files it makes itself are fine
            self.assertEqual(cs.get_installer(source, True, temp)[1]["edited"], [])
            (folder / "manifest.json").write_text('{"more": 1}')
            self.assertEqual(cs.get_installer(source, True, temp)[1]["edited"], ["manifest.json"])

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_windows_gets_a_libusb_that_pyusb_finds(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp, mock.patch.object(cs.Path, "home", lambda: Path(temp)), \
                mock.patch.dict(os.environ), mock.patch.object(cs, "say"):
            rig = cs.Rig.__new__(cs.Rig); rig.prepare_python()
            code = "import usb.backend.libusb1 as b, sys; sys.exit(b.get_backend() is None)"
            self.assertEqual(subprocess.run([rig.python, "-c", code]).returncode, 0)

    def test_report_hides_windows_names_and_uuids_but_not_the_rest(self):
        text = ('"path": "C:\\\\Users\\\\Dana Smith\\\\setups"\nRUN C:\\Users\\Dana Smith\\x C:/Users/Dana Smith/y D:\\Users\\other\\z\n'
                "uuid=28eaea74-54cc-52fd-895a-1638643662ba\n2026-12-26 18:42:52 [G0TESTSERIAL0001] getprop ro.product.device -> 0 crumpet\n"
                "getprop ro.serialno -> 0 G0TESTSERIAL0001\n2026-12-26 18:42:53 ok --serial ABCDEF123456\n")
        with mock.patch.object(cs.Path, "home", lambda: "C:\\Users\\Dana Smith"):
            out = cs.redact(text, dict(serial="G0TESTSERIAL0001"))
        for secret in ("Dana", "Smith", "other", "28eaea74", "G0TEST", "ABCDEF123456"):
            self.assertNotIn(secret, out)
        self.assertIn("[serial]] getprop ro.product.device -> 0 crumpet", out)
        self.assertIn("\n2026-12-26 18:42:53 ok", out)

    def test_old_python_stops_with_a_clear_message(self):
        with contextlib.redirect_stdout(io.StringIO()) as screen, mock.patch.object(cs.sys, "version_info", (3, 9, 18)):
            self.assertEqual(cs.main(["--status"]), 1)
        self.assertIn("3.10 or newer", screen.getvalue())

    def test_secrets_stay_out_of_the_log(self):
        with tempfile.TemporaryDirectory() as temp:
            rig = cs.Rig.__new__(cs.Rig); rig.log = Path(temp) / "log"; rig.installer = temp; rig.python = sys.executable
            rig.adb = lambda *a, **k: (0, "OK")
            rig.shell("d", "wpa_cli set_network 1 psk deadbeef")
            code, out = rig._run([sys.executable, "-c", "print('code:', hex(4660))"], False, True)
            log = rig.log.read_text()
            self.assertIn("0x1234", out)
            self.assertNotIn("deadbeef", log); self.assertNotIn("0x1234", log)

    def test_block_lines_become_a_counter_but_stay_in_the_log(self):
        code = ("print('start')\nfor _ in range(40): print('/w/block-scratch.bin: 1 file pushed, 0 skipped.')\nprint('done')")
        with tempfile.TemporaryDirectory() as temp:
            rig = cs.Rig.__new__(cs.Rig); rig.log = Path(temp) / "log"; rig.installer = temp
            with contextlib.redirect_stdout(io.StringIO()) as screen:
                status, out = rig._run([sys.executable, "-c", code], True, False)
            self.assertEqual(status, 0)
            self.assertNotIn("block-scratch", screen.getvalue())
            self.assertIn("block 40 ", screen.getvalue()); self.assertIn("\n    done", screen.getvalue())
            self.assertEqual(rig.log.read_text().count("\n/w/block-scratch.bin: 1"), 40)

    def test_adb_errors_are_a_drop_not_an_answer(self):
        with tempfile.TemporaryDirectory() as temp:
            rig = cs.Rig.__new__(cs.Rig); rig.log = Path(temp) / "log"
            for text in ("error: device 'X' not found", "adb: error: failed to get feature set: closed", "error: closed", "error: timed out"):
                rig.adb = lambda *a, t=text, **k: (1, t)
                with self.assertRaises(cs.Dropped):
                    rig.shell("X", "ls /sbin")
            rig.adb = lambda *a, **k: (1, "ls: /x: No such file or directory")
            self.assertIn("No such", rig.shell("X", "ls /x"))

    def test_report_hides_private_details(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "e"; folder.mkdir()
            cs.save_state(folder, dict(done=["fastboot"], serial="G0TESTSERIAL0001", idme_sha256=IDME))
            secrets = ("G0TESTSERIAL0001", "G0OTHERSERIAL002", IDME, "aa:bb:cc:dd:ee:ff", "10.1.2.3", "4d79576966", "MyWifi",
                       "0xdeadbeef12345678", str(Path.home()), "fe80::1234:5678:9abc:def0")
            (folder / "setup.log").write_text(
                "[G0TESTSERIAL0001] wpa_cli set_network 1 ssid 4d79576966 -> 0 OK\nssid=MyWifi\nbssid=aa:bb:cc:dd:ee:ff\n"
                f"ip_address=10.1.2.3\nx G0OTHERSERIAL002 {IDME} unlock_code: 0xdeadbeef12345678\n"
                f"inet6 addr: fe80::1234:5678:9abc:def0\nRUN {Path.home()}/x\nslot-selected target b (exit 1)\n")
            with mock.patch.object(cs, "say"):
                cs.report("e", Path(temp))
            text = (folder / "report-safe-to-share.txt").read_text()
            for secret in secrets:
                self.assertNotIn(secret, text)
            self.assertIn("slot-selected target b (exit 1)", text)

    def test_wifi_key_matches_the_published_wpa_vector(self):
        self.assertTrue(hashlib.pbkdf2_hmac("sha1", b"password", b"IEEE", 4096, 32).hex().startswith("f42c6fc52df0ebef"))


if __name__ == "__main__":
    unittest.main()
