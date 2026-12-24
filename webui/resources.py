"""System counters while jobs are active. Never spawn a monitoring process."""
import ctypes as ct
from pathlib import Path
import os
import sys
import threading
import time
import weakref
import psutil


class Memory(ct.Structure):
    _fields_ = [(k, ct.c_ulonglong) for k in ("total", "free", "used")]


class Usage(ct.Structure):
    _fields_ = [("gpu", ct.c_uint), ("memory", ct.c_uint)]


class GPU:
    """NVML is distributed with the NVIDIA display driver; it is optional."""
    def __init__(self):
        if sys.platform == "win32":
            directory = Path(os.environ["SystemRoot"]) / "System32"
            lib = ct.WinDLL(str(directory/"nvml.dll"))
        else:
            lib = ct.CDLL("libnvidia-ml.so.1")
        self.lib = lib
        self.device = ct.c_void_p()
        self.name = None
        if lib.nvmlInit_v2():
            raise OSError("NVML unavailable")
        try:
            if lib.nvmlDeviceGetHandleByIndex_v2(0, ct.byref(self.device)):
                raise OSError("No NVIDIA GPU")
            buf = ct.create_string_buffer(128)
            if not lib.nvmlDeviceGetName(self.device,buf,128):
                self.name = buf.value.decode("utf-8",errors="replace")
        except BaseException:
            self.close()
            raise

    def read(self, data):
        m, u = Memory(), Usage()
        if not self.lib.nvmlDeviceGetMemoryInfo(self.device,ct.byref(m)):
            data.update(vram=m.used, vram_total=m.total)
        if not self.lib.nvmlDeviceGetUtilizationRates(self.device,ct.byref(u)):
            data["gpu"] = u.gpu
        data["device"] = self.name

    def close(self):
        self.lib.nvmlShutdown()


_lock = threading.Lock()
_clients = weakref.WeakSet()
_running = False
_wake = threading.Event()


def subscribe(task):
    global _running
    with _lock:
        _clients.add(task)
        if not _running:
            _running = True
            threading.Thread(target=_sample,daemon=True,name="system-counters").start()


def unsubscribe(task):
    with _lock:
        _clients.discard(task)
        if not _clients:
            _wake.set()


def _sample():
    global _running
    gpu = None
    try:
        try:
            gpu = GPU()
        except Exception:
            pass
        psutil.cpu_percent(None)
        first = True
        while True:
            with _lock:
                clients = list(_clients)
                if not clients:
                    _running = False
                    return
            stamp = time.perf_counter()
            vm = psutil.virtual_memory()
            data = {"memory":vm.total-vm.available,"memory_total":vm.total}
            if not first:
                data["cpu"] = psutil.cpu_percent(None)
            if gpu:
                try:
                    gpu.read(data)
                except Exception:
                    gpu.close()
                    gpu = None
            for task in clients:
                task.sample(stamp,data)
            del task, clients
            _wake.wait(.4 if first else 2.0)
            _wake.clear()
            first = False
    except Exception:
        # Resource readings must never block a task or prevent future runs.
        with _lock:
            _running = False
    finally:
        if gpu:
            gpu.close()
