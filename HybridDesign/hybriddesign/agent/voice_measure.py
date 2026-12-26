# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Which Whisper for the voice input: word errors and time on recorded phrases (the voice environment's Python)."""
import argparse
import json
import os
import sys
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import voice_service
import voice_text


def read_wav(path):
    import numpy as np
    with wave.open(path, "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2, path
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype("float32") / 32768.0
    if rate != voice_service.RATE:
        n = int(len(data) * voice_service.RATE / rate)
        data = np.interp(np.linspace(0, len(data) - 1, n), np.arange(len(data)), data).astype("float32")
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wavs", required=True)
    ap.add_argument("--phrases", required=True)
    ap.add_argument("--model", default=voice_service.DEFAULT_MODEL)
    ap.add_argument("--compute", default=None)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--no-prompt", action="store_true")
    ap.add_argument("--beam", type=int, default=5)
    a = ap.parse_args()
    lines = [l.rstrip("\n").split("\t") for l in open(a.phrases, encoding="utf-8") if l.strip()]
    t0 = time.perf_counter()
    engine = voice_service.Engine(a.model, a.device, a.compute)
    engine.load()
    load_s = time.perf_counter() - t0
    prompt = None if a.no_prompt else voice_text.VOCABULARY
    errors = words = 0
    times, audio_s = [], 0.0
    for i, (_said, expected) in enumerate(lines, 1):
        audio = read_wav(os.path.join(a.wavs, "%02d.wav" % i))
        t = time.perf_counter()
        text = engine.transcribe(audio, prompt=prompt, beam=a.beam)
        dt = time.perf_counter() - t
        e, n = voice_text.word_errors(expected, text)
        errors, words = errors + e, words + n
        if i > 1:
            times.append(dt)
        audio_s += len(audio) / voice_service.RATE
        print(json.dumps({"n": i, "expected": expected, "heard": text, "errors": e, "words": n,
                          "seconds": round(dt, 3), "audio_s": round(len(audio) / voice_service.RATE, 2)},
                         ensure_ascii=False), flush=True)
    times.sort()
    print(json.dumps({"summary": True, "model": a.model, "device": engine.device, "compute": engine.compute,
                      "prompt": prompt is not None, "beam": a.beam, "load_s": round(load_s, 2),
                      "wer": round(errors / max(1, words), 4), "errors": errors, "words": words,
                      "median_s": round(times[len(times) // 2], 3) if times else None,
                      "max_s": round(times[-1], 3) if times else None, "audio_s": round(audio_s, 1)},
                     ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
