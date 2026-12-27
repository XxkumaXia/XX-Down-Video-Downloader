"""Run against the staged Windows app, without contacting GitHub or installing files."""
import hashlib
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
STAGE = Path(__file__).resolve().parents[1] / ".install"
sys.path.insert(0, str(STAGE))
import ytdlp_gui as gui


def response(url, payload=b""):
    stream = io.BytesIO(payload)
    stream.headers = {"Content-Length": str(len(payload))}
    stream.geturl = lambda: url
    return stream


class AppUpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = gui.QtWidgets.QApplication([])
        assert gui.app_dir() == STAGE

    def wait_for_check(self, ui):
        deadline = time.monotonic() + 5
        while ui._checking_updates or ui._startup_update_timer.isActive():
            self.assertLess(time.monotonic(), deadline, "update check timed out")
            self.app.processEvents()
            time.sleep(0.01)

    def test_startup_and_manual_update(self):
        tag_url = gui.REPO_URL + "/releases/tag/v1.6.10"
        with (patch.object(gui, "APP_VERSION", "1.6.3"),
              patch.object(gui.urllib.request, "urlopen", side_effect=lambda *a, **kw: response(tag_url)),
              patch.object(gui, "save_settings"), patch.object(gui.App, "_check_components") as components,
              patch.object(gui.messagebox, "askyesno", return_value=False) as confirm,
              patch.object(gui, "run_app_updater") as install):
            root = gui._RootWindow()
            ui = gui.App(root)
            ui._startup_update_timer.start(1)
            self.wait_for_check(ui)
            self.assertIn("1.6.10", ui.btn_update.text())
            self.assertIn(tag_url, ui.app_update_label.text())
            confirm.assert_not_called()
            ui.btn_update.click()
            self.wait_for_check(ui)
            confirm.assert_called_once()
            self.assertTrue(ui.btn_update.isEnabled())
            components.assert_not_called()
            install.assert_not_called()
            with patch.object(gui, "latest_app_version", side_effect=TimeoutError("offline")):
                ui.btn_update.click()
                self.wait_for_check(ui)
                self.assertIn("检查失败", ui.app_update_label.text())
                self.assertTrue(ui.btn_update.isEnabled())
                components.assert_not_called()
                install.assert_not_called()
            root.deleteLater()

    def test_only_verified_installers_run(self):
        binary = b"test setup"
        digest = hashlib.sha256(binary).hexdigest()
        manifest = f"{digest}  XX-Down-v1.6.10-setup-win-x64.exe\r\n".encode("ascii")
        with (tempfile.TemporaryDirectory() as temp, patch.object(gui, "APP_VERSION", "1.6.3"),
              patch.object(gui.QtCore.QStandardPaths, "writableLocation", return_value=temp),
              patch.object(gui.urllib.request, "urlopen") as request,
              patch.object(gui.subprocess, "Popen") as launch):
            cancel = threading.Event()
            for payload in (b"corrupted", binary):
                request.side_effect = [response(gui.REPO_URL, manifest), response(gui.REPO_URL, payload)]
                if payload != binary:
                    with self.assertRaisesRegex(RuntimeError, "SHA256"):
                        gui.run_app_updater("1.6.10", print, None, cancel)
                    launch.assert_not_called()
                else:
                    gui.run_app_updater("1.6.10", print, None, cancel)
                    launch.assert_called_once()
                    args = launch.call_args.args[0]
                    self.assertEqual(Path(args[0]).read_bytes(), binary)
                    self.assertIn(f"/DIR={STAGE}", args)
                    self.assertIn("/XXDownPortable=1", args)
                    self.assertIn(f"/XXDownWaitPid={os.getpid()}", args)

    def test_cancel_repair_download(self):
        payload = b"a" * 131072
        name = "XX-Down-v1.6.3-autoupdate-setup-win-x64.exe"
        manifest = f"{hashlib.sha256(payload).hexdigest()}  {name}\r\n".encode("ascii")
        with (tempfile.TemporaryDirectory() as temp, patch.object(gui, "APP_VERSION", "1.6.2"),
              patch.object(gui.QtCore.QStandardPaths, "writableLocation", return_value=temp),
              patch.object(gui.urllib.request, "urlopen") as request,
              patch.object(gui.subprocess, "Popen") as launch):
            cancel = threading.Event()
            request.side_effect = [response(gui.REPO_URL, manifest), response(gui.REPO_URL, payload)]
            with self.assertRaises(InterruptedError):
                gui.run_app_updater("1.6.3", print, lambda percent: cancel.set(), cancel)
            self.assertTrue(request.call_args.args[0].full_url.endswith("/v1.6.3/" + name))
            self.assertEqual(list((Path(temp) / "updates").iterdir()), [])
            launch.assert_not_called()

    def test_reject_other_versions_and_bad_manifests(self):
        with patch.object(gui, "APP_VERSION", "1.6.3"):
            for version in ("1.6.2", "1.6.3", "1.6.3.0"):
                self.assertFalse(gui.app_update_available(version))
        for line in (b"", b"0" * 64 + b"  XX-Down-v1.6.2-setup-win-x64.exe", b"<html>error</html>"):
            with patch.object(gui.urllib.request, "urlopen", return_value=response(gui.REPO_URL, line)):
                with self.assertRaises(ValueError):
                    gui.app_setup_asset("1.6.3")


if __name__ == "__main__":
    unittest.main()
