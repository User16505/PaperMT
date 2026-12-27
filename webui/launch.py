"""Start the private loopback server once, then open the workbench."""
from pathlib import Path
import http.client
import json
import os
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from edition import NAME
PY = HERE.parent / ".venv" / "Scripts" / "python.exe"
if not PY.is_file() or Path(sys.executable).parent == HERE.parent / "setup" / "runtime":
    PY = Path(sys.executable).with_name("python.exe")
PORT = 8918
URL = f"http://127.0.0.1:{PORT}/"
LOG = HERE / "data" / "logs" / "web.log"


def running():
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=0.25)
    try:
        try:
            conn.connect()
        except (TimeoutError, ConnectionRefusedError):
            return False
        conn.sock.settimeout(8)
        conn.request("GET", "/api/status")
        response = conn.getresponse()
        if response.status == 200:
            data = json.loads(response.read(8*1024*1024))
            if data.get("app") == "paddle-workbench-v1":
                if data.get("edition",{}).get("name") != NAME:
                    raise RuntimeError("另一个版本的 PaperMT 正在运行。请先在原工作台的设置 → 运行状态中退出本地服务，再启动此版本。")
                return True
    except ConnectionRefusedError:
        return False
    except (ValueError, AttributeError, OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    raise RuntimeError(f"本机端口 {PORT} 已被占用或暂时无响应，请稍后重试。")


def main():
    if not running():
        LOG.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        for k in ("PADDLE_WORKBENCH_PORT", "PADDLE_WORKBENCH_DATA","UVICORN_PORT","UVICORN_HOST"):
            env.pop(k,None)
        with LOG.open("ab") as log:
            proc = subprocess.Popen([str(PY), "-I", "-B", "-X", "utf8", "-u", str(HERE/"app.py")],
                       cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW,
                       stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env)
        for n in range(120):
            time.sleep(0.2)
            if running():
                break
            if proc.poll() is not None and n>12:
                raise RuntimeError(f"启动失败，请查看日志 {LOG}")
        else:
            raise RuntimeError(f"服务未及时启动，请查看日志 {LOG}")
    print("PaperMT 工作台已就绪  " + URL)
    if "--no-browser" not in sys.argv:
        os.startfile(URL)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(str(e),file=sys.stderr)
        sys.exit(1)
