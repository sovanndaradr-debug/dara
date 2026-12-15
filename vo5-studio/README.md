# VO5 Studio Pro: script scene to song

Two parts (see `lyric-engine/PRODUCT.md`):

1. **ទំនុកច្រៀង (lyrics):** a script scene or story becomes Box 1 (style) and Box 2 (lyrics). This step is free. Both boxes can be edited, so you can paste lyrics you finished in Lyric Engine.
2. **តន្ត្រី (music):** Suno sings what is in Box 1 and Box 2, or makes a score. This step spends credits, so it only runs when you press its own button.

Other features are kept but hidden from users until these two parts are polished. To try the production budget, set `VO5_FEATURES=budget` on the server.

It needs `vo5_master_synchronicity_pipeline.py` (and optionally `vo5_billing_quota_engine.py`) next to it. Those modules are not in this repository.

```bash
pip install -r vo5-studio/requirements.txt
export SUNO_API_KEY=...                 # AceData Cloud token; server side only, never typed into the page
# Suno through AceData Cloud (default base URL https://api.acedata.cloud):
# POST /suno/audios to create, POST /suno/tasks {"action":"retrieve"} to poll.
# Models: chirp-v6, chirp-v6-wild, chirp-v6-mini.
python vo5-studio/live_suno.py          # serves on 127.0.0.1:7860
```

To serve other people, set `VO5_HOST=0.0.0.0` **and** `VO5_AUTH=user:password`. The app refuses a public address without a login, because every press of «ផលិតសំឡេង» spends credits.

Tests (fake Suno server, stand-in pipeline): `python -m unittest vo5-studio/test_live_suno.py`

## Script brain: Claude Opus 5.5 (`script_brain.py`)

`[M: SCRIPT]` / `[M: OMNI]`: one call turns a scene request into the screenplay scene, Box 1, Box 2 and
era-check notes, ready for the music part.

```python
from script_brain import write_scene
out = write_scene("ឪពុកនិងកូនជួបគ្នាលើភ្នំ ក្រោយសង្គ្រាម", era="KhmerRouge", tone="Dark")
# out["ok"], out["scene"], out["box1"], out["box2"], out["notes"], out["warnings"], out["error"]
```

- Goes through AceData Cloud with the official `anthropic` SDK (`base_url=https://api.acedata.cloud`, Bearer key).
  The key (`VO5_CLAUDE_API_KEY`, else `ACEDATACLOUD_API_KEY`, else `SUNO_API_KEY`) must be allowed to call
  Claude; a key limited to other APIs gets `403 api_not_allowed`. `VO5_CLAUDE_PROVIDER=anthropic` calls
  Anthropic directly with `ANTHROPIC_API_KEY` instead.
- This repository is public, so the full VO5 kernel and the era DNA files are not stored here: point
  `VO5_KERNEL_PATH` (system prompt) and `VO5_ERA_DNA_DIR` (`<era>.json`) at private copies on the server.
  Without them a short built-in prompt is used. The system prompt is cached for 1 hour.
- Thinking is always on for Claude Opus 5.5; depth is `VO5_CLAUDE_EFFORT` (default `high`; the model's own
  default is `medium`). Responses are streamed with `max_tokens` 64000.
- `VO5_CLAUDE_FALLBACKS=default` (the default) asks the API to re-run a declined request on a fallback model;
  not yet tried through AceData, so set it to `off` if AceData rejects it. A refusal is reported, a fallback
  answer carries a warning naming the model, and a Box 1 over 120 characters is flagged, not cut.

Tests: `python -m unittest vo5-studio/test_script_brain.py`

## Video and images: AceData Cloud or APIPass (`media_providers.py`)

Decision 2026-12-15: text (Claude) and music (Suno) stay on AceData Cloud. Video (Veo 3.1) and images
(Nano Banana 2.1) can go through either provider; the rest of the app calls the same three functions.

```python
from media_providers import MediaClient
client = MediaClient()                                   # provider from VO5_MEDIA_PROVIDER
job = client.create_video("...", aspect_ratio="16:9")    # {"ok", "task_id", "error"}
res = client.retrieve("video", job["task_id"])           # {"state": pending|succeeded|failed, "urls", "error"}
```

| Setting | AceData Cloud (default) | APIPass |
|---|---|---|
| `VO5_MEDIA_PROVIDER` | `acedata` | `apipass` |
| Key | `ACEDATACLOUD_API_KEY` (or `SUNO_API_KEY`) | `APIPASS_API_KEY` |
| Video model | `veo31-lite` | `google/veo-3-1-fast` |
| Image model | `nano-banana-2.1` | `google/nano-banana-2-1` |
| Video ratios | 16:9, 9:16 | 16:9, 9:16 |
| Image ratios | 1:1, 16:9, 9:16, 4:3, 3:4, 3:2, 2:3, 21:9, auto | 1:1, 16:9, match_input_image |

AceData now renders every legacy Veo ID (`veo31-fast`, `veo31`...) with Veo 3.1 Lite but bills the old price,
so `veo31-lite` is the default. APIPass's lowest prices are for `APIPASS_CHANNEL=starter`, which it calls less
stable; the default is `auto`. APIPass video is 720p with no length setting: its live schema for
`google/veo-3-1-fast` has no `resolution` or `duration` although its web docs list them. On 2026-12-15 every live
APIPass text-to-video task failed with `505 UNSUPPORTED_INPUT_80DB` (images worked); keep video on AceData until that is solved. Override models with `VO5_VIDEO_MODEL` / `VO5_IMAGE_MODEL`.
A create is billed and is never re-sent automatically. Tests: `python -m unittest vo5-studio/test_media_providers.py`

## vo5.app: slim UI layer (`vo5_app_slim.css`)

A CSS-only layer for the live vo5.app (Gradio 6.31) that makes it tidier without changing any behaviour:
one 32px button height, 8px corners, single-layer cards with 1px lines, a 260px banner, thin "start with" chips,
shorter song rows, and the content using the space the closed left sidebar used to reserve (332px).

Add it after the app's own CSS. Gradio 6 takes CSS in `launch()`:

```python
slim = open("vo5_app_slim.css", encoding="utf-8").read()
demo.launch(css=EXISTING_CSS + "\n" + slim)
```

It was checked by injecting it into https://vo5.app/ in a local browser at 1440px and 390px (no horizontal scroll).
