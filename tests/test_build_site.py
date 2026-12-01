"""Exercise the local Pages builder on disposable outputs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from textwrap import dedent
import unittest
from unittest.mock import patch

from scripts import build_site


class BuildSiteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.output = self.root / "served"
        self.state = self.root / ".served.whykit-build"
        self.env = patch.dict(os.environ, {"WHYKIT_SITE_DEMO": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_command_builds_new_empty_and_previous_outputs(self):
        for state in ("new", "empty", "previous"):
            if state == "empty":
                self.output = self.root / "empty"
                self.output.mkdir()
            with self.subTest(state=state):
                subprocess.run([sys.executable, build_site.__file__, self.output], check=True,
                               stdout=subprocess.PIPE)
                self.assertTrue((self.output / "index.html").is_file())
                self.assertTrue((self.output / ".nojekyll").is_file())
                self.assertEqual((self.output / build_site.MARKER).read_bytes(),
                                 build_site.fingerprint(self.output).encode("ascii") + b"\n")
                self.assertTrue(build_site.replaceable(self.output))

    def test_rejects_unknown_and_modified_contents(self):
        self.output.mkdir()
        note = self.output / "keep.md"
        note.write_text("owner data", encoding="utf-8")
        with self.assertRaises(ValueError):
            build_site.build(self.output)
        self.assertEqual(note.read_text(encoding="utf-8"), "owner data")
        note.unlink()
        build_site.build(self.output)
        note.write_text("new owner data", encoding="utf-8")
        with self.assertRaises(ValueError):
            build_site.build(self.output)
        self.assertEqual(note.read_text(encoding="utf-8"), "new owner data")
        note.unlink()
        index = self.output / "index.html"
        index.write_text("edited page", encoding="utf-8")
        with self.assertRaises(ValueError):
            build_site.build(self.output)
        self.assertEqual(index.read_text(encoding="utf-8"), "edited page")

    def test_failed_demo_build_leaves_previous_output_intact(self):
        build_site.build(self.output)
        with patch.dict(os.environ, {"WHYKIT_SITE_DEMO": "1"}), patch.object(
            build_site.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "npm")
        ), self.assertRaises(subprocess.CalledProcessError):
            build_site.build(self.output)
        self.assertTrue(build_site.replaceable(self.output))

    def test_demo_uses_separate_index_and_output_directories(self):
        checkout = self.root / "checkout"
        app = checkout / "apps/explorer"
        (app / "src/generated").mkdir(parents=True)
        (app / "dist").mkdir()
        (checkout / "src/whykit").mkdir(parents=True)
        (checkout / "scripts").mkdir()
        (checkout / "scripts/whykit.py").touch()
        for name in ("package.json", "tsconfig.json", "vite.config.ts", "index.html"):
            (app / name).touch()
        for name in ("src/generated/vault.json", "dist/index.html"):
            (app / name).write_text("local Explorer", encoding="utf-8")
        if os.name != "nt":
            (app / "node_modules/vite").mkdir(parents=True)

        def fake_build(command, *, env, check):
            build = Path(command[-1])
            self.assertNotEqual(build.resolve(), app.resolve())
            self.assertEqual(env["WHYKIT_VAULT_DIR"], str(checkout / "examples/payments"))
            self.assertEqual(env["WHYKIT_EXPLORER_PRIVATE"], "")
            self.assertFalse((build / "src/generated").exists())
            self.assertFalse((build / "dist").exists())
            if os.name != "nt":
                self.assertTrue((build / "node_modules/vite").samefile(app / "node_modules/vite"))
                self.assertFalse((build / "node_modules").samefile(app / "node_modules"))
            (build / "src/generated").mkdir()
            (build / "src/generated/vault.json").write_text("public sample", encoding="utf-8")
            (build / "dist").mkdir()
            (build / "dist/index.html").write_text("public sample", encoding="utf-8")

        with patch.object(build_site, "ROOT", checkout), patch.object(build_site.subprocess, "run", fake_build):
            build_site.build_demo(self.output)
        self.assertEqual((self.output / "index.html").read_text(encoding="utf-8"), "public sample")
        for name in ("src/generated/vault.json", "dist/index.html"):
            self.assertEqual((app / name).read_text(encoding="utf-8"), "local Explorer")

    def test_an_edit_during_replacement_returns_to_the_output(self):
        build_site.build(self.output)
        rename = Path.rename

        def save_edit(source, target):
            if source == self.output:
                (source / "notes.txt").write_text("local changes", encoding="utf-8")
            return rename(source, target)

        with patch.object(Path, "rename", save_edit), self.assertRaisesRegex(ValueError, "changed"):
            build_site.build(self.output)
        self.assertEqual((self.output / "notes.txt").read_text(encoding="utf-8"), "local changes")
        self.assertEqual({path.name for path in self.state.iterdir()}, {build_site.STATE_MARKER, "lock"})

    def test_unreadable_directory_stops_replacement(self):
        build_site.build(self.output)
        original = os.scandir

        def scan(path):
            if not isinstance(path, int) and Path(path) == self.output / "media":
                raise PermissionError("cannot read build directory")
            return original(path)

        with patch.object(os, "scandir", scan), self.assertRaises(PermissionError):
            build_site.build(self.output)
        self.assertTrue(build_site.replaceable(self.output))

    def test_failed_install_restores_previous_output(self):
        build_site.build(self.output)
        rename = Path.rename

        def fail_install(source, target):
            if source.name == "new":
                raise OSError("could not install the new site")
            return rename(source, target)

        with patch.object(Path, "rename", fail_install), self.assertRaisesRegex(OSError, "could not install"):
            build_site.build(self.output)
        self.assertTrue(build_site.replaceable(self.output))
        self.assertEqual({path.name for path in self.state.iterdir()}, {build_site.STATE_MARKER, "lock"})

    def test_restart_recovers_a_build_stopped_during_replacement(self):
        interrupt = dedent("""
            import os
            from pathlib import Path
            import sys
            from unittest.mock import patch
            from scripts import build_site

            out = Path(sys.argv[1])
            phase = sys.argv[2]
            rename = Path.rename

            def stop(source, target):
                if phase == "before" and source == out:
                    os._exit(22)
                result = rename(source, target)
                if phase in ("backup", "empty-placeholder") and source == out:
                    os._exit(22)
                if phase == "installed" and source.name == "new":
                    os._exit(22)
                if phase == "cleanup" and source.name == "previous":
                    os._exit(22)
                return result

            with patch.object(Path, "rename", stop):
                build_site.build(out)
        """)
        for phase in ("before", "backup", "empty-placeholder", "installed", "cleanup"):
            with self.subTest(phase=phase):
                build_site.build(self.output)
                before = (self.output / "index.html").read_bytes()
                crash = subprocess.run([sys.executable, "-c", interrupt, self.output, phase], timeout=30)
                self.assertEqual(crash.returncode, 22)
                self.assertEqual(self.output.exists(), phase not in ("backup", "empty-placeholder"))
                if phase == "empty-placeholder":
                    self.output.mkdir()
                # Recovery must run before the next build, even if its demo fails.
                with patch.dict(os.environ, {"WHYKIT_SITE_DEMO": "1"}), patch.object(
                    build_site, "build_demo", side_effect=ValueError("demo failed")
                ), self.assertRaisesRegex(ValueError, "demo failed"):
                    build_site.build(self.output)
                self.assertEqual((self.output / "index.html").read_bytes(), before)
                self.assertFalse((self.state / "previous").exists())
                build_site.build(self.output)
                self.assertTrue(build_site.replaceable(self.output))
                self.assertEqual({path.name for path in self.state.iterdir()}, {build_site.STATE_MARKER, "lock"})

    def test_existing_unowned_state_directory_is_preserved(self):
        scratch = self.state / "scratch"
        scratch.mkdir(parents=True)
        notes = scratch / "notes.txt"
        notes.write_text("someone else's work", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not marked as WhyKit site build state"):
            build_site.build(self.output)
        self.assertEqual(notes.read_text(encoding="utf-8"), "someone else's work")
        self.assertFalse(self.output.exists())

    def test_live_builder_holds_the_output_lock(self):
        build_site.build(self.output)
        with (self.state / "lock").open("a+b") as handle:
            build_site._acquire_exclusive(handle, non_blocking=True)
            retry = subprocess.run([sys.executable, build_site.__file__, self.output],
                                   capture_output=True, timeout=30)
        self.assertNotEqual(retry.returncode, 0)
        self.assertTrue(build_site.replaceable(self.output))
        build_site.build(self.output)

    def test_recovery_preserves_edits_in_a_previous_build(self):
        build_site.build(self.output)
        previous = self.state / "previous"
        self.output.rename(previous)
        note = previous / "notes.txt"
        note.write_text("local changes", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "contains files"):
            build_site.build(self.output)
        self.assertEqual((self.output / "notes.txt").read_text(encoding="utf-8"), "local changes")

    @unittest.skipIf(os.name == "nt", "symlink creation may require privileges on Windows")
    def test_refuses_symlinks_and_source_tree(self):
        original = self.root / "original"
        original.mkdir()
        self.output.symlink_to(original, target_is_directory=True)
        for out in (self.output, build_site.ROOT, build_site.ROOT / "site" / "nested"):
            with self.subTest(out=out), self.assertRaises(ValueError):
                build_site.build(out)
        self.assertEqual(list(original.iterdir()), [])
