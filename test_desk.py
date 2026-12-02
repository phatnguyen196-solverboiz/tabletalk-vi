import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from aiohttp.test_utils import AioHTTPTestCase
from booking import Dialogue, setup
from server import app

DAY = date(2026, 6, 10)


class BookingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "desk.sqlite"
        setup(self.path)

    def test_correction_then_confirmation_is_idempotent(self):
        d = Dialogue(self.path)
        d.turn("ngày mai lúc bảy giờ tối cho bốn người", DAY)
        self.assertEqual(d.slots, {"day": "2026-06-11", "hour": 19, "size": 4})
        d.turn("đổi sang 20 giờ", DAY)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0], 0
            )
            d.turn("xác nhận", DAY)
            d.turn("xác nhận", DAY)
            self.assertEqual(
                db.execute("SELECT hour,size FROM bookings").fetchall(), [(20, 4)]
            )
            d.turn("21 giờ", DAY)
            d.turn("đồng ý", DAY)
            self.assertEqual(
                db.execute("SELECT hour,size FROM bookings").fetchall(), [(21, 4)]
            )

    def test_capacity_and_invalid_slots(self):
        a, b = Dialogue(self.path), Dialogue(self.path)
        for d in (a, b):
            d.turn("ngày mai 19 giờ 8 khách", DAY)
        a.turn("xác nhận", DAY)
        self.assertIn("hết chỗ", b.turn("xác nhận", DAY))
        d = Dialogue(self.path)
        for text in ["2026-02-31", "2024-01-01", "9 giờ", "22 giờ", "19:45", "0 khách"]:
            d.turn(text, DAY)
            self.assertFalse(d.pending)
            self.assertEqual(d.slots, {})

    def test_invalid_or_ambiguous_correction_revokes_pending_confirmation(self):
        for correction in ("20 giờ hoặc 21 giờ", "19:45", "0 khách"):
            with self.subTest(correction=correction):
                d = Dialogue(self.path)
                d.turn("ngày mai 19 giờ 4 khách", DAY)
                self.assertTrue(d.pending)
                d.turn(correction, DAY)
                d.turn("xác nhận", DAY)
                with closing(sqlite3.connect(self.path)) as db:
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0], 0
                    )
                self.assertFalse(d.pending)
                d.turn("20 giờ", DAY)
                self.assertTrue(d.pending)
                self.assertEqual(d.slots["hour"], 20)

    def test_two_concurrent_confirmations_cannot_overbook_the_same_slot(self):
        desks = [Dialogue(self.path), Dialogue(self.path)]
        for d in desks:
            d.turn("ngày mai 19 giờ 8 khách", DAY)
        start = Barrier(2, timeout=4)

        def confirm(d):
            start.wait()
            return d.turn("xác nhận", DAY)

        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(confirm, desks, timeout=6))
        self.assertEqual(sum("hết chỗ" in reply for reply in replies), 1)
        with closing(sqlite3.connect(self.path)) as db:
            saved = db.execute("SELECT hour,size FROM bookings").fetchall()
        self.assertEqual(saved, [(19, 8)])


class SocketTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.first_started = Event()
        self.release_first = Event()
        self.let_first_finish = True
        outer = self

        class Synth:
            def listener(self):
                return object()

            def phrase(self, text):
                if "19 giờ" in text and not outer.let_first_finish:
                    outer.first_started.set()
                    if not outer.release_first.wait(5):
                        raise TimeoutError("Test did not release blocked synthesis")
                    return [(22050, b"\x02\x00" * 160)]
                return [(22050, b"\x01\x00" * 160)]

        return app(Synth(), Path(self.tmp.name) / "db")

    async def test_interrupt_advances_turn_and_corrected_reply_replaces_old_audio(self):
        async with self.client.ws_connect("/ws") as ws:
            await ws.send_json({"kind": "text", "text": "ngày mai 19 giờ 4 người"})
            first = await ws.receive_json()
            reply = await ws.receive_json()
            self.assertEqual(first["kind"], "stop")
            self.assertEqual(reply["slots"]["hour"], 19)
            await ws.send_json({"kind": "interrupt"})
            while (event := await ws.receive_json())["kind"] != "stop":
                pass
            self.assertGreater(event["turn"], first["turn"])
            await ws.send_json({"kind": "text", "text": "20 giờ"})
            next_stop = await ws.receive_json()
            second = await ws.receive_json()
            self.assertEqual(next_stop["kind"], "stop")
            self.assertEqual(second["slots"]["hour"], 20)
            audio = await ws.receive_json()
            self.assertEqual((audio["kind"], audio["turn"]), ("audio", second["turn"]))

    async def test_cancelled_synthesis_never_sends_audio_after_ack(self):
        self.let_first_finish = False
        self.addCleanup(self.release_first.set)
        async with self.client.ws_connect("/ws") as ws:
            await ws.send_json({"kind": "text", "text": "ngày mai 19 giờ 4 người"})
            initial_stop = await ws.receive_json(timeout=3)
            initial = await ws.receive_json(timeout=3)
            self.assertEqual(initial["turn"], initial_stop["turn"])
            self.assertTrue(await asyncio.to_thread(self.first_started.wait, 3))
            await ws.send_json({"kind": "interrupt", "ticket": 42})
            ack = await ws.receive_json(timeout=3)
            self.assertEqual((ack["kind"], ack["ticket"]), ("stop", 42))
            self.release_first.set()
            await ws.send_json({"kind": "text", "text": "20 giờ"})
            stop = await ws.receive_json(timeout=3)
            reply = await ws.receive_json(timeout=3)
            self.assertEqual(stop["kind"], "stop")
            self.assertEqual(
                (reply["turn"], reply["slots"]["hour"]), (stop["turn"], 20)
            )
            self.assertGreater(reply["turn"], ack["turn"])
            kinds = []
            for _ in range(3):
                event = await ws.receive_json(timeout=3)
                self.assertEqual(event["turn"], reply["turn"])
                kinds.append(event["kind"])
            self.assertEqual(kinds, ["audio", "audio", "end"])
