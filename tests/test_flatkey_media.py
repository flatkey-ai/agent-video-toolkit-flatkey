"""Tests for tools/flatkey_media.py against a stand-in for the Flatkey API. No key, no cost.

Run from the root of this repository, in the toolkit's environment:

    python -m unittest discover tests
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import shlex
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
KEY = "sk-example-not-a-real-key"
CLIP = b"clip " * 1000

# The two modules that the tool takes from the toolkit.
RECEIPTS: list[dict] = []
spend = types.ModuleType("media_spend")
spend.record_spend = lambda tool, provider, unit, units, *, cost_usd=None, elapsed_s=None, model=None: RECEIPTS.append(
    {"unit": unit, "units": units, "cost_usd": cost_usd, "model": model})
encoding = types.ModuleType("win_encoding")
encoding.ensure_utf8_output = lambda: None
sys.modules.update(media_spend=spend, win_encoding=encoding)
sys.path.insert(0, str(ROOT / "tools"))

import flatkey_media as tool  # noqa: E402

PRICES = [
    {"model": "gemini-nano-banana-3", "per_million_tokens": {"input": 1.2, "output": 6, "image_output": 24}},
    {"model": "gpt-image-2.6-flare", "per_million_tokens": {"input": 4, "image_input": 6.4, "image_output": 24}},
    {"model": "seedream-5-0", "per_image": 0.028},
    {"model": "seedream-5-0-pro", "per_image": 0.036, "starting_price": True},
    {"model": "seedance-2.0-mini", "per_second": [
        {"resolution": "720p", "reference_video": True, "price": 0.05},
        {"resolution": "720p", "reference_video": False, "price": 0.068},
        {"resolution": "480p", "reference_video": False, "price": 0.0316}]},
    {"model": "MiniMax-H3", "per_second": [{"resolution": "768p", "reference_video": False, "price": 0.072}]},
]


def drawn(kind: str, size=(64, 36), color="orange") -> bytes:
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, kind)
    return data.getvalue()


def kind_of(path: str) -> str:
    with Image.open(path) as image:
        return image.format


GEMINI_ANSWER = {
    "candidates": [{"content": {"parts": [
        {"text": "Here it is."},
        {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(drawn("PNG")).decode()}}]}}],
    "usageMetadata": {
        "promptTokenCount": 100, "candidatesTokenCount": 1420, "thoughtsTokenCount": 200,
        "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}, {"modality": "TEXT", "tokenCount": 300}]},
}


class StandIn(BaseHTTPRequestHandler):
    """Answers like Flatkey. `planned` holds answers that come first, by method and path."""

    calls: list[dict] = []
    planned: dict[str, list] = {}
    states: list[str] = []

    def log_message(self, *_):
        pass

    def reply(self, status: int, body, **headers):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_call(self):
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        kind = self.headers.get("Content-Type", "")
        call = {
            "call": f"{self.command} {self.path}",
            "host": self.headers["Host"].split(":")[0],
            "key": self.headers.get("Authorization", ""),
            "body": json.loads(data) if kind == "application/json" else data,
        }
        self.calls.append(call)
        if waiting := self.planned.get(call["call"]):
            answer = waiting.pop(0)
            if answer is None:
                self.close_connection = True
                return None
            return self.reply(*answer)
        port = self.server.server_port
        path = self.path
        if path == "/price-index":
            return self.reply(200, {"data": {"items": PRICES}})
        if path == "/v1/credits":
            return self.reply(200, {"remaining": 9.5, "used": 0.5})
        if path.endswith(":generateContent"):
            return self.reply(200, GEMINI_ANSWER)
        if path.startswith("/v1/images/"):
            return self.reply(200, {
                "data": [{"url": f"http://localhost:{port}/storage/still.jpg"}],
                "usage": {"input_tokens": 1000, "output_tokens": 1500, "input_tokens_details": {"image_tokens": 900}}})
        if path == "/v1/temp-media/images":
            number = sum(c["call"] == call["call"] for c in self.calls)
            return self.reply(200, {"success": True, "data": {"signed_url": f"https://storage.example/{number}"}})
        if call["call"] == "POST /v1/videos":
            return self.reply(200, {"id": "task_1", "task_id": "task_1", "status": "queued"})
        if path == "/v1/videos/task_1":
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return self.reply(200, {"id": "task_1", "status": state, "error": {"message": "It broke"}})
        if path == "/v1/videos/task_1/content":
            return self.reply(302, b"", Location=f"http://localhost:{port}/storage/clip.mp4")
        if path == "/storage/clip.mp4":
            return self.reply(200, CLIP)
        if path == "/storage/still.jpg":
            return self.reply(200, drawn("JPEG"))
        return self.reply(404, {"error": {"message": "Task not found"}})

    do_GET = do_POST = handle_call


class FlatkeyMediaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.address = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        RECEIPTS.clear()
        StandIn.calls = []
        StandIn.planned = {}
        StandIn.states = ["queued", "in_progress", "completed"]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)
        Path("mug.png").write_bytes(drawn("PNG"))
        Path("day.jpg").write_bytes(drawn("JPEG", color="white"))
        for name, value in {
            "API": self.address, "PRICE_LIST": f"{self.address}/price-index", "POLL_SECONDS": 0.01,
            "BUSY_PAUSES": (0.01, 0.01), "RETRY_PAUSES": (0.01, 0.01), "load_dotenv": lambda: None,
        }.items():
            patch = mock.patch.object(tool, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        environment = mock.patch.dict(os.environ, {"FLATKEY_API_KEY": KEY, "NO_PROXY": "127.0.0.1,localhost"})
        environment.start()
        self.addCleanup(environment.stop)

    def run_tool(self, line: str) -> tuple[int, dict, str]:
        """Run a command line. Returns the exit code, the JSON result and the log."""
        out, log = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["flatkey_media.py", *shlex.split(line), "--json-out"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(log):
            try:
                code = tool.main()
            except SystemExit as stop:
                code = stop.code
        self.assertNotIn(KEY, out.getvalue() + log.getvalue())
        return code, json.loads(out.getvalue() or "{}"), log.getvalue()

    def sent(self, call: str) -> list[dict]:
        return [c for c in StandIn.calls if c["call"] == call]

    def sent_body(self, call: str) -> dict:
        calls = self.sent(call)
        self.assertEqual(len(calls), 1, [c["call"] for c in StandIn.calls])
        self.assertEqual(calls[0]["key"], f"Bearer {KEY}")
        return calls[0]["body"]

    # Stills

    def test_nano_banana_still(self):
        code, result, _ = self.run_tool('image --prompt "A studio" --size 2k --output stills/bg.png')
        self.assertEqual(code, 0)
        body = self.sent_body("POST /v1beta/models/gemini-nano-banana-3:generateContent")
        self.assertEqual(body["contents"], [{"role": "user", "parts": [{"text": "A studio"}]}])
        self.assertEqual(body["generationConfig"]["imageConfig"], {"imageSize": "2K", "aspectRatio": "16:9"})
        self.assertEqual(kind_of("stills/bg.png"), "PNG")
        # 100 input, 500 text and 1,120 picture tokens
        cost = round((100 * 1.2 + 500 * 6 + 1120 * 24) / 1_000_000, 4)
        self.assertEqual(result, {
            "success": True, "output": "stills/bg.png", "model": "gemini-nano-banana-3", "pixels": "64x36",
            "cost_usd": cost})
        self.assertEqual(RECEIPTS, [{"unit": "images", "units": 1, "cost_usd": cost, "model": "gemini-nano-banana-3"}])

    def test_nano_banana_references_and_other_format(self):
        code, _, _ = self.run_tool('image --prompt "Mug" --reference mug.png --reference day.jpg -o desk.webp')
        self.assertEqual(code, 0)
        parts = self.sent_body("POST /v1beta/models/gemini-nano-banana-3:generateContent")["contents"][0]["parts"]
        self.assertEqual([p["inlineData"]["mimeType"] for p in parts[1:]], ["image/png", "image/jpeg"])
        self.assertEqual(base64.b64decode(parts[1]["inlineData"]["data"]), Path("mug.png").read_bytes())
        self.assertEqual(kind_of("desk.webp"), "WEBP")

    def test_seedream_still(self):
        code, result, _ = self.run_tool(
            'image --model seedream-5-0 --size 4K --ratio 9:16 --prompt "Paper" --reference mug.png -o plate.jpg')
        self.assertEqual(code, 0)
        body = self.sent_body("POST /v1/images/generations")
        self.assertTrue(body.pop("image")[0].startswith("data:image/png;base64,"))
        self.assertEqual(body, {
            "model": "seedream-5-0", "prompt": "Paper", "size": "2880x5120", "response_format": "url", "watermark": False})
        self.assertEqual(result["cost_usd"], 0.028)
        self.assertEqual(self.sent("GET /storage/still.jpg")[0]["key"], "")

    def test_gpt_image_still(self):
        code, result, _ = self.run_tool('image --model gpt-image-2.6-flare --prompt "Title card" -o title.png')
        self.assertEqual(code, 0)
        self.assertEqual(self.sent_body("POST /v1/images/generations"), {
            "model": "gpt-image-2.6-flare", "prompt": "Title card", "size": "1536x1024", "quality": "medium",
            "temp_url": True})
        # The answer counts 100 text, 900 seen and 1,500 made tokens
        self.assertEqual(result["cost_usd"], round((100 * 4 + 900 * 6.4 + 1500 * 24) / 1_000_000, 4))
        self.assertEqual(kind_of("title.png"), "PNG")

    def test_gpt_image_edit(self):
        code, _, _ = self.run_tool(
            'image --model gpt-image-2.6-flare --quality high --prompt "Blue mug" '
            '--reference mug.png --reference day.jpg -o b.png')
        self.assertEqual(code, 0)
        form = self.sent_body("POST /v1/images/edits")
        self.assertEqual(re.findall(rb'name="image\[\]"; filename="([^"]+)"', form), [b"picture.png", b"picture.jpeg"])
        for field in (b'name="quality"\r\n\r\nhigh', b'name="temp_url"\r\n\r\ntrue', Path("mug.png").read_bytes()):
            self.assertIn(field, form)
        self.assertNotIn(b"mug.png", form)

    def test_answer_without_picture(self):
        StandIn.planned["POST /v1beta/models/gemini-nano-banana-3:generateContent"] = [
            (200, {"candidates": [{"content": {"parts": [{"text": "I can't draw this."}]}, "finishReason": "STOP"}]})]
        code, result, _ = self.run_tool('image --prompt "A" -o a.png')
        self.assertEqual((code, result["error_type"]), (1, "no_image"))
        self.assertIn("I can't draw this. STOP", result["error"])

    def test_answer_that_cannot_be_saved(self):
        """It is paid for, so the exit code must not invite a second order."""
        Path("taken.png").mkdir()
        broken = {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": "bm8="}}]}}]}
        for answer, output in ((GEMINI_ANSWER, "taken.png"), (broken, "a.png")):
            StandIn.planned["POST /v1beta/models/gemini-nano-banana-3:generateContent"] = [(200, answer)]
            code, result, _ = self.run_tool(f'image --prompt "A" -o {output}')
            self.assertEqual((code, result["error_type"]), (3, "not_saved"))
            self.assertIn("console.flatkey.ai/usage-logs/task", result["error"])

    # Clips

    def test_clip_from_text(self):
        code, result, log = self.run_tool('video --prompt "Coast" --output demos/coast.mp4')
        self.assertEqual(code, 0)
        self.assertEqual(self.sent_body("POST /v1/videos"), {
            "model": "seedance-2.0-mini", "duration": 5, "resolution": "720p", "ratio": "16:9",
            "content": [{"type": "text", "text": "Coast"}], "generate_audio": False})
        self.assertEqual(Path("demos/coast.mp4").read_bytes(), CLIP)
        self.assertEqual(result, {
            "success": True, "output": "demos/coast.mp4", "model": "seedance-2.0-mini", "task_id": "task_1",
            "cost_usd": 0.34})
        self.assertEqual(RECEIPTS, [
            {"unit": "video_seconds", "units": 5, "cost_usd": 0.34, "model": "seedance-2.0-mini"}])
        self.assertIn("fetch task_1 --output demos/coast.mp4", log)
        self.assertEqual([c["key"] for c in self.sent("GET /storage/clip.mp4")], [""])

    def test_job_that_waits_for_its_turn(self):
        StandIn.states = ["queued", "unknown", "in_progress", "completed"]
        code, _, log = self.run_tool('video --prompt "Coast" -o coast.mp4')
        self.assertEqual((code, log.count("-> waiting"), log.count("-> in progress")), (0, 1, 1))
        self.assertNotIn("unknown", log)

    def test_clip_between_two_frames(self):
        self.run_tool('video --prompt "Dusk" --input day.jpg --last-frame mug.png --sound -o a.mp4')
        body = self.sent_body("POST /v1/videos")
        self.assertEqual([(c.get("role"), c.get("image_url")) for c in body["content"][1:]], [
            ("first_frame", {"url": "https://storage.example/1"}), ("last_frame", {"url": "https://storage.example/2"})])
        self.assertEqual((body["ratio"], body["generate_audio"]), ("adaptive", True))
        uploaded = [c["body"] for c in self.sent("POST /v1/temp-media/images")]
        self.assertIn(b'name="file"; filename="picture.jpeg"', uploaded[0])
        self.assertIn(Path("day.jpg").read_bytes(), uploaded[0])

    def test_kling_and_minimax(self):
        self.run_tool('video --model kling-4.0 --prompt "Dusk" --input day.jpg --last-frame mug.png --seconds 8 -o a.mp4')
        self.assertEqual(self.sent_body("POST /v1/videos"), {
            "model": "kling-4.0", "duration": 8, "resolution": "720p", "prompt": "Dusk",
            "image": "https://storage.example/1", "metadata": {"image_tail": "https://storage.example/2"}})
        StandIn.calls = []
        self.run_tool('video --model MiniMax-H3 --prompt "Mug" --reference mug.png --ratio 9:16 -o b.mp4')
        body = self.sent_body("POST /v1/videos")
        self.assertEqual(
            (body["resolution"], body["ratio"], body["content"][1]["role"]), ("768P", "9:16", "reference_image"))
        self.assertNotIn("generate_audio", body)

    def test_order_now_and_fetch_later(self):
        code, result, _ = self.run_tool('video --prompt "Coast" --wait 0 -o coast.mp4')
        self.assertEqual((code, result["output"], result["task_id"]), (0, None, "task_1"))
        self.assertEqual(self.sent("GET /v1/videos/task_1"), [])
        code, result, _ = self.run_tool("fetch task_1 -o coast.mp4")
        self.assertEqual((code, Path("coast.mp4").read_bytes()), (0, CLIP))
        self.assertEqual(len(self.sent("POST /v1/videos")), 1)

    def test_clip_that_takes_too_long(self):
        StandIn.states = ["in_progress"]
        code, result, _ = self.run_tool('video --prompt "Coast" --wait 0.001 -o coast.mp4')
        self.assertEqual((code, result["error_type"], result["task_id"]), (3, "running", "task_1"))
        self.assertFalse(Path("coast.mp4").exists())

    def test_clip_that_fails(self):
        StandIn.states = ["queued", "failed"]
        code, result, _ = self.run_tool('video --prompt "Coast" -o coast.mp4')
        self.assertEqual((code, result["error_type"], result["task_id"]), (1, "failed", "task_1"))
        self.assertIn("It broke", result["error"])

    # Trouble on the way

    def test_trouble_while_waiting(self):
        StandIn.planned = {
            "GET /v1/videos/task_1": [(502, b"Bad gateway"), None, (429, {})],
            "GET /v1/videos/task_1/content": [(429, {}), (503, {})],
        }
        code, _, _ = self.run_tool('video --prompt "Coast" -o coast.mp4')
        self.assertEqual((code, Path("coast.mp4").read_bytes()), (0, CLIP))

    def test_download_that_never_works_keeps_the_old_file(self):
        Path("coast.mp4").write_bytes(b"old take")
        StandIn.planned["GET /v1/videos/task_1/content"] = [(503, {})] * 3
        code, result, _ = self.run_tool('video --prompt "Coast" -o coast.mp4')
        self.assertEqual((code, result["error_type"], result["task_id"]), (3, "not_saved", "task_1"))
        self.assertEqual(Path("coast.mp4").read_bytes(), b"old take")

    def test_busy_model_is_asked_again(self):
        StandIn.planned["POST /v1/videos"] = [(429, {}), (429, {})]
        code, _, _ = self.run_tool('video --prompt "Coast" -o coast.mp4')
        self.assertEqual((code, len(self.sent("POST /v1/videos"))), (0, 3))
        StandIn.planned["POST /v1/videos"] = [(429, {})] * 3
        code, result, _ = self.run_tool('video --prompt "Coast" -o coast.mp4')
        self.assertEqual((code, result["error_type"]), (1, "busy"))

    def test_lost_answer_is_never_ordered_twice(self):
        for lost in (None, (504, b"<html>"), (500, {})):
            StandIn.calls = []
            StandIn.planned["POST /v1/videos"] = [lost]
            code, result, _ = self.run_tool('video --prompt "Coast" -o coast.mp4')
            self.assertEqual((code, result["error_type"]), (3, "unconfirmed"), lost)
            self.assertIn("console.flatkey.ai/usage-logs/task", result["error"])
            self.assertEqual(len(self.sent("POST /v1/videos")), 1)
        self.assertEqual(RECEIPTS, [])

    def test_refused_orders(self):
        for answer, kind in (
            ((401, {"error": {"message": f"Invalid token {KEY}", "code": ""}}), "auth"),
            ((403, {"error": {"message": "Used up", "code": "insufficient_user_quota"}}), "credit"),
            ((400, {"code": "invalid_request", "message": "prompt is too long"}), "refused"),
            ((503, {"error": {"message": "Not available", "code": "model_not_found"}}), "refused"),
        ):
            StandIn.planned["POST /v1/videos"] = [answer]
            code, result, _ = self.run_tool('video --prompt "Coast" -o coast.mp4')
            self.assertEqual((code, result["error_type"]), (1, kind))
        self.assertEqual(RECEIPTS, [])

    def test_refused_picture_stops_before_the_order(self):
        StandIn.planned["POST /v1/temp-media/images"] = [(200, {"success": False, "message": "Too large"})]
        code, result, _ = self.run_tool('video --prompt "Steam" --input mug.png -o a.mp4')
        self.assertEqual((code, self.sent("POST /v1/videos")), (1, []))
        self.assertIn("Too large", result["error"])

    def test_without_a_key_nothing_is_sent(self):
        for key in ("", "your_flatkey_api_key_here"):
            with mock.patch.dict(os.environ, {"FLATKEY_API_KEY": key}):
                code, result, _ = self.run_tool('video --prompt "Steam" --input mug.png -o new/a.mp4')
            self.assertEqual((code, result["error_type"]), (1, "no_key"))
        self.assertEqual({c["call"] for c in StandIn.calls}, {"GET /price-index"})
        self.assertFalse(Path("new").exists())

    # Prices, limits, free commands

    def test_dry_run_sends_nothing(self):
        Path("photo.png").write_bytes(drawn("PNG", (2000, 2000)) + b"\0" * 1000)
        with mock.patch.dict(os.environ, {"FLATKEY_API_KEY": ""}):
            _, clip, _ = self.run_tool('video --prompt "Steam" --input photo.png --seconds 10 -o new/a.mp4 --dry-run')
            _, still, _ = self.run_tool('image --prompt "Mug" --reference photo.png --size 2K -o new/a.png --dry-run')
            _, edit, _ = self.run_tool(
                'image --model gpt-image-2.6-flare --prompt "Mug" --reference photo.png -o new/a.png --dry-run')
            _, pro, _ = self.run_tool('image --model seedream-5-0-pro --size 2K --prompt "Mug" -o a.png --dry-run')
        self.assertEqual((clip["cost_usd"], clip["price"]), (0.68, "$0.68"))
        self.assertEqual(clip["request"]["body"]["content"][1]["image_url"], {"url": "<photo.png>"})
        self.assertEqual((still["cost_usd"], still["price"]), (0.0445, "about $0.045"))
        self.assertEqual(still["request"]["body"]["contents"][0]["parts"][1]["inlineData"]["data"], "...")
        self.assertEqual((edit["cost_usd"], edit["request"]["body"]["image[]"]), (0.0348, ["<photo.png>"]))
        self.assertEqual(pro["price"], "from $0.072")
        self.assertEqual({c["call"] for c in StandIn.calls}, {"GET /price-index"})
        self.assertFalse(Path("new").exists())

    def test_wrong_usage_sends_nothing(self):
        Path("notes.png").write_text("no picture")
        Path("file").write_text("not a folder")
        for line, reason in {
            'image --prompt A --size 4K -o a.png': "1K, 2K",
            'image --prompt A --model gpt-image-2.6-flare --ratio 16:9 -o a.png': "3:2, 2:3, 1:1",
            'image --prompt A --quality high -o a.png': "GPT Image",
            'image --prompt A -o a.gif': "must end with",
            'image --prompt A -o file/new/a.png': "can't write to",
            'image --prompt A --reference gone.png -o a.png': "no such file",
            'image --prompt A --reference notes.png -o a.png': "PNG, JPEG or WebP",
            'image --prompt A -o a.png' + ' --reference mug.png' * 11: "at most 10",
            'video --prompt A --seconds 20 -o a.mp4': "4 to 15 seconds",
            'video --prompt A --resolution 1080p -o a.mp4': "720p, 480p",
            'video --prompt A --model kling-4.0-flash --resolution 1080p -o a.mp4': "720p",
            'video --prompt A --last-frame mug.png -o a.mp4': "needs --input",
            'video --prompt A --input mug.png --reference mug.png -o a.mp4': "don't take both",
            'video --prompt A --model kling-4.0 --reference mug.png -o a.mp4': "no --reference",
            'video --prompt A --model kling-4.0 --ratio 1:1 -o a.mp4': "no setting for the shape",
            'video --prompt A --model kling-4.0 --sound -o a.mp4': "no switch for sound",
            'video --prompt A --model seedance-2.5 --input mug.png --ratio 16:9 -o a.mp4': "keeps the shape",
            'video --prompt A -o a.mov': "must end with",
        }.items():
            code, _, log = self.run_tool(line)
            self.assertEqual(code, 2, line)
            self.assertIn(reason, log, line)
        self.assertEqual(StandIn.calls, [])

    def test_works_without_the_price_list(self):
        StandIn.planned["GET /price-index"] = [(503, b"")] * 2
        code, result, log = self.run_tool('video --prompt "Coast" -o coast.mp4')
        self.assertEqual((code, result["cost_usd"]), (0, None))
        self.assertIn("unknown, see https://flatkey.ai/models", log)
        code, result, _ = self.run_tool('image --prompt "Mug" -o a.png')
        self.assertEqual((code, result["cost_usd"]), (0, None))

    def test_free_commands(self):
        self.assertEqual(self.run_tool("credits")[1], {"success": True, "remaining_usd": 9.5})
        models = {row["model"]: row for row in self.run_tool("models")[1]["models"]}
        self.assertEqual(models["seedance-2.0-mini"]["price"], "a second in 720p $0.068, 480p $0.032")
        self.assertEqual(models["MiniMax-H3"]["price"], "a second in 768P $0.072")
        self.assertEqual(models["kling-4.0"]["price"], "unknown, see https://flatkey.ai/models")

    def test_phone_photo(self):
        photo = io.BytesIO()
        Image.new("RGB", (64, 36)).save(photo, "MPO", save_all=True, append_images=[Image.new("RGB", (32, 18))])
        Path("photo.jpg").write_bytes(photo.getvalue())
        self.assertEqual(self.run_tool('image --prompt "Mug" --reference photo.jpg -o a.png')[0], 0)

    def test_documented_commands(self):
        """Every command in the guides fits the tool."""
        commands = []
        guides = ("README.md", "docs/flatkey-media.md", ".claude/skills/flatkey-media/SKILL.md", "tools/flatkey_media.py")
        for name in guides:
            text = (ROOT / name).read_text(encoding="utf-8").replace("\\\\\n", " ").replace("\\\n", " ")
            found = re.findall(r"uv run tools/flatkey_media\.py ((?:image|video|fetch|models|credits)\b[^`\n]*)", text)
            self.assertTrue(found, name)
            commands += found
        known = tool.Picture("any.png", "PNG", b"")
        with mock.patch.object(tool, "picture", lambda path: known):
            for command in commands:
                with self.subTest(command):
                    tool.parse(shlex.split(command, comments=True))


if __name__ == "__main__":
    unittest.main()
