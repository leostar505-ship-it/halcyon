import time

from halcyon import modes
from halcyon.config import DEFAULTS


class Cfg:
    def __init__(self, **kw):
        self.data = dict(DEFAULTS)
        self.data.update(kw)

    def get(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        pass


class Srv:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def can_start(self):
        return self.ok

    def start(self, log=None):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")

    def install_then_start(self, log=None):
        self.calls.append("install")


class Lst:
    def __init__(self):
        self.calls = []

    def start(self):
        self.calls.append("start")

    def stop(self, wait=0):
        self.calls.append("stop")


class Hud:
    def __init__(self):
        self.calls = []

    def force(self, name, *a):
        self.calls.append(name)


class Lights:
    def __init__(self):
        self.calls = []

    def apply_default(self):
        self.calls.append("default")


def build(**kw):
    cfg = Cfg(**kw)
    m = modes.Modes(cfg, hud=Hud(), lights=Lights(), listener=Lst(), chatterbox=Srv(), kokoro=Srv())
    return cfg, m


def test_pure_rules():
    c = Cfg()
    assert modes.tts_engine(c) == "chatterbox"
    assert modes.whisper_models(c) == ("base.en", "small.en")
    c = Cfg(resource_saver=True)
    assert modes.tts_engine(c) == "kokoro"
    assert modes.tts_url(c) == DEFAULTS["kokoro_url"]
    assert modes.whisper_models(c) == ("tiny.en", "base.en")
    c = Cfg(silent_mode=True)
    assert modes.tts_engine(c) == "chatterbox" and not modes.voice_off(c)
    c = Cfg(resource_saver=True, silent_mode=True)
    assert modes.voice_off(c) and modes.tts_engine(c) is None and modes.tts_url(c) is None


def test_first_start_normal():
    cfg, m = build()
    m.apply(first=True)
    assert m.chatterbox.calls == ["start"]
    assert m.kokoro.calls == ["stop"]
    assert m.listener.calls == ["start"]
    assert m.hud.calls == []


def test_saver_swaps_voice_and_restarts_listener():
    cfg, m = build()
    m.apply(first=True)
    m.listener.calls.clear()
    m.set(resource_saver=True, wait=True)
    assert m.chatterbox.calls[-1] == "stop"
    assert m.kokoro.calls[-1] == "start"
    assert m.listener.calls == ["stop", "start"]


def test_saver_installs_kokoro_when_missing():
    cfg, m = build()
    m.kokoro.ok = False
    m.apply(first=True)
    m.set(resource_saver=True, wait=True)
    assert m.kokoro.calls[-1] == "install"


def test_silent_closes_hud_keeps_voice():
    cfg, m = build()
    m.apply(first=True)
    m.listener.calls.clear()
    m.set(silent_mode=True, wait=True)
    assert m.hud.calls == ["close"]
    assert m.lights.calls == ["default"]
    assert m.listener.calls == ["start"]
    assert "stop" not in m.chatterbox.calls


def test_both_turns_everything_off_and_back():
    cfg, m = build()
    m.apply(first=True)
    m.set(resource_saver=True, wait=True)
    m.listener.calls.clear()
    m.set(silent_mode=True, wait=True)
    assert m.listener.calls == ["stop"]
    assert m.kokoro.calls[-1] == "stop"
    assert m.chatterbox.calls[-1] == "stop"
    m.listener.calls.clear()
    m.set(silent_mode=False, wait=True)
    assert m.listener.calls[-1] == "start"
    assert m.kokoro.calls[-1] == "start"


def test_first_start_both_on_never_starts_listener():
    cfg, m = build(resource_saver=True, silent_mode=True)
    m.apply(first=True)
    assert "start" not in m.listener.calls
    assert "start" not in m.chatterbox.calls and "start" not in m.kokoro.calls


def test_voice_off_returns_immediately():
    from halcyon.voice_out import Voice
    v = Voice(Cfg(resource_saver=True, silent_mode=True))
    hits = []
    v.start_hook = lambda: hits.append(1)
    t0 = time.monotonic()
    v.speak("Sir, Alex has just logged on.", on_amp=lambda a: hits.append(a))
    assert time.monotonic() - t0 < 0.5
    assert v.engine_name == "off" and hits == [1]


def test_hud_gate_blocks_but_force_passes():
    from halcyon.hud import HudBridge
    b = HudBridge()
    got = []
    b.call.connect(lambda n, a: got.append(n))
    b.gate = lambda: False
    b.state("listening")
    b.job_add("x")
    b.force("close")
    assert got == ["close"]
    b.gate = lambda: True
    b.state("idle")
    assert got == ["close", "state"]


def test_listener_restart_uses_fresh_thread():
    from halcyon.voice_in import Listener
    cfg = Cfg()
    lst = Listener(cfg, lambda t: None, source=iter(()))
    lst._prepare = lambda: (_Fake(), _Fake())
    lst.start()
    first = lst.stop_flag
    lst.stop(wait=2)
    assert lst.thread is None and first.is_set()
    lst.start()
    assert lst.thread is not None and lst.stop_flag is not first and not lst.stop_flag.is_set()
    lst.stop(wait=2)


class _Fake:
    def stop(self):
        pass

    def transcribe(self, *a, **k):
        return ""
