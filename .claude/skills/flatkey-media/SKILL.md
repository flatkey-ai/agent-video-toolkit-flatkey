---
name: flatkey-media
description: Images and video clips from hosted models through Flatkey, with one API key and no cloud GPU. Nano Banana 3, GPT Image 2.6 and Seedream 5.0 for images, Seedance, Kling 4.0, Wan 3.0, HappyWan and MiniMax H3 for clips. Paid per use. Use when the user asks for Flatkey or for one of these models, or wants the images or clips of a video project from hosted models. Triggers include Flatkey, Nano Banana, GPT Image, Seedream, Seedance, Kling, Wan, HappyWan, MiniMax, hosted image model, hosted video model.
---

# Images and Clips through Flatkey

[Flatkey](https://flatkey.ai) is an AI infrastructure platform with one API key for image, video and text models. `tools/flatkey_media.py` orders images and clips there and saves them in the project.

Every image and every clip costs money. Requires `FLATKEY_API_KEY` in `.env`. If it is missing, point the user at `docs/flatkey-media.md` and stop.

## Quick Reference

```bash
# Free: check the key, list the models with their live prices
uv run tools/flatkey_media.py credits
uv run tools/flatkey_media.py models

# The price of an order, without sending it (add --dry-run to any image or video command)
uv run tools/flatkey_media.py image --prompt "Empty studio, soft morning light" --output studio.png --dry-run --json-out

# Image
uv run tools/flatkey_media.py image --prompt "Empty studio, soft morning light" --output projects/NAME/public/images/studio.png

# Image that shows a given product, person or place
uv run tools/flatkey_media.py image --prompt "This mug on an oak desk" --reference mug.png --output projects/NAME/public/images/desk.png

# Clip that starts from an image
uv run tools/flatkey_media.py video --input projects/NAME/public/images/desk.png --prompt "Slow push in, steam rises" --output projects/NAME/public/demos/desk.mp4

# Clip from text only
uv run tools/flatkey_media.py video --prompt "Drone shot over a coast at sunrise" --seconds 6 --output projects/NAME/public/demos/coast.mp4

# Save a clip that was ordered earlier (free)
uv run tools/flatkey_media.py fetch TASK_ID --output projects/NAME/public/demos/coast.mp4
```

## Rules for Paid Orders

1. **Price first.** Show the price of each image and clip and the total, retries included. Order only after the user's yes, and ask again before going over that total.
2. **Name the files that leave this computer.** Pictures given with `--input`, `--last-frame` or `--reference` are sent to Flatkey and to the provider that runs the model.
3. **Never repeat an order after exit code 3.** It went through, or may have, and a second one is paid too. Use `fetch TASK_ID`, or ask the user to look at https://console.flatkey.ai/usage-logs/task .
4. **Images before clips.** Make the image that a clip starts from, show it, and turn it into a clip once the user likes it. With the default models a 5-second clip costs about ten times as much as an image.

## The Images and Clips of a Project

1. Run `credits`. It shows whether the key works and how much is left.
2. Read `projects/NAME/project.json` and take the scenes with `status: "asset-needed"`. Screen recordings still come from `/record-demo`.
3. For each scene choose an image or a clip, a model, the shape of the video (`16:9`, or `9:16` for a short), and seconds that fit `durationSeconds`. Write the prompt. Get the price with `--dry-run --json-out` (`cost_usd`).
4. Show one table and wait for the user's changes and yes:

   | Scene | Image or clip | Model | Size, length | Prompt | Price |
   |-------|---------------|-------|--------------|--------|-------|

   Below it: the total, how many retries it includes, and the pictures that would be sent.
5. Order the images. Look at each file before you show it. A new try counts as a retry.
6. Order the clips from the images that the user likes, with `--input`.
7. Save images in `public/images/` and clips in `public/demos/`. In `project.json` set the scene's `visual.asset` to the path from `public/`, such as `demos/desk.mp4`, and its `status` to `"asset-present"`. Leave all other fields as they are.
8. Report the files, the sum of `cost_usd`, and what is still missing.

Nano Banana 3 and GPT Image are billed by tokens. Their price before the order is an estimate ("about"), and with GPT Image the reference pictures add to it. The result of the order names the real cost.

## Clips Take Minutes

A 5-second clip usually takes two to four minutes. Run the command in the background or give the shell a timeout of 10 minutes. The log prints the task ID right after the order, so a stopped command loses nothing: `fetch TASK_ID` saves the clip.

For several clips, order each one with `--wait 0`, note its `task_id` from `--json-out`, then `fetch` them one after the other.

## Models

| Model | Makes | Sizes, default first | Seconds | `--reference` | Good to know |
|-------|-------|----------------------|---------|---------------|--------------|
| `gemini-nano-banana-3` (default) | images | 1K, 2K | | up to 10 | Nano Banana 3. Take 2K for an image that fills a 1080p frame |
| `gpt-image-2.6-flare`, `gpt-image-2.6-sunburst` | images | 1K | | up to 10 | GPT Image 2.6. Only 3:2, 2:3 and 1:1. Flare is the faster one |
| `seedream-5-0` | images | 2K, 3K, 4K | | up to 10 | |
| `seedream-5-0-pro` | images | 1.5K, 1K, 2K | | up to 10 | 1.5K in 16:9 is 1920x1080. 2K costs twice as much |
| `seedream-5-0-flash` | images | 2K | | up to 10 | |
| `seedance-2.0-mini` (default), `seedance-2.0-fast` | clips | 720p, 480p | 4 to 15 | up to 9 | |
| `seedance-2.0` | clips | 720p, 480p, 1080p, 4k | 4 to 15 | up to 9 | |
| `seedance-2.5` | clips | 720p, 480p, 1080p | 4 to 30 | up to 9 | Keeps the shape of `--input` |
| `kling-4.0` | clips | 720p, 1080p | 3 to 30 | none | Keeps the shape of `--input`, no `--ratio` |
| `kling-4.0-flash` | clips | 720p | 3 to 30 | none | Same as Kling 4.0, for less |
| `wan3.0-video`, `wan3.0-video-prime` | clips | 720p, 480p, 1080p | 2 to 30 | up to 10 | |
| `happywan`, `happywan-prime` | clips | 720p, 480p, 1080p | 2 to 45 | up to 10 | |
| `MiniMax-H3` | clips | 768P, 2K | 4 to 15 | up to 9 | |

Every clip model takes a start image (`--input`) and an end image (`--last-frame`).

## Parameters

| Parameter | For | Default | Description |
|-----------|-----|---------|-------------|
| `--prompt` | both | (required) | What to show. For a clip also how things and the camera move |
| `--output` | both | (required) | `.png`, `.jpg` or `.webp` for an image, `.mp4` for a clip |
| `--model` | both | see above | One of the models above |
| `--reference` | both | - | Picture of a person, thing or place to keep. Can be repeated. Not together with `--input` |
| `--ratio` | both | 16:9 | Shape: 16:9, 9:16, 1:1, 4:3, 3:4. Clips and Nano Banana 3 also 21:9, images also 3:2 and 2:3. GPT Image takes 3:2 (its default), 2:3 and 1:1. A clip with `--input` keeps the shape of that picture |
| `--size` | images | see above | Size of the image |
| `--quality` | images | medium | GPT Image only: low, medium or high |
| `--input` | clips | - | Picture that the clip starts from |
| `--last-frame` | clips | - | Picture that the clip ends on, needs `--input` |
| `--seconds` | clips | 5 | Length |
| `--resolution` | clips | see above | Size of the clip |
| `--sound` | clips | off | Let the model add sound: Seedance, Wan and HappyWan |
| `--wait` | clips | 30 | Minutes to wait for the clip. 0: order it and go on |
| `--dry-run` | both | off | Show the order and its price, send nothing |
| `--json-out` | all | off | Print the result as one line of JSON |

## Hints

- **Sound is off by default**, because narration and music are added in the composition. Kling and MiniMax H3 have no switch for it. If one of their clips comes with sound, play it with `muted` on `<OffthreadVideo>`.
- **The same product or person in several scenes:** give the same `--reference` picture with every order.
- **Real faces:** Seedance refuses pictures that show the face of a real person. Take another model, or a picture without the face.
- **Titles and captions** belong in the composition. There they stay sharp and can be edited.
- **Prices and limits change.** `models` reads the prices live.
