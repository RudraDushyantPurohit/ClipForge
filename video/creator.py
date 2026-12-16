"""
Video Creator — Cinematic Edition (Normal) + Shorts Edition
Normal  : Kurzgesagt-style 1920×1080, one image per section, Ken Burns,
          animated title cards, bullet points, lower-third captions.
Shorts  : Fast-paced 1080×1920, image slideshow (cuts every 2-3 s),
          NO section-type labels, synced SRT captions burnt in,
          high-energy zoom pulses, gradient text overlay.

Runs fully offline: MoviePy 1.0.3 + Pillow + NumPy.
"""
import os, re, math, shutil, subprocess
from bisect import bisect_right
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from moviepy.editor import VideoClip, AudioFileClip, concatenate_videoclips

import config

_RESAMPLE_BILINEAR = getattr(Image, "Resampling", Image).BILINEAR
_RESAMPLE_LANCZOS  = getattr(Image, "Resampling", Image).LANCZOS

# ── globals (overwritten per call) ────────────────────────────
W   = config.VIDEO_WIDTH
H   = config.VIDEO_HEIGHT
FPS = config.VIDEO_FPS
C   = config.COLORS

# FIX: Font cache — load each (variant, size) pair once, not every frame.
_font_cache: dict = {}
_caption_patch_cache: dict = {}
_brand_patch_cache: dict = {}
_nvenc_probe_cache: bool | None = None
_cuda_probe_cache: bool | None = None

_NVENC_PRESET_MAP = {
    "ultrafast": "p1",
    "superfast": "p2",
    "veryfast":  "p3",
    "faster":    "p3",
    "fast":      "p4",
    "medium":    "p5",
    "slow":      "p6",
}


def _resolve_ffmpeg_exe() -> str | None:
    """Return FFmpeg executable path from imageio-ffmpeg or system PATH."""
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass
    return shutil.which("ffmpeg")


def _probe_nvenc() -> bool:
    """Run a 0.1s null encode test to verify NVIDIA NVENC actually works on this host."""
    global _nvenc_probe_cache
    if _nvenc_probe_cache is not None:
        return _nvenc_probe_cache
    ff = _resolve_ffmpeg_exe()
    if not ff:
        _nvenc_probe_cache = False
        return False
    try:
        res = subprocess.run(
            [
                ff, "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=black:s=640x360:d=0.1",
                "-c:v", "h264_nvenc", "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        _nvenc_probe_cache = (res.returncode == 0)
    except Exception:
        _nvenc_probe_cache = False
    return _nvenc_probe_cache


def _probe_cuda_tensors() -> bool:
    """Return True if PyTorch with CUDA is installed and detects an active GPU."""
    global _cuda_probe_cache
    if _cuda_probe_cache is not None:
        return _cuda_probe_cache
    try:
        import torch
        _cuda_probe_cache = bool(torch.cuda.is_available())
    except Exception:
        _cuda_probe_cache = False
    return _cuda_probe_cache


def _resolve_render_backend(render_device: str | None = None) -> dict:
    """
    Resolve effective render backend for ('auto', 'gpu', 'cpu').
    Returns dict with mode, codec, preset, ffmpeg_params, threads, use_cuda.
    """
    raw = (render_device or getattr(config, "RENDER_DEVICE", "auto") or "auto").strip().lower()
    requested = raw if raw in ("auto", "gpu", "cpu") else "auto"
    cpu_preset = getattr(config, "RENDER_PRESET", "veryfast") or "veryfast"

    cpu_cfg = {
        "requested": requested,
        "mode": "cpu",
        "codec": "libx264",
        "preset": cpu_preset,
        "ffmpeg_params": ["-pix_fmt", "yuv420p"],
        "threads": 4,
        "use_cuda": False,
    }

    if requested == "cpu":
        return cpu_cfg

    has_nvenc = _probe_nvenc()
    has_cuda = _probe_cuda_tensors()

    if has_nvenc:
        nv_preset = _NVENC_PRESET_MAP.get(cpu_preset.lower(), "p3")
        return {
            "requested": requested,
            "mode": "gpu",
            "codec": "h264_nvenc",
            "preset": nv_preset,
            "ffmpeg_params": ["-rc", "vbr", "-cq", "23", "-b:v", "0", "-pix_fmt", "yuv420p"],
            "threads": 2,
            "use_cuda": has_cuda,
        }

    if requested == "gpu":
        print("   ⚠ GPU render requested (--device gpu), but h264_nvenc is unavailable on this host — falling back to CPU (libx264).")
    return cpu_cfg


# ══════════════════════════════════════════════════════════════
#  FONT LOADING
# ══════════════════════════════════════════════════════════════

def _load_font(variant: str, size: int) -> ImageFont.FreeTypeFont:
    key = (variant, size)
    if key in _font_cache:
        return _font_cache[key]
    paths = config.FONT_PATHS.get(variant, config.FONT_PATHS["regular"])
    font  = None
    for path in paths:
        try:
            font = ImageFont.truetype(path, size)
            break
        except (OSError, IOError):
            continue
    if font is None:
        font = ImageFont.load_default()
    _font_cache[key] = font
    return font


# ══════════════════════════════════════════════════════════════
#  SRT CAPTION PARSER
# ══════════════════════════════════════════════════════════════

def _parse_srt(srt_path: str) -> list:
    """
    Returns list of {"start": float_sec, "end": float_sec, "text": str}.
    Prints a clear warning if the file is missing or empty.
    """
    if not srt_path or not os.path.exists(srt_path):
        print(f"   ⚠ SRT file not found: {srt_path}")
        print("      Captions will not appear. Run the Narration step first.")
        return []

    raw = open(srt_path, encoding="utf-8").read().strip()
    if not raw:
        print(f"   ⚠ SRT file exists but is empty: {srt_path}")
        print("      This usually means edge-tts returned no word-boundary events.")
        return []

    def _ts(s):
        h, m, rest = s.strip().split(":")
        sec, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000

    captions = []
    for block in re.split(r"\n{2,}", raw):
        lines = block.strip().splitlines()
        if len(lines) < 3:
            continue
        try:
            times = lines[1].split(" --> ")
            captions.append({
                "start": _ts(times[0]),
                "end":   _ts(times[1]),
                "text":  " ".join(lines[2:]),
            })
        except Exception:
            continue

    if not captions:
        print(f"   ⚠ SRT file has content but no valid cues could be parsed.")
        print(f"      First 300 chars: {raw[:300]!r}")

    return captions


# ══════════════════════════════════════════════════════════════
#  IMAGE UTILITIES
# ══════════════════════════════════════════════════════════════

def _load_bg_image(path: str) -> np.ndarray | None:
    """Load + cover-resize to current W×H."""
    if not path or not os.path.exists(path):
        return None
    img  = Image.open(path).convert("RGB")
    iw, ih = img.size
    scale  = max(W / iw, H / ih)
    nw, nh = int(iw * scale), int(ih * scale)
    img    = img.resize((nw, nh), Image.LANCZOS)
    left   = (nw - W) // 2
    top    = (nh - H) // 2
    return np.array(img.crop((left, top, left + W, top + H)), dtype=np.uint8)


def _ken_burns(base: np.ndarray, t: float, duration: float,
               zoom_start=None, zoom_end=None, pan_dir=(1, 0),
               cuda_tensor=None, pil_base: Image.Image | None = None) -> np.ndarray:
    zs = zoom_start or config.KB_ZOOM_START
    ze = zoom_end   or config.KB_ZOOM_END
    p  = t / max(duration, 0.001)
    scale   = zs + (ze - zs) * p
    crop_w  = int(W / scale)
    crop_h  = int(H / scale)
    max_x   = W - crop_w
    max_y   = H - crop_h
    ox = int(max_x * 0.5 + max_x * 0.5 * pan_dir[0] * p)
    oy = int(max_y * 0.5 + max_y * 0.5 * pan_dir[1] * p)
    ox = max(0, min(ox, max_x))
    oy = max(0, min(oy, max_y))
    if cuda_tensor is not None:
        return _cuda_crop_resize(cuda_tensor, ox, oy, crop_w, crop_h)
    if pil_base is not None:
        return np.array(
            pil_base.resize((W, H), _RESAMPLE_BILINEAR, box=(ox, oy, ox + crop_w, oy + crop_h)),
            dtype=np.uint8,
        )
    cropped = base[oy: oy + crop_h, ox: ox + crop_w]
    return np.array(Image.fromarray(cropped).resize((W, H), _RESAMPLE_BILINEAR), dtype=np.uint8)


def _to_cuda_tensor(arr: np.ndarray):
    """Upload (H, W, 3) uint8 image once to CUDA (1, 3, H, W) float32 tensor."""
    import torch
    t = torch.from_numpy(arr).to(device="cuda", dtype=torch.float32)
    return t.permute(2, 0, 1).unsqueeze(0).contiguous()


def _cuda_crop_resize_tensor(tensor_1chw, ox: int, oy: int, crop_w: int, crop_h: int):
    """Crop + bilinear resize on GPU tensor, returning (1, 3, H, W) float32 tensor on CUDA."""
    import torch
    import torch.nn.functional as F
    with torch.no_grad():
        roi = tensor_1chw[:, :, oy: oy + crop_h, ox: ox + crop_w]
        return F.interpolate(roi, size=(H, W), mode="bilinear", align_corners=False)


def _cuda_crop_resize(tensor_1chw, ox: int, oy: int, crop_w: int, crop_h: int) -> np.ndarray:
    """Crop + bilinear resize on GPU tensor and return (H, W, 3) uint8 NumPy array."""
    out = _cuda_crop_resize_tensor(tensor_1chw, ox, oy, crop_w, crop_h)
    return out[0].clamp_(0, 255).byte().permute(1, 2, 0).contiguous().cpu().numpy()


def _pack_rgba_patch(strip: Image.Image, y0: int) -> dict | None:
    """Trim transparent margins from an RGBA strip and precompute fast uint16 CPU blend arrays."""
    bbox = strip.getbbox()
    if bbox is None:
        return None
    bx0, by0, bx1, by1 = bbox
    cropped = strip.crop(bbox)
    arr = np.asarray(cropped, dtype=np.uint8)
    alpha_u8 = arr[:, :, 3:4]
    a_u16 = alpha_u8.astype(np.uint16)
    a_u16[a_u16 == 255] = 256
    inv_u16 = np.ascontiguousarray(256 - a_u16)
    premul_u16 = np.ascontiguousarray(arr[:, :, :3].astype(np.uint16) * a_u16)
    return {
        "x0": bx0,
        "x1": bx1,
        "y0": y0 + by0,
        "y1": y0 + by1,
        "inv_u16": inv_u16,
        "premul_u16": premul_u16,
        "rgba_u8": np.ascontiguousarray(arr),
        "cuda": None,
    }


def _blend_rgba_patch(frame_np: np.ndarray, patch_info: dict | None) -> np.ndarray:
    """Alpha-blend a tightly bounded uint16 fixed-point patch onto frame_np in-place."""
    if patch_info is None:
        return frame_np
    x0, x1 = patch_info["x0"], patch_info["x1"]
    y0, y1 = patch_info["y0"], patch_info["y1"]
    roi = frame_np[y0:y1, x0:x1].astype(np.uint16)
    frame_np[y0:y1, x0:x1] = ((roi * patch_info["inv_u16"] + patch_info["premul_u16"]) >> 8).astype(np.uint8)
    return frame_np


def _blend_rgba_patch_cuda(frame_t, patch_info: dict | None):
    """Alpha-blend a cached patch onto a CUDA (1, 3, H, W) float32 tensor in-place."""
    if patch_info is None:
        return frame_t
    import torch
    cuda_pair = patch_info.get("cuda")
    if cuda_pair is None:
        rgba = torch.from_numpy(patch_info["rgba_u8"]).to(device="cuda", dtype=torch.float32)
        alpha = rgba[:, :, 3:4] / 255.0
        premul = (rgba[:, :, :3] * alpha).permute(2, 0, 1).unsqueeze(0).contiguous()
        inv_a = (1.0 - alpha).permute(2, 0, 1).unsqueeze(0).contiguous()
        cuda_pair = (premul, inv_a)
        patch_info["cuda"] = cuda_pair
    premul_t, inv_t = cuda_pair
    x0, x1 = patch_info["x0"], patch_info["x1"]
    y0, y1 = patch_info["y0"], patch_info["y1"]
    with torch.no_grad():
        roi = frame_t[:, :, y0:y1, x0:x1]
        roi.mul_(inv_t).add_(premul_t)
    return frame_t


def _apply_overlay(arr: np.ndarray, opacity: float = None) -> np.ndarray:
    op = opacity if opacity is not None else config.OVERLAY_OPACITY
    return (arr * (1 - op)).astype(np.uint8)


def _gradient_bg(t: float) -> np.ndarray:
    img  = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        r = int(C["background"][0] + (C["primary"][0] - C["background"][0]) * (y / H) * 0.4)
        g = int(C["background"][1] + (C["primary"][1] - C["background"][1]) * (y / H) * 0.3)
        b = int(C["background"][2] + (C["primary"][2] - C["background"][2]) * (y / H) * 0.5)
        draw.line([(0, y), (W, y)], fill=(r, g, b))
    for i in range(3):
        phase = t * 0.3 + i * 2.1
        cx = W // 2 + int(300 * math.cos(phase * 0.5 + i))
        cy = H // 2 + int(200 * math.sin(phase * 0.4 + i))
        r_px = int(280 + 60 * math.sin(phase))
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        od.ellipse([cx - r_px, cy - r_px, cx + r_px, cy + r_px],
                   fill=(*C["primary"], 20))
        img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    return np.array(img, dtype=np.uint8)


# ══════════════════════════════════════════════════════════════
#  TEXT UTILITIES
# ══════════════════════════════════════════════════════════════

def _shadow_text(draw, pos, text, font, fill, shadow_color=(0, 0, 0), shadow_offset=3):
    x, y = pos
    for ox in range(-shadow_offset, shadow_offset + 1):
        for oy in range(-shadow_offset, shadow_offset + 1):
            if abs(ox) + abs(oy) >= shadow_offset:
                draw.text((x + ox, y + oy), text, font=font, fill=shadow_color)
    draw.text((x, y), text, font=font, fill=fill)


def _wrap_text(draw, text, font, max_width):
    words, lines, current = text.split(), [], []
    for word in words:
        test = " ".join(current + [word])
        if draw.textbbox((0, 0), test, font=font)[2] > max_width and current:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    return lines or [""]


def _ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def _alpha(color, a):
    a = max(0.0, min(1.0, a))
    return tuple(int(c * a) for c in color[:3])


# ══════════════════════════════════════════════════════════════
#  NORMAL VIDEO — PERSISTENT UI
# ══════════════════════════════════════════════════════════════

def _draw_progress_bar(draw, progress, section_num, total):
    bar_h = 4
    draw.rectangle([0, H - bar_h, W, H], fill=(30, 30, 60))
    draw.rectangle([0, H - bar_h, int(W * progress), H], fill=C["primary"])
    dot_y = H - 22
    for i in range(total):
        cx = W - 30 - (total - i - 1) * 20
        col = C["primary"] if i < section_num else (60, 60, 90)
        draw.ellipse([cx - 5, dot_y - 5, cx + 5, dot_y + 5], fill=col)


def _draw_lower_third(frame, caption, alpha, section_title=""):
    if alpha <= 0:
        return frame
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    bar_h, bar_y = 80, H - 120
    od.rectangle([0, bar_y, W, bar_y + bar_h], fill=(10, 10, 30, int(200 * alpha)))
    od.rectangle([0, bar_y, 6, bar_y + bar_h], fill=(*C["primary"], int(255 * alpha)))
    if section_title:
        od.text((30, bar_y + 8), section_title.upper(),
                font=_load_font("regular", 22), fill=(*C["accent"], int(200 * alpha)))
    if caption:
        od.text((30, bar_y + 36), caption[:80],
                font=_load_font("bold", 34), fill=(*C["white"], int(255 * alpha)))
    return Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB")


# ══════════════════════════════════════════════════════════════
#  NORMAL VIDEO — SRT CAPTION OVERLAY
# ══════════════════════════════════════════════════════════════

NORMAL_CAP_FONT_SIZE = 36       # smaller than Shorts (56px) — 1920×1080 context
NORMAL_CAP_BG        = (0, 0, 0, 160)   # semi-transparent dark pill
NORMAL_CAP_FG        = (255, 255, 255)
NORMAL_CAP_MARGIN_B  = 90       # px from bottom (above progress bar)


def _render_caption_patch(
    text: str,
    font_size: int,
    bg_rgba: tuple,
    fg_rgb: tuple,
    max_w: int,
    line_extra: int,
    pad_x: int,
    radius: int,
    shadow_offset: int,
    block_y_fn,
    uppercase: bool = False,
) -> tuple | None:
    """
    Render a tight horizontal RGBA strip (y0, y1, rgb_f32, alpha_f32) for a caption cue
    and cache it by cue text and dimensions so identical frames do zero text drawing.
    """
    if not text or not text.strip():
        return None
    norm = text.upper() if uppercase else text
    cache_key = (norm, font_size, W, H, uppercase)
    if cache_key in _caption_patch_cache:
        return _caption_patch_cache[cache_key]

    dummy = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    measure_draw = ImageDraw.Draw(dummy)
    font = _load_font("bold", font_size)
    lines = _wrap_text(measure_draw, norm, font, max_w)
    line_h = font_size + line_extra
    block_h = len(lines) * line_h
    block_y = block_y_fn(block_h)

    y0 = max(0, block_y - 12 - shadow_offset)
    y1 = min(H, block_y + block_h + 10 + shadow_offset)
    patch_h = max(1, y1 - y0)

    strip = Image.new("RGBA", (W, patch_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(strip)

    for i, line in enumerate(lines):
        bbox = measure_draw.textbbox((0, 0), line, font=font)
        lw = bbox[2] - bbox[0]
        lx = (W - lw) // 2
        ly = (block_y - y0) + i * line_h
        sd.rounded_rectangle(
            [lx - pad_x, ly - 6, lx + lw + pad_x, ly + line_h - 4],
            radius=radius,
            fill=bg_rgba,
        )

    for i, line in enumerate(lines):
        bbox = measure_draw.textbbox((0, 0), line, font=font)
        lw = bbox[2] - bbox[0]
        lx = (W - lw) // 2
        ly = (block_y - y0) + i * line_h
        _shadow_text(sd, (lx, ly), line, font, fill=fg_rgb, shadow_color=(0, 0, 0), shadow_offset=shadow_offset)

    result = _pack_rgba_patch(strip, y0)
    _caption_patch_cache[cache_key] = result
    return result


def _get_normal_caption_patch(text: str) -> tuple | None:
    return _render_caption_patch(
        text=text,
        font_size=NORMAL_CAP_FONT_SIZE,
        bg_rgba=NORMAL_CAP_BG,
        fg_rgb=NORMAL_CAP_FG,
        max_w=W - 200,
        line_extra=8,
        pad_x=16,
        radius=8,
        shadow_offset=3,
        block_y_fn=lambda bh: H - NORMAL_CAP_MARGIN_B - bh,
        uppercase=False,
    )


def _draw_normal_caption(frame: Image.Image, text: str) -> Image.Image:
    """Burn a subtitle cue into a normal (16:9) video frame using cached patch."""
    patch = _get_normal_caption_patch(text)
    if patch is None:
        return frame
    arr = np.array(frame, dtype=np.uint8)
    _blend_rgba_patch(arr, patch)
    return Image.fromarray(arr)


# ══════════════════════════════════════════════════════════════
#  NORMAL VIDEO — SECTION RENDERERS
# ══════════════════════════════════════════════════════════════

def _render_hook(draw, section, t, duration):
    narr  = section.get("narration", "")
    title = section.get("title", "")
    if t > 0.3:
        a = min(1.0, (t - 0.3) / 0.4)
        _shadow_text(draw, (60, 50), "▶ " + config.CHANNEL_NAME.upper(),
                     _load_font("regular", 24), fill=_alpha(C["accent"], a), shadow_offset=2)
    sentences = [s.strip() for s in narr.replace("...", "…").split(".") if s.strip()]
    first_two = ". ".join(sentences[:2]) + ("." if sentences else "")
    if t > 0.5:
        a = min(1.0, _ease_out((t - 0.5) / 0.8))
        font_big = _load_font("bold", 64)
        lines = _wrap_text(draw, first_two, font_big, W - 200)
        y0 = H // 2 - len(lines) * 78 // 2
        for i, line in enumerate(lines[:5]):
            la    = min(1.0, _ease_out(max(0.0, (t - 0.5 - i * 0.18) / 0.5)))
            slide = int((1 - la) * 60)
            _shadow_text(draw, (100 + slide, y0 + i * 78), line,
                         font_big, fill=_alpha(C["white"], la), shadow_offset=4)


def _render_content(draw, section, t, duration, section_num):
    title   = section.get("title", "")
    bullets = section.get("bullet_points", [])
    narr    = section.get("narration", "")
    if t > 0.2:
        a = min(1.0, _ease_out((t - 0.2) / 0.5))
        font_title = _load_font("bold", 52)
        bbox = draw.textbbox((0, 0), title, font=font_title)
        tw   = bbox[2] - bbox[0]
        px, py, pad = 70, 55, 18
        draw.rounded_rectangle([px - pad, py - 10, px + tw + pad, py + 65],
                                radius=10, fill=(10, 10, 30, 200))
        draw.rectangle([px - pad, py - 10, px - pad + 5, py + 65],
                       fill=_alpha(C["primary"], a))
        _shadow_text(draw, (px, py), title, font_title,
                     fill=_alpha(C["white"], a), shadow_offset=3)
    if bullets:
        font_b = _load_font("regular", 40)
        for i, bullet in enumerate(bullets[:6]):
            appear = 0.8 + i * 0.55
            if t <= appear:
                continue
            ba    = min(1.0, _ease_out((t - appear) / 0.4))
            slide = int((1 - ba) * 80)
            bx    = 110 - slide
            by    = 200 + i * 88
            draw.ellipse([bx - 2, by + 4, bx + 36, by + 40],
                         fill=_alpha(C["primary"], ba))
            draw.text((bx + 8, by + 6), str(i + 1),
                      font=_load_font("bold", 26), fill=_alpha(C["white"], ba))
            _shadow_text(draw, (bx + 50, by),
                         bullet[:70] + ("…" if len(bullet) > 70 else ""),
                         font_b, fill=_alpha(C["light"], ba), shadow_offset=3)
    else:
        if t > 0.7:
            a = min(1.0, _ease_out((t - 0.7) / 0.6))
            font_n = _load_font("regular", 38)
            lines  = _wrap_text(draw, narr, font_n, W - 220)
            for i, line in enumerate(lines[:10]):
                la = min(1.0, _ease_out(max(0.0, (t - 0.7 - i * 0.1) / 0.4)))
                _shadow_text(draw, (110, 200 + i * 56), line, font_n,
                             fill=_alpha(C["light"], la), shadow_offset=2)


def _render_conclusion(draw, section, t, duration):
    bullets = section.get("bullet_points", [])
    title   = section.get("title", "Key Takeaways")
    if t > 0.3:
        a = min(1.0, _ease_out((t - 0.3) / 0.5))
        font_h = _load_font("bold", 70)
        bbox = draw.textbbox((0, 0), title, font=font_h)
        tw   = bbox[2] - bbox[0]
        x    = (W - tw) // 2
        _shadow_text(draw, (x, 80), title, font_h,
                     fill=_alpha(C["highlight"], a), shadow_offset=4)
        uw = int(min(1.0, (t - 0.3) / 0.6) * tw)
        if uw > 0:
            draw.rectangle([x, 162, x + uw, 168], fill=_alpha(C["highlight"], a))
    font_b = _load_font("regular", 44)
    for i, pt in enumerate(bullets[:4]):
        appear = 0.9 + i * 0.6
        if t <= appear:
            continue
        ba = min(1.0, _ease_out((t - appear) / 0.5))
        by = 210 + i * 110
        _shadow_text(draw, (100, by), "✓", _load_font("bold", 40),
                     fill=_alpha(C["success"], ba), shadow_offset=2)
        _shadow_text(draw, (160, by), pt[:65] + ("…" if len(pt) > 65 else ""),
                     font_b, fill=_alpha(C["white"], ba), shadow_offset=3)


def _render_cta(draw, section, t):
    if t > 0.3:
        a = min(1.0, _ease_out((t - 0.3) / 0.5))
        font_s = _load_font("bold", 100)
        txt  = "SUBSCRIBE"
        bbox = draw.textbbox((0, 0), txt, font=font_s)
        tw   = bbox[2] - bbox[0]
        _shadow_text(draw, ((W - tw) // 2, H // 2 - 150), txt, font_s,
                     fill=_alpha(C["white"], a), shadow_offset=6)
    if t > 1.0:
        a2 = min(1.0, _ease_out((t - 1.0) / 0.5))
        font_sub = _load_font("regular", 44)
        sub  = "New video every week"
        bbox = draw.textbbox((0, 0), sub, font=font_sub)
        tw   = bbox[2] - bbox[0]
        _shadow_text(draw, ((W - tw) // 2, H // 2), sub, font_sub,
                     fill=_alpha(C["light"], a2), shadow_offset=3)
    if t > 1.8:
        a3 = min(1.0, _ease_out((t - 1.8) / 0.4))
        font_b = _load_font("bold", 36)
        bell   = "🔔 Hit the notification bell"
        bbox   = draw.textbbox((0, 0), bell, font=font_b)
        tw     = bbox[2] - bbox[0]
        draw.text(((W - tw) // 2, H // 2 + 90), bell, font=font_b,
                  fill=_alpha(C["highlight"], a3))


# ══════════════════════════════════════════════════════════════
#  NORMAL VIDEO — CLIP BUILDER
# ══════════════════════════════════════════════════════════════

# B-roll timing — read from config so GUI changes take effect without restart.
# Fallback literals keep creator.py working even if config is missing the attrs.
BROLL_INTERVAL  = float(getattr(config, "BROLL_INTERVAL",  10.0))
BROLL_XFADE_DUR = float(getattr(config, "BROLL_XFADE_DUR",  1.2))


def _make_clip(section, duration, bg_images, section_num, total_sections,
               pan_dir=(1, 0), captions: list = None, section_start_t: float = 0.0,
               use_cuda: bool = False):
    """
    Build a single section clip with:
      • B-roll image cycling every BROLL_INTERVAL seconds with smooth crossfade
      • Alternating Ken Burns direction per image for visual rhythm
      • On-screen title / bullets / narration overlay
      • Cached SRT subtitle cues burnt in at bottom-centre (36px, sentence-level sync)
      • Progress bar
    """
    s_type  = section.get("section_type", "content")
    caption = section.get("caption_text", "")
    title   = section.get("title", "")

    # Pre-apply static overlay once per loaded B-roll image instead of per frame
    prepped_imgs = [_apply_overlay(img) for img in (bg_images or [])]
    n_imgs = len(prepped_imgs)
    pil_imgs = [Image.fromarray(img) for img in prepped_imgs] if (not use_cuda and n_imgs > 0) else [None] * n_imgs
    cuda_imgs = [_to_cuda_tensor(img) for img in prepped_imgs] if (use_cuda and n_imgs > 0) else [None] * n_imgs

    # Pan directions cycle per B-roll image for alternating motion
    BROLL_PAN_DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1)]

    def make_frame(t):
        # ── Background: B-roll cycling with crossfade ──────────────────────
        if n_imgs > 0:
            slot      = t / BROLL_INTERVAL
            cur_idx   = int(slot) % n_imgs
            img_t     = t % BROLL_INTERVAL          # time within this image slot
            pan_cur   = BROLL_PAN_DIRS[cur_idx % len(BROLL_PAN_DIRS)]
            cur_frame = _ken_burns(prepped_imgs[cur_idx], img_t, BROLL_INTERVAL,
                                   pan_dir=pan_cur, cuda_tensor=cuda_imgs[cur_idx],
                                   pil_base=pil_imgs[cur_idx])

            # Crossfade into next image during last BROLL_XFADE_DUR seconds
            xfade_start = BROLL_INTERVAL - BROLL_XFADE_DUR
            if img_t >= xfade_start and n_imgs > 1:
                raw_a     = (img_t - xfade_start) / BROLL_XFADE_DUR
                alpha     = raw_a * raw_a * (3.0 - 2.0 * raw_a)   # smoothstep
                next_idx  = (cur_idx + 1) % n_imgs
                pan_next  = BROLL_PAN_DIRS[next_idx % len(BROLL_PAN_DIRS)]
                nxt_img_t = max(0.0, img_t - BROLL_INTERVAL)
                nxt_frame = _ken_burns(prepped_imgs[next_idx], nxt_img_t, BROLL_INTERVAL,
                                       pan_dir=pan_next, cuda_tensor=cuda_imgs[next_idx],
                                       pil_base=pil_imgs[next_idx])
                frame_np  = (cur_frame.astype(np.float32) * (1.0 - alpha) +
                             nxt_frame.astype(np.float32) * alpha).astype(np.uint8)
            else:
                frame_np = cur_frame
        else:
            frame_np = _gradient_bg(t)
            frame_np = _apply_overlay(frame_np, 0.3)

        frame = Image.fromarray(frame_np)
        draw  = ImageDraw.Draw(frame)

        # ── On-screen title / bullets / narration ─────────────────────────
        if s_type == "hook":
            _render_hook(draw, section, t, duration)
        elif s_type == "cta":
            _render_cta(draw, section, t)
        elif s_type == "conclusion":
            _render_conclusion(draw, section, t, duration)
        else:
            _render_content(draw, section, t, duration, section_num)

        # ── Lower-third caption bar (section caption_text field) ───────────
        cap_alpha = 0.0
        if t > 1.5:
            cap_alpha = min(1.0, (t - 1.5) / 0.6)
        frame = _draw_lower_third(frame, caption, cap_alpha, title)

        # ── Progress bar ──────────────────────────────────────────────────
        draw2 = ImageDraw.Draw(frame)
        _draw_progress_bar(draw2, t / duration, section_num, total_sections)

        # ── Cached SRT subtitle cue (blended onto bottom slice) ───────────
        out_np = np.array(frame, dtype=np.uint8)
        if captions:
            global_t = section_start_t + t
            srt_text = _get_caption_at(captions, global_t)
            if srt_text:
                _blend_rgba_patch(out_np, _get_normal_caption_patch(srt_text))
        return out_np

    return VideoClip(make_frame, duration=duration)


# ══════════════════════════════════════════════════════════════
#  TRANSITION
# ══════════════════════════════════════════════════════════════

def _crossfade(clip_a, clip_b, fade_dur=0.8):
    total = clip_a.duration + clip_b.duration - fade_dur

    def make_frame(t):
        if t < clip_a.duration - fade_dur:
            return clip_a.get_frame(t)
        elif t > clip_a.duration:
            return clip_b.get_frame(t - clip_a.duration + fade_dur)
        else:
            alpha   = (t - (clip_a.duration - fade_dur)) / fade_dur
            frame_a = clip_a.get_frame(t)
            frame_b = clip_b.get_frame(t - (clip_a.duration - fade_dur))
            return (frame_a * (1 - alpha) + frame_b * alpha).astype(np.uint8)

    return VideoClip(make_frame, duration=total)


# ══════════════════════════════════════════════════════════════
#  SHORTS — FAST-PACED SLIDESHOW RENDERER
# ══════════════════════════════════════════════════════════════

# How long each image stays on screen (seconds).
# The crossfade overlaps the last CROSSFADE_DURATION seconds of one image
# with the first CROSSFADE_DURATION seconds of the next, so images blend
# rather than pop.  Actual visible time per image = SHORTS_IMG_DURATION.
SHORTS_IMG_DURATION = 2.5   # seconds of visible time per image (before fade)

# Caption styling
CAP_BG        = (0, 0, 0, 180)
CAP_FG        = (255, 255, 255)
CAP_FONT_SIZE = 56           # large for vertical mobile viewing

# Vignette darkness at edges
VIGNETTE_STRENGTH = 0.55

# FIX: Vignette is now built with NumPy (vectorised) instead of a Python
# double-for-loop over millions of pixels — ~100× faster.
_vignette_cache: dict = {}


def _build_vignette(w: int, h: int) -> np.ndarray:
    """Pre-build a vignette mask using NumPy broadcasting (fast)."""
    cx, cy = w / 2, h / 2
    xs = (np.arange(w, dtype=np.float32) - cx) / cx   # -1 … +1
    ys = (np.arange(h, dtype=np.float32) - cy) / cy   # -1 … +1
    xx, yy = np.meshgrid(xs, ys)
    d    = np.sqrt(xx ** 2 + yy ** 2)                 # distance from centre
    mask = 1.0 - np.clip(d, 0.0, 1.0) * VIGNETTE_STRENGTH
    return mask[:, :, np.newaxis].astype(np.float32)   # (H, W, 1) for broadcasting


def _get_vignette():
    key = (W, H)
    if key not in _vignette_cache:
        _vignette_cache[key] = _build_vignette(W, H)
    return _vignette_cache[key]


def _apply_vignette(arr: np.ndarray) -> np.ndarray:
    v = _get_vignette()
    return np.clip(arr.astype(np.float32) * v, 0, 255).astype(np.uint8)


def _zoom_pulse_box(img_t: float, img_index: int = 0) -> tuple[int, int, int, int]:
    progress = min(img_t / max(SHORTS_IMG_DURATION, 0.001), 1.0)
    scale    = 1.0 + 0.06 * progress          # 0 → 6% zoom

    # Alternate pan direction: even images pan right, odd images pan left
    pan_x = 0.015 * progress * (1 if img_index % 2 == 0 else -1)

    crop_w = int(W / scale)
    crop_h = int(H / scale)
    # Centre crop with pan offset
    x0 = int((W - crop_w) / 2 + pan_x * W)
    y0 = (H - crop_h) // 2
    x0 = max(0, min(x0, W - crop_w))
    y0 = max(0, min(y0, H - crop_h))
    return x0, y0, crop_w, crop_h


def _zoom_pulse(base: np.ndarray, img_t: float, img_index: int = 0,
                cuda_tensor=None, pil_base: Image.Image | None = None,
                return_tensor: bool = False):
    """
    Ken Burns effect per image: slow zoom-in + subtle alternating pan.
    img_t    = time within current image slot (0 → SHORTS_IMG_DURATION).
    img_index = used to alternate pan direction each image.
    """
    x0, y0, crop_w, crop_h = _zoom_pulse_box(img_t, img_index)
    if cuda_tensor is not None:
        if return_tensor:
            return _cuda_crop_resize_tensor(cuda_tensor, x0, y0, crop_w, crop_h)
        return _cuda_crop_resize(cuda_tensor, x0, y0, crop_w, crop_h)
    if pil_base is not None:
        return np.array(
            pil_base.resize((W, H), _RESAMPLE_BILINEAR, box=(x0, y0, x0 + crop_w, y0 + crop_h)),
            dtype=np.uint8,
        )
    cropped = base[y0: y0 + crop_h, x0: x0 + crop_w]
    return np.array(Image.fromarray(cropped).resize((W, H), _RESAMPLE_BILINEAR), dtype=np.uint8)


def _get_shorts_caption_patch(text: str) -> tuple | None:
    return _render_caption_patch(
        text=text,
        font_size=CAP_FONT_SIZE,
        bg_rgba=CAP_BG,
        fg_rgb=CAP_FG,
        max_w=W - 80,
        line_extra=12,
        pad_x=20,
        radius=10,
        shadow_offset=4,
        block_y_fn=lambda _bh: int(H * 0.72),
        uppercase=True,
    )


def _get_brand_strip_patch() -> tuple:
    brand = "▶ " + config.CHANNEL_NAME.upper()
    key = (brand, W, H)
    if key in _brand_patch_cache:
        return _brand_patch_cache[key]

    font_brand = _load_font("bold", 30)
    dummy = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dummy)
    bbox = dd.textbbox((0, 0), brand, font=font_brand)
    bw = bbox[2] - bbox[0]
    bh = bbox[3] - bbox[1]
    y0, y1 = 44, min(H, 56 + bh + 10)
    strip = Image.new("RGBA", (W, y1 - y0), (0, 0, 0, 0))
    sd = ImageDraw.Draw(strip)
    sd.text(((W - bw) // 2, 50 - y0), brand, font=font_brand, fill=(255, 255, 255, 160))
    patch = _pack_rgba_patch(strip, y0)
    _brand_patch_cache[key] = patch
    return patch


def _draw_shorts_caption(frame_img: Image.Image, text: str) -> Image.Image:
    """Burnt-in caption bar using cached RGBA patch."""
    patch = _get_shorts_caption_patch(text)
    if patch is None:
        return frame_img
    arr = np.array(frame_img, dtype=np.uint8)
    _blend_rgba_patch(arr, patch)
    return Image.fromarray(arr)


def _get_caption_at(captions: list, t_global: float, _index: tuple | None = None) -> str:
    """Return the caption text active at global time t_global (seconds)."""
    if _index is not None:
        starts, sorted_caps = _index
        idx = bisect_right(starts, t_global) - 1
        if idx >= 0 and sorted_caps[idx]["start"] <= t_global < sorted_caps[idx]["end"]:
            return sorted_caps[idx]["text"]
        return ""
    for cap in captions:
        if cap["start"] <= t_global < cap["end"]:
            return cap["text"]
    return ""


_PROGRESS_EVERY = 0  # seconds of video between progress prints; 0 = silent


def _build_shorts_clip(section_shots: list, sections: list, total_duration: float,
                       captions: list, use_cuda: bool = False, branded_cards: bool = False) -> VideoClip:
    """
    Section-aware Shorts builder with pre-baked dim/vignette, cached overlays,
    and full-GPU CUDA composition when PyTorch CUDA is available.
    """
    # ── Section time windows: proportional to narration word counts ──
    words   = [max(1, len(s.get("narration", "").split())) for s in sections]
    total_w = sum(words)
    bounds  = [0.0]
    for w in words:
        bounds.append(bounds[-1] + total_duration * w / total_w)

    XFADE = 0.6   # crossfade seconds at each section boundary
    DIM   = 0.15  # light dim — keeps charts/text clearly readable

    # Pre-bake dim + vignette once per shot image (eliminates 6.2M float ops per frame)
    prepped_sections = []
    pil_sections = []
    cuda_sections = []
    for shots in section_shots:
        p_shots = [img if branded_cards else _apply_vignette(_apply_overlay(img, opacity=DIM)) for img in shots]
        prepped_sections.append(p_shots)
        pil_sections.append([Image.fromarray(img) for img in p_shots] if (not use_cuda and p_shots) else [None] * len(p_shots))
        cuda_sections.append([_to_cuda_tensor(img) for img in p_shots] if (use_cuda and p_shots) else [None] * len(p_shots))

    brand_patch = None if branded_cards else _get_brand_strip_patch()
    cap_index = None
    if captions:
        sorted_caps = sorted(captions, key=lambda c: c["start"])
        cap_index = ([c["start"] for c in sorted_caps], sorted_caps)

    def _section_at(t):
        for i in range(len(sections)):
            if t < bounds[i + 1]:
                return i
        return len(sections) - 1

    def _render_shot(shots, p_shots, c_shots, t_local, idx, return_tensor=False):
        shot_idx = int(t_local / 4.0) % len(shots) if len(shots) > 1 else 0
        return _zoom_pulse(
            shots[shot_idx],
            t_local,
            idx,
            cuda_tensor=c_shots[shot_idx],
            pil_base=p_shots[shot_idx],
            return_tensor=return_tensor,
        )

    def make_frame(t):
        i = _section_at(t)
        if _PROGRESS_EVERY:
            tick = int(t) // _PROGRESS_EVERY
            if tick != make_frame._last_tick:
                make_frame._last_tick = tick
                print(f"   … render t={t:.0f}s / {total_duration:.0f}s", flush=True)
        t0      = bounds[i]
        shots   = prepped_sections[i] if i < len(prepped_sections) else []
        p_shots = pil_sections[i] if i < len(pil_sections) else []
        c_shots = cuda_sections[i] if i < len(cuda_sections) else []
        cap_text = _get_caption_at(captions, t, cap_index) if captions else ""
        cap_patch = _get_shorts_caption_patch(cap_text) if cap_text else None

        if shots and use_cuda:
            frame_t = _render_shot(shots, p_shots, c_shots, t - t0, i, return_tensor=True)
            if t - t0 < XFADE and i > 0:
                prev = prepped_sections[i - 1]
                prev_p = pil_sections[i - 1]
                prev_c = cuda_sections[i - 1]
                if prev:
                    prev_dur = t0 - bounds[i - 1]
                    a = (t - t0) / XFADE
                    a = a * a * (3.0 - 2.0 * a)  # smoothstep
                    pf_t = _render_shot(prev, prev_p, prev_c, prev_dur, i - 1, return_tensor=True)
                    frame_t.mul_(a).add_(pf_t, alpha=1.0 - a)
            if cap_patch is not None:
                _blend_rgba_patch_cuda(frame_t, cap_patch)
            if brand_patch is not None:
                _blend_rgba_patch_cuda(frame_t, brand_patch)
            return frame_t[0].clamp_(0, 255).byte().permute(1, 2, 0).contiguous().cpu().numpy()

        if shots:
            frame_np = _render_shot(shots, p_shots, c_shots, t - t0, i)
            # ease in from the previous section's visual at the boundary
            if t - t0 < XFADE and i > 0:
                prev = prepped_sections[i - 1]
                prev_p = pil_sections[i - 1]
                prev_c = cuda_sections[i - 1]
                if prev:
                    prev_dur = t0 - bounds[i - 1]
                    a = (t - t0) / XFADE
                    a = a * a * (3.0 - 2.0 * a)  # smoothstep
                    pf = _render_shot(prev, prev_p, prev_c, prev_dur, i - 1)
                    frame_np = (frame_np.astype(np.float32) * a +
                                pf.astype(np.float32) * (1.0 - a)).astype(np.uint8)
        else:
            frame_np = _gradient_bg(t)

        # ── Cached captions + cached top brand strip ───────────
        if cap_patch is not None:
            _blend_rgba_patch(frame_np, cap_patch)
        if brand_patch is not None:
            _blend_rgba_patch(frame_np, brand_patch)
        return frame_np

    make_frame._last_tick = -1
    return VideoClip(make_frame, duration=total_duration)



# ══════════════════════════════════════════════════════════════
#  MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════

def create_video(script: dict, audio_path: str, output_dir: str,
                 image_map: dict = None, video_type: str = "normal",
                 render_device: str | None = None) -> str:
    """
    Assembles the final video.
    image_map for Shorts: {section_id: [path, path, …]}
    image_map for Normal: {section_id: path | None}
    video_type: "normal" | "shorts"
    render_device: "auto" | "gpu" | "cpu" | None (defaults to config.RENDER_DEVICE)
    """
    global W, H, FPS

    # Clear caches when dimensions change
    _font_cache.clear()
    _vignette_cache.clear()
    _caption_patch_cache.clear()
    _brand_patch_cache.clear()

    backend = _resolve_render_backend(render_device)
    use_cuda = backend["use_cuda"]

    # Refresh B-roll constants from config each render (picks up GUI changes)
    global BROLL_INTERVAL, BROLL_XFADE_DUR
    BROLL_INTERVAL  = float(getattr(config, "BROLL_INTERVAL",  10.0))
    BROLL_XFADE_DUR = float(getattr(config, "BROLL_XFADE_DUR",  1.2))

    is_shorts = video_type == "shorts" or script.get("video_type") == "shorts"
    if is_shorts:
        W, H, FPS = config.SHORTS_WIDTH, config.SHORTS_HEIGHT, config.SHORTS_FPS
    else:
        W, H, FPS = config.VIDEO_WIDTH,  config.VIDEO_HEIGHT,  config.VIDEO_FPS

    # ── SHORTS PATH ────────────────────────────────────────────
    if is_shorts:
        print(f"\n   Building Shorts ({W}×{H}, {FPS} fps) …")
        print(f"   → Render backend: {backend['mode'].upper()} ({backend['codec']}, preset={backend['preset']}, cuda_frames={use_cuda})")

        # Per-section image lists — kept section-aware so each visual shows
        # while its own section is narrated (not a blind rotation loop)
        section_shots = []
        for section in script["sections"]:
            sid   = section["id"]
            paths = (image_map or {}).get(sid, [])
            if isinstance(paths, str):
                paths = [paths]   # handle single-path fallback
            shots = []
            for p in paths:
                arr = _load_bg_image(p)
                if arr is not None:
                    shots.append(arr)
            section_shots.append(shots)

        n_loaded = sum(len(s) for s in section_shots)
        if n_loaded == 0:
            print("   ⚠ No images loaded — using animated gradient")

        # ── FIX: Load and validate SRT with clear diagnostics ──
        srt_path = os.path.join(output_dir, "narration.srt")
        captions = _parse_srt(srt_path)
        if captions:
            print(f"   → {len(captions)} caption cues loaded  ✓")
            # Sanity check: do timecodes fit within likely audio duration?
            last_end = max(c["end"] for c in captions)
            print(f"   → Caption range: 0.0s → {last_end:.1f}s")
        else:
            print("   ⚠ 0 caption cues — Shorts will render WITHOUT captions.")
            print("      To fix: delete narration.mp3 + narration.srt and re-run")
            print("      the Narration step, then re-run Video.")

        for s, shots in zip(script["sections"], section_shots):
            print(f"   → section {s['id']}: {len(shots)} image(s)")

        # Attach audio first to know true duration
        audio      = AudioFileClip(audio_path)
        total_dur  = audio.duration
        print(f"   → Audio duration: {total_dur:.1f}s")

        card_paths = []
        for section in script["sections"]:
            paths = (image_map or {}).get(section["id"], [])
            card_paths.append([paths] if isinstance(paths, str) else paths)
        branded_cards = (len(card_paths) == 3 and all(
            len(paths) == 1 and os.path.basename(paths[0]) == f"{index}.png"
            and os.path.isfile(os.path.join(os.path.dirname(paths[0]), f"bg_{index}.png.json"))
            for index, paths in enumerate(card_paths, start=1)))
        final = _build_shorts_clip(section_shots, script["sections"], total_dur, captions, use_cuda=use_cuda, branded_cards=branded_cards)
        final = final.set_audio(audio)

        output_path = os.path.join(output_dir, "final_short.mp4")

    # ── NORMAL PATH ────────────────────────────────────────────
    else:
        sections       = script["sections"]
        total_sections = len(sections)

        # Load SRT captions for burnt-in subtitles
        srt_path = os.path.join(output_dir, "narration.srt")
        captions = _parse_srt(srt_path)
        if captions:
            print(f"   → {len(captions)} SRT cues loaded for normal video subtitles ✓")
        else:
            print("   → No SRT captions — subtitles will be disabled for this render.")

        print(f"   → Render backend: {backend['mode'].upper()} ({backend['codec']}, preset={backend['preset']}, cuda_frames={use_cuda})")
        print(f"\n   Building {total_sections} section clips (B-roll cycling every {BROLL_INTERVAL:.0f}s):")
        clips           = []
        section_start_t = 0.0   # running global timestamp for SRT lookup

        for i, section in enumerate(sections):
            words    = len(section.get("narration", "").split())
            duration = max(8.0, (words / 110) * 60)
            s_type   = section.get("section_type", "content")
            print(f"     [{section['id']:02d}] {section['title']:<42} {duration:5.1f}s  [{s_type}]")

            # Load all B-roll images for this section (list of np arrays)
            bg_images = []
            if image_map:
                raw = image_map.get(section["id"])
                if raw is None:
                    raw = []
                elif isinstance(raw, str):
                    raw = [raw]   # single path → list
                for p in raw:
                    arr = _load_bg_image(p)
                    if arr is not None:
                        bg_images.append(arr)
            if not bg_images:
                print(f"          ⚠ no images for section {section['id']} — gradient fallback")

            clip = _make_clip(section, duration, bg_images, i + 1, total_sections,
                              captions=captions, section_start_t=section_start_t,
                              use_cuda=use_cuda)
            clips.append(clip)
            section_start_t += duration   # advance global timestamp

        print("\n   → Crossfading sections…")
        final = clips[0]
        for clip in clips[1:]:
            final = _crossfade(final, clip, fade_dur=0.7)

        print("   → Attaching narration…")
        audio = AudioFileClip(audio_path)
        if audio.duration > final.duration:
            audio = audio.subclip(0, final.duration)
        else:
            final = final.subclip(0, audio.duration)
        final = final.set_audio(audio)

        output_path = os.path.join(output_dir, "final_video.mp4")

    # ── EXPORT ─────────────────────────────────────────────────
    total_secs = int(final.duration)
    print(f"\n   → Rendering {total_secs // 60}m {total_secs % 60}s video [{backend['codec']}]…")

    try:
        try:
            final.write_videofile(
                output_path,
                fps=FPS,
                codec=backend["codec"],
                audio_codec="aac",
                threads=backend["threads"],
                preset=backend["preset"],
                ffmpeg_params=backend["ffmpeg_params"],
                verbose=False,
                logger=None,
                remove_temp=True,
            )
        except Exception as enc_err:
            if backend["codec"] != "libx264":
                cpu_preset = getattr(config, "RENDER_PRESET", "veryfast") or "veryfast"
                print(f"   ⚠ {backend['codec']} encode failed ({enc_err}) — retrying with CPU libx264…")
                final.write_videofile(
                    output_path,
                    fps=FPS,
                    codec="libx264",
                    audio_codec="aac",
                    threads=4,
                    preset=cpu_preset,
                    ffmpeg_params=["-pix_fmt", "yuv420p"],
                    verbose=False,
                    logger=None,
                    remove_temp=True,
                )
            else:
                raise
    finally:
        try:
            final.close()
        except Exception:
            pass
        if "audio" in locals() and audio is not None:
            try:
                audio.close()
            except Exception:
                pass

    # Clean up any leftover temporary audio files left by MoviePy on Windows
    for item in os.listdir("."):
        if "TEMP_MPY" in item:
            try:
                os.remove(item)
            except Exception:
                pass

    size_mb = os.path.getsize(output_path) // (1024 * 1024)
    print(f"\n   ✅ Video rendered: {output_path} ({size_mb} MB)")
    return output_path
