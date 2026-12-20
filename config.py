import os
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


# ─────────────────────────────────────────────────────────────────────────────
#  YouTube AI Agent Studio — Configuration
#  Copy this file as-is. Fill in your API keys below (or use env vars).
#  All settings are documented. Change only what you need.
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────
#  API Keys  (all free-tier)
# ─────────────────────────────────────────
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "")
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "")  # optional

# ─────────────────────────────────────────
#  Your Channel Identity
#  The more specific you are, the better the AI's topic suggestions.
# ─────────────────────────────────────────
CHANNEL_DESCRIPTION = """
A finance channel that turns earnings season into plain-English insight.
Each video breaks down a company's quarterly earnings report and earnings call — revenue, EPS vs expectations,
margins, guidance, and the 2-3 takeaways that actually matter — as 60-120 second Shorts and deeper 6-8 minute analyses.
No hype, no stock picks, no price targets: just what the company reported and what it means, verified against the numbers.
Target audience: retail investors and curious professionals who want the signal from earnings without reading the 10-Q.
"""
CHANNEL_NAME = "Beat or Miss"   # shown on-screen and in upload metadata   # shown on-screen and in upload metadata

# ─────────────────────────────────────────
#  Voice (Edge TTS — free, no API key)
#  Voices confirmed to emit word-level timing (needed for caption sync):
#    en-GB-RyanNeural     — British, deep, cinematic
#    en-US-AndrewNeural   — US, warm, authoritative  ← default
#    en-US-BrianNeural    — US, calm, documentary
#    en-US-GuyNeural      — US, clear, neutral
# ─────────────────────────────────────────
VOICE_ID    = "en-US-AndrewNeural"
VOICE_RATE  = "-5%"     # slow down slightly for narration feel
VOICE_PITCH = "-3Hz"    # slightly deeper = more cinematic

# ─────────────────────────────────────────
#  AI Model
#  Starting model for the fallback chain — the system auto-switches
#  through all models below if quota or errors are hit.
#  Change this in the GUI under Settings → AI Model, or here directly.
#  Options (free tier):
#    gemini-2.5-flash        — highest quality   (500 req/day)
#    gemma-4-31b-it          — Gemma 4 31B       (500 req/day)
#    gemini-2.0-flash        — recommended       (1500 req/day)  ← default
#    gemini-2.0-flash-lite   — fastest           (1500 req/day)
#    gemini-1.5-flash-001    — reliable fallback (1500 req/day)
# ─────────────────────────────────────────
GEMINI_MODEL = "gemini-3.8-flash"

# LLM Backend: "agy" (Antigravity CLI in terminal, no API key required) or "gemini_api"
LLM_BACKEND = os.getenv("LLM_BACKEND", "agy")
AGY_MODEL   = os.getenv("AGY_MODEL", "gemini-3.8-flash-high")

# Providers: openai, google. Explicit legacy LLM_BACKEND selects Google.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "google" if os.getenv("LLM_BACKEND") else "openai")
# Connections: codex_cli for OpenAI, agy or gemini_api for Google.
LLM_CONNECTION = os.getenv("LLM_CONNECTION", "codex_cli" if LLM_PROVIDER == "openai" else LLM_BACKEND)
# Empty model means the provider default. Stage providers accept inherit, openai, google.
LLM_MODEL = os.getenv("LLM_MODEL", "")
RESEARCH_PROVIDER = os.getenv("RESEARCH_PROVIDER", "inherit")
RESEARCH_MODEL = os.getenv("RESEARCH_MODEL", "")
SCRIPT_PROVIDER = os.getenv("SCRIPT_PROVIDER", "inherit")
SCRIPT_MODEL = os.getenv("SCRIPT_MODEL", "")
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", "inherit")
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "")
GOOGLE_CONNECTION = os.getenv("GOOGLE_CONNECTION", "agy")  # agy, gemini_api
# Supported defaults: gpt-image-2.6-sunburst, gpt-image-2.6-flare.
OPENAI_IMAGE_MODEL = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2.6-sunburst")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
SHORTS_MIN_SECONDS = int(os.getenv("SHORTS_MIN_SECONDS", "60"))
SHORTS_MAX_SECONDS = int(os.getenv("SHORTS_MAX_SECONDS", "120"))
SHORTS_INTRO_TEMPLATES = (
    "Welcome in to today's earnings summary! Let's see if {company} beat or missed, and how the market reacted to the call.",
    "Welcome in to today's earnings summary. Did {company} beat or miss, and how did the market take the call?",
    "Welcome to today's earnings summary! Did {company} beat expectations, miss the mark, and how did the market react?",
)
SHORTS_INTRO_FALLBACK = (
    "Welcome in to today's earnings summary! Let's see what moved the numbers and how the market reacted."
)
SHORTS_OUTRO_TEMPLATES = (
    "That's the print. Beat or miss in your book? Tell us below and subscribe to {channel_name}.",
    "So, beat or miss in your book? Drop your take below, and follow {channel_name} for the next call.",
    "Where do you land on this one, beat or miss? Comment below, and subscribe to {channel_name}.",
)

# ─────────────────────────────────────────
#  Video Dimensions
# ─────────────────────────────────────────
VIDEO_WIDTH  = 1920
VIDEO_HEIGHT = 1080
VIDEO_FPS    = 24

# YouTube Shorts dimensions (9:16 vertical)
SHORTS_WIDTH  = 1080
SHORTS_HEIGHT = 1920
SHORTS_FPS    = 30

# ─── Visual Style ───────────────────────
# Ken Burns effect: how much to zoom/pan each image
KB_ZOOM_START = 1.00    # starting scale (1.0 = no zoom)
KB_ZOOM_END   = 1.10    # ending scale   (1.1 = 10% zoom in)

# Image crossfade duration (seconds)
# 0.0 = instant cut  |  0.5 = snappy  |  0.7 = smooth  |  1.2 = dreamy
CROSSFADE_DURATION = 0.7

# Normal video B-roll cycling
BROLL_INTERVAL  = 10.0   # seconds each image stays on screen
BROLL_XFADE_DUR =  1.2   # crossfade duration (must be < BROLL_INTERVAL)

# Render quality preset (ffmpeg libx264 / nvenc)
# "ultrafast" = fastest/largest  |  "veryfast" = recommended  |  "medium" = best quality
RENDER_PRESET = "veryfast" # "ultrafast"

# Render device toggle: "auto" (GPU if available, else CPU) | "gpu" | "cpu"
RENDER_DEVICE = os.getenv("RENDER_DEVICE", "auto")

# Overlay opacity: lower = more image visible but text harder to read (0–1)
OVERLAY_OPACITY = 0.62

# Colour palette — customise to match your brand
COLORS = {
    "background": (10,  10,  20),
    "overlay":    (0,   0,   0),
    "primary":    (99,  102, 241),   # indigo
    "accent":     (167, 139, 250),   # purple
    "highlight":  (251, 191,  36),   # amber
    "white":      (255, 255, 255),
    "light":      (199, 210, 254),   # indigo-200
    "success":    (52,  211, 153),
    "red":        (239,  68,  68),
}

# Fonts — add your own .ttf paths for best results; system falls back gracefully
FONT_PATHS = {
    "bold":    [
        "C:/Windows/Fonts/Impact.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/System/Library/Fonts/Supplemental/Impact.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "regular": [
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "light":   [
        "C:/Windows/Fonts/segoeuil.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
}

# ─────────────────────────────────────────
#  Review Server
# ─────────────────────────────────────────
REVIEW_PORT = 5050

# ─────────────────────────────────────────
#  YouTube Upload
# ─────────────────────────────────────────
YOUTUBE_CHANNEL_ID    = os.getenv("YOUTUBE_CHANNEL_ID", "").strip()
YOUTUBE_UPLOAD_PROVIDER = os.getenv("YOUTUBE_UPLOAD_PROVIDER", "google").strip().lower()
BUFFER_API_KEY = os.getenv("BUFFER_API_KEY", "").strip()
BUFFER_CHANNEL_ID = os.getenv("BUFFER_CHANNEL_ID", "").strip()
YOUTUBE_CLIENT_SECRET = os.getenv("YOUTUBE_CLIENT_SECRET", "client_secret.json")
YOUTUBE_TOKEN_FILE    = os.getenv("YOUTUBE_TOKEN_FILE", "youtube_token.json")
VIDEO_CATEGORY_ID     = "27"       # 27 = Education
VIDEO_PRIVACY         = "public"   # "public" | "unlisted" | "private"

# ─────────────────────────────────────────
#  Background Music
#  Drop MP3/WAV files into the  music library/  folder.
#  Tracks are shuffled and looped automatically to match video length.
# ─────────────────────────────────────────
MUSIC_ENABLED     = True
MUSIC_VOLUME      = 0.12          # 0.0–1.0  (0.12 = subtle underscore)
MUSIC_LIBRARY_DIR = os.path.join(os.path.dirname(__file__), "music library")

# ─────────────────────────────────────────
#  Paths  (do not change unless you know what you're doing)
# ─────────────────────────────────────────
OUTPUT_DIR   = "output"
IMAGES_DIR   = "output/images"
