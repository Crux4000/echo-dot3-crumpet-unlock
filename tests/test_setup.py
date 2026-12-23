"""crumpet-setup.py against a pretend Echo: order, stops and resume. No hardware, no installer needed."""
import contextlib
import hashlib
import importlib.util
import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("crumpet_setup", ROOT / "crumpet-setup.py")
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)

IDME, USB, WIFI = "a" * 64, "G0TESTSERIAL", "10.0.0.9:5555"
BODY = b"good bootloader"
GOOD = struct.pack("<2I", 0x58881688, len(BODY)).ljust(512, b"\0") + BODY + b"\xff"


class FakeRig:
    def __init__(self, log):
        self.log, self.mode, self.build, self.board = log, "fastboot", cs.GOOD_LK, "crumpet"
        self.adb_path, self.calls, self.pushed, self.commands = "adb", [], [], []
        self.idme, self.install_ok, self.hassmic_up = IDME, True, True
        self.wifi = self.usb = True; self.joined = False; self.wifi_serial = USB; self.drops = 0; self.pushed_to = []
        self.lk = {"lk_a": GOOD, "lk_b": GOOD}
        self.key = self.bundle = self.installer = Path("x")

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
        if "--execute" in args and not self.install_ok:
            return 1, "failed"
        (work / "events.jsonl").write_text("root-adb-complete" if "--execute" in args else "plan-ready")
        if "--execute" in args:
            self.mode = "normal"
        return 0, ""

    def shell(self, dev, cmd):
        if "ro.serialno" in cmd: return self.wifi_serial if dev == WIFI else USB
        for key, answer in (("/proc/mtd", 'mtd6: 00040000 00040000 "idme_nand"'), ("sha256sum /dev", self.idme + "  x"),
                            ("ro.product.device", "crumpet"), ("wlan0/address", "aa:bb"), ("runas puffin", "uid=5100"),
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
        self.mixed = False
        self.build = self.base / "hassmic-crumpet.zip"
        with zipfile.ZipFile(self.build, "w") as z:
            for n in ("hassmic", "main.sh", "device.conf", "hassmic.rc", "wakealign/x.wa", "system/lockdown.sh", "system/sysinstall.sh"):
                z.writestr(n, n)
            z.writestr("SHA256SUMS", hashlib.sha256(b"hassmic").hexdigest() + "  hassmic\n")
        for name, value in (("newest", lambda p: self.build), ("preflight", lambda r, f: None), ("say", lambda *a: None),
                            ("GOOD_LK_BODY", (len(BODY), hashlib.sha256(BODY).hexdigest())),
                            ("get_installer", lambda *a: (Path("x"), dict(version="v1.0.3", mixed_lk=self.mixed))),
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
        self.rig.build = "df24712-20210312_072713"
        self.go("single Amazon update")
        self.rig.build, self.rig.board = cs.GOOD_LK, "doebrite"
        self.go("not a crumpet")
        self.assertEqual(len(self.rig.calls), 2)

    def test_mixed_slots(self):
        self.rig.lk["lk_a"] = b"old"
        self.go("only looks in lk_a")
        self.assertFalse(self.rig.writes())
        self.mixed = True
        self.go()
        self.assertEqual(len(self.rig.writes()), 1)

    def test_hassmic_goes_over_wifi_and_falls_back_to_usb(self):
        self.go()
        self.assertEqual(set(self.rig.pushed_to), {WIFI})
        for change in (dict(wifi=False), dict(wifi_serial="SOMEONE-ELSE")):     # no Wi-Fi route, or the IP is another device
            self.rig = FakeRig(self.base / "log")
            vars(self.rig).update(change)
            cs.run("e" + str(len(change)) + next(iter(change)), rig=self.rig, base=self.base)
            self.assertEqual(set(self.rig.pushed_to), {USB})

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
        self.go("did NOT finish")
        self.rig.install_ok = True
        for self.rig.mode in ("recovery", "fastboot"):
            self.go("blindly")
        self.assertEqual(len(self.rig.writes()), 1)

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
