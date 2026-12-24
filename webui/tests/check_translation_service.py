"""Offline lifecycle and retry checks. No live model, ports or document library."""
from pathlib import Path
import threading
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import translation_service as ts
import translate_client as tc


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.svc = ts.TranslationService()
        self.addCleanup(self.svc.close)
        self.worker = Mock()
        self.worker.process.poll.return_value = None

    def test_managed_boot_and_release(self):
        with patch.object(ts, "_inspect", side_effect=["absent", "ready", "sleeping"]), \
                patch.object(ts, "_spawn", return_value=self.worker) as launch:
            self.svc.start()
            self.svc.ensure()
            self.svc.ensure()
            self.assertEqual(self.svc.info()["mode"], "sleeping")
            launch.assert_called_once()
            self.svc.close()
            self.worker.close.assert_called_once()

    def test_leave_manual_instance(self):
        with patch.object(ts, "_inspect", return_value="ready"), patch.object(ts, "_spawn") as launch:
            self.svc.ensure()
            self.assertEqual(self.svc.info()["mode"], "external")
            self.svc.close()
            launch.assert_not_called()

    def test_restart_after_disconnect(self):
        with patch.object(tc, "service", self.svc), \
                patch.object(ts, "_inspect", side_effect=["ready", "absent", "ready"]), \
                patch.object(ts, "_spawn", return_value=self.worker) as launch, \
                patch.object(tc, "_send", side_effect=[ConnectionResetError(), {"ok": True}]) as send:
            self.assertTrue(tc._request("/tokenize", {}, threading.Event())["ok"])
            self.assertEqual(send.call_count, 2)
            launch.assert_called_once()

    def test_abort_avoids_start(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(ts, "_spawn") as launch, self.assertRaises(tc.TranslationCancelled):
            self.svc.ensure(cancel)
        launch.assert_not_called()

    def test_incompatible_worker(self):
        with patch.object(tc, "service", self.svc), patch.object(tc, "_send") as send, \
                patch.object(ts, "_inspect", side_effect=ts.TranslationError("wrong model")):
            with self.assertRaises(ts.TranslationError):
                tc._request("/tokenize", {}, threading.Event())
            send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
