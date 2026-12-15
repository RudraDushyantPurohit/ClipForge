"""
Gemini / Gemma Client — shared across all agents.
Tries models in order starting from config.GEMINI_MODEL, then falls back
through the rest of the chain until one works.
Free-tier daily limits (approximate):
  gemini-2.5-flash      → 500 req/day
  gemini-2.0-flash      → 1,500 req/day
  gemini-2.0-flash-lite → 1,500 req/day
  gemma-4-31b-it        → 500 req/day
  gemini-1.5-flash-001  → 1,500 req/day
If ALL are exhausted, wait until midnight Pacific and try again.
"""
import os
import shutil
import subprocess
import time
import config

# Full list of supported models in preference order for the API fallback chain.
_ALL_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemma-4-31b-it",        # Gemma 4 31B dense — strong reasoning, free tier
    "gemma-3-27b-it",
]

_IMAGE_MODELS = [
    "gemini-3.1-flash-image-preview",
    "gemini-2.5-flash-image",
    "gemini-3-pro-image",
]


def _find_agy_executable() -> str:
    """Find agy executable in PATH or standard installation paths."""
    found = shutil.which("agy") or shutil.which("agy.exe")
    if found:
        return found
    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.exe"),
        os.path.expanduser(r"~/.gemini/antigravity-cli/bin/agy.exe"),
        r"C:\Users\siddh\AppData\Local\agy\bin\agy.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return "agy"


def _generate_via_agy(prompt: str, model: str | None = None, enable_tools: bool = False, timeout: int = 180) -> str:
    """Execute prompt non-interactively via Antigravity CLI (agy)."""
    import threading

    agy_cmd = _find_agy_executable()
    selected_model = model or getattr(config, "AGY_MODEL", "gemini-3.8-flash-high")

    cmd = [
        agy_cmd,
        "--input-format", "text",
        "--output-format", "text",
        "--disable-slash-commands",
    ]
    if enable_tools:
        cmd.append("--dangerously-skip-permissions")
    if selected_model:
        cmd.extend(["--model", selected_model])

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.stdin:
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
        except Exception:
            pass

    out_chunks: list[str] = []
    err_chunks: list[str] = []
    auth_blocked = threading.Event()

    def _reader(stream, sink):
        try:
            for line in iter(stream.readline, ""):
                sink.append(line)
                if "Authentication required" in line or "Please sign in" in line:
                    auth_blocked.set()
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    break
        except Exception:
            pass

    t_out = threading.Thread(target=_reader, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise RuntimeError(f"agy CLI timed out after {timeout}s")

    t_out.join(timeout=2)
    t_err.join(timeout=2)
    stdout = "".join(out_chunks)
    stderr = "".join(err_chunks)

    if auth_blocked.is_set():
        raise RuntimeError("agy CLI requires interactive authentication")

    if proc.returncode != 0:
        err_msg = stderr.strip() or stdout.strip()
        raise RuntimeError(f"agy CLI execution failed (code {proc.returncode}):\n{err_msg}")

    return stdout.strip()


def build_chain(starting_model: str | None = None) -> list:
    """
    Return MODEL_CHAIN rotated so `starting_model` is first.
    If starting_model is not in the list (typo / unknown), falls back to
    the default order so generation always has a working chain.
    """
    preferred = (starting_model or "").strip()
    if preferred and preferred in _ALL_MODELS:
        idx = _ALL_MODELS.index(preferred)
        return _ALL_MODELS[idx:] + _ALL_MODELS[:idx]
    return list(_ALL_MODELS)

_client = None
_agy_auth_failed = False


def _get_client():
    global _client
    if _client is None:
        from google import genai
        from google.genai import types
        _client = genai.Client(
            api_key=config.GEMINI_API_KEY,
            http_options=types.HttpOptions(timeout=60_000),
        )
    return _client


def _should_switch_model(err: Exception) -> bool:
    """Return True for any error code that means we should try the next model."""
    msg = str(err)
    return any(k in msg for k in [
        "429", "RESOURCE_EXHAUSTED", "quota", "rate limit",  # 429 – quota
        "503", "UNAVAILABLE", "overloaded", "high demand",   # 503 – overloaded
        "504", "DEADLINE_EXCEEDED", "502", "BAD_GATEWAY",    # 504/502 – gateway/deadline
        "500", "INTERNAL",                                   # 500 – transient
        "404", "NOT_FOUND", "not found",                     # 404 – model gone
        "timeout", "Timeout", "timed out",                   # network/SDK timeout
    ])


def _is_tool_unsupported_error(err: Exception) -> bool:
    """Return True if a model rejected google_search tool configuration."""
    msg = str(err).lower()
    return "400" in msg and ("tool" in msg or "search" in msg or "not supported" in msg or "invalid_argument" in msg)


def _generate_via_gemini_api(prompt: str, starting_model: str | None = None, use_search: bool = False) -> str:
    from google.genai import types
    client = _get_client()
    chain  = build_chain(starting_model or getattr(config, "GEMINI_MODEL", None))

    # Prefer Gemini models first when search grounding is requested (Gemma models don't support GoogleSearch)
    if use_search:
        gemini_models = [m for m in chain if not m.startswith("gemma-")]
        gemma_models  = [m for m in chain if m.startswith("gemma-")]
        chain = gemini_models + gemma_models

    for model in chain:
        allow_search = use_search and not model.startswith("gemma-")
        for attempt in range(2):
            try:
                mode_tag = " [Google Search]" if allow_search else ""
                print(f"   → Using {model}{mode_tag}…")
                cfg_kwargs = {"temperature": 0.3 if use_search else 0.9}
                if allow_search:
                    cfg_kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                return (response.text or "").strip()

            except Exception as e:
                err_s = str(e)
                if allow_search and (_is_tool_unsupported_error(e) or "429" in err_s or "RESOURCE_EXHAUSTED" in err_s):
                    # Some free-tier keys have 0 quota for Search grounding tool on certain models —
                    # drop the GoogleSearch tool on retry so pre-fetched transcript/SEC context still runs.
                    print(f"   ⚠ {model} search tool unavailable ({err_s.splitlines()[0][:80]}) — retrying with grounded context…")
                    allow_search = False
                    continue
                if _should_switch_model(e):
                    # Never sleep on 404 NOT_FOUND or 429 quota/rate-limit — switch straight to next model in chain
                    if any(k in err_s for k in ("404", "NOT_FOUND", "429", "RESOURCE_EXHAUSTED", "quota")):
                        print(f"   ⚠ {model} unavailable ({err_s.splitlines()[0][:70]}) — trying next model…")
                        break
                    if attempt == 0:
                        print(f"   ⚠ {model} transient error — retrying in 3s…")
                        time.sleep(3)
                    else:
                        print(f"   ⚠ {model} unavailable — trying next model…")
                else:
                    raise   # auth error or bug — surface immediately

    raise RuntimeError(
        "\n\n❌  All Gemini models failed.\n"
        "    • 503/500 = temporary — wait a few minutes and retry\n"
        "    • 429 = quota — wait until midnight Pacific or add billing\n"
        "      https://aistudio.google.com/apikey\n"
    )


def generate(prompt: str, starting_model: str | None = None, enable_tools: bool = False, use_search: bool = False) -> str:
    """
    Generate text using configured LLM_BACKEND ("agy" or "gemini_api").
    Falls back to Gemini API automatically if agy fails and GEMINI_API_KEY is set.
    """
    global _agy_auth_failed
    backend = getattr(config, "LLM_BACKEND", "agy").lower()
    if backend == "agy" and not _agy_auth_failed:
        try:
            return _generate_via_agy(prompt, model=starting_model, enable_tools=(enable_tools or use_search))
        except Exception as e:
            if "authentication" in str(e).lower() or "sign in" in str(e).lower():
                _agy_auth_failed = True
            if getattr(config, "GEMINI_API_KEY", "").strip():
                print(f"   ⚠ agy backend unavailable ({str(e).splitlines()[0][:100]}) — falling back to Gemini API…")
                return _generate_via_gemini_api(prompt, starting_model=starting_model, use_search=use_search)
            raise
    return _generate_via_gemini_api(prompt, starting_model=starting_model, use_search=use_search)


def _save_cover_image(image_bytes: bytes, output_path: str, target_size: tuple[int, int]) -> None:
    """Decode generated image bytes, cover-resize to target_size, and save as PNG."""
    import io
    from PIL import Image

    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    tw, th = target_size
    iw, ih = img.size
    if (iw, ih) != (tw, th):
        scale = max(tw / iw, th / ih)
        nw, nh = int(round(iw * scale)), int(round(ih * scale))
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        left = max(0, (nw - tw) // 2)
        top  = max(0, (nh - th) // 2)
        img = img.crop((left, top, left + tw, top + th))

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    img.save(output_path, "PNG")


def generate_image(
    prompt: str,
    output_path: str,
    aspect_ratio: str = "9:16",
    target_size: tuple[int, int] = (1080, 1920),
) -> bool:
    """
    Generate a 9:16 background image using agy image-generator (if LLM_BACKEND=='agy')
    and/or Gemini Image API models, saving the resized PNG to output_path.
    Returns True if saved successfully.
    """
    global _agy_auth_failed
    backend = getattr(config, "LLM_BACKEND", "agy").lower()

    if backend == "agy" and not _agy_auth_failed:
        try:
            _generate_via_agy(
                f"Use your image-generator subagent to generate a {aspect_ratio} vertical ({target_size[0]}x{target_size[1]}) image: '{prompt}', and save it to '{output_path}'.",
                enable_tools=True,
                timeout=90,
            )
            if os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
                return True
        except Exception as e:
            if "authentication" in str(e).lower() or "sign in" in str(e).lower():
                _agy_auth_failed = True
            print(f"   ⚠ agy image-generator skipped ({str(e).splitlines()[0][:90]})")

    if not getattr(config, "GEMINI_API_KEY", "").strip():
        return False

    from google.genai import types
    client = _get_client()

    for model in _IMAGE_MODELS:
        try:
            print(f"   → Generating AI background via {model}…")
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
                ),
            )
            candidates = getattr(resp, "candidates", None) or []
            for cand in candidates:
                parts = getattr(getattr(cand, "content", None), "parts", None) or []
                for part in parts:
                    inline = getattr(part, "inline_data", None)
                    data = getattr(inline, "data", None) if inline else None
                    if data:
                        _save_cover_image(data, output_path, target_size)
                        return True
        except Exception as e:
            if _should_switch_model(e) or "400" in str(e):
                print(f"   ⚠ {model} image generation unavailable ({str(e).splitlines()[0][:90]}) — trying next…")
                continue
            print(f"   ⚠ {model} image generation failed: {e}")
            continue

    return False