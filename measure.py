"""Measure local synthesis and ASR on authored, synthetic speech, using the actual model files."""

import argparse
from datetime import date
import json
from pathlib import Path
import statistics
import time
from tempfile import TemporaryDirectory
import wave
import numpy as np
from booking import Dialogue, setup
from server import Speech


def measure(root, clip):
    start = time.perf_counter()
    speech = Speech(root)
    load = time.perf_counter() - start
    cases = ["ngày mai", "bảy giờ tối", "bốn người", "đổi sang tám giờ tối", "xác nhận"]
    rows = []
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "bookings.sqlite"
        setup(db)
        desk = Dialogue(db)
        for i, phrase in enumerate(cases):
            audio = speech.phrase(phrase)
            rate = audio[0][0]
            pcm = b"".join(data for _, data in audio)
            samples = np.frombuffer(pcm, dtype="<i2")
            compressed = (
                np.interp(
                    np.arange(0, len(samples), rate / 16000),
                    np.arange(len(samples)),
                    samples,
                )
                .astype("<i2")
                .tobytes()
            )
            unrestricted = speech.listener(constrained=False)
            unrestricted.AcceptWaveform(compressed)
            baseline = json.loads(unrestricted.FinalResult())["text"]
            rec = speech.listener()
            t = time.perf_counter()
            fragments = []
            for j in range(0, len(compressed), 1280):
                if rec.AcceptWaveform(compressed[j : j + 1280]):
                    fragments.append(json.loads(rec.Result())["text"])
            fragments.append(json.loads(rec.FinalResult())["text"])
            heard = " ".join(filter(None, fragments))
            asr_ms = (time.perf_counter() - t) * 1000
            t = time.perf_counter()
            reply = desk.turn(heard, date(2026, 6, 10))
            plan_ms = (time.perf_counter() - t) * 1000
            t = time.perf_counter()
            chunks = speech.phrase(reply.split(".")[0])
            tts_ms = (time.perf_counter() - t) * 1000
            rows.append(
                dict(
                    input=phrase,
                    unrestricted=baseline,
                    recognized=heard,
                    reply=reply,
                    asr_compute_ms=round(asr_ms, 1),
                    planner_ms=round(plan_ms, 2),
                    first_phrase_tts_ms=round(tts_ms, 1),
                )
            )
            if clip and i == 2:
                with wave.open(str(clip), "wb") as wav:
                    wav.setnchannels(1)
                    wav.setsampwidth(2)
                    wav.setframerate(chunks[0][0])
                    wav.writeframes(b"".join(chunk for _, chunk in chunks))
    if not all(r["recognized"] for r in rows):
        raise RuntimeError("An audio sample yielded an empty transcript")
    return {
        "method": "Five Piper-generated guest phrases decoded by Vosk faster than real time. Timings measure compute, excluding microphone, endpointing, network and loudspeaker.",
        "model_load_s": round(load, 2),
        "median_first_phrase_tts_ms": statistics.median(
            r["first_phrase_tts_ms"] for r in rows
        ),
        "cases": rows,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--models", type=Path, default=Path("models"))
    p.add_argument("--json", type=Path)
    p.add_argument("--sample", type=Path)
    a = p.parse_args()
    report = measure(a.models, a.sample)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if a.json:
        a.json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
