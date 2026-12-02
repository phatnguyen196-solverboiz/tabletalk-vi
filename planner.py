"""Optional streaming Ollama normalizer for Vietnamese reservation expressions."""

import json
import time
from aiohttp import ClientSession, ClientTimeout

CONFIRM = {"xac nhan", "dong y", "dung roi", "vang", "ok"}


async def normalize(text, url, model):
    from booking import fold

    if fold(text).strip(" .!?") in CONFIRM:
        return text, None
    prompt = (
        "Rewrite the guest's utterance as a short literal Vietnamese booking request for a restaurant. "
        "Preserve exactly the stated date, time and party size. Use digits for numbers. Omit every omitted field. "
        "Never confirm a booking. Respond with only the rewritten utterance. Guest: "
        + text
    )
    start = time.perf_counter()
    first = None
    tokens = []
    async with ClientSession(timeout=ClientTimeout(total=8)) as session:
        async with session.post(
            url.rstrip("/") + "/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "stream": True,
                "options": {"temperature": 0, "num_predict": 70},
            },
        ) as response:
            response.raise_for_status()
            async for line in response.content:
                part = json.loads(line)
                token = part.get("response", "")
                if token:
                    if first is None:
                        first = round((time.perf_counter() - start) * 1000, 1)
                    tokens.append(token)
                if part.get("done"):
                    break
    command = "".join(tokens).strip()[:320]
    return (
        text if not command or fold(command).strip(" .!?") in CONFIRM else command
    ), first
