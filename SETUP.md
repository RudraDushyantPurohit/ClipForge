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
The default Shorts duration is 60 to 120 seconds.
Fresh Shorts scripts add rotating intro and outro templates from `config.py` while keeping the 3-card layout.

The run writes output to `output/orcl-q2-fy2027/` and images to `assets/orcl-q2-fy2027/`.
`--no-review` stops after rendering. Remove it to open the review dashboard and enable an optional upload.
Run `python gui.py` for the graphical interface at `http://localhost:7070`.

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
### YouTube authorization

ClipForge publishes through YouTube Data API v3. Use a separate OAuth client and token for interactive uploads and BOM.

1. Enable YouTube Data API v3 in Google Cloud and create a Desktop app OAuth client.
2. Save the downloaded client JSON as `client_secret.json` or set `YOUTUBE_CLIENT_SECRET` in `.env`.
3. Set `YOUTUBE_CHANNEL_ID` to the destination channel ID. Set `YOUTUBE_TOKEN_FILE` if you use a different token path.
4. Run `python -m uploader.youtube authorize` and select the matching YouTube channel in the browser.

The command verifies the channel and saves `youtube_token.json`. Run it once if you used the old `youtube_token.pickle` file.
Use a separate token path for each channel. Keep both credential files outside version control.
Google OAuth refresh tokens for external apps in Testing can expire after seven days. [Google OAuth documentation](https://developers.google.com/identity/protocols/oauth2#expiration)

### Upload a Short

The CLI opens an editable approval page by default. Add `--auto-upload youtube` to upload after rendering with no approval page.
Studio offers the same per-run choice when you select YouTube Shorts. Unattended uploads default to public.

```powershell
python pipeline.py --shorts --topic "ORCL Q2 FY2027" --auto-upload youtube --upload-privacy private
python pipeline.py --shorts --upload-existing output/orcl-q2-fy2027/final_short.mp4 --auto-upload youtube
```

For an existing MP4, keep its `script.json` and `research.json` beside it.
Use `--upload-metadata` with a JSON object to override the generated `title`, `description`, or `tags` for a CLI run.
Use `--upload-thumbnail` to supply a cover. Use `--synthetic-media` when the video requires disclosure of realistic altered or synthetic content.

ClipForge uses market coverage published within 48 hours. When no fresh coverage is available, it uses the clip research.
If coverage expires during approval, refresh the YouTube details and review them before uploading.
For scheduling, Studio uploads a private video and asks YouTube to publish it at the chosen time.

`output/uploads.sqlite3` stores upload receipts. Repeating the same video and channel returns the saved result.
The receipt also records the requested AI use setting and the value YouTube echoed when it accepted the video.
A missing or different echo calls for a check of **Attributes → AI use** in YouTube Studio for the existing video.
[YouTube's video lookup](https://developers.google.com/youtube/data/reference/rest/v3/videos#status.containsSyntheticMedia) omits this setting. Older receipts may have no disclosure record.
If an upload result is uncertain, check the target channel in YouTube Studio. Keep the receipt if the video exists.

Keep uncertain or in-progress receipts locked until you identify the existing video. A missing result from a search does not establish that an upload failed.

### BOM cutover on Atlas

- Keep the automated agent token outside the repository. Set `BOM_YOUTUBE_TOKEN_FILE` if it differs from `~/.config/clipforge/bom-token.json`. BOM verifies the Beat Or Miss channel ID independently of interactive settings.
- Set `BOM_YOUTUBE_DAILY_UPLOAD_LIMIT` to the project's upload allowance. The default is 100. Local receipts provide a partial count. Other hosts and channel-level limits can affect capacity.
- Pause publication on all surfaces and wait for active workers to finish. Keep calendar refreshes enabled.
- From the checkout, run `python -m bom.migrate --archive ~/.local/state/clipforge/archives/youtube-cutover`. This saves both databases and the wake list outside the checkout. Migration verifies ownership of historical Beat Or Miss videos.
- Repeat the migration to verify that it has no further work. Check `python -m bom status` and run `python -m bom preflight` before resuming publication.
- Use `python -m bom verify REPORT_ID` after an accepted upload. If an interrupted upload has no ID, match the report to its video in YouTube Studio first. Then run `python -m bom reconcile REPORT_ID VIDEO_ID` to record the receipt and verify it.

Python projects can import `YouTubeUploader` from `uploader.youtube` and `UploadRequest` from `uploader.router`.
Pass your own channel ID, OAuth client path, token path, category, and prepared metadata to use the adapter directly.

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
