import os
import pathlib
import shutil
import subprocess
import sys
import urllib.request

from .config import config_dir

FLAGS = 0x08000000 if sys.platform == "win32" else 0
GOOD = ("3.11", "3.10", "3.12")


def root():
    path = config_dir() / "chatterbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


def venv_python():
    sub = ("Scripts", "python.exe") if sys.platform == "win32" else ("bin", "python")
    return root() / "venv" / sub[0] / sub[1]


def installed():
    py = venv_python()
    if not py.exists():
        return False
    return (root() / "ready").exists()


def server_script():
    here = pathlib.Path(__file__).resolve()
    meipass = getattr(sys, "_MEIPASS", None)
    cands = []
    if meipass:
        cands.append(pathlib.Path(meipass) / "tools" / "chatterbox_server.py")
    cands.append(pathlib.Path(sys.executable).parent / "_internal" / "tools" / "chatterbox_server.py")
    cands.append(here.parents[2] / "tools" / "chatterbox_server.py")
    for c in cands:
        if c.exists():
            return c
    return None


def find_python():
    if sys.platform != "win32":
        for v in GOOD:
            exe = shutil.which("python%s" % v)
            if exe:
                return [exe]
        return None
    for v in GOOD:
        try:
            r = subprocess.run(["py", "-%s" % v, "-c", "import sys;print(sys.version)"], capture_output=True,
                               text=True, creationflags=FLAGS, timeout=20)
            if r.returncode == 0:
                return ["py", "-%s" % v]
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def stream(cmd, log, cwd=None):
    log("> " + " ".join(cmd))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", cwd=cwd, creationflags=FLAGS)
    last = ""
    for line in p.stdout:
        line = line.strip()
        if line and line != last and (line.startswith(("Collecting", "Downloading", "Installing", "Successfully", "ERROR", "Using cached")) or "error" in line.lower()):
            log(line[:140])
            last = line
    return p.wait()


def wipe(log):
    target = root()
    for child in list(target.iterdir()):
        if child.name == "server.log":
            continue
        try:
            shutil.rmtree(child) if child.is_dir() else child.unlink()
        except OSError as exc:
            log("Could not remove %s: %s" % (child.name, exc))
            return False
    log("Old Chatterbox install removed.")
    return True


def install(log, clean=False):
    if clean and not wipe(log):
        return False
    py = find_python()
    if not py and sys.platform == "win32":
        log("Python 3.11 not found. Installing it with winget (this can take a few minutes)...")
        code = stream(["winget", "install", "-e", "--id", "Python.Python.3.11", "--silent",
                       "--accept-package-agreements", "--accept-source-agreements"], log)
        if code != 0:
            log("winget could not install Python. Install Python 3.11 from python.org, then press Install again.")
            return False
        py = find_python()
    if not py:
        log("Python 3.10 to 3.12 is required but was not found.")
        return False
    vdir = root() / "venv"
    if not venv_python().exists():
        log("Creating a private Python environment...")
        if stream(py + ["-m", "venv", str(vdir)], log) != 0:
            log("Could not create the environment.")
            return False
    vp = str(venv_python())
    log("Installing Chatterbox. This downloads about 2 GB and can take 5 to 15 minutes.")
    if stream([vp, "-m", "pip", "install", "--upgrade", "pip"], log) != 0:
        return False
    if stream([vp, "-m", "pip", "install", "chatterbox-tts"], log) != 0:
        log("Install failed. See the lines above.")
        return False
    stream([vp, "-m", "pip", "install", "setuptools<81"], log)
    (root() / "ready").write_text("ok")
    log("Chatterbox installed.")
    return True


def has_amd_gpu():
    if sys.platform != "win32":
        return False
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
                           capture_output=True, text=True, creationflags=FLAGS, timeout=20)
        return any(w in (r.stdout or "").lower() for w in ("radeon", "amd"))
    except Exception:
        return False


AMD_INDEX = "https://repo.amd.com/rocm/whl-multi-arch/"


def gpu_ready():
    py = venv_python()
    if not py.exists():
        return False
    try:
        r = subprocess.run([str(py), "-c", "import torch;print(torch.cuda.is_available())"],
                           capture_output=True, text=True, creationflags=FLAGS, timeout=120)
        return (r.stdout or "").strip().splitlines()[-1:] == ["True"]
    except Exception:
        return False


def install_gpu(log):
    if not installed():
        log("Install Chatterbox first.")
        return False
    if gpu_ready():
        log("The GPU version of PyTorch is already installed and working, so nothing needs installing.")
        return True
    vp = str(venv_python())
    log("Installing the AMD GPU version of PyTorch (about 3 GB, can take 10 minutes or more)...")
    code = stream([vp, "-m", "pip", "install", "--index-url", AMD_INDEX, "--extra-index-url", "https://pypi.org/simple",
                   "torch[device-gfx1201]==2.9.1+rocm7.13.0", "torchaudio==2.9.0+rocm7.13.0"], log)
    if code != 0:
        log("The GPU install failed. Chatterbox will keep using the CPU.")
        return False
    r = subprocess.run([vp, "-c", "import torch;print(torch.cuda.is_available());print([torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())])"],
                       capture_output=True, text=True, creationflags=FLAGS, timeout=120)
    out = (r.stdout or "").strip().splitlines()
    log("GPU check: " + " ".join(out)[:200] if out else "GPU check printed nothing: " + (r.stderr or "")[-200:])
    return bool(out) and out[0].strip() == "True"


class Server:
    def __init__(self, config):
        self.config = config
        self.proc = None

    def can_start(self):
        return installed() and server_script() is not None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, log=lambda s: None):
        if self.running():
            log("Chatterbox is already starting or running. Watch the log below; the first start downloads the model.")
            return True
        script = server_script()
        if not installed() or not script:
            log("Chatterbox is not installed yet.")
            return False
        port = self.config.get("chatterbox_url").rsplit(":", 1)[-1].strip("/")
        logf = open(root() / "server.log", "a", encoding="utf-8")
        self.proc = subprocess.Popen([str(venv_python()), str(script), "--device", "cpu" if self.config.get("chatterbox_force_cpu") else "cuda", "--port", port, "--threads", "4"],
                                     stdout=logf, stderr=logf, creationflags=FLAGS)
        log("Chatterbox is starting. The first start downloads the model (about 3 GB) and can take several minutes.")
        import threading
        threading.Thread(target=self.watch, args=(log,), daemon=True).start()
        return True

    def tail(self, n=6):
        try:
            lines = (root() / "server.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()
            return lines[-n:]
        except OSError:
            return []

    def watch(self, log, limit=900):
        import time
        end = time.monotonic() + limit
        mark = 0
        while time.monotonic() < end:
            if self.proc is None:
                return False
            if self.proc.poll() is not None:
                log("Chatterbox stopped with code %s. Last lines of server.log:" % self.proc.returncode)
                for line in self.tail():
                    log("  " + line[:160])
                self.proc = None
                return False
            if self.healthy():
                log("Chatterbox is ready.")
                if any("GPU not available" in ln for ln in self.tail(40)):
                    log("It is running on the CPU, which is slow. Press 'Use my AMD GPU' to install the GPU version.")
                return True
            mark += 1
            if mark % 6 == 0:
                lines = self.tail(1)
                log("Chatterbox still loading... %s" % (lines[0][:120] if lines else "(no output yet)"))
            time.sleep(5)
        log("Chatterbox did not become ready in 15 minutes. Check %s" % (root() / "server.log"))
        return False

    def stop(self):
        if self.proc is not None:
            try:
                self.proc.terminate()
                try:
                    self.proc.wait(2)
                except Exception:
                    self.proc.kill()
            except OSError:
                pass
        self.proc = None

    def healthy(self):
        try:
            with urllib.request.urlopen(self.config.get("chatterbox_url") + "/health", timeout=1.5):
                return True
        except Exception:
            return False
