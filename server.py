"""Loopback WebSocket voice desk with streaming ASR and interruptible, turn-tagged audio."""

import asyncio
import base64
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import json
import os
import re
from pathlib import Path
import time
from aiohttp import ClientError, WSMsgType, web
from booking import Dialogue, setup
from planner import normalize

ROOT = Path(__file__).parent
VIETNAM = timezone(timedelta(hours=7))
SPEECH = web.AppKey("speech", object)
DATABASE = web.AppKey("database", object)
WORDS = "một hai ba bốn năm sáu bảy tám chín mười".split()
HOURS = WORDS + ["mười " + n for n in WORDS[:9]] + ["hai mươi", "hai mươi mốt"]
PHRASES = [
    "[unk]",
    "đặt bàn",
    "cho",
    "lúc",
    "ngày mai",
    "tối nay",
    "hôm nay",
    "đổi sang",
    "xác nhận",
    "đồng ý",
    "đúng rồi",
    "vâng",
]
PHRASES += [n + " người" for n in WORDS[:8]] + [n + " khách" for n in WORDS[:8]]
PHRASES += [n + " giờ" + suffix for n in HOURS for suffix in ("", " tối", " chiều")]


class Speech:
    def __init__(self, root):
        from piper import PiperVoice
        from vosk import Model

        self.voice = PiperVoice.load(str(root / "vi.onnx"))
        self.asr = Model(str(root / "vosk-model-small-vn-0.4"))

    def listener(self, constrained=True):
        from vosk import KaldiRecognizer

        if constrained:
            return KaldiRecognizer(
                self.asr, 16000, json.dumps(PHRASES, ensure_ascii=False)
            )
        return KaldiRecognizer(self.asr, 16000)

    def phrase(self, text):
        return [
            (c.sample_rate, c.audio_int16_bytes) for c in self.voice.synthesize(text)
        ]


async def socket(request):
    request_origin = request.headers.get("Origin")
    if request_origin and request_origin != f"{request.scheme}://{request.host}":
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(max_msg_size=16384, heartbeat=30)
    await ws.prepare(request)
    speech = request.app[SPEECH]
    listener = speech.listener()
    desk = Dialogue(request.app[DATABASE])
    turn = 0
    task = None
    last_partial = ""

    async def stop(ticket=None):
        nonlocal task, turn
        turn += 1
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            task = None
        await ws.send_json({"kind": "stop", "turn": turn, "ticket": ticket})

    async def respond(text, number):
        plan_start = time.perf_counter()
        command = text
        ttft = None
        if model := os.getenv("TABLETALK_MODEL"):
            try:
                command, ttft = await normalize(
                    text, os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"), model
                )
            except (OSError, ValueError, TimeoutError, ClientError):
                command = text
        if number != turn:
            return
        reply = desk.turn(command, datetime.now(VIETNAM).date())
        plan_ms = round((time.perf_counter() - plan_start) * 1000, 2)
        await ws.send_json(
            {
                "kind": "reply",
                "turn": number,
                "heard": text,
                "text": reply,
                "slots": desk.slots,
                "ref": desk.ref if desk.confirmed else None,
                "llm_ttft_ms": ttft,
            }
        )
        start = time.perf_counter()
        try:
            for sentence in re.findall(r"[^.!?]+[.!?]?", reply):
                chunks = await asyncio.to_thread(speech.phrase, sentence.strip())
                for rate, pcm in chunks:
                    if number != turn:
                        return
                    await ws.send_json(
                        {
                            "kind": "audio",
                            "turn": number,
                            "rate": rate,
                            "pcm": base64.b64encode(pcm).decode(),
                            "synthesis_elapsed_ms": round(
                                1000 * (time.perf_counter() - start), 1
                            ),
                            "plan_ms": plan_ms,
                        }
                    )
            await ws.send_json({"kind": "end", "turn": number})
        except Exception:
            if number == turn:
                await ws.send_json(
                    {"kind": "error", "message": "Speech synthesis failed."}
                )

    async def accept(text):
        nonlocal task
        await stop()
        task = asyncio.create_task(respond(text, turn))

    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                if not msg.data or len(msg.data) % 2:
                    continue
                final = await asyncio.to_thread(listener.AcceptWaveform, msg.data)
                if final:
                    last_partial = ""
                    text = json.loads(listener.Result()).get("text", "")
                    if text:
                        await accept(text)
                else:
                    partial = json.loads(listener.PartialResult()).get("partial", "")
                    if partial and partial != last_partial:
                        last_partial = partial
                        await ws.send_json({"kind": "partial", "text": partial})
            elif msg.type == WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                if data.get("kind") == "interrupt":
                    await stop(data.get("ticket"))
                elif (
                    data.get("kind") == "text"
                    and isinstance(data.get("text"), str)
                    and 0 < len(data["text"].strip()) <= 320
                ):
                    await accept(data["text"].strip())
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    return ws


def app(speech, database):
    setup(database)
    application = web.Application()
    application[SPEECH], application[DATABASE] = speech, database
    application.router.add_get("/ws", socket)

    async def home(request):
        return web.FileResponse(ROOT / "web/index.html")

    application.router.add_get("/", home)
    application.router.add_static("/assets", ROOT / "web")
    return application


if __name__ == "__main__":
    web.run_app(
        app(
            Speech(Path(os.getenv("MODEL_DIR", "models"))),
            os.getenv("BOOKING_DB", "bookings.sqlite"),
        ),
        host="127.0.0.1",
        port=8765,
    )
