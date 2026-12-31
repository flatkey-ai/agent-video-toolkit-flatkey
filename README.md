# Flatkey images and clips for the Agent Video Toolkit

Make the images and clips of an [Agent Video Toolkit](https://github.com/digitalsamba/agent-video-toolkit) project with hosted models: Nano Banana 3, GPT Image 2.6 and Seedream 5.0 for images, Seedance, Kling 4.0, Wan 3.0, HappyWan and MiniMax H3 for clips. They run on [Flatkey](https://flatkey.ai/?utm_source=avtoolkit&utm_medium=plugin&utm_campaign=own_avtoolkit), an AI infrastructure platform with one API key for image, video and text models. You pay per use and need no GPU account.

The add-on is one skill and one script. In Claude Code, `/flatkey-media` finds the scenes that still need an image or a clip, shows what each one costs, and orders after your yes. The script `tools/flatkey_media.py` also works on its own.

## Install

You need Agent Video Toolkit v0.31.0 or newer. From the root of your toolkit checkout:

```bash
git clone https://github.com/flatkey-ai/agent-video-toolkit-flatkey.git /tmp/flatkey-addon
cp /tmp/flatkey-addon/tools/flatkey_media.py tools/
cp /tmp/flatkey-addon/docs/flatkey-media.md docs/
cp -r /tmp/flatkey-addon/.claude/skills/flatkey-media .claude/skills/
cat /tmp/flatkey-addon/.env.example >> .env   # then put your key in
```

The files are new, so nothing in the toolkit is overwritten. `requests`, `python-dotenv` and Pillow are already toolkit dependencies.

Restart Claude Code so that it finds the skill. For Codex or Kiro CLI, run the toolkit's set-up once more, it copies the skill to them:

```bash
uv run scripts/setup_agent.py --agent codex --force   # or: --agent kiro --force
```

Any other agent can read `.claude/skills/flatkey-media/SKILL.md` when you ask it to.

## Set-up

1. [Create a Flatkey account](https://console.flatkey.ai/sign-up?redirect=/keys&utm_source=avtoolkit&utm_medium=plugin&utm_campaign=own_avtoolkit) and add credit in the [wallet](https://console.flatkey.ai/wallet). A new account has none.
2. Create an API key and put it in `.env` as `FLATKEY_API_KEY`.
3. Check it. This costs nothing:

   ```bash
   uv run tools/flatkey_media.py credits
   ```

## Use

In Claude Code:

```
/flatkey-media my-project
```

Or call the script:

```bash
# Models with their live prices
uv run tools/flatkey_media.py models

# An image, then a clip that starts from it
uv run tools/flatkey_media.py image --prompt "This mug on an oak desk, window light" --reference mug.png --output desk.png
uv run tools/flatkey_media.py video --input desk.png --prompt "Slow push in, steam rises" --output desk.mp4
```

Add `--dry-run` to see an order and its price without sending it. More examples, results and troubleshooting: [docs/flatkey-media.md](docs/flatkey-media.md). Models and options: [the skill](.claude/skills/flatkey-media/SKILL.md#models).

## Safe by default

- **Price first.** The skill shows the total and waits for your yes. You can also give the key a limit of its own in the console.
- **Never orders twice.** An order is sent once. If its answer gets lost, the script says where to look instead of ordering again, and `fetch` saves a clip that was ordered earlier.
- **Your key goes to `router.flatkey.ai` only** and never appears in the log.
- **Receipts.** Every order is noted in the toolkit's `logs/media-spend.log`.

## Tests

```bash
python -m unittest discover tests
```

They run the script against a stand-in for the API, without a key and without cost.

On December 31, 2026, the script also ran with the live models. It made images with GPT Image 2.6, Nano Banana 3 and Seedream 5.0, the last two with a picture as reference, and a five-second clip with Seedance 2.0 Mini from the first frame. The four orders cost $0.25. The other models and the skill inside Claude Code have not been tried live yet.

## Links

- [Models and prices](https://flatkey.ai/models?utm_source=avtoolkit&utm_medium=plugin&utm_campaign=own_avtoolkit)
- [API docs](https://docs.flatkey.ai)
- [Privacy](https://flatkey.ai/privacy)
- [Agent Video Toolkit](https://github.com/digitalsamba/agent-video-toolkit)

Flatkey is a hosted third-party service and makes this add-on. The add-on is not part of the Agent Video Toolkit. MIT licensed.
