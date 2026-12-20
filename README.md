# ClipForge

ClipForge creates narrated earnings videos and vertical Shorts for the Beat or Miss channel.
It researches an earnings release and call, writes a script, generates visuals, and renders a local video.
You can review the result before an optional YouTube upload.

## Quick start

Install Python 3.10 or later, FFmpeg, and the [Codex CLI](https://developers.openai.com/codex/cli/).
Then create a virtual environment and install the dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
codex login
codex login status
```

Edit `.env` with your preferred providers and optional API keys.
Never commit `.env`, OAuth credentials, or tokens.
See [SETUP.md](SETUP.md) for Linux and macOS setup, authentication, and troubleshooting.

Generate a local Short from a released earnings report.

```powershell
python pipeline.py --shorts --topic "ORCL Q2 FY2027" --no-review --device auto
```

`--no-review` stops after rendering. It does not upload the video.
Without that option, the pipeline opens a review dashboard before an optional upload.
Use `--auto-upload youtube` to upload a Short after rendering. Unattended uploads default to public.
Set `YOUTUBE_UPLOAD_PROVIDER=buffer` to publish through a connected Buffer YouTube channel.
Run `python pipeline.py --shorts --topic "ORCL Q2 FY2027" --auto-upload youtube --upload-privacy private --device auto` for a private test upload.
Studio starts with `python gui.py` at `http://localhost:7070` and offers the same per-run upload choice.
See [YouTube authorization and upload options](SETUP.md#youtube-authorization) for setup and existing MP4 uploads.

## Providers and models

ClipForge has an OpenAI adapter and a Google adapter.
The default OpenAI configuration uses the signed-in Codex CLI for research and scripts.
An empty text model uses the Codex configuration default.
Set `LLM_MODEL` to an available Codex model ID, or use `--model` for one run.

| Setting | Values and behavior |
|---|---|
| `LLM_PROVIDER` | `openai` or `google` |
| `LLM_CONNECTION` | `codex_cli` for OpenAI, `agy` or `gemini_api` for Google |
| `LLM_MODEL` | Text model ID, or empty for the provider default |
| `RESEARCH_PROVIDER`, `SCRIPT_PROVIDER`, `IMAGE_PROVIDER` | `inherit`, `openai`, or `google` |
| `RESEARCH_MODEL`, `SCRIPT_MODEL`, `IMAGE_MODEL` | Stage model ID, or empty to inherit a suitable default |
| `GOOGLE_CONNECTION` | `agy` or `gemini_api` for a Google stage override |
| `OPENAI_IMAGE_MODEL` | OpenAI Image API model. Default `gpt-image-2.6-sunburst` |
| `SHORTS_MIN_SECONDS`, `SHORTS_MAX_SECONDS` | Narration duration bounds. Defaults `60` and `120` |

The `.env.example` file documents the full set of environment options.
An explicit CLI option overrides the matching environment or saved setting for that run.
The GUI saves provider settings in the ignored `.env` file.

### OpenAI images

With `OPENAI_API_KEY` configured, the OpenAI adapter requests the selected Image API model.
API usage may consume separate credits or incur charges.
If the key is missing or the API returns HTTP 401 or 403, ClipForge tries the signed-in Codex CLI image tool.
The Codex image tool selects its own image model. It does not guarantee the configured Image API model.
Other API errors stop generation and report an error.

### Google

Select `LLM_PROVIDER=google` and either `LLM_CONNECTION=agy` or `LLM_CONNECTION=gemini_api`.
Sign in to Antigravity for `agy`, or set `GEMINI_API_KEY` for `gemini_api`.
Use `GOOGLE_CONNECTION` when Google is selected only for a stage override.
The API adapter uses `GEMINI_MODEL` from `config.py` when no model override is set.

```powershell
# Use Google for the whole run.
python pipeline.py --shorts --topic "ORCL Q2 FY2027" --provider google --connection gemini_api --no-review

# Use Codex for research and scripts, and Google for images.
python pipeline.py --shorts --topic "ORCL Q2 FY2027" --provider openai --connection codex_cli --image-provider google --no-review
```

Check `python pipeline.py --help` for all stage and model overrides.
Available model IDs depend on the selected account and provider.

## Pipeline and output

1. Research the topic and gather earnings release and call context.
2. Generate a structured narration script and company-specific visual prompts.
3. Generate or load section images and render the financial cards.
4. Generate narration and captions with Edge TTS.
5. Render the video with MoviePy and FFmpeg.
6. Review and optionally upload, unless `--no-review` is set.

For recognized earnings topics, the researcher requires a matching SEC release and call evidence.
These checks do not verify every generated claim. Review figures and sources before publishing.
Shorts target 60 to 120 seconds. The pipeline measures narration and tries one rewrite if needed.
Fresh Shorts scripts add rotating intro and outro templates from `config.py` (`SHORTS_INTRO_TEMPLATES`, `SHORTS_INTRO_FALLBACK`, and `SHORTS_OUTRO_TEMPLATES`) while keeping the 3-card layout.
Do not pass `--skip-ai` or `--resume` when regenerating a Short to pick up updated intro and outro templates.

For `ORCL Q2 FY2027`, the run tag is `orcl-q2-fy2027`.
The main artifacts are in `output/orcl-q2-fy2027/` and `assets/orcl-q2-fy2027/`.
They include `research.json`, `script.json`, `narration.mp3`, `narration.srt`, `generation.json`, three cards, and `final_short.mp4`.
These generated directories are ignored by Git.

## Resume and rerender

```powershell
# Reuse existing artifacts where available.
python pipeline.py --shorts --topic "ORCL Q2 FY2027" --resume --no-review

# Reuse a saved script, narration, and section images.
python rerender.py --run orcl-q2-fy2027 --images-dir assets/orcl-q2-fy2027 --device auto

# Regenerate the cards and backgrounds before rerendering.
python rerender.py --run orcl-q2-fy2027 --regen-cards --device auto
```

Rerender writes to the selected run's output directory and can replace its existing video.
Use a separate run directory to keep a comparison copy.
`--images-dir` accepts section IDs or numbered images such as `1.png`, `2.png`, and `3.png`.
Use `--image-provider` and `--image-model` with `--regen-cards` to override the image stage.
The pipeline also supports `--from-step`, `--skip-ai`, `--regen-cards`, and `--device auto|gpu|cpu`.

## Visual design

The researcher creates three company-specific cinematic prompts and a proposed accent color.
The card renderer applies the accent to headings and visual details, and preserves green and red financial indicators.
It applies a dark overlay to keep text readable over the generated scenes.
Review generated images for accuracy. They are illustrative and do not document actual facilities or people.
Saved prompts are in `research.json` under `visual_theme`.

## Verification

```powershell
python -m unittest discover -s tests -v
python -m compileall -q agents video pipeline.py gui.py rerender.py
python pipeline.py --help
python rerender.py --help
git diff --check
```

The tests mock external provider calls. A live run requires working credentials and network access.
Keep `moviepy==1.0.3` and `numpy<2` as specified in `requirements.txt`.

## Project layout

| Path | Purpose |
|---|---|
| `pipeline.py`, `gui.py`, `rerender.py` | Pipeline, GUI, and rerender entry points |
| `agents/generation.py`, `agents/providers/` | Provider selection and adapters |
| `agents/researcher.py`, `agents/earnings_data.py` | Earnings research and source gathering |
| `agents/scriptwriter.py` | Narration scripts |
| `video/cards.py`, `video/creator.py` | Financial cards and video rendering |
| `video/narrator.py`, `video/stock.py` | Narration, captions, and stock visuals |
| `review/`, `uploader/` | Review dashboard and optional YouTube upload |
| `tests/` | Automated tests |

See [SETUP.md](SETUP.md) for detailed installation, credential handling, and troubleshooting.
