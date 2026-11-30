import pathlib
import subprocess
import sys
import threading
import time
import urllib.request

from .config import config_dir
from .chatterbox_setup import FLAGS, find_python, stream

RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES = (("kokoro-v1.0.onnx", 300), ("voices-v1.0.bin", 25))


def root():
    path = config_dir() / "kokoro"
    path.mkdir(parents=True, exist_ok=True)
    return path


def venv_python():
    sub = ("Scripts", "python.exe") if sys.platform == "win32" else ("bin", "python")
    return root() / "venv" / sub[0] / sub[1]


def model_ok(name, min_mb):
    path = root() / name
    return path.is_file() and path.stat().st_size >= min_mb * 1024 * 1024


def installed():
    return venv_python().exists() and (root() / "ready").exists() and all(model_ok(n, s) for n, s in FILES)


def server_script():
    here = pathlib.Path(__file__).resolve()
    meipass = getattr(sys, "_MEIPASS", None)
    cands = []
    if meipass:
        cands.append(pathlib.Path(meipass) / "tools" / "kokoro_server.py")
    cands.append(pathlib.Path(sys.executable).parent / "_internal" / "tools" / "kokoro_server.py")
    cands.append(here.parents[2] / "tools" / "kokoro_server.py")
    for c in cands:
        if c.exists():
            return c
    return None


def download(name, log):
    dest = root() / name
    tmp = dest.with_suffix(dest.suffix + ".part")
    log("Downloading %s..." % name)
    with urllib.request.urlopen(RELEASE + name, timeout=60) as resp, open(tmp, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        step = 0
        while True:
            block = resp.read(1 << 20)
            if not block:
                break
            f.write(block)
            got += len(block)
            if total and got * 10 // total > step:
                step = got * 10 // total
                log("  %s: %d%%" % (name, step * 10))
    tmp.replace(dest)


def install(log):
    py = find_python()
    if not py:
        log("Kokoro needs Python 3.10 to 3.12. Install Chatterbox first (it sets up Python), or install Python 3.11.")
        return False
    if not venv_python().exists():
        log("Creating a private Python environment for Kokoro...")
        if stream(py + ["-m", "venv", str(root() / "venv")], log) != 0:
            log("Could not create the Kokoro environment.")
            return False
    vp = str(venv_python())
    log("Installing Kokoro (small, runs on the CPU)...")
    stream([vp, "-m", "pip", "install", "--upgrade", "pip"], log)
    if stream([vp, "-m", "pip", "install", "kokoro-onnx", "numpy"], log) != 0:
        log("Kokoro install failed. See the lines above.")
        return False
    for name, size in FILES:
        if not model_ok(name, size):
            try:
                download(name, log)
            except Exception as exc:
                log("Could not download %s: %s" % (name, exc))
                return False
    (root() / "ready").write_text("ok")
    log("Kokoro installed.")
    return True


class Server:
    def __init__(self, config):
        self.config = config
        self.proc = None
        self.installing = False
        self.lock = threading.Lock()

    def can_start(self):
        return installed() and server_script() is not None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, log=lambda s: None):
        with self.lock:
            if self.running():
                return True
            script = server_script()
            if not installed() or not script:
                log("Kokoro is not installed yet.")
                return False
            port = self.config.get("kokoro_url").rsplit(":", 1)[-1].strip("/")
            logf = open(root() / "server.log", "a", encoding="utf-8")
            self.proc = subprocess.Popen([str(venv_python()), str(script), "--model", str(root() / FILES[0][0]),
                                          "--voices", str(root() / FILES[1][0]), "--voice", self.config.get("kokoro_voice"),
                                          "--port", port], stdout=logf, stderr=logf, creationflags=FLAGS)
        log("Kokoro voice is starting.")
        threading.Thread(target=self.watch, args=(log,), daemon=True).start()
        return True

    def install_then_start(self, log=lambda s: None):
        with self.lock:
            if self.installing:
                return
            self.installing = True

        def job():
            try:
                log("Resource saver needs the Kokoro voice. Installing it now (about 350 MB)...")
                if install(log) and self.config.get("resource_saver") and not self.config.get("silent_mode"):
                    self.start(log)
            except Exception as exc:
                log("Kokoro install error: %s" % exc)
            finally:
                self.installing = False
        threading.Thread(target=job, daemon=True).start()

    def tail(self, n=6):
        try:
            return (root() / "server.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-n:]
        except OSError:
            return []

    def watch(self, log, limit=300):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            proc = self.proc
            if proc is None:
                return False
            if proc.poll() is not None:
                log("Kokoro stopped with code %s. Last lines of its log:" % proc.returncode)
                for line in self.tail():
                    log("  " + line[:160])
                self.proc = None
                return False
            if self.healthy():
                log("Kokoro voice is ready.")
                return True
            time.sleep(2)
        log("Kokoro did not become ready. Check %s" % (root() / "server.log"))
        return False

    def stop(self):
        with self.lock:
            proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.terminate()
                try:
                    proc.wait(2)
                except Exception:
                    proc.kill()
            except OSError:
                pass

    def healthy(self):
        try:
            with urllib.request.urlopen(self.config.get("kokoro_url") + "/health", timeout=1.5):
                return True
        except Exception:
            return False
