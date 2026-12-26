"""Offline integration tests for concurrent installation checks on Windows."""
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import install


class VerificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.setup = self.root / "setup"
        self.setup.mkdir()
        self.ready = self.setup / "ready.txt"
        self.ready.write_text("previous", encoding="utf8")
        self.worker = self.setup / "verify.py"
        self.log = self.root / "install.log"
        self.addCleanup(os.chdir, Path.cwd())
        self.enterContext(patch.dict(os.environ))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.multiple(
            install, HOME=self.root, SETUP=self.setup, CACHE=self.root / ".download",
            PYTHON=Path(sys.executable), LOG=self.log, MANIFEST={},
            engines=lambda: None, packages=lambda: None, models=lambda: None))

    def test_workbench_installs_without_inference_dependencies(self):
        self.worker.write_text("import sys\nassert sys.argv[1:] == ['--runtime']\n", encoding="utf8")
        def unexpected(*args, **kwargs):
            self.fail("Workbench requested a model, engine or model validation")
        with patch.multiple(install, FLAVOR="Workbench", engines=unexpected, fetch=unexpected,
                            models=unexpected, prepare_models=unexpected):
            install.main()
        self.assertEqual(self.ready.read_text("utf8"), "Workbench")
        for name in ("llama.cpp", "models"):
            self.assertFalse((self.root / name).exists())

    def test_concurrent_then_paths(self):
        self.worker.write_text("""
from pathlib import Path
import sys,time
if sys.argv[1] == "--runtime":
    print("CHECK|SDK",flush=True)
    Path("starting").touch()
    for _ in range(500):
        if Path("weights").exists():break
        time.sleep(.01)
    else: raise RuntimeError("no overlap")
else:
    assert sys.argv[1]=="--paths" and Path("weights").exists()
    Path("checked").touch()
""", encoding="utf8")
        def models():
            self.assertFalse(self.ready.exists())
            for _ in range(500):
                if (self.root / "starting").exists():
                    break
                time.sleep(.01)
            self.assertTrue((self.root / "starting").exists())
            install.status(50, "weights")
            (self.root / "weights").touch()
        with patch.object(install,"models",models):
            install.main()
        self.assertTrue((self.root / "checked").exists())
        self.assertEqual(self.ready.read_text("utf8"),install.FLAVOR)
        self.assertIn("CHECK|SDK",self.log.read_text("utf8"))
        self.assertIn("97|",self.output.getvalue())

    def test_failed_runtime_then_retry(self):
        self.worker.write_text('print("CHECK|PaddleOCR")\nraise SystemExit(7)\n',encoding="utf8")
        with self.assertRaisesRegex(RuntimeError,"PaddleOCR.*7"):
            install.main()
        self.assertFalse(self.ready.exists())
        self.worker.write_text("pass\n",encoding="utf8")
        install.main()
        self.assertTrue(self.ready.exists())

    def test_bad_model_paths(self):
        self.worker.write_text('import sys\nsys.exit(1 if "--paths" in sys.argv else 0)',encoding="utf8")
        with self.assertRaisesRegex(RuntimeError,"模型路径"):
            install.main()
        self.assertFalse(self.ready.exists())

    def test_timeout(self):
        self.worker.write_text("import time\ntime.sleep(30)",encoding="utf8")
        with patch.object(install,"VERIFY_TIMEOUT",0.3), self.assertRaisesRegex(RuntimeError,"超时"):
            install.main()
        self.assertFalse(self.ready.exists())

    def test_model_failure_stops_runtime(self):
        self.worker.write_text("import time\ntime.sleep(30)",encoding="utf8")
        workers = []
        def fail():
            workers.append(install._runtime.proc)
            raise RuntimeError("download failed")
        with patch.object(install,"models",fail), self.assertRaisesRegex(RuntimeError,"download failed"):
            install.main()
        self.assertIsNotNone(workers[0].poll())
        self.assertIsNone(install._runtime)
        self.assertFalse(self.ready.exists())


if __name__ == "__main__":
    unittest.main()
