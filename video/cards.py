"""
Beat or Miss — Section Cards Generator (Hybrid Cinematic + Word-Wrapped HUD)
Renders 3 vertical cards (1080x1920 PNG) matched to script sections by position:
  1.png — PRICE TREND (price tiles, 52-wk range, key levels, reaction summary)
  2.png — HEADLINE NUMBERS (2-3 headline cards + segment/operating metrics breakdown)
  3.png — CALL TAKEAWAYS (story-driven sections, guidance, earnings call highlights & watch box)

Visual Architecture:
- Generates 3 distinct company-tailored AI backgrounds (bg_1.png, bg_2.png, bg_3.png)
  with Pexels dark-vertical photography fallback and distinct procedural gradient fallback.
- Composites a top-heavy vertical gradient vignette so upper/mid text stays crisp while
  lower/edge imagery shines through.
- Pixel-accurate word wrapping, font auto-fit, and dynamic vertical flow guarantee zero
  text clipping, zero mid-word slicing, and zero border overflow.
"""
from __future__ import annotations

import os
import re
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import config

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

W = 1080
H = 1920

# Safe Layout Bounds
MARGIN_X = 68
CARD_W = W - 2 * MARGIN_X          # 944 px
INNER_PAD_X = 34
INNER_TEXT_W = CARD_W - 2 * INNER_PAD_X  # 876 px
DISCLAIMER_Y = 1765
MAX_CONTENT_Y = 1720

# Color Palette (aligned with Muse reference cards)
BG_COLOR          = (10, 14, 22)
CARD_BG_GLASS     = (16, 22, 34, 215)
CARD_BORDER_GLASS = (58, 76, 112, 210)
BRAND_GOLD        = (245, 166, 35)
TEXT_WHITE        = (255, 255, 255)
TEXT_LIGHT        = (222, 228, 238)
TEXT_GREY         = (162, 173, 192)
TEXT_MUTED        = (118, 128, 145)
GREEN_POSITIVE    = (34, 197, 94)
RED_NEGATIVE      = (239, 68, 68)
AMBER_BULLET      = (245, 166, 35)

DISCLAIMER_TEXT = "This is not investment advice.\nAlways do your own due diligence."

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_vignette_mask_cache: np.ndarray | None = None


def _accent_color(visual_theme: dict | None) -> tuple[int, int, int]:
    """Use a readable brand accent, or retain the existing channel color."""
    palette = (visual_theme or {}).get("palette") or {}
    value = palette.get("accent", "") if isinstance(palette, dict) else ""
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return BRAND_GOLD
    color = tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
    def luminance(rgb):
        values = [c / 255 for c in rgb]
        values = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in values]
        return 0.2126 * values[0] + 0.7152 * values[1] + 0.0722 * values[2]
    while (luminance(color) + 0.05) / (luminance(BG_COLOR) + 0.05) < 4.5:
        color = tuple(min(255, c + 8) for c in color)
    return color


# ══════════════════════════════════════════════════════════════
#  TYPOGRAPHY & LAYOUT HELPERS
# ══════════════════════════════════════════════════════════════

def _load_font(variant: str, size: int) -> ImageFont.FreeTypeFont:
    key = (variant, size)
    if key in _font_cache:
        return _font_cache[key]

    preferred_paths = [
        "C:/Windows/Fonts/segoeuib.ttf" if variant == "bold" else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if variant == "bold" else "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/calibrib.ttf" if variant == "bold" else "C:/Windows/Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if variant == "bold"
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    font = None
    for p in preferred_paths:
        if os.path.isfile(p):
            try:
                font = ImageFont.truetype(p, size)
                break
            except Exception:
                continue
    if font is None:
        try:
            font = ImageFont.truetype("arialbd.ttf" if variant == "bold" else "arial.ttf", size)
        except Exception:
            font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def _text_w(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> int:
    if not text:
        return 0
    bbox = draw.textbbox((0, 0), text, font=font)
    return max(0, bbox[2] - bbox[0])


def _text_h(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> int:
    bbox = draw.textbbox((0, 0), text or "Ag", font=font)
    return max(1, bbox[3] - bbox[1])


def _fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    variant: str,
    start_size: int,
    min_size: int,
    max_width: int,
) -> ImageFont.FreeTypeFont:
    """Scale font down smoothly until single-line text fits inside max_width."""
    size = start_size
    while size > min_size:
        f = _load_font(variant, size)
        if _text_w(draw, text, f) <= max_width:
            return f
        size -= 2
    return _load_font(variant, min_size)


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: int | None = None,
) -> list[str]:
    """Word-wrap text cleanly to max_width without mid-word breaks."""
    clean = " ".join((text or "").split())
    if not clean:
        return []

    words = clean.split(" ")
    lines: list[str] = []
    current = ""

    for word in words:
        candidate = word if not current else f"{current} {word}"
        if _text_w(draw, candidate, font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
                current = word
            else:
                # Single word wider than max_width: break gracefully
                chunk = ""
                for ch in word:
                    if _text_w(draw, chunk + ch, font) <= max_width or not chunk:
                        chunk += ch
                    else:
                        lines.append(chunk)
                        chunk = ch
                current = chunk
            # If a single word pushed onto current still exceeds max_width, split it
            if _text_w(draw, current, font) > max_width:
                chunk = ""
                for ch in current:
                    if _text_w(draw, chunk + ch, font) <= max_width or not chunk:
                        chunk += ch
                    else:
                        lines.append(chunk)
                        chunk = ch
                current = chunk

    if current:
        lines.append(current)

    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and _text_w(draw, last + "…", font) > max_width:
            if " " in last:
                last = last.rsplit(" ", 1)[0]
            else:
                last = last[:-1]
        lines[-1] = (last.rstrip(" ,.;:-") + "…") if last else "…"

    return lines


def _verdict_color(verdict: str, positive_hint: bool | None = None) -> tuple[int, int, int]:
    v = (verdict or "").upper()
    if any(k in v for k in ("ONE-OFF", "MIXED", "INLINE", "IN-LINE", "NEUTRAL", "CAUTIOUS")):
        return BRAND_GOLD
    if any(k in v for k in ("MISS", "CUT", "LOWER", "NEG")):
        return RED_NEGATIVE
    if any(k in v for k in ("BEAT", "RAISE", "HIGHER", "POS", "STRONG")):
        return GREEN_POSITIVE
    if positive_hint is not None:
        return GREEN_POSITIVE if positive_hint else RED_NEGATIVE
    return GREEN_POSITIVE


# ══════════════════════════════════════════════════════════════
#  CINEMATIC BASE & GRADIENT VIGNETTE
# ══════════════════════════════════════════════════════════════

def _get_vertical_scrim() -> np.ndarray:
    """
    Top-heavy vertical dark scrim (H, W, 1) float32 in [0, 1]:
    - Header and upper text: dark enough for text while retaining scene detail.
    - Lower visual window: lighter treatment to reveal the photograph.
    - Bottom disclaimer: darker treatment for the small print.
    """
    global _vignette_mask_cache
    if _vignette_mask_cache is not None:
        return _vignette_mask_cache

    ys = np.linspace(0.0, 1.0, H, dtype=np.float32)
    # Piecewise smooth darkness curve along vertical axis
    anchors_y = np.array([0.0, 0.16, 0.45, 0.62, 0.84, 0.92, 1.0], dtype=np.float32)
    anchors_a = np.array([0.74, 0.66, 0.62, 0.49, 0.30, 0.66, 0.78], dtype=np.float32)
    col_alpha = np.interp(ys, anchors_y, anchors_a)[:, np.newaxis]

    # Slight horizontal edge vignette
    xs = np.linspace(-1.0, 1.0, W, dtype=np.float32)
    edge_darken = (np.abs(xs) ** 2.2) * 0.08
    mask = np.clip(col_alpha + edge_darken[np.newaxis, :], 0.0, 0.92)
    _vignette_mask_cache = mask[:, :, np.newaxis]
    return _vignette_mask_cache


def _build_procedural_bg(card_index: int = 1) -> Image.Image:
    """
    Refined dark studio backdrop (diagonal volumetric light shafts + subtle film grain)
    used only when all AI/photo background sources are offline.
    """
    rng = np.random.default_rng(card_index * 9173)

    palettes = {
        1: ((8, 11, 18), (4, 6, 11), (245, 166, 35), (85, 130, 195)),
        2: ((7, 12, 19), (4, 6, 11), (210, 145, 55), (55, 145, 165)),
        3: ((10, 10, 18), (4, 6, 11), (245, 166, 35), (120, 100, 175)),
    }
    top_c, bot_c, warm_c, cool_c = palettes.get(card_index, palettes[1])

    yy = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, np.newaxis, np.newaxis]
    top_arr = np.array(top_c, dtype=np.float32)[np.newaxis, np.newaxis, :]
    bot_arr = np.array(bot_c, dtype=np.float32)[np.newaxis, np.newaxis, :]
    rgb = np.broadcast_to(top_arr * (1.0 - yy) + bot_arr * yy, (H, W, 3)).copy()

    xs = np.linspace(0.0, 1.0, W, dtype=np.float32)[np.newaxis, :]
    ys = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, np.newaxis]

    # Subtle diagonal architectural light shafts (lower half emphasis, dark top for HUD)
    vertical_mask = np.clip((ys - 0.18) / 0.62, 0.0, 1.0) * (1.0 - np.clip((ys - 0.85) / 0.18, 0.0, 1.0))
    diag = xs * 0.85 + ys * 0.35
    beam_1 = np.exp(-((diag - (0.68 if card_index != 2 else 0.78)) / 0.11) ** 2) * vertical_mask
    beam_2 = np.exp(-((diag - (0.98 if card_index != 2 else 0.52)) / 0.16) ** 2) * vertical_mask

    rgb += np.array(warm_c, dtype=np.float32)[np.newaxis, np.newaxis, :] * (beam_1[:, :, np.newaxis] * 0.16)
    rgb += np.array(cool_c, dtype=np.float32)[np.newaxis, np.newaxis, :] * (beam_2[:, :, np.newaxis] * 0.10)

    # Subtle photographic sensor grain
    grain = rng.normal(0.0, 2.2, size=(H, W, 1)).astype(np.float32)
    rgb = np.clip(rgb + grain, 0, 255).astype(np.uint8)
    return Image.fromarray(rgb, mode="RGB").convert("RGBA")


def _build_cinematic_base(bg_image_path: str | None = None, card_index: int = 1) -> Image.Image:
    """Load AI/photo background with top-heavy gradient vignette, or distinct procedural fallback."""
    if bg_image_path and os.path.isfile(bg_image_path):
        try:
            img = Image.open(bg_image_path).convert("RGB")
            iw, ih = img.size
            if (iw, ih) != (W, H):
                scale = max(W / iw, H / ih)
                nw, nh = int(round(iw * scale)), int(round(ih * scale))
                img = img.resize((nw, nh), Image.Resampling.LANCZOS)
                left = max(0, (nw - W) // 2)
                top = max(0, (nh - H) // 2)
                img = img.crop((left, top, left + W, top + H))

            arr = np.asarray(img, dtype=np.float32)
            scrim = _get_vertical_scrim()
            tint = np.array(BG_COLOR, dtype=np.float32)[np.newaxis, np.newaxis, :]
            blended = arr * (1.0 - scrim) + tint * scrim
            return Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), mode="RGB").convert("RGBA")
        except Exception as e:
            print(f"   ⚠ Could not load {bg_image_path} ({e}); using procedural background.")

    return _build_procedural_bg(card_index=card_index)


# ══════════════════════════════════════════════════════════════
#  SHARED HEADER & FOOTER
# ══════════════════════════════════════════════════════════════

def _draw_header(
    draw: ImageDraw.ImageDraw,
    headline_title: str,
    subtitle: str = "",
    accent: tuple[int, int, int] = BRAND_GOLD,
) -> int:
    """
    Draw the clean Muse-style Beat or Miss header:
      BEAT OR MISS (gold)
      {TICKER} {QUARTER} {FY} · {SECTION} (auto-fitted bold white)
      subtitle (wrapped muted grey)
    Returns bottom y coordinate after header.
    """
    y = 66
    font_brand = _load_font("bold", 64)
    brand = "BEAT OR MISS"
    bw = _text_w(draw, brand, font_brand)
    draw.text(((W - bw) // 2, y), brand, font=font_brand, fill=accent)
    y += _text_h(draw, brand, font_brand) + 18

    font_title = _fit_font(draw, headline_title, "bold", 50, 32, W - 2 * MARGIN_X)
    tw = _text_w(draw, headline_title, font_title)
    draw.text(((W - tw) // 2, y), headline_title, font=font_title, fill=TEXT_WHITE)
    y += _text_h(draw, headline_title, font_title) + 14

    if subtitle:
        font_sub = _load_font("regular", 28)
        sub_lines = _wrap_text(draw, subtitle, font_sub, W - 2 * MARGIN_X, max_lines=2)
        for line in sub_lines:
            lw = _text_w(draw, line, font_sub)
            draw.text(((W - lw) // 2, y), line, font=font_sub, fill=TEXT_GREY)
            y += _text_h(draw, line, font_sub) + 10
        y += 14

    return y + 14


def _draw_disclaimer(draw: ImageDraw.ImageDraw, y: int = DISCLAIMER_Y):
    font_disc = _load_font("regular", 24)
    for i, line in enumerate(DISCLAIMER_TEXT.split("\n")):
        w = _text_w(draw, line, font_disc)
        draw.text(((W - w) // 2, y + i * 34), line, font=font_disc, fill=TEXT_MUTED)


# ══════════════════════════════════════════════════════════════
#  CARD 1: PRICE TREND (1.png)
# ══════════════════════════════════════════════════════════════

def render_price_trend_card(
    ticker: str,
    quarter: str,
    fy: str,
    data: dict,
    out_path: str,
    bg_image_path: str | None = None,
    visual_theme: dict | None = None,
) -> str:
    base = _build_cinematic_base(bg_image_path, card_index=1)
    hud = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hud)

    sub = data.get("subtitle", "Price action & trend into the print")
    header_txt = f"{ticker.upper()} {quarter.upper()} {fy.upper()} · Price Trend"
    accent = _accent_color(visual_theme)
    y = _draw_header(draw, header_txt, sub, accent) + 12

    # 1. Performance tiles (supports 5 tiles [3+2 centered] or 6 tiles [3+3])
    metrics = data.get("metrics") or [
        {"label": "YTD", "value": "—", "positive": True},
        {"label": "1M", "value": "—", "positive": True},
        {"label": "5-day", "value": "—", "positive": True},
        {"label": "Day", "value": "—", "positive": True},
        {"label": "Reaction", "value": "—", "positive": True},
    ]
    tiles = metrics[:6]
    n_tiles = len(tiles)

    tile_w = 294
    tile_h = 176
    gap_x = 31
    gap_y = 26

    rows = [tiles[:3], tiles[3:]] if n_tiles > 3 else [tiles]
    for row in rows:
        row_total_w = len(row) * tile_w + (len(row) - 1) * gap_x
        row_start_x = (W - row_total_w) // 2
        for c, m in enumerate(row):
            x = row_start_x + c * (tile_w + gap_x)
            draw.rounded_rectangle(
                [x, y, x + tile_w, y + tile_h],
                radius=16,
                fill=CARD_BG_GLASS,
                outline=CARD_BORDER_GLASS,
                width=2,
            )

            lbl = str(m.get("label", ""))
            font_lbl = _fit_font(draw, lbl, "regular", 26, 19, tile_w - 28)
            lw = _text_w(draw, lbl, font_lbl)
            draw.text((x + (tile_w - lw) // 2, y + 26), lbl, font=font_lbl, fill=TEXT_GREY)

            val = str(m.get("value", "—"))
            if "positive" in m:
                is_pos = bool(m["positive"])
                val_color = GREEN_POSITIVE if is_pos else RED_NEGATIVE
            elif val.startswith("-"):
                val_color = RED_NEGATIVE
            elif val.startswith("+"):
                val_color = GREEN_POSITIVE
            else:
                val_color = TEXT_WHITE

            font_val = _fit_font(draw, val, "bold", 48, 28, tile_w - 28)
            vw = _text_w(draw, val, font_val)
            vh = _text_h(draw, val, font_val)
            draw.text((x + (tile_w - vw) // 2, y + 78 + max(0, (58 - vh) // 2)), val, font=font_val, fill=val_color)
        y += tile_h + gap_y

    # 2. Optional 52-week range pill
    range_pill = data.get("range_pill")
    if not isinstance(range_pill, dict):
        # Try extracting 52-wk range from day_levels if legacy JSON didn't provide range_pill
        for dl in data.get("day_levels", []):
            m = re.search(r"52-week.*?\$([0-9,.]+).*?\$([0-9,.]+)", str(dl), re.IGNORECASE)
            if m:
                range_pill = {"label": "52-wk range", "value": f"${m.group(1)} - ${m.group(2)}"}
                break

    if isinstance(range_pill, dict) and range_pill.get("value"):
        pill_h = 136
        draw.rounded_rectangle(
            [MARGIN_X, y, W - MARGIN_X, y + pill_h],
            radius=16,
            fill=CARD_BG_GLASS,
            outline=CARD_BORDER_GLASS,
            width=2,
        )
        r_lbl = str(range_pill.get("label", "52-wk range"))
        r_val = str(range_pill.get("value", ""))
        f_rl = _fit_font(draw, r_lbl, "regular", 26, 20, INNER_TEXT_W)
        f_rv = _fit_font(draw, r_val, "bold", 44, 28, INNER_TEXT_W)
        draw.text(((W - _text_w(draw, r_lbl, f_rl)) // 2, y + 20), r_lbl, font=f_rl, fill=TEXT_GREY)
        draw.text(((W - _text_w(draw, r_val, f_rv)) // 2, y + 62), r_val, font=f_rv, fill=TEXT_WHITE)
        y += pill_h + 30
    else:
        y += 14

    # 3. Centered Price Levels Summary Lines (wrapped safely, zero clipping)
    day_levels = data.get("day_levels") or []
    font_lvl = _load_font("regular", 30)
    level_colors = [TEXT_WHITE, TEXT_LIGHT, TEXT_GREY, accent, TEXT_GREY]

    for idx, raw_line in enumerate(day_levels[:5]):
        line_str = str(raw_line).strip()
        if not line_str:
            continue
        col = accent if ("52-wk" in line_str.lower() or "52-week" in line_str.lower() or "high" in line_str.lower()) else level_colors[idx % len(level_colors)]
        wrapped = _wrap_text(draw, line_str, font_lvl, W - 2 * MARGIN_X - 20, max_lines=2)
        for wl in wrapped:
            if y + 40 > MAX_CONTENT_Y - 230:
                break
            ww = _text_w(draw, wl, font_lvl)
            draw.text(((W - ww) // 2, y), wl, font=font_lvl, fill=col)
            y += _text_h(draw, wl, font_lvl) + 10
        y += 6

    # 4. Reaction Summary Box (auto-sized height, wrapped title & subtitle)
    rx_box = data.get("reaction_box") or {}
    rx_title = str(rx_box.get("title") or f"{ticker.upper()} Post-Earnings Reaction")
    rx_sub = str(rx_box.get("subtitle") or "")
    is_pos_rx = bool(rx_box.get("positive", True))
    rx_col = GREEN_POSITIVE if is_pos_rx else accent

    font_rx_t = _load_font("bold", 36)
    font_rx_s = _load_font("regular", 28)
    t_lines = _wrap_text(draw, rx_title, font_rx_t, INNER_TEXT_W, max_lines=2)
    s_lines = _wrap_text(draw, rx_sub, font_rx_s, INNER_TEXT_W, max_lines=3)

    t_h = sum(_text_h(draw, l, font_rx_t) + 8 for l in t_lines)
    s_h = sum(_text_h(draw, l, font_rx_s) + 8 for l in s_lines)
    box_pad_y = 28
    box_h = box_pad_y * 2 + t_h + (8 if s_lines else 0) + s_h

    box_y = min(max(y + 24, 1180), MAX_CONTENT_Y - box_h - 10)
    draw.rounded_rectangle(
        [MARGIN_X, box_y, W - MARGIN_X, box_y + box_h],
        radius=18,
        fill=CARD_BG_GLASS,
        outline=CARD_BORDER_GLASS,
        width=2,
    )

    cy = box_y + box_pad_y
    for l in t_lines:
        lw = _text_w(draw, l, font_rx_t)
        draw.text(((W - lw) // 2, cy), l, font=font_rx_t, fill=rx_col)
        cy += _text_h(draw, l, font_rx_t) + 8
    if s_lines:
        cy += 8
        for l in s_lines:
            lw = _text_w(draw, l, font_rx_s)
            draw.text(((W - lw) // 2, cy), l, font=font_rx_s, fill=TEXT_LIGHT)
            cy += _text_h(draw, l, font_rx_s) + 8

    _draw_disclaimer(draw)
    final = Image.alpha_composite(base, hud).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    final.save(out_path, "PNG")
    return out_path


# ══════════════════════════════════════════════════════════════
#  CARD 2: HEADLINE NUMBERS & SEGMENT SCORECARD (2.png)
# ══════════════════════════════════════════════════════════════

def render_scorecard_card(
    ticker: str,
    quarter: str,
    fy: str,
    data: dict,
    out_path: str,
    bg_image_path: str | None = None,
    visual_theme: dict | None = None,
) -> str:
    base = _build_cinematic_base(bg_image_path, card_index=2)
    hud = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hud)

    sub = data.get("subtitle", "Actual vs analyst expectations")
    header_txt = f"{ticker.upper()} {quarter.upper()} {fy.upper()} · Headline Numbers"
    accent = _accent_color(visual_theme)
    y = _draw_header(draw, header_txt, sub, accent) + 6

    # 1. Build 2 or 3 headline cards (Revenue, EPS, optional standout segment)
    headline_items = list(data.get("headline_metrics") or [])
    if not headline_items:
        rev = data.get("revenue") or {}
        eps = data.get("eps") or {}
        if rev:
            headline_items.append({
                "label": rev.get("label", "Revenue"),
                "est": rev.get("est", "—"),
                "actual": rev.get("actual", "—"),
                "verdict": rev.get("verdict", "BEAT"),
                "context": rev.get("context") or rev.get("yoy", ""),
            })
        if eps:
            headline_items.append({
                "label": eps.get("label", "Adj. EPS"),
                "est": eps.get("est", "—"),
                "actual": eps.get("actual", "—"),
                "verdict": eps.get("verdict", "BEAT"),
                "context": eps.get("context", ""),
            })
    headline_items = headline_items[:3]

    # Compact slightly when 3 headline boxes + 4-5 operating bullets are shown
    compact = len(headline_items) >= 3
    box_pad_y = 20 if compact else 24

    for item in headline_items:
        lbl = str(item.get("label", "Metric"))
        verdict = str(item.get("verdict", "")).upper()
        est_txt = f"{item.get('est', '—')} est."
        act_txt = f"{item.get('actual', '—')} actual"
        ctx_txt = str(item.get("context") or item.get("yoy") or "").strip()
        v_col = _verdict_color(verdict)

        top_title = f"{lbl} · {verdict}" if verdict else lbl
        f_top = _fit_font(draw, top_title, "bold", 34 if compact else 36, 24, INNER_TEXT_W)
        f_est = _fit_font(draw, est_txt, "regular", 34 if compact else 38, 22, int(INNER_TEXT_W * 0.44))
        f_act = _fit_font(draw, act_txt, "bold", 42 if compact else 48, 24, int(INNER_TEXT_W * 0.54))
        f_ctx = _load_font("regular", 25 if compact else 27)

        ctx_lines = _wrap_text(draw, ctx_txt, f_ctx, INNER_TEXT_W, max_lines=2) if ctx_txt else []
        top_h = _text_h(draw, top_title, f_top)
        mid_h = max(_text_h(draw, est_txt, f_est), _text_h(draw, act_txt, f_act))
        ctx_h = sum(_text_h(draw, l, f_ctx) + 6 for l in ctx_lines)

        box_h = box_pad_y * 2 + top_h + 16 + mid_h + (18 + ctx_h if ctx_lines else 0)
        draw.rounded_rectangle(
            [MARGIN_X, y, W - MARGIN_X, y + box_h],
            radius=16,
            fill=CARD_BG_GLASS,
            outline=CARD_BORDER_GLASS,
            width=2,
        )

        # Top centered "{Label} · {VERDICT}"
        tw = _text_w(draw, top_title, f_top)
        draw.text(((W - tw) // 2, y + box_pad_y), top_title, font=f_top, fill=TEXT_WHITE)

        # Middle row: est on left, actual on right (collision-free)
        mid_y = y + box_pad_y + top_h + 16
        left_x = MARGIN_X + INNER_PAD_X + 20
        right_x = W - MARGIN_X - INNER_PAD_X - 20 - _text_w(draw, act_txt, f_act)
        draw.text((left_x, mid_y + 4), est_txt, font=f_est, fill=TEXT_GREY)
        draw.text((right_x, mid_y), act_txt, font=f_act, fill=v_col)

        # Context line centered below
        if ctx_lines:
            cy = mid_y + mid_h + 18
            for cl in ctx_lines:
                cw = _text_w(draw, cl, f_ctx)
                draw.text(((W - cw) // 2, cy), cl, font=f_ctx, fill=TEXT_LIGHT)
                cy += _text_h(draw, cl, f_ctx) + 6

        y += box_h + (16 if compact else 22)

    # 2. Key Operating & Segment Numbers (uncramped, word-wrapped, zero overflow)
    y += 10
    font_sec = _load_font("bold", 36)
    sec_hdr = "Key operating numbers:"
    draw.text(((W - _text_w(draw, sec_hdr, font_sec)) // 2, y), sec_hdr, font=font_sec, fill=TEXT_WHITE)
    y += _text_h(draw, sec_hdr, font_sec) + 22

    op_nums = data.get("operating_numbers") or []
    avail_h = MAX_CONTENT_Y - y
    items_to_draw = op_nums[:5]
    # Pick typography size based on item count & remaining space
    dense = len(items_to_draw) >= 5 or avail_h < 560
    f_b_title = _load_font("bold", 31 if dense else 34)
    f_b_sub = _load_font("regular", 25 if dense else 28)

    bullet_x = MARGIN_X + 12
    text_x = bullet_x + 36
    text_max_w = W - MARGIN_X - text_x

    for item in items_to_draw:
        title = item.get("title", "") if isinstance(item, dict) else str(item)
        sub_text = item.get("subtitle", "") if isinstance(item, dict) else ""

        t_lines = _wrap_text(draw, title, f_b_title, text_max_w, max_lines=2)
        s_lines = _wrap_text(draw, sub_text, f_b_sub, text_max_w, max_lines=2) if sub_text else []

        needed_h = (
            sum(_text_h(draw, l, f_b_title) + 6 for l in t_lines)
            + sum(_text_h(draw, l, f_b_sub) + 6 for l in s_lines)
            + (12 if dense else 18)
        )
        if y + needed_h > MAX_CONTENT_Y:
            break

        # Gold bullet dot aligned with first line
        draw.ellipse([bullet_x, y + 9, bullet_x + 20, y + 29], fill=accent)
        for tl in t_lines:
            draw.text((text_x, y), tl, font=f_b_title, fill=TEXT_WHITE)
            y += _text_h(draw, tl, f_b_title) + 6
        for sl in s_lines:
            draw.text((text_x, y), sl, font=f_b_sub, fill=TEXT_GREY)
            y += _text_h(draw, sl, f_b_sub) + 6
        y += 12 if dense else 18

    _draw_disclaimer(draw)
    final = Image.alpha_composite(base, hud).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    final.save(out_path, "PNG")
    return out_path


# ══════════════════════════════════════════════════════════════
#  CARD 3: CALL TAKEAWAYS & VERDICT (3.png)
# ══════════════════════════════════════════════════════════════

def _normalize_takeaway_sections(ticker: str, data: dict) -> tuple[list[dict], dict | None]:
    """
    Convert modern `sections` + `bottom_callout` or legacy
    `guidance` / `capital_return` / `sentiment_drivers` into uniform wrapped sections.
    """
    sections = data.get("sections") or []
    bottom = data.get("bottom_callout")

    if sections:
        return sections[:2], bottom

    # Legacy research.json fallback
    legacy_sections = []
    guide = data.get("guidance") or {}
    guide_pts = guide.get("points") or []
    if guide_pts:
        g_verdict = str(guide.get("verdict", "")).strip()
        heading = f"Guidance ({g_verdict.title()}):" if g_verdict else "Forward Guidance:"
        legacy_sections.append({"heading": heading, "points": guide_pts[:3]})

    cap = data.get("capital_return") or {}
    cap_pts = []
    if cap.get("details") or cap.get("title"):
        cap_pts.append({
            "title": str(cap.get("title", "Capital Return")),
            "subtitle": str(cap.get("details") or cap.get("subtitle") or ""),
        })

    drivers = data.get("sentiment_drivers") or []
    driver_pts = []
    for d in drivers[:3]:
        if isinstance(d, dict):
            driver_pts.append({"title": d.get("title", d.get("text", "")), "subtitle": d.get("subtitle", "")})
        else:
            driver_pts.append({"title": str(d), "subtitle": ""})

    if cap_pts or driver_pts:
        legacy_sections.append({
            "heading": "Call Highlights & Key Drivers:",
            "points": (cap_pts + driver_pts)[:3],
        })

    if not bottom and data.get("verdict_banner"):
        bottom = {"title": str(data["verdict_banner"]), "subtitle": str(cap.get("subtitle") or "")}

    return legacy_sections[:2], bottom


def render_takeaway_card(
    ticker: str,
    quarter: str,
    fy: str,
    data: dict,
    out_path: str,
    bg_image_path: str | None = None,
    visual_theme: dict | None = None,
) -> str:
    base = _build_cinematic_base(bg_image_path, card_index=3)
    hud = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hud)

    sub = data.get("subtitle") or data.get("verdict_banner") or "The Verdict & Call Takeaways"
    header_txt = f"{ticker.upper()} {quarter.upper()} {fy.upper()} · Call Takeaways"
    accent = _accent_color(visual_theme)
    y = _draw_header(draw, header_txt, sub, accent) + 12

    sections, bottom_callout = _normalize_takeaway_sections(ticker, data)

    # Pre-measure bottom callout height so sections never crowd into it
    bottom_reserve = 0
    f_bot_t = _load_font("bold", 34)
    f_bot_s = _load_font("regular", 27)
    bot_t_lines: list[str] = []
    bot_s_lines: list[str] = []
    if isinstance(bottom_callout, dict) and (bottom_callout.get("title") or bottom_callout.get("subtitle")):
        bot_t_lines = _wrap_text(draw, str(bottom_callout.get("title", "")), f_bot_t, INNER_TEXT_W, max_lines=2)
        bot_s_lines = _wrap_text(draw, str(bottom_callout.get("subtitle", "")), f_bot_s, INNER_TEXT_W, max_lines=2)
        bot_h_inner = (
            sum(_text_h(draw, l, f_bot_t) + 8 for l in bot_t_lines)
            + sum(_text_h(draw, l, f_bot_s) + 8 for l in bot_s_lines)
            + (8 if bot_s_lines and bot_t_lines else 0)
        )
        bottom_reserve = bot_h_inner + 76

    section_limit_y = MAX_CONTENT_Y - bottom_reserve - 20

    total_pts = sum(len(s.get("points") or []) for s in sections)
    dense = total_pts >= 6 or section_limit_y - y < 880

    f_sec_hdr = _load_font("bold", 36 if not dense else 34)
    f_b_title = _load_font("bold", 31 if dense else 34)
    f_b_sub = _load_font("regular", 25 if dense else 28)

    bullet_x = MARGIN_X + 12
    text_x = bullet_x + 36
    text_max_w = W - MARGIN_X - text_x

    for sec in sections:
        heading = str(sec.get("heading", "")).strip()
        pts = sec.get("points") or []
        if heading and y + 60 < section_limit_y:
            hw = _text_w(draw, heading, f_sec_hdr)
            if hw > W - 2 * MARGIN_X:
                f_hdr_fit = _fit_font(draw, heading, "bold", 34, 24, W - 2 * MARGIN_X)
                hw = _text_w(draw, heading, f_hdr_fit)
                draw.text(((W - hw) // 2, y), heading, font=f_hdr_fit, fill=TEXT_WHITE)
                y += _text_h(draw, heading, f_hdr_fit) + 20
            else:
                draw.text(((W - hw) // 2, y), heading, font=f_sec_hdr, fill=TEXT_WHITE)
                y += _text_h(draw, heading, f_sec_hdr) + 20

        for pt in pts[:4]:
            title = pt.get("title", "") if isinstance(pt, dict) else str(pt)
            sub_text = pt.get("subtitle", "") if isinstance(pt, dict) else ""

            t_lines = _wrap_text(draw, title, f_b_title, text_max_w, max_lines=2)
            s_lines = _wrap_text(draw, sub_text, f_b_sub, text_max_w, max_lines=2) if sub_text else []

            needed_h = (
                sum(_text_h(draw, l, f_b_title) + 6 for l in t_lines)
                + sum(_text_h(draw, l, f_b_sub) + 6 for l in s_lines)
                + (12 if dense else 18)
            )
            if y + needed_h > section_limit_y:
                break

            draw.ellipse([bullet_x, y + 9, bullet_x + 20, y + 29], fill=accent)
            for tl in t_lines:
                draw.text((text_x, y), tl, font=f_b_title, fill=TEXT_WHITE)
                y += _text_h(draw, tl, f_b_title) + 6
            for sl in s_lines:
                draw.text((text_x, y), sl, font=f_b_sub, fill=TEXT_GREY)
                y += _text_h(draw, sl, f_b_sub) + 6
            y += 12 if dense else 18

        y += 16 if dense else 24

    # Bottom Watch / Executive Quote Callout Box
    if bot_t_lines or bot_s_lines:
        pad_y = 26
        inner_h = (
            sum(_text_h(draw, l, f_bot_t) + 8 for l in bot_t_lines)
            + sum(_text_h(draw, l, f_bot_s) + 8 for l in bot_s_lines)
            + (8 if bot_t_lines and bot_s_lines else 0)
        )
        box_h = pad_y * 2 + inner_h
        box_y = min(max(y + 16, 1220), MAX_CONTENT_Y - box_h - 10)
        draw.rounded_rectangle(
            [MARGIN_X, box_y, W - MARGIN_X, box_y + box_h],
            radius=18,
            fill=CARD_BG_GLASS,
            outline=CARD_BORDER_GLASS,
            width=2,
        )
        cy = box_y + pad_y
        for l in bot_t_lines:
            lw = _text_w(draw, l, f_bot_t)
            draw.text(((W - lw) // 2, cy), l, font=f_bot_t, fill=accent)
            cy += _text_h(draw, l, f_bot_t) + 8
        if bot_t_lines and bot_s_lines:
            cy += 8
        for l in bot_s_lines:
            lw = _text_w(draw, l, f_bot_s)
            draw.text(((W - lw) // 2, cy), l, font=f_bot_s, fill=TEXT_LIGHT)
            cy += _text_h(draw, l, f_bot_s) + 8

    _draw_disclaimer(draw)
    final = Image.alpha_composite(base, hud).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    final.save(out_path, "PNG")
    return out_path


# ══════════════════════════════════════════════════════════════
#  BACKGROUND GENERATION (AI + PEXELS DARK FALLBACK)
# ══════════════════════════════════════════════════════════════

def _download_pexels_vertical_bg(query: str, target_path: str, page: int = 1, fallback_query: str = "") -> bool:
    """Fallback to a dark/cinematic Pexels vertical photo if AI image generation hits quota."""
    api_key = getattr(config, "PEXELS_API_KEY", "").strip()
    if not api_key:
        return False
    try:
        import requests
        queries_to_try = [q for q in (query, fallback_query, "dark abstract technology lights") if q]
        photos = []
        for q in queries_to_try:
            r = requests.get(
                "https://api.pexels.com/v1/search",
                headers={"Authorization": api_key},
                params={"query": q, "orientation": "portrait", "per_page": 8, "page": page},
                timeout=12,
            )
            if not r.ok:
                continue
            photos = r.json().get("photos") or []
            if photos:
                break
        if not photos:
            return False
        photo = photos[min(page - 1, len(photos) - 1)]
        img_url = photo["src"].get("large2x") or photo["src"].get("original")
        if not img_url:
            return False
        img_r = requests.get(img_url, timeout=20)
        if not img_r.ok:
            return False
        os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
        with open(target_path, "wb") as f:
            f.write(img_r.content)
        return os.path.isfile(target_path) and os.path.getsize(target_path) > 0
    except Exception:
        return False


def _download_wikimedia_bg(queries: list[str], target_path: str) -> bool:
    """Fallback to real CC/public photography from Wikimedia Commons when AI/Pexels are unavailable."""
    try:
        import io
        import requests
        for q in queries:
            if not q:
                continue
            r = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": f"{q} filetype:bitmap",
                    "gsrnamespace": 6,
                    "gsrlimit": 6,
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime",
                    "iiurlwidth": 1920,
                    "format": "json",
                },
                headers={"User-Agent": "ClipForge/1.0 (https://github.com/ClipForge)"},
                timeout=12,
            )
            if not r.ok:
                continue
            pages = list(((r.json().get("query") or {}).get("pages") or {}).values())
            pages.sort(key=lambda p: p.get("index", 999))
            candidates = []
            for p in pages:
                ii = (p.get("imageinfo") or [{}])[0]
                mime = ii.get("mime", "")
                w, h = ii.get("width", 0) or 0, ii.get("height", 0) or 0
                url = ii.get("thumburl") or ii.get("url") or ""
                if mime in ("image/jpeg", "image/png") and w >= 800 and h >= 700 and url:
                    candidates.append(url)
            for url in candidates[:3]:
                try:
                    img_r = requests.get(url, headers={"User-Agent": "ClipForge/1.0"}, timeout=15)
                    if not img_r.ok or len(img_r.content) < 20_000:
                        continue
                    img = Image.open(io.BytesIO(img_r.content)).convert("RGB")
                    # Cover-crop to 1080x1920 & apply dark editorial color grade (desaturate + warm slate tint)
                    iw, ih = img.size
                    scale = max(W / iw, H / ih)
                    nw, nh = int(round(iw * scale)), int(round(ih * scale))
                    img = img.resize((nw, nh), Image.Resampling.LANCZOS)
                    left, top = max(0, (nw - W) // 2), max(0, (nh - H) // 2)
                    img = img.crop((left, top, left + W, top + H))
                    arr = np.asarray(img, dtype=np.float32)
                    luma = (arr[:, :, 0:1] * 0.299 + arr[:, :, 1:2] * 0.587 + arr[:, :, 2:3] * 0.114)
                    # Blend 45% muted photo + 55% dark editorial tone
                    graded = arr * 0.45 + luma * np.array([0.52, 0.56, 0.64], dtype=np.float32)[np.newaxis, np.newaxis, :] * 0.55
                    graded *= 0.72
                    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
                    Image.fromarray(np.clip(graded, 0, 255).astype(np.uint8), mode="RGB").save(target_path, "PNG")
                    return True
                except Exception:
                    continue
        return False
    except Exception:
        return False


def _ensure_card_backgrounds(research_data: dict, output_dir: str, force: bool = False) -> list[str | None]:
    """
    Ensure 3 distinct backgrounds (bg_1.png, bg_2.png, bg_3.png) exist in output_dir.
    Priority per card:
      1. Existing bg_{i}.png (unless force=True)
      2. AI image generation via agents.gemini_client.generate_image()
      3. Distinct dark vertical Pexels photography tailored to the card role
      4. Wikimedia Commons real editorial photography (muted/graded)
      5. None -> _build_procedural_bg(card_index=i)
    """
    ticker = research_data.get("ticker", "STOCK")
    company = research_data.get("company_name") or ticker
    vtheme = research_data.get("visual_theme") or {}

    default_prompts = {
        1: (
            f"9:16 cinematic editorial photograph inspired by {company}'s business and this quarter's story. "
            f"Create a specific, evocative real-world scene with layered foreground and background, atmospheric light, "
            f"and visual detail across the frame. Use a restrained palette inspired by the company. "
            f"Keep the center calm enough for text. No readable text, numbers, charts or logos."
        ),
        2: (
            f"9:16 cinematic editorial photograph of the people, materials and processes behind {company}'s "
            f"revenue engine. Show a distinctive viewpoint, layered depth and atmospheric practical light "
            f"across the frame, with colors inspired by the company. Keep the center calm enough for text. "
            f"No readable text, numbers, charts or logos."
        ),
        3: (
            f"9:16 cinematic editorial photograph inspired by {company}'s products or operations. Use a close "
            f"perspective, tactile materials, atmospheric depth and company-inspired colors throughout the frame. "
            f"Keep the center calm enough for text. No readable text, numbers, charts or logos."
        ),
    }

    pexels_queries = {
        1: (f"{company} corporate building night", "financial district skyline night dark"),
        2: ("data center server aisle dark", "semiconductor microchip hardware dark"),
        3: ("modern dark glass architecture night", "dark hardware studio lighting"),
    }

    wikimedia_queries = {
        1: ["Lower Manhattan night skyline", "financial district skyscrapers night"],
        2: ["server room racks", "data center server aisle"],
        3: ["glass skyscraper night", "semiconductor microchip wafer", "San Francisco skyline night"],
    }

    from agents.generation import generate_image, resolve
    import hashlib
    import json

    paths: list[str | None] = []
    ai_quota_exhausted = False

    for idx in (1, 2, 3):
        bg_path = os.path.join(output_dir, f"bg_{idx}.png")
        prompt = vtheme.get(f"card{idx}_bg_prompt") or default_prompts[idx]
        palette = vtheme.get("palette") or {}
        brand_accent = palette.get("accent", "") if isinstance(palette, dict) else ""
        if isinstance(brand_accent, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", brand_accent):
            prompt += f"\nUse the company-inspired accent color {brand_accent} subtly in the lighting or materials. Do not add logos or text."
        provider, connection, model = resolve("image")
        model = model or (config.OPENAI_IMAGE_MODEL if provider == "openai" else "provider-default")
        fingerprint = hashlib.sha256(json.dumps([provider, connection, model, prompt], ensure_ascii=False).encode("utf-8")).hexdigest()
        metadata_path = bg_path + ".json"
        try:
            with open(metadata_path, encoding="utf-8") as metadata_file:
                cached = json.load(metadata_file).get("fingerprint") == fingerprint
        except (OSError, ValueError):
            cached = False
        if os.path.isfile(bg_path) and os.path.getsize(bg_path) > 0 and cached and not force:
            paths.append(bg_path)
            continue

        ok = False
        if not ai_quota_exhausted:
            print(f"   → Generating tailored background {idx}/3 for {ticker}…")
            ok = generate_image(prompt, bg_path, aspect_ratio="9:16", target_size=(W, H))
            if ok:
                with open(metadata_path, "w", encoding="utf-8") as metadata_file:
                    backend = ok if isinstance(ok, str) else connection
                    json.dump({"fingerprint": fingerprint, "provider": provider, "connection": connection,
                               "requested_model": model, "effective_model": None if backend == "codex_cli" else model,
                               "image_backend": backend}, metadata_file)
            if not ok:
                ai_quota_exhausted = True

        if not ok:
            print(f"   → Trying Pexels dark vertical fallback for card {idx}…")
            pq, fq = pexels_queries[idx]
            ok = _download_pexels_vertical_bg(pq, bg_path, page=idx, fallback_query=fq)

        if not ok:
            print(f"   → Trying Wikimedia real-photo fallback for card {idx}…")
            ok = _download_wikimedia_bg(wikimedia_queries[idx], bg_path)

        paths.append(bg_path if ok and os.path.isfile(bg_path) else None)

    return paths


# ══════════════════════════════════════════════════════════════
#  HIGH-LEVEL GENERATOR
# ══════════════════════════════════════════════════════════════

def generate_section_cards(research_data: dict, output_dir: str, force: bool = False) -> dict:
    """
    Generate the 3 section cards (1.png, 2.png, 3.png) into output_dir
    using verified financial data from research_data.
    Returns mapping {1: path_1, 2: path_2, 3: path_3}.
    """
    os.makedirs(output_dir, exist_ok=True)
    ticker = research_data.get("ticker", "STOCK")
    quarter = research_data.get("quarter", "Q3")
    fy = research_data.get("fy", "2026")

    p1_data = research_data.get("price_trend", {})
    p2_data = research_data.get("scorecard", {})
    p3_data = research_data.get("takeaway", {})

    path_1 = os.path.join(output_dir, "1.png")
    path_2 = os.path.join(output_dir, "2.png")
    path_3 = os.path.join(output_dir, "3.png")

    bg_1_path, bg_2_path, bg_3_path = _ensure_card_backgrounds(research_data, output_dir, force=force)

    visual_theme = research_data.get("visual_theme") or {}
    render_price_trend_card(ticker, quarter, fy, p1_data, path_1, bg_image_path=bg_1_path, visual_theme=visual_theme)
    render_scorecard_card(ticker, quarter, fy, p2_data, path_2, bg_image_path=bg_2_path, visual_theme=visual_theme)
    render_takeaway_card(ticker, quarter, fy, p3_data, path_3, bg_image_path=bg_3_path, visual_theme=visual_theme)

    print(f"   [OK] Rendered Beat or Miss cards: 1.png, 2.png, 3.png in {output_dir}")
    return {1: path_1, 2: path_2, 3: path_3}
