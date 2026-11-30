import argparse
import io
import json
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
from kokoro_onnx import Kokoro

lock = threading.Lock()
engine = None
VOICE = ["am_fenrir"]
SPEED = [1.0]


def synth(text, voice=None):
    with lock:
        t0 = time.monotonic()
        samples, rate = engine.create(text, voice=voice or VOICE[0], speed=SPEED[0], lang="en-us")
        print("generated %d chars in %.1fs" % (len(text), time.monotonic() - t0), flush=True)
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        pcm = (np.clip(arr, -1.0, 1.0) * 32767).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(rate))
            w.writeframes(pcm.tobytes())
        return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(("ok engine=kokoro device=cpu voice=%s" % VOICE[0]).encode())
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path != "/tts":
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            body = {}
        text = body.get("text", "")
        if not text.strip():
            self.send_response(400)
            self.end_headers()
            return
        audio = synth(text, body.get("voice"))
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)


def main():
    global engine
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--voices", required=True)
    ap.add_argument("--voice", default="am_fenrir")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--port", type=int, default=8124)
    args = ap.parse_args()
    VOICE[0] = args.voice
    SPEED[0] = args.speed
    engine = Kokoro(args.model, args.voices)
    for warm in ("Ready.", "Good evening, sir. All systems are running and I am ready for your next request."):
        synth(warm)
    print("Kokoro server ready on port %d" % args.port, flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
