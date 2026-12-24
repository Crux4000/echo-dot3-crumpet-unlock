"""boot_hook.py against a real unpacked echo-mt8167-installer release.

    CRUMPET_INSTALLER=/path/to/unpacked/release python3 -m unittest tests.test_boot_hook
Skipped without it: the installer isn't part of this repo.
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
WHERE = os.environ.get("CRUMPET_INSTALLER")
sys.path.insert(0, str(ROOT / "hooks"))
import boot_hook  # noqa: E402

ADDONS = ROOT / "postroot" / "root-adb-addons"


class Scripts(unittest.TestCase):
    def test_service_names_fit_android_6(self):
        names = [l.split()[1] for l in boot_hook.RC.splitlines() if l.startswith("service ")]
        self.assertEqual(len(names), 4)
        self.assertTrue(all(len(n) <= 16 for n in names))
        started = {l.split()[1] for l in boot_hook.RC.splitlines() if l.strip().startswith("start ")}
        self.assertEqual(started, set(names))

    def test_every_script_exists_and_is_started(self):
        for name in boot_hook.SCRIPTS:
            self.assertTrue((ADDONS / name).read_bytes().startswith(b"#!/sbin/root-adb/busybox sh\n"))
            self.assertIn(f"/sbin/root-adb/{name}", boot_hook.RC)


@unittest.skipUnless(WHERE, "set CRUMPET_INSTALLER to an unpacked release")
class RealInstaller(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(WHERE) / "tools"))
        path = Path(WHERE) / "tests" / "test_root_adb.py"
        spec = importlib.util.spec_from_file_location("upstream_test_root_adb", path)
        cls.up = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.up)

    def test_we_know_the_bootloaders_and_options_they_do(self):
        spec = importlib.util.spec_from_file_location("crumpet_setup", ROOT / "crumpet-setup.py")
        cs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cs)
        if not (Path(WHERE) / "tools" / "lk_profiles.py").is_file():
            self.skipTest("v1.0.3 and older know one bootloader")
        import lk_profiles
        theirs = {p.build: (p.body_size, p.body_sha256) for p in lk_profiles.profiles_for_board("crumpet")}
        self.assertEqual(cs.LK_BODIES, theirs)
        for name in ("build_echo_fastboot.py", "device_data.py"):
            text = subprocess.run([sys.executable, str(Path(WHERE) / "tools" / name), "--help"], capture_output=True, text=True).stdout
            self.assertIn("--lk-build", text)

    def test_their_own_tests_pass_with_the_hook_on(self):
        """Their image-building tests, run through the hook, on their fixtures: images stay valid and carry our files."""
        tool, seen = self.up.root_adb, []
        plain = tool.build_root_adb_boot_image
        boot_hook.attach(tool, ADDONS)
        hooked = tool.build_root_adb_boot_image

        def spy(*args, **kwargs):
            image, report = hooked(*args, **kwargs)
            files = boot_hook.cpio_names(boot_hook.ramdisk(image))
            before = boot_hook.cpio_names(boot_hook.ramdisk(plain(*args, **kwargs)[0]))
            seen.append((before, files, report))
            return image, report

        try:
            with mock.patch.object(tool, "build_root_adb_boot_image", spy):
                names = ("test_build_usb_wlan_and_idempotent_repatch", "test_build_root_adb_with_and_without_ota_blocking")
                case = next(c for c in vars(self.up).values() if isinstance(c, type) and hasattr(c, names[0]))
                result = unittest.TextTestRunner(stream=io.StringIO()).run(unittest.TestSuite(map(case, names)))
        finally:
            tool.build_root_adb_boot_image = plain
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertGreaterEqual(len(seen), 4)
        for before, after, report in seen:
            new = {f"root-adb/{n}" for n in boot_hook.SCRIPTS}
            self.assertEqual(set(after) - set(before), new)
            changed = {n for n in before if before[n] != after[n]}
            self.assertEqual(changed, {"root-adb/init.root-adb.rc"})
            self.assertTrue(after["root-adb/init.root-adb.rc"].startswith(before["root-adb/init.root-adb.rc"]))
            self.assertEqual(report["crumpet_unlock_boot_scripts"], sorted(boot_hook.SCRIPTS))

    def test_a_dropped_script_is_caught(self):
        tool = self.up.root_adb
        plain = tool.build_root_adb_boot_image
        try:
            tool.build_root_adb_boot_image = lambda *a, **k: (self.image, {})
            with tempfile.TemporaryDirectory():
                self.image = self.up._make_synthetic_boot(b"\0" * 8192)
                boot_hook.attach(tool, ADDONS)
                with self.assertRaisesRegex(RuntimeError, "Nothing was written"):
                    tool.build_root_adb_boot_image()
        finally:
            tool.build_root_adb_boot_image = plain


    def test_their_failures_are_judged_right(self):
        """Their real install code, failing at different points on their pretend Echo, against our reading of what's left."""
        spec = importlib.util.spec_from_file_location("crumpet_setup", ROOT / "crumpet-setup.py")
        cs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cs)
        tool, real = self.up.root_adb, self.up.root_adb.install_live
        chain = tool.install_bootchain

        class Judged(Exception):
            pass

        def attempt(fail_chain=None, chain_stuck=False, fail_boot=False, preflight=False, slot="a"):
            def bootchain(args):
                if preflight:
                    raise ValueError("preflight rejected")
                args.work.mkdir()
                flash = {n: "old" for n in range(7)}

                def event(kind, **values):
                    with (args.work / "events.jsonl").open("a") as log:
                        log.write(json.dumps(dict(event=kind, **values)) + "\n")

                def write(item, kind):
                    if (kind, item["name"]) == ("new", fail_chain) or (chain_stuck and kind == "old" and item["name"] == 0):
                        raise RuntimeError("USB dropped")
                    flash[item["name"]] = kind
                chain.apply_regions([dict(name=n, new="new", old="old") for n in flash], write, lambda i: flash[i["name"]],
                                    event, on_before_write=args.on_before_write)
                event("install-complete")

            def blocks(_sess, _helper, dev, old, *_rest, **_kw):
                if old is not None and fail_boot:
                    raise RuntimeError("USB dropped")
                if old is None and chain_stuck and dev.endswith("mtd0"):
                    raise RuntimeError("still dropped")

            def judge(args):
                args.slot = args.expect_target_slot = slot                 # slot A is the one running
                with mock.patch.object(chain, "install", bootchain), mock.patch.object(tool, "_write_mtd_blocks", blocks):
                    code, last = 0, ""
                    try:
                        real(args)
                    except RuntimeError as error:
                        code, last = 1, f"Traceback:\nRuntimeError: {error}\n"
                raise Judged(cs.install_outcome(args.work, last, True), code)

            case = self.up.TestRootAdbBuilder("test_preflight_bootchain_rejection_triggers_zero_rollback_writes")
            case.setUpClass()
            case.setUp()
            with mock.patch.object(tool, "install_live", judge), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(Judged) as caught:
                    getattr(case, case._testMethodName)()
            return caught.exception.args

        self.assertEqual(attempt(), ("installed", 0))
        self.assertEqual(attempt(preflight=True), ("untouched", 1))
        self.assertEqual(attempt(slot="b"), ("restored", 1))                # their pretend Echo refuses to switch slots
        self.assertEqual(attempt(fail_chain=0), ("restored", 1))
        self.assertEqual(attempt(fail_chain=4), ("restored", 1))
        self.assertEqual(attempt(fail_boot=True), ("restored", 1))
        self.assertEqual(attempt(fail_chain=4, chain_stuck=True), ("unknown", 1))


if __name__ == "__main__":
    unittest.main()
