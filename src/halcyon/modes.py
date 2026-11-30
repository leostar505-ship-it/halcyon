import threading


def saver(config):
    return bool(config.get("resource_saver"))


def silent(config):
    return bool(config.get("silent_mode"))


def voice_off(config):
    return saver(config) and silent(config)


def whisper_models(config):
    if saver(config):
        return config.get("saver_wake_model"), config.get("saver_command_model")
    return config.get("wake_model"), config.get("command_model")


def tts_engine(config):
    if voice_off(config):
        return None
    return "kokoro" if saver(config) else "chatterbox"


def tts_url(config):
    engine = tts_engine(config)
    if engine is None:
        return None
    return config.get("kokoro_url" if engine == "kokoro" else "chatterbox_url")


def describe(config):
    if voice_off(config):
        return "Resource saver and silent mode are both on: voice and microphone are off, only the small screen shows notifications."
    if saver(config):
        return "Resource saver is on: Kokoro voice on the CPU and lighter speech recognition."
    if silent(config):
        return "Silent mode is on: no HUD and no light changes, only the small screen."
    return "Normal mode."


class Modes:
    def __init__(self, config, hud=None, lights=None, listener=None, chatterbox=None, kokoro=None, on_status=None):
        self.config = config
        self.hud = hud
        self.lights = lights
        self.listener = listener
        self.chatterbox = chatterbox
        self.kokoro = kokoro
        self.on_status = on_status or (lambda s: None)
        self.lock = threading.Lock()
        self.listeners = []
        self.applied = None

    def state(self):
        return saver(self.config), silent(self.config)

    def subscribe(self, fn):
        self.listeners.append(fn)

    def set(self, resource_saver=None, silent_mode=None, wait=False):
        if resource_saver is not None:
            self.config.data["resource_saver"] = bool(resource_saver)
        if silent_mode is not None:
            self.config.data["silent_mode"] = bool(silent_mode)
        self.config.save()
        for fn in list(self.listeners):
            try:
                fn(*self.state())
            except Exception:
                pass
        t = threading.Thread(target=self.apply, daemon=True)
        t.start()
        if wait:
            t.join()

    def apply(self, first=False):
        with self.lock:
            now = self.state()
            before = self.applied
            self.applied = now
            if before == now and not first:
                return
            sv, sl = now
            off = sv and sl
            if sl and self.hud is not None:
                try:
                    self.hud.force("close")
                except Exception:
                    pass
            if self.lights is not None and before is not None and sl != before[1]:
                try:
                    self.lights.apply_default()
                except Exception:
                    pass
            self._servers(sv, off)
            self._listener(sv, off, before, first)
            if not first:
                text = describe(self.config)
                if text:
                    self.on_status(text)

    def _servers(self, sv, off):
        cb = self.chatterbox
        kk = self.kokoro
        if cb is not None:
            if sv:
                cb.stop()
            elif cb.can_start():
                cb.start(self.on_status)
        if kk is not None:
            if sv and not off:
                if kk.can_start():
                    kk.start(self.on_status)
                else:
                    kk.install_then_start(self.on_status)
            else:
                kk.stop()

    def _listener(self, sv, off, before, first):
        lst = self.listener
        if lst is None:
            return
        if off:
            lst.stop(wait=5)
            return
        if first:
            lst.start()
            return
        if before is not None and (before[0] != sv or (before[0] and before[1])):
            lst.stop(wait=5)
        lst.start()
