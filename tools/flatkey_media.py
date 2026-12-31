#!/usr/bin/env python3
"""
Images and clips from hosted models through Flatkey, with one API key and no GPU of your own:
Nano Banana 3, GPT Image 2.6 and Seedream 5.0 for images, Seedance, Kling 4.0, Wan 3.0,
HappyWan and MiniMax H3 for clips.

Needs FLATKEY_API_KEY in .env, see docs/flatkey-media.md. Images and clips are paid per use:
`models` lists the live prices, and --dry-run shows an order with its price and sends nothing.

Examples:
  # Free: the models with their prices, and whether the key works
  uv run tools/flatkey_media.py models
  uv run tools/flatkey_media.py credits

  # Images
  uv run tools/flatkey_media.py image --prompt "Empty studio, soft morning light" --output bg.png
  uv run tools/flatkey_media.py image --prompt "This mug on an oak desk" --reference mug.png --output desk.png
  uv run tools/flatkey_media.py image --model seedream-5-0 --size 4K --prompt "Paper texture" --output plate.png

  # Clips
  uv run tools/flatkey_media.py video --prompt "Drone shot over a coast" --output coast.mp4 --dry-run
  uv run tools/flatkey_media.py video --input desk.png --prompt "Slow push in, steam rises" --output desk.mp4
  uv run tools/flatkey_media.py video --model kling-4.0 --input day.png --last-frame night.png \\
      --prompt "Day turns to night, still camera" --seconds 8 --output night.mp4

  # A clip that was ordered earlier
  uv run tools/flatkey_media.py fetch TASK_ID --output desk.mp4
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from media_spend import record_spend
from win_encoding import ensure_utf8_output

try:
    import requests
    from dotenv import load_dotenv
    from PIL import Image
except ImportError as e:
    print(f"Missing dependency: {e}", file=sys.stderr)
    print("Install with: uv sync", file=sys.stderr)
    sys.exit(1)

# The key is sent to this address only, so there is no setting for it.
API = "https://router.flatkey.ai"
PRICE_LIST = "https://flatkey.ai/api/models/price-index"
MODELS_PAGE = "https://flatkey.ai/models"
KEYS_PAGE = "https://console.flatkey.ai/keys"
WALLET_PAGE = "https://console.flatkey.ai/wallet"
# Every ordered still and clip, with its file for 30 days.
HISTORY_PAGE = "https://console.flatkey.ai/usage-logs/task"

POLL_SECONDS = 15
ORDER_SECONDS = 600
BUSY_PAUSES = (10, 20)
RETRY_PAUSES = (2, 5, 20, 20)
MAX_PICTURE_BYTES = 20 * 1024 * 1024
MAX_STILL_REFERENCES = 10

FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
CLIP_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
# Pixels of a 2K Seedream still. Its other sizes are multiples of these.
SEEDREAM_PIXELS = {
    "16:9": (2560, 1440), "9:16": (1440, 2560), "1:1": (2048, 2048), "4:3": (2304, 1728),
    "3:4": (1728, 2304), "3:2": (2496, 1664), "2:3": (1664, 2496),
}
SEEDREAM_SCALE = {"1K": 0.5, "1.5K": 0.75, "2K": 1, "3K": 1.5, "4K": 2}
GPT_PIXELS = {"3:2": "1536x1024", "2:3": "1024x1536", "1:1": "1024x1024"}
# Tokens of one Nano Banana 3 still, counted in real calls in December 2026: the picture
# itself, and the text that the model writes around it.
NANO_BANANA_TOKENS = {"1K": 1120, "2K": 1680}
NANO_BANANA_TEXT = 700
# The same for a square GPT Image 2.6 image. Its other shapes take about a fifth less.
GPT_TOKENS = {"low": 824, "medium": 1449, "high": 1756}


@dataclass(frozen=True)
class Still:
    """What a model for stills accepts. The first size and ratio are the defaults."""

    api: str
    sizes: tuple[str, ...]
    ratios: tuple[str, ...] = tuple(SEEDREAM_PIXELS)


@dataclass(frozen=True)
class Clip:
    """What a model for clips accepts."""

    resolutions: tuple[str, ...]
    seconds: tuple[int, int]
    references: int = 0
    sound: bool = False
    # Kling takes a plain prompt and refuses fields that it doesn't know.
    plain: bool = False


WAN = {"resolutions": ("720p", "480p", "1080p"), "references": 10, "sound": True}
SEEDANCE = {"references": 9, "sound": True}

STILLS = {
    "gemini-nano-banana-3": Still("gemini", ("1K", "2K"), (*SEEDREAM_PIXELS, "21:9")),
    "gpt-image-2.6-flare": Still("gpt", ("1K",), tuple(GPT_PIXELS)),
    "gpt-image-2.6-sunburst": Still("gpt", ("1K",), tuple(GPT_PIXELS)),
    "seedream-5-0": Still("seedream", ("2K", "3K", "4K")),
    "seedream-5-0-pro": Still("seedream", ("1.5K", "1K", "2K")),
    "seedream-5-0-flash": Still("seedream", ("2K",)),
}
CLIPS = {
    "seedance-2.0-mini": Clip(("720p", "480p"), (4, 15), **SEEDANCE),
    "seedance-2.0-fast": Clip(("720p", "480p"), (4, 15), **SEEDANCE),
    "seedance-2.0": Clip(("720p", "480p", "1080p", "4k"), (4, 15), **SEEDANCE),
    "seedance-2.5": Clip(("720p", "480p", "1080p"), (4, 30), **SEEDANCE),
    "kling-4.0-flash": Clip(("720p", "1080p"), (3, 30), plain=True),
    "kling-4.0": Clip(("720p", "1080p"), (3, 30), plain=True),
    "wan3.0-video": Clip(seconds=(2, 30), **WAN),
    "wan3.0-video-prime": Clip(seconds=(2, 30), **WAN),
    "happywan": Clip(seconds=(2, 45), **WAN),
    "happywan-prime": Clip(seconds=(2, 45), **WAN),
    "MiniMax-H3": Clip(("768P", "2K"), (4, 15), references=9),
}


@dataclass(frozen=True)
class Picture:
    """A picture from disk, read and checked before anything is ordered."""

    path: str
    format: str
    data: bytes

    @property
    def mime(self) -> str:
        return f"image/{self.format.lower()}"

    @property
    def base64(self) -> str:
        return base64.b64encode(self.data).decode()

    def upload_part(self) -> tuple[str, bytes, str]:
        # Flatkey reads the type from the ending. The real file name stays here.
        return f"picture.{self.format.lower()}", self.data, self.mime


class Stop(Exception):
    """Why there is no file, in plain words."""

    def __init__(self, message: str, kind: str = "refused", task_id: str = ""):
        super().__init__(message)
        self.kind = kind
        self.task_id = task_id


def log(message: str, level: str = "info") -> None:
    prefix = {"info": "->", "success": "OK", "error": "!!"}[level]
    print(f"{prefix} {message}", file=sys.stderr, flush=True)


# --- Orders -----------------------------------------------------------------


def still_order(args) -> tuple[str, dict]:
    """The path for one still, and what goes there."""
    api = STILLS[args.model].api
    if api == "gemini":
        parts = [{"text": args.prompt}]
        parts += [{"inlineData": {"mimeType": p.mime, "data": p.base64}} for p in args.reference]
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseModalities": ["TEXT", "IMAGE"],
                "imageConfig": {"imageSize": args.size, "aspectRatio": args.ratio},
            },
        }
        return f"/v1beta/models/{args.model}:generateContent", {"json": body}

    if api == "seedream":
        width, height = SEEDREAM_PIXELS[args.ratio]
        scale = SEEDREAM_SCALE[args.size]
        body = {
            "model": args.model,
            "prompt": args.prompt,
            "size": f"{int(width * scale)}x{int(height * scale)}",
            "response_format": "url",
            "watermark": False,
        }
        if args.reference:
            body["image"] = [f"data:{p.mime};base64,{p.base64}" for p in args.reference]
        return "/v1/images/generations", {"json": body}

    # temp_url: a link instead of the still itself. A download can be repeated, an order can't.
    body = {"model": args.model, "prompt": args.prompt, "size": GPT_PIXELS[args.ratio], "quality": args.quality}
    if not args.reference:
        return "/v1/images/generations", {"json": {**body, "temp_url": True}}
    files = [("image[]", p.upload_part()) for p in args.reference]
    return "/v1/images/edits", {"data": {**body, "temp_url": "true"}, "files": files}


def clip_order(args, address: Callable[[Picture], str]) -> dict:
    """The body for one clip. address() puts a picture where the model can open it."""
    clip = CLIPS[args.model]
    body = {"model": args.model, "duration": args.seconds, "resolution": args.resolution}
    if clip.plain:
        body["prompt"] = args.prompt
        if args.input:
            body["image"] = address(args.input)
        if args.last_frame:
            body["metadata"] = {"image_tail": address(args.last_frame)}
        return body

    pictures = [(args.input, "first_frame"), (args.last_frame, "last_frame")]
    pictures = [(p, role) for p, role in pictures if p] + [(p, "reference_image") for p in args.reference]
    body["content"] = [{"type": "text", "text": args.prompt}]
    body["content"] += [{"type": "image_url", "image_url": {"url": address(p)}, "role": role} for p, role in pictures]
    body["ratio"] = args.ratio or ("adaptive" if pictures else "16:9")
    if clip.sound:
        body["generate_audio"] = args.sound
    return body


def still_problem(args) -> str | None:
    """What the model would refuse, said before anything is sent."""
    still = STILLS[args.model]
    if args.size not in still.sizes:
        return f"{args.model} makes images in {', '.join(still.sizes)}"
    if args.ratio not in still.ratios:
        return f"{args.model} makes images in {', '.join(still.ratios)}. Crop it in the composition, or pick another model"
    if args.quality and still.api != "gpt":
        return "--quality is for the GPT Image models"
    if len(args.reference) > MAX_STILL_REFERENCES:
        return f"use at most {MAX_STILL_REFERENCES} --reference pictures"
    return None


def clip_problem(args) -> str | None:
    clip = CLIPS[args.model]
    shortest, longest = clip.seconds
    if args.resolution not in clip.resolutions:
        return f"{args.model} makes clips in {', '.join(clip.resolutions)}"
    if not shortest <= args.seconds <= longest:
        return f"{args.model} makes clips of {shortest} to {longest} seconds"
    if args.last_frame and not args.input:
        return "--last-frame needs --input, the picture that the clip starts from"
    if args.reference and args.input:
        return "use --input or --reference, the models don't take both"
    if len(args.reference) > clip.references:
        most = f"at most {clip.references}" if clip.references else "no"
        return f"{args.model} takes {most} --reference pictures"
    if args.sound and not clip.sound:
        return f"{args.model} has no switch for sound. Mute the clip in the composition if it comes with some"
    if args.ratio and clip.plain:
        return f"{args.model} has no setting for the shape. It keeps the shape of --input"
    if args.ratio and args.input and args.model == "seedance-2.5":
        return "seedance-2.5 keeps the shape of --input. Leave --ratio out"
    return None


# --- Prices -----------------------------------------------------------------


def price_list() -> dict[str, dict]:
    """The public prices by model. Empty when the list can't be read right now."""
    try:
        answer = requests.get(PRICE_LIST, headers={"User-Agent": "agent-video-toolkit-flatkey"}, timeout=15)
        return {item["model"]: item for item in answer.json()["data"]["items"]}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return {}


def clip_price(item: dict, seconds: int, resolution: str) -> float | None:
    for rate in item.get("per_second", []):
        if rate["resolution"].lower() == resolution.lower() and not rate.get("reference_video"):
            return round(rate["price"] * seconds, 4)
    return None


def still_price(item: dict, size: str, quality: str | None = None) -> tuple[float | None, str]:
    """The price of one still, None if it is unknown, and the same in words."""
    if price := item.get("per_image"):
        if item["model"] == "seedream-5-0-pro" and size == "2K":
            price *= 2  # its rate above 2.61 megapixels
        return price, f"{'from ' if item.get('starting_price') else ''}${price:g}"
    rates = item.get("per_million_tokens", {})
    if "image_output" not in rates:
        return None, f"unknown, see {MODELS_PAGE}"
    if item["model"] == "gemini-nano-banana-3":
        cost = NANO_BANANA_TOKENS[size] * rates["image_output"] + NANO_BANANA_TEXT * rates["output"]
    else:
        cost = GPT_TOKENS[quality or "medium"] * rates["image_output"]
    return round(cost / 1_000_000, 4), f"about ${cost / 1_000_000:.3f}"


def tokens_price(item: dict, answer: dict) -> float | None:
    """What an answer cost by its tokens. None without a price per token or without counts."""
    rates = item.get("per_million_tokens")
    if not rates:
        return None
    if gemini := answer.get("usageMetadata"):
        details = gemini.get("candidatesTokensDetails") or []
        if not details:
            return None  # which of its tokens are the picture?
        picture = sum(d.get("tokenCount", 0) for d in details if d.get("modality") == "IMAGE")
        text = gemini.get("candidatesTokenCount", 0) - picture + gemini.get("thoughtsTokenCount", 0)
        tokens = {"input": gemini.get("promptTokenCount", 0), "output": text, "image_output": picture}
    else:
        usage = answer.get("usage") or {}
        picture = usage.get("output_tokens", 0)
        seen = (usage.get("input_tokens_details") or {}).get("image_tokens", 0)
        tokens = {"input": usage.get("input_tokens", 0) - seen, "image_input": seen, "image_output": picture}
        if not picture:
            return None
    return round(sum(count * rates.get(kind, 0) for kind, count in tokens.items()) / 1_000_000, 4)


# --- Network ----------------------------------------------------------------


def api_key() -> str:
    key = os.environ.get("FLATKEY_API_KEY", "").strip()
    if not key or key.startswith("your_"):
        raise Stop(f"FLATKEY_API_KEY is not set. Create a key at {KEYS_PAGE} and put it in .env", "no_key")
    return key


def headers() -> dict[str, str]:
    # The title says which program an order comes from, nothing about who runs it.
    return {"Authorization": f"Bearer {api_key()}", "X-Title": "Agent Video Toolkit"}


def send(method: str, path: str, **options) -> tuple[int, dict]:
    """One call to the API: its status and JSON, or status 0 when no answer came back."""
    try:
        answer = requests.request(method, API + path, headers=headers(), allow_redirects=False, **options)
    except requests.RequestException as error:
        return 0, {"message": type(error).__name__}
    try:
        body = answer.json()
    except ValueError:
        body = None
    return answer.status_code, body if isinstance(body, dict) else {}


def error_of(body: dict) -> dict:
    return body["error"] if isinstance(body.get("error"), dict) else body


def refusal(status: int, body: dict) -> Stop:
    """An error answer in plain words. Nothing was ordered, so nothing is billed."""
    error = error_of(body)
    reason = str(error.get("message") or error.get("code") or "no reason given").replace(api_key(), "***")[:400]
    if status == 0:
        return Stop(f"No answer from {API} ({reason})", "network")
    if status == 401:
        return Stop(f"Flatkey doesn't accept this key. Your keys are at {KEYS_PAGE} ({reason})", "auth")
    if status == 402 or error.get("code") == "insufficient_user_quota":
        return Stop(f"Not enough credit, or the limit of this key is used up. Top up at {WALLET_PAGE} ({reason})", "credit")
    if status == 429:
        return Stop(f"The model is busy. Nothing was ordered, try again in a minute ({reason})", "busy")
    return Stop(f"Flatkey refused this with status {status}: {reason}")


def ask(method: str, path: str, **options) -> dict:
    """A call that costs nothing, so it is repeated while the line or the server is in trouble."""
    pauses = iter(RETRY_PAUSES)
    while True:
        status, body = send(method, path, timeout=(15, 120), **options)
        if status == 200:
            return body
        pause = next(pauses, None)
        if pause is None or (0 < status < 500 and status != 429):
            raise refusal(status, body)
        time.sleep(pause)


def order(path: str, **options) -> dict:
    """Send an order that costs money, once.

    Only a busy model (429) is asked again, because it has taken nothing. When the answer
    gets lost, the order may have been taken all the same, and a second one would be paid too.
    """
    pauses = iter(BUSY_PAUSES)
    while True:
        status, body = send("POST", path, timeout=(15, ORDER_SECONDS), **options)
        pause = next(pauses, None)
        if status != 429 or pause is None:
            break
        log(f"The model is busy, trying again in {pause} seconds")
        time.sleep(pause)
    if 200 <= status < 300:
        return body
    if 0 < status < 500 or (status and error_of(body).get("code")):
        raise refusal(status, body)
    raise Stop(
        f"The answer to this order got lost ({status or body['message']}). It may be made and billed all the same: "
        f"look at {HISTORY_PAGE} before you order it again",
        "unconfirmed",
    )


def upload(picture: Picture) -> str:
    """Give a picture an address for 12 hours, so that the model can open it. Free."""
    log(f"Uploading {picture.path}")
    answer = ask("POST", "/v1/temp-media/images", files={"file": picture.upload_part()})
    if address := (answer.get("data") or {}).get("signed_url"):
        return address
    raise Stop(f"Flatkey did not take {picture.path}: {answer.get('message') or 'no reason given'}")


def download(url: str) -> bytes:
    """Fetch a finished file. Requests drops the key when Flatkey passes it on to its storage."""
    pauses = iter(RETRY_PAUSES)
    while True:
        try:
            answer = requests.get(url, headers=headers() if url.startswith(f"{API}/") else {}, timeout=(15, 300))
            if answer.ok:
                return answer.content
            problem = f"status {answer.status_code}"
        except requests.RequestException as error:
            problem = type(error).__name__
        pause = next(pauses, None)
        if pause is None:
            raise OSError(f"download failed, {problem}")
        time.sleep(pause)


# --- Files ------------------------------------------------------------------


@contextmanager
def paid_for() -> Iterator[None]:
    """What fails in here fails after the order, so the file is still at Flatkey."""
    try:
        yield
    except (OSError, ValueError) as error:
        raise Stop(f"It is finished, but could not be saved here ({error}). It is at {HISTORY_PAGE}", "not_saved") from error


def save(path: Path, data: bytes) -> None:
    """Write the whole file or nothing, so that half a download never replaces a good take."""
    part = path.with_name(f".{path.name}.part")
    part.write_bytes(data)
    part.replace(path)


def save_still(path: Path, data: bytes) -> str:
    """Save a still in the format that its name asks for, and return its size in pixels."""
    wanted = FORMATS[path.suffix.lower()]
    with Image.open(BytesIO(data)) as image:
        size = f"{image.width}x{image.height}"
        if image.format != wanted:
            converted = BytesIO()
            (image.convert("RGB") if wanted == "JPEG" else image).save(converted, wanted, quality=95)
            data = converted.getvalue()
    save(path, data)
    return size


def still_in(answer: dict) -> bytes:
    """The still in an answer: the data itself, or a link to it."""
    for item in answer.get("data") or []:
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            return download(item["url"])
    words = []
    for candidate in answer.get("candidates") or []:
        for part in (candidate.get("content") or {}).get("parts") or []:
            if part.get("inlineData"):
                return base64.b64decode(part["inlineData"]["data"])
            words.append(part.get("text", ""))
        words.append(str(candidate.get("finishReason", "")))
    raise Stop(f"The model sent no image. It said: {' '.join(words).strip()[:400] or 'nothing'}", "no_image")


# --- Commands ---------------------------------------------------------------


def make_still(args) -> dict:
    path, options = still_order(args)
    item = price_list().get(args.model, {})
    price, words = still_price(item, args.size, args.quality)
    log(f"{args.model}, {args.size}, {args.ratio}: {words}")
    if args.dry_run:
        return dry_run(args, path, options, price, words)

    get_ready(args)
    started = time.monotonic()
    answer = order(path, **options)
    elapsed = round(time.monotonic() - started, 1)
    price = tokens_price(item, answer) or price
    record_spend("flatkey_media.py", "flatkey", "images", 1, cost_usd=price, elapsed_s=elapsed, model=args.model)
    with paid_for():
        pixels = save_still(args.output, still_in(answer))
    log(f"Saved {args.output}, {pixels}{f', about ${price:g}' if price else ''}", "success")
    return {"output": str(args.output), "model": args.model, "pixels": pixels, "cost_usd": price}


def make_clip(args) -> dict:
    price = clip_price(price_list().get(args.model, {}), args.seconds, args.resolution)
    words = f"${price:.2f}" if price else f"unknown, see {MODELS_PAGE}"
    log(f"{args.model}, {args.seconds} s in {args.resolution}: {words}")
    if args.dry_run:
        body = clip_order(args, lambda picture: f"<{picture.path}>")
        return dry_run(args, "/v1/videos", {"json": body}, price, words)

    get_ready(args)
    answer = order("/v1/videos", json=clip_order(args, upload))
    record_spend("flatkey_media.py", "flatkey", "video_seconds", args.seconds, cost_usd=price, model=args.model)
    task_id = str(answer.get("task_id") or answer.get("id") or "")
    if not re.fullmatch(r"[\w-]{1,128}", task_id):
        raise Stop(f"Flatkey took the order but named no task. Look for the clip at {HISTORY_PAGE}", "unconfirmed")
    log(f"Ordered, task {task_id}. If this stops, get the clip with: fetch {task_id} --output {args.output}")
    if args.wait > 0:
        collect(task_id, args)
    return {
        "output": str(args.output) if args.wait > 0 else None,
        "model": args.model,
        "task_id": task_id,
        "cost_usd": price,
    }


def fetch(args) -> dict:
    get_ready(args)
    collect(args.task_id, args)
    return {"output": str(args.output), "task_id": args.task_id}


def get_ready(args) -> None:
    """Find out what is missing here before anything is ordered."""
    api_key()
    args.output.parent.mkdir(parents=True, exist_ok=True)


def collect(task_id: str, args) -> None:
    """Wait for an ordered clip and save it."""
    deadline = time.monotonic() + args.wait * 60
    last = ""
    try:
        while True:
            status, body = send("GET", f"/v1/videos/{task_id}", timeout=(15, 60))
            state = body.get("status", "") if status == 200 else ""
            if state == "completed":
                break
            if state == "failed":
                reason = error_of(body).get("message") or "no reason given"
                raise Stop(f"The model could not make this clip, and it is refunded: {reason}", "failed")
            if 0 < status < 500 and status not in (200, 408, 429):
                raise refusal(status, body)
            # A job that waits for its turn is "queued" or "unknown".
            words = "waiting" if state in ("queued", "unknown") else state.replace("_", " ")
            if words and words != last:
                log(words)
                last = words
            if time.monotonic() >= deadline:
                raise Stop("The clip is still being made. Don't order it again, fetch it later", "running")
            time.sleep(POLL_SECONDS)
        with paid_for():
            save(args.output, download(f"{API}/v1/videos/{task_id}/content"))
    except Stop as stop:
        stop.task_id = task_id
        raise
    log(f"Saved {args.output}", "success")


def dry_run(args, path: str, options: dict, price: float | None, words: str) -> dict:
    """Show an order without the data of its pictures."""
    body = {**options.get("json", options.get("data", {}))}
    if "files" in options:
        body["image[]"] = [f"<{picture.path}>" for picture in args.reference]
    text = json.dumps({"POST": API + path, "body": body}, indent=2, ensure_ascii=False)
    text = re.sub(r"[A-Za-z0-9+/=]{200,}", "...", text)
    if not args.json_out:
        print(text)
    log("Dry run, nothing was sent")
    return {"dry_run": True, "model": args.model, "cost_usd": price, "price": words, "request": json.loads(text)}


def show_models(args) -> dict:
    prices = price_list()
    rows = []
    for name, still in STILLS.items():
        words = still_price(prices.get(name, {}), still.sizes[0])[1]
        rows.append({"model": name, "makes": "images", "sizes": still.sizes, "ratios": still.ratios, "price": words})
    for name, clip in CLIPS.items():
        rates = {r: clip_price(prices.get(name, {}), 1, r) for r in clip.resolutions}
        words = ", ".join(f"{r} ${rate:.3f}" for r, rate in rates.items() if rate)
        rows.append({
            "model": name,
            "makes": "clips",
            "sizes": clip.resolutions,
            "seconds": clip.seconds,
            "references": clip.references,
            "price": f"a second in {words}" if words else f"unknown, see {MODELS_PAGE}",
        })
    if not args.json_out:
        for row in rows:
            seconds = "{} to {} s".format(*row["seconds"]) if "seconds" in row else ""
            print(f"{row['model']:<24}{row['makes']:<8}{seconds:<11}{row['price']}")
    return {"models": rows}


def show_credits(args) -> dict:
    answer = ask("GET", "/v1/credits")
    if not args.json_out:
        print(f"${answer['remaining']:.2f} left")
    return {"remaining_usd": answer["remaining"]}


# --- Command line -----------------------------------------------------------


def picture(path: str) -> Picture:
    file = Path(path)
    if not file.is_file():
        raise argparse.ArgumentTypeError(f"{path}: no such file")
    data = file.read_bytes()
    try:
        with Image.open(BytesIO(data)) as image:
            kind = "JPEG" if image.format == "MPO" else image.format  # MPO: a JPEG as phones write it
    except OSError:
        kind = None
    if kind not in FORMATS.values():
        raise argparse.ArgumentTypeError(f"{path}: must be a PNG, JPEG or WebP picture")
    if len(data) > MAX_PICTURE_BYTES:
        raise argparse.ArgumentTypeError(f"{path}: over 20 MB")
    return Picture(path, kind, data)


def ending(*endings: str) -> Callable[[str], Path]:
    """A place for the result, looked at before anything is ordered."""

    def check(path: str) -> Path:
        file = Path(path)
        if file.suffix.lower() not in endings:
            raise argparse.ArgumentTypeError(f"{path}: must end with {' or '.join(endings)}")
        folder = next(parent for parent in file.absolute().parents if parent.exists())
        if not folder.is_dir() or not os.access(folder, os.W_OK):
            raise argparse.ArgumentTypeError(f"{path}: can't write to {folder}")
        return file

    return check


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Images and clips from hosted models through Flatkey. Paid per use, needs FLATKEY_API_KEY.",
        epilog="Set-up, models and options: docs/flatkey-media.md",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name: str, run: Callable, text: str) -> argparse.ArgumentParser:
        added = commands.add_parser(name, help=text, description=text)
        added.add_argument("--json-out", action="store_true", help="Print the result as one line of JSON to stdout")
        added.set_defaults(run=run)
        return added

    command("models", show_models, "List the models with their live prices. Free, needs no key")
    command("credits", show_credits, "Show the balance. Free, a good check of the key")

    still = command("image", make_still, "Make one image")
    still.add_argument("--model", choices=STILLS, default="gemini-nano-banana-3", help="Default: %(default)s")
    still.add_argument("--reference", metavar="IMAGE", type=picture, action="append", default=[],
                       help="Picture to look at or to change, can be repeated")
    still.add_argument("--size", help="Default: 1K, for Seedream 2K, for Seedream Pro 1.5K")
    still.add_argument("--ratio", help="Default: 16:9, for GPT Image 3:2")
    still.add_argument("--quality", choices=("low", "medium", "high"), help="GPT Image only, default: medium")
    still.add_argument("--output", "-o", type=ending(*FORMATS), required=True, help="Where to save the image")

    clip = command("video", make_clip, "Make one clip")
    clip.add_argument("--model", choices=CLIPS, default="seedance-2.0-mini", help="Default: %(default)s")
    clip.add_argument("--input", "-i", metavar="IMAGE", type=picture, help="Picture that the clip starts from")
    clip.add_argument("--last-frame", metavar="IMAGE", type=picture, help="Picture that the clip ends on")
    clip.add_argument("--reference", metavar="IMAGE", type=picture, action="append", default=[],
                      help="Picture of a person, thing or place to keep, can be repeated")
    clip.add_argument("--seconds", type=int, default=5, help="Default: %(default)s")
    clip.add_argument("--resolution", help="Default: 720p, for MiniMax H3 768P")
    clip.add_argument("--ratio", choices=CLIP_RATIOS, help="Default: the shape of the picture, without one 16:9")
    clip.add_argument("--sound", action="store_true", help="Let the model add sound (Seedance, Wan and HappyWan)")
    clip.add_argument("--output", "-o", type=ending(".mp4"), required=True, help="Where to save the clip")

    for paid in (still, clip):
        paid.add_argument("--prompt", "-p", required=True)
        paid.add_argument("--dry-run", action="store_true", help="Show the order and its price, send nothing")

    fetched = command("fetch", fetch, "Save a clip that was ordered earlier. Free")
    fetched.add_argument("task_id", metavar="TASK_ID")
    fetched.add_argument("--output", "-o", type=ending(".mp4"), required=True, help="Where to save the clip")
    for waiting in (clip, fetched):
        waiting.add_argument("--wait", metavar="MINUTES", type=float, default=30,
                             help="How long to wait for the clip, default: %(default)s. 0: don't wait")
    return parser


def parse(arguments: list[str] | None = None) -> argparse.Namespace:
    """Read the command line, fill in the defaults of the model and refuse what it can't do."""
    parser = build_parser()
    args = parser.parse_args(arguments)
    problem = None
    if args.command == "image":
        still = STILLS[args.model]
        args.size = (args.size or still.sizes[0]).upper()
        args.ratio = args.ratio or still.ratios[0]
        problem = still_problem(args)
        args.quality = args.quality or "medium"
    elif args.command == "video":
        sizes = {size.lower(): size for size in CLIPS[args.model].resolutions}
        wanted = args.resolution or CLIPS[args.model].resolutions[0]
        args.resolution = sizes.get(wanted.lower(), wanted)
        problem = clip_problem(args)
    if problem:
        parser.error(problem)
    return args


def main() -> int:
    ensure_utf8_output()
    load_dotenv()
    args = parse()
    try:
        result = {"success": True, **args.run(args)}
    except Stop as stop:
        log(str(stop), "error")
        result = {"success": False, "error_type": stop.kind, "error": str(stop), "task_id": stop.task_id}
    if args.json_out:
        print(json.dumps(result, ensure_ascii=False))
    if result["success"]:
        return 0
    # 3: it is ordered, or may be, so a second order would be paid too.
    return 3 if result["error_type"] in ("unconfirmed", "running", "not_saved") else 1


if __name__ == "__main__":
    sys.exit(main())
