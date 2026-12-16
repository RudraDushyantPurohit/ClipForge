# ClipForge setup

## Prerequisites

- Python 3.10 or later.
- FFmpeg and FFprobe on `PATH`.
- Network access for research, AI generation, and Edge TTS.
- A signed-in Codex CLI for the default OpenAI configuration.
- A Google account and OAuth client only if you want YouTube uploads.

## Install

Clone the project and create a virtual environment.

```powershell
git clone https://github.com/RudraDushyantPurohit/ClipForge.git
cd ClipForge
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
ffmpeg -version
ffprobe -version
```

On macOS or Linux, activate with `source .venv/bin/activate` and copy the example with `cp .env.example .env`.
Install the [Codex CLI](https://developers.openai.com/codex/cli/), then sign in.

```powershell
codex login
codex login status
```

An eligible ChatGPT account can provide Codex access. Available models and usage limits depend on the account.
Do not upgrade MoviePy or NumPy beyond the versions specified in `requirements.txt` without testing the renderer.

## Configure AI providers

Edit the local `.env` file. Comments in `.env.example` describe the supported values.
The default `LLM_PROVIDER=openai` and `LLM_CONNECTION=codex_cli` use Codex for text.
Leave `LLM_MODEL` empty to use the Codex default, or set an available Codex model ID.

For OpenAI Image API backgrounds, set `OPENAI_API_KEY` in `.env`.
The default image model is `gpt-image-2.6-sunburst`.
The API uses separate credits or billing. A ChatGPT login does not automatically supply an API key.
If the key is missing or returns HTTP 401 or 403, the adapter tries the Codex CLI image tool.
The image model used by Codex may differ from the configured API model.

For Google, set `LLM_PROVIDER=google` and select `LLM_CONNECTION=agy` or `LLM_CONNECTION=gemini_api`.
The Antigravity CLI needs a signed-in account. The Gemini API connection needs `GEMINI_API_KEY`.
Set `GOOGLE_CONNECTION` to choose the connection for Google stage overrides.

Use `RESEARCH_PROVIDER`, `SCRIPT_PROVIDER`, and `IMAGE_PROVIDER` to override individual stages.
Each accepts `inherit`, `openai`, or `google`.
Use the corresponding `RESEARCH_MODEL`, `SCRIPT_MODEL`, or `IMAGE_MODEL` for a model override.
CLI options take precedence for one run. The GUI saves provider settings in `.env`.

## Generate a Short

```powershell
python pipeline.py --shorts --topic "ORCL Q2 FY2027" --no-review --device auto
```

Use a ticker, quarter, and fiscal year with a released earnings report.
The earnings workflow requires a matching SEC release and call evidence.
Review the generated sources and figures before publication.
The default Shorts duration is 60 to 90 seconds.

The run writes output to `output/orcl-q2-fy2027/` and images to `assets/orcl-q2-fy2027/`.
`--no-review` stops after rendering. Remove it to open the review dashboard and enable an optional upload.
Run `python gui.py` for the graphical interface at `http://localhost:7842`.

## Reuse generated work

```powershell
# Resume from saved artifacts.
python pipeline.py --shorts --topic "ORCL Q2 FY2027" --resume --no-review

# Use saved research, narration, captions, and numbered section images.
python rerender.py --run orcl-q2-fy2027 --images-dir assets/orcl-q2-fy2027 --device auto

# Generate new backgrounds and cards before rendering.
python rerender.py --run orcl-q2-fy2027 --regen-cards --device auto
```

Rerender can replace the video in the selected run directory.
`--images-dir` maps images by section ID or position.
See `python pipeline.py --help` and `python rerender.py --help` for model, stage, and device options.

## Optional services

Pexels provides stock images for non-card workflows when `PEXELS_API_KEY` is configured.
To upload, enable the YouTube Data API in Google Cloud and create desktop OAuth credentials.
Save the downloaded file locally as `client_secret.json`.
The first authorization creates `youtube_token.pickle`.
Both files and `.env` are ignored by Git. Keep them private.

## Troubleshooting

| Problem | Check |
|---|---|
| Codex executable is missing | Install the Codex CLI and confirm `codex --version` works. |
| Codex sign-in or access fails | Run `codex login status` and check account access. |
| OpenAI image API returns 401 or 403 | Check the API key and access. ClipForge attempts Codex image generation. |
| Image API returns another error | Check the configured model, quota, network, and API account. |
| Earnings sources are missing | Confirm the fiscal period and verify release and call sources are available. |
| Narration is outside the duration range | Review the script and regenerate narration. The pipeline stops if its correction also fails. |
| FFmpeg or FFprobe is missing | Install both executables and add them to `PATH`. |
| A GPU render fails | Retry with `--device cpu`. |
| The review port is occupied | Change `REVIEW_PORT` in `config.py`. |

## Verify the installation

```powershell
python -m unittest discover -s tests -v
python -m compileall -q agents video pipeline.py gui.py rerender.py
python pipeline.py --help
python rerender.py --help
git diff --check
```

Automated tests mock provider calls. A live generation test requires working provider access.
