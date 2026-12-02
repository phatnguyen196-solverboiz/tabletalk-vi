"""Pace three recorded guest utterances through the application's real WebSocket."""

import argparse
import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import wave
from contextlib import closing
import numpy as np
from aiohttp.test_utils import TestClient, TestServer
from server import Speech, app

ROOT = Path(__file__).parent
GUEST = [
    ("request", "hôm nay lúc bảy giờ tối cho bốn người"),
    ("correction", "đổi sang tám giờ tối"),
    ("confirmation", "xác nhận"),
]


def build_fixtures(speech, folder):
    folder.mkdir(exist_ok=True)
    for name, text in GUEST:
        chunks = speech.phrase(text)
        samples = np.frombuffer(b"".join(pcm for rate, pcm in chunks), dtype="<i2")
        rate = chunks[0][0]
        at = np.arange(0, len(samples), rate / 16000)
        resampled = np.interp(at, np.arange(len(samples)), samples).astype("<i2")
        voiced = np.flatnonzero(np.abs(resampled.astype(np.int32)) > 180)
        if not len(voiced):
            raise ValueError("Empty speech fixture")
        with wave.open(str(folder / (name + ".wav")), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(
                resampled[: min(len(resampled), voiced[-1] + 240)].tobytes()
            )


async def send_pcm(ws, data):
    # The server endpoint detector needs trailing silence to finalize a live turn.
    stream = data + bytes(16000 * 2 * 2)
    start = time.perf_counter()
    for offset in range(0, len(stream), 1280):
        await ws.send_bytes(stream[offset : offset + 1280])
        await asyncio.sleep(
            max(0, start + (offset + 1280) / 32000 - time.perf_counter())
        )


async def replay(speech, folder):
    records = []
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "call.sqlite"
        async with TestClient(TestServer(app(speech, db))) as client:
            async with client.ws_connect("/ws") as ws:
                for ticket, (name, prompt) in enumerate(GUEST, 1):
                    with wave.open(str(folder / (name + ".wav")), "rb") as wav:
                        pcm = wav.readframes(wav.getnframes())
                    # Drain audio from the last turn up to the acknowledgement for this interruption.
                    await ws.send_json({"kind": "interrupt", "ticket": ticket})
                    while (await ws.receive_json(timeout=10)).get("ticket") != ticket:
                        pass
                    start = time.perf_counter()
                    task = asyncio.create_task(send_pcm(ws, pcm))
                    row = {"file": name + ".wav", "intended": prompt}
                    try:
                        async with asyncio.timeout(9):
                            while True:
                                event = await ws.receive_json()
                                if event["kind"] == "reply":
                                    row.update(
                                        recognized=event["heard"],
                                        slots=event["slots"],
                                        reply=event["text"],
                                        confirmed=bool(event["ref"]),
                                    )
                                if event["kind"] == "audio" and event["pcm"]:
                                    row["last_input_to_first_audio_ms"] = round(
                                        (time.perf_counter() - start - len(pcm) / 32000)
                                        * 1000
                                    )
                                    break
                    except TimeoutError:
                        row["error"] = "No voiced reply before timeout"
                    finally:
                        await task
                    with closing(sqlite3.connect(db)) as conn:
                        row["saved"] = [
                            list(r)
                            for r in conn.execute("SELECT hour,size FROM bookings")
                        ]
                    records.append(row)
        with closing(sqlite3.connect(db)) as conn:
            booked = conn.execute("SELECT hour,size FROM bookings").fetchall()
    expected = [(19, False, []), (20, False, []), (20, True, [[20, 4]])]
    passed = all(
        "last_input_to_first_audio_ms" in r
        and r.get("slots", {}).get("hour") == hour
        and r["slots"].get("size") == 4
        and r["confirmed"] == confirmed
        and r["saved"] == saved
        for r, (hour, confirmed, saved) in zip(records, expected, strict=True)
    )
    return {
        "method": "Recorded synthetic Vietnamese guest WAVs, 16 kHz, replayed at wall-clock speed over a loopback WebSocket. Time starts at the last input speech sample and ends at first reply PCM received. Speaker output is excluded.",
        "turns": records,
        "persisted_hour_and_party": booked,
        "correct_booking": passed and booked == [(20, 4)],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--models", type=Path, default=Path("models"))
    p.add_argument("--create-fixtures", action="store_true")
    p.add_argument("--json", type=Path)
    args = p.parse_args()
    speech = Speech(args.models)
    folder = ROOT / "examples"
    if args.create_fixtures:
        build_fixtures(speech, folder)
    report = asyncio.run(replay(speech, folder))
    output = json.dumps(report, ensure_ascii=False, indent=2)
    print(output)
    if args.json:
        args.json.write_text(output + "\n", encoding="utf-8")
    raise SystemExit(0 if report["correct_booking"] else 1)
