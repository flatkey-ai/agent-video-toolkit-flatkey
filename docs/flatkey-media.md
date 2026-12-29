# Images and Clips through Flatkey

`tools/flatkey_media.py` makes images and video clips with hosted models. They run on [Flatkey](https://flatkey.ai/?utm_source=avtoolkit&utm_medium=plugin&utm_campaign=own_avtoolkit), an AI infrastructure platform with one API key for image, video and text models.

**Disclosure:** Flatkey is a hosted third-party service, paid per use. This add-on is made by Flatkey.

| | `flatkey_media.py` | The toolkit's own `flux2.py`, `ltx2.py` and others |
|---|---|---|
| Models | Nano Banana 3, GPT Image 2.6, Seedream 5.0, Seedance, Kling 4.0, Wan 3.0, HappyWan, MiniMax H3 | Open models such as FLUX.2 and LTX-2 |
| Run on | Flatkey, no GPU account needed | Your own Modal or RunPod account |
| Set-up | One API key and credit | Deploy each model once |
| You pay | per image (GPT Image and Nano Banana 3 by tokens) and per second of a clip | for GPU time |

## Set-up

1. [Create an account](https://console.flatkey.ai/sign-up?redirect=/keys&utm_source=avtoolkit&utm_medium=plugin&utm_campaign=own_avtoolkit).
2. Add credit in the [wallet](https://console.flatkey.ai/wallet). A new account has none, and orders are refused without it.
3. Create a key under [API keys](https://console.flatkey.ai/keys). To cap what an agent can spend, open the three dots next to the key, choose **Edit** and set a limit.
4. Put the key in the toolkit's `.env`:

   ```bash
   FLATKEY_API_KEY=your_flatkey_api_key_here
   ```
5. Check it. This costs nothing and prints your balance:

   ```bash
   uv run tools/flatkey_media.py credits
   ```

## Examples

```bash
# The models with their live prices, no key needed
uv run tools/flatkey_media.py models

# A background for a title scene, sharp enough for a 1080p frame
uv run tools/flatkey_media.py image --size 2K --prompt "Empty studio, soft morning light" --output bg.png

# Your product in a new place
uv run tools/flatkey_media.py image --prompt "This mug on an oak desk, window light" --reference mug.png --output desk.png

# A title card with GPT Image
uv run tools/flatkey_media.py image --model gpt-image-2.6-flare --quality high --prompt "Poster with the word HELLO in cut paper" --output hello.png

# What a clip would cost. Nothing is sent
uv run tools/flatkey_media.py video --input desk.png --prompt "Slow push in, steam rises" --seconds 8 --output desk.mp4 --dry-run

# A clip that starts from an image
uv run tools/flatkey_media.py video --input desk.png --prompt "Slow push in, steam rises" --seconds 8 --output desk.mp4

# A clip from one image to another
uv run tools/flatkey_media.py video --model kling-4.0 --input day.png --last-frame night.png --prompt "Day turns to night, still camera" --output night.mp4

# A vertical clip with sound
uv run tools/flatkey_media.py video --model wan3.0-video --ratio 9:16 --sound --prompt "Rain on a tin roof, close up" --output rain.mp4

# Several clips at once: order them, then save them
uv run tools/flatkey_media.py video --prompt "Drone shot over a coast" --output coast.mp4 --wait 0 --json-out
uv run tools/flatkey_media.py fetch TASK_ID --output coast.mp4
```

In Claude Code, `/flatkey-media my-project` does this for a whole project: it finds the scenes that still need an image or a clip, shows the prices, and orders after your yes.

All models with their sizes and lengths, and all options, are in [the skill](../.claude/skills/flatkey-media/SKILL.md#models). Each command also has `--help`.

## Results

With `--json-out` the last line on stdout is the result. The log goes to stderr.

```json
{"success": true, "output": "desk.png", "model": "gemini-nano-banana-3", "pixels": "1376x768", "cost_usd": 0.0312}
{"success": true, "output": "desk.mp4", "model": "seedance-2.0-mini", "task_id": "task_abc", "cost_usd": 0.5443}
{"success": false, "error_type": "credit", "error": "Not enough credit, or the limit of this key is used up. ...", "task_id": ""}
```

`cost_usd` comes from the public price list. Nano Banana 3 and GPT Image are billed by tokens: a dry run gives an estimate for them, and the result of an order is worked out from the tokens in its answer. What counts is your balance and the usage logs in the console.

| Exit code | Meaning |
|-----------|---------|
| 0 | Done |
| 1 | There is no image or clip. You can order again |
| 2 | An option is wrong. Nothing was sent |
| 3 | The order went through, or may have. Don't order it again |

## How It Behaves

- **An order is sent once.** Only a busy model (status 429) is asked again, twice. If the answer to an order gets lost, the script stops with exit code 3 and tells you where to look.
- **A clip that fails is refunded.**
- **Files are complete or not there.** A failed download never replaces an older take. Flatkey keeps finished files for 30 days under [Media Collections](https://console.flatkey.ai/usage-logs/task).
- **Your key goes to `router.flatkey.ai` only**, and it never appears in the log.
- **Your pictures:** for an image they travel with the order. For a clip they are uploaded first, free, and get an address that works for 12 hours. Flatkey passes orders on to the provider that runs the model. See section 9 of the [privacy policy](https://flatkey.ai/privacy) for how long data is kept.
- **Each order gets a receipt** in the toolkit's `logs/media-spend.log`, like the orders of its other paid tools.

## Troubleshooting

| `error_type` | What happened | What helps |
|--------------|---------------|------------|
| `no_key` | `FLATKEY_API_KEY` is not set | Put the key in `.env`, in the folder where you run the command |
| `auth` | Flatkey doesn't accept the key | Copy it again from [API keys](https://console.flatkey.ai/keys) |
| `credit` | The balance or the limit of the key is used up | Top up in the [wallet](https://console.flatkey.ai/wallet), or raise the limit of the key |
| `busy` | The model has too many orders right now | Wait a minute and order again, or take another model |
| `network` | No connection | Check the connection. Nothing was ordered |
| `refused` | The order was turned down. The message says why | Often the prompt or a picture: change it |
| `no_image` | The model answered with words instead of an image | Change the prompt. The message shows its words |
| `failed` | The clip could not be made | It is refunded. Change the prompt or the picture and order again |
| `running` | The clip was not ready within `--wait` | `fetch` it later with the task ID |
| `unconfirmed` | The answer to the order got lost | Look at [Media Collections](https://console.flatkey.ai/usage-logs/task) before you order again |
| `not_saved` | It is finished, but the file could not be saved here | `fetch` a clip again. An image is under [Media Collections](https://console.flatkey.ai/usage-logs/task) |

Seedance refuses pictures that show the face of a real person. Take another model, or a picture without the face.

Questions or a bug: [open an issue](https://github.com/flatkey-ai/agent-video-toolkit-flatkey/issues) or write to us through [flatkey.ai/contact](https://flatkey.ai/contact).
