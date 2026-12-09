"""
Research Agent — uses shared Gemini client with model fallback chain.
Banned topics are read from banned_topics.txt (one topic per line) in the
project root. Edit that file — or use the GUI textarea — instead of changing
Python code.
"""
import json
import os
import re
import random
import time
import sys

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import config
from agents.gemini_client import generate
from agents.earnings_data import fetch_earnings_transcript_context

# Path to the banned-topics file (sits next to this package's parent directory)
_BANNED_TOPICS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "banned_topics.txt",
)

_BUILTIN_BANNED = [
    "The Boltzmann Brain",
    "Simulation Theory",
    "Quantum Immortality",
]

# All available focus angles — used by researcher AND exposed to the GUI
FOCUS_ANGLES = [
    "Theoretical Physics & Time Travel",
    "The Dark Forest Theory & Aliens",
    "Existential Human Psychology & Illusions",
    "Frightening AI Futures & Simulation Theory",
    "Mind-bending Mathematical Paradoxes",
    "The limits of Human Biology & Immortality",
    "Quantum Mechanics & Alternate Realities",
    "Cosmic scale, Black Holes, and the end of the Universe",
    "Neuroscience & the Mystery of Consciousness",
    "Ancient Civilisations & Lost History",
    "Cutting-edge Biotechnology & Genetic Engineering",
    "The Future of Space Colonisation",
]


def load_banned_topics() -> list:
    """
    Return the combined list of banned topics.
    Built-in list is always included; file entries are appended.
    Returns an empty-safe list — never raises.
    """
    topics = list(_BUILTIN_BANNED)
    try:
        if os.path.exists(_BANNED_TOPICS_FILE):
            with open(_BANNED_TOPICS_FILE, encoding="utf-8") as f:
                for line in f:
                    t = line.strip()
                    if t and not t.startswith("#") and t not in topics:
                        topics.append(t)
    except Exception as e:
        print(f"   ⚠ Could not read banned_topics.txt: {e}")
    return topics


def save_banned_topics(topics: list) -> None:
    """
    Write the user-managed portion of the banned list to banned_topics.txt.
    Built-in topics are excluded from the file (they're always applied anyway).
    """
    user_topics = [t for t in topics if t not in _BUILTIN_BANNED and t.strip()]
    with open(_BANNED_TOPICS_FILE, "w", encoding="utf-8") as f:
        f.write("# One banned topic per line. Lines starting with # are comments.\n")
        f.write("# Built-in banned: The Boltzmann Brain, Simulation Theory, Quantum Immortality\n")
        f.write("# Add topics here after you make a video about them.\n\n")
        for t in user_topics:
            f.write(t + "\n")


def extract_earnings_tags(text: str) -> tuple[str, str, str] | None:
    """Extract (ticker, quarter, fy) from topic string if present."""
    if not text:
        return None
    m = re.search(r'\b([A-Za-z]{1,5})\b.*?\b(Q[1-4])\b.*?\b(FY\d{2,4}|20\d{2})\b', text, re.IGNORECASE)
    if m:
        return m.group(1).upper(), m.group(2).upper(), m.group(3).upper()
    m2 = re.search(r'([A-Za-z]{1,5})-q([1-4])-(\w+)', text, re.IGNORECASE)
    if m2:
        return m2.group(1).upper(), f"Q{m2.group(2)}", m2.group(3).upper()
    return None


def research_topic(channel_description: str,
                   topic_override: str = "",
                   focus_angle: str = "") -> dict:
    """
    Research a video topic for the channel.
    """
    banned     = load_banned_topics()
    banned_str = ", ".join(f'"{t}"' for t in banned)

    # ── MODE 1: USER-SPECIFIED EXACT TOPIC ───────────────────────────────────
    if topic_override.strip():
        exact_topic = topic_override.strip()
        print(f"   → Exact topic override: \"{exact_topic}\"")

        earnings_info = extract_earnings_tags(exact_topic)
        if earnings_info:
            ticker, quarter, fy = earnings_info
            print(f"   → Detected Earnings Subject: {ticker} {quarter} {fy}")
            print(f"   → Fetching market snapshot, SEC 8-K release & online transcript context…")
            ctx = fetch_earnings_transcript_context(ticker, quarter, fy)
            mkt = ctx.get("market_snapshot") or {}
            sec = ctx.get("sec_info") or {}
            company_name = mkt.get("company_name") or sec.get("company_name") or ticker
            if ctx.get("sources"):
                print(f"   → Grounded with {len(ctx['sources'])} source(s) (transcript_found={ctx.get('transcript_found')})")

            mkt_block = json.dumps(mkt, indent=2) if mkt else "No live quote snapshot retrieved."
            excerpt_block = ctx.get("excerpt") or "No external release/transcript excerpt retrieved; use search grounding and verified facts only."

            prompt = f"""You are a senior Wall Street equity research analyst and content strategist for '{config.CHANNEL_NAME}'.
Channel description:
{channel_description}

MANDATORY INSTRUCTION: Conduct deep, company-specific research on this quarterly earnings report:
>>> {exact_topic} ({company_name}, Ticker: {ticker}, Period: {quarter} {fy}) <<<

VERIFIED MARKET SNAPSHOT (Yahoo Finance):
{mkt_block}

GROUNDED EARNINGS RELEASE / SEC 8-K / CALL TRANSCRIPT CONTEXT:
{excerpt_block}

CRITICAL INSTRUCTIONS:
1. Never invent or hallucinate financial figures. Use verified actuals and consensus estimates from the SEC release, news/transcript leads, and search.
2. GO BEYOND HIGH-LEVEL REVENUE & EPS:
   - Break down the company's ACTUAL reporting segments with exact revenue, YoY growth, and operating income/margins (e.g. for GOOGL: Google Search & other, YouTube Ads, Google Network, Google Cloud revenue/op income/margin, Services total; for META: Family of Apps vs Reality Labs; for AAPL: iPhone, Services, Mac, etc.).
   - Include company-defining KPIs, one-off items (e.g. unrealized equity losses/gains, legal settlements, restructuring), backlog/RPO, CapEx, Free Cash Flow, and capital returns (dividends, buybacks or pause).
   - FORBIDDEN: generic filler like "Core revenue expansion", "Operational leverage", "Segment growth". Every bullet must contain real segment names and specific numbers.
3. EARNINGS CALL TRANSCRIPT & GUIDANCE:
   - Incorporate call-specific takeaways, executive quotes/commentary (CEO/CFO by name), analyst Q&A focus areas, and exact quantitative forward guidance numbers (next-quarter and full-year revenue, EPS, margin, CapEx, run-rate).
4. CONCISE MOBILE-READY COPY FOR VIDEO CARDS:
   - Keep `price_trend.metrics` to 5 or 6 crisp items (e.g. YTD, 1M, 5-day, Day, AH/Reaction) with short labels/values.
   - In `scorecard.headline_metrics`, provide Revenue, EPS, plus a 3rd standout segment/KPI box ONLY when a single segment defines the quarter (e.g. "Google Cloud"). Keep `est`, `actual`, and `context` concise.
   - In `scorecard.operating_numbers`, provide 4 to 5 sharp segment/KPI bullets (`title` <= 42 chars, `subtitle` <= 62 chars).
   - In `takeaway.sections`, provide 2 company-specific narrative sections (e.g. "Why the stock fell:" + "Why it still matters:", OR "Guidance raised:" + "Call highlights:"), 3-4 bullets each (`title` <= 42 chars, `subtitle` <= 62 chars), plus `bottom_callout` (`title` <= 48 chars, `subtitle` <= 62 chars).
5. VISUAL THEME (3 DISTINCT EDITORIAL PHOTOGRAPHY BACKGROUNDS — NO SCI-FI SLOP):
   - Write 3 distinct, grounded 9:16 vertical editorial photography prompts in `visual_theme` tailored to {company_name} ({ticker})'s REAL-WORLD business, assets, and products:
     * `card1_bg_prompt` (Price Trend): Moody night/dusk architectural or real-world business footprint photograph (e.g., rain-slicked factory lot, flagship retail facade, corporate glass campus, or Wall Street district at night) with natural streetlights/warm amber reflections.
     * `card2_bg_prompt` (Headline Numbers): Grounded interior or hardware macro photograph of {company_name}'s actual revenue engine (e.g., dark hyperscale data-center server aisle, semiconductor cleanroom, optical lab, silicon wafer, or retail/payments hardware).
     * `card3_bg_prompt` (Call Takeaways): Studio-lit close-up of a flagship product, hardware, or operational catalyst discussed on the earnings call (e.g., VR headset, autonomous lidar vehicle, custom TPU blade, aircraft hangar, or minimalist architectural monoliths in warm amber light).
   - STRICTLY FORBIDDEN in prompts: "neural", "quantum", "hologram", "matrix", "cyberpunk", "neon", "chart tracer", "abstract waves", "glowing brain", "sci-fi".
   - Every prompt MUST specify: dark uncluttered upper two-thirds for white/gold text overlay, main subject anchored in lower third, 35mm editorial photography, muted warm amber and cool slate tones, NO text, NO words, NO numbers, NO logos.

Respond with ONLY a valid JSON object. No markdown fences, no explanation:
{{
  "ticker": "{ticker}",
  "company_name": "{company_name}",
  "quarter": "{quarter}",
  "fy": "{fy}",
  "topic": "{exact_topic}",
  "why_now": "2-sentence explanation of why this print & call matter right now",
  "video_title": "Compelling YouTube title <= 75 chars about {ticker} {quarter} {fy}",
  "description": "2-sentence YouTube description optimized for SEO and curiosity",
  "hook_question": "The single sharpest tension/question this earnings print raises",
  "key_points": [
    "Headline revenue & EPS vs consensus with exact figures",
    "Key segment breakdown (e.g. Cloud/Search/Services) with exact growth & margins",
    "Cash flow, CapEx, or one-off item explaining the real story",
    "Earnings call transcript takeaway & exact forward guidance",
    "Stock reaction and what to watch next quarter"
  ],
  "target_audience": "Retail investors and market watchers",
  "tags": ["{ticker}", "{company_name}", "Earnings", "{quarter}", "{fy}", "Stocks", "Investing", "Finance"],
  "thumbnail_concept": "Visual thumbnail concept with exact numbers and verdict badge",
  "estimated_virality": "high",
  "price_trend": {{
    "subtitle": "Concise 1-line report date & verdict (<= 55 chars)",
    "metrics": [
      {{"label": "YTD", "value": "+3.8%", "positive": true}},
      {{"label": "1M", "value": "-5.2%", "positive": false}},
      {{"label": "5-day", "value": "-5.6%", "positive": false}},
      {{"label": "Day", "value": "+1.34%", "positive": true}},
      {{"label": "AH / Reaction", "value": "-9.97%", "positive": false}}
    ],
    "range_pill": {{"label": "52-wk range", "value": "$266.50 - $408.61"}},
    "day_levels": [
      "Close price & day move vs prior close",
      "After-hours / reaction price & % move",
      "Day range or 52-week high comparison",
      "1-year performance context"
    ],
    "reaction_box": {{
      "title": "Short reaction headline (<= 44 chars)",
      "subtitle": "Concise 1-2 line reason the stock moved (<= 90 chars)",
      "positive": false
    }}
  }},
  "scorecard": {{
    "subtitle": "Actual vs analyst expectations",
    "revenue": {{
      "label": "Total Revenue",
      "est": "128.22B",
      "actual": "127.58B",
      "verdict": "MISS",
      "yoy": "+25% YoY",
      "context": "+25% YoY, from 102.35B"
    }},
    "eps": {{
      "label": "Diluted EPS",
      "est": "3.02",
      "actual": "2.12",
      "verdict": "MISS",
      "context": "down from 2.87 a year ago, -26%"
    }},
    "headline_metrics": [
      {{"label": "Total Revenue", "est": "128.22B", "actual": "127.58B", "verdict": "MISS", "context": "+25% YoY, from 102.35B"}},
      {{"label": "Diluted EPS", "est": "3.02", "actual": "2.12", "verdict": "MISS", "context": "down from 2.87 a year ago"}},
      {{"label": "Key Segment (optional)", "est": "29.57B", "actual": "30.71B", "verdict": "BEAT", "context": "+103% YoY"}}
    ],
    "operating_numbers": [
      {{"title": "Segment 1 $XXB, +XX%", "subtitle": "Specific driver or sequential trend"}},
      {{"title": "Segment 2 $XXB, +XX%", "subtitle": "Margin or monetization detail"}},
      {{"title": "Segment Op Income $XXB", "subtitle": "Margin %, YoY expansion"}},
      {{"title": "CapEx $XXB / FCF $XXB", "subtitle": "Cash conversion or investment pace"}}
    ]
  }},
  "takeaway": {{
    "subtitle": "Verdict: concise 1-line summary (<= 55 chars)",
    "verdict_banner": "PRINT: MISS - CLOUD DOUBLED",
    "sections": [
      {{
        "heading": "Why the stock moved / Guidance:",
        "points": [
          {{"title": "Specific point 1", "subtitle": "Supporting exact number or call detail"}},
          {{"title": "Specific point 2", "subtitle": "Supporting exact number or call detail"}},
          {{"title": "Specific point 3", "subtitle": "Supporting exact number or call detail"}}
        ]
      }},
      {{
        "heading": "Call highlights / Why it matters:",
        "points": [
          {{"title": "Call takeaway 1", "subtitle": "Backlog, product milestone, or Q&A answer"}},
          {{"title": "Call takeaway 2", "subtitle": "Guidance range or margin commentary"}},
          {{"title": "Call takeaway 3", "subtitle": "Capital return / buybacks / strategic shift"}}
        ]
      }}
    ],
    "bottom_callout": {{
      "title": "Next watch: key catalysts or CEO quote",
      "subtitle": "Specific metrics to watch next quarter"
    }},
    "guidance": {{
      "verdict": "RAISED | MAINTAINED | CAUTIOUS | CUT",
      "points": [
        {{"title": "Specific quantitative guidance metric", "subtitle": "Exact range vs consensus"}},
        {{"title": "Second guidance / CapEx / margin target", "subtitle": "Management call commentary"}}
      ]
    }},
    "capital_return": {{
      "title": "Dividend & Share Repurchases",
      "details": "Exact dividend per share and buyback amount or pause",
      "subtitle": "Balance sheet / liquidity context"
    }},
    "sentiment_drivers": [
      "Key bull/bear driver 1 from the earnings call",
      "Key bull/bear driver 2 from segment results",
      "Key catalyst or risk item for next quarter"
    ]
  }},
  "earnings_call": {{
    "transcript_found": {str(bool(ctx.get("transcript_found"))).lower()},
    "sources": {json.dumps(ctx.get("sources", []))},
    "guidance_numbers": [
      "Exact forward revenue / EPS / CapEx / margin guidance number from release or call"
    ],
    "management_quotes": [
      {{"speaker": "CEO / CFO Name", "takeaway": "Key prepared-remarks or call quote/takeaway"}}
    ],
    "qa_takeaways": [
      "Key question analysts pushed on in Q&A and how management responded"
    ]
  }},
  "visual_theme": {{
    "card1_bg_prompt": "9:16 vertical moody dusk architectural photograph of {company_name} corporate headquarters or financial district in light rain, muted warm amber streetlights and cool slate reflections, upper two-thirds dark overcast sky and clean shadow for text overlay, main subject in lower third, 35mm editorial photography, no text, no words, no numbers, no logos",
    "card2_bg_prompt": "9:16 vertical moody editorial photograph inside {company_name} core physical operations or data center server aisle, deep unlit ceiling and upper frame in shadow for text legibility, warm amber and subtle cool steel lighting in lower half, shallow depth of field, 35mm documentary photography, no text, no words, no numbers",
    "card3_bg_prompt": "9:16 vertical dark studio photograph of {company_name} flagship physical hardware or architectural glass monoliths on dark obsidian slate, subtle warm amber rim light shaft in lower third, upper 65 percent deep clean black shadow for text overlay, photorealistic editorial photography, no text, no words, no numbers"
  }}
}}"""
        else:
            prompt = f"""You are a top YouTube content strategist for a viral science/tech channel.

Channel description:
{channel_description}

MANDATORY INSTRUCTION: You MUST make a video about this EXACT topic:
>>> {exact_topic} <<<

Do NOT substitute a different topic, do NOT pick a related angle — write specifically
about "{exact_topic}". The user has explicitly requested this topic.

BANNED TOPICS: Do NOT include any of these in the output: {banned_str}
If the requested topic conflicts with a banned one, still write about it (user override).

Your mission: Research and plan a compelling 6-8 minute YouTube video about "{exact_topic}".

Respond with ONLY a valid JSON object. No markdown fences, no explanation:

{{
  "topic": "{exact_topic}",
  "why_now": "Why this topic resonates with audiences right now",
  "video_title": "MIND-BLOWING YouTube title under 70 characters about {exact_topic}",
  "description": "2-sentence YouTube description optimised for SEO and curiosity",
  "hook_question": "The single most mind-blowing question this video answers",
  "key_points": [
    "First key concept or revelation about {exact_topic}",
    "Second key concept — the twist or surprise",
    "Third key concept — deeper implication",
    "Fourth key concept — real-world consequence",
    "Fifth key concept — the philosophical angle"
  ],
  "target_audience": "Exactly who will watch and share this",
  "tags": ["tag1","tag2","tag3","tag4","tag5","tag6","tag7","tag8"],
  "thumbnail_concept": "Describe the perfect YouTube thumbnail for this topic",
  "estimated_virality": "high"
}}"""


        raw = generate(prompt, use_search=bool(earnings_info))
        raw = re.sub(r"^```(?:json)?", "", raw).strip()
        raw = re.sub(r"```$",          "", raw).strip()
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            raise ValueError(f"Researcher returned no JSON.\nRaw:\n{raw[:600]}")
        data = json.loads(match.group())
        for field in ["topic", "video_title", "key_points", "tags"]:
            if field not in data:
                raise ValueError(f"Research JSON missing field: '{field}'")
        if earnings_info:
            data.setdefault("company_name", company_name)
            ec = data.setdefault("earnings_call", {})
            if ctx.get("sources") and not ec.get("sources"):
                ec["sources"] = ctx["sources"]
            if ctx.get("transcript_found") and "transcript_found" not in ec:
                ec["transcript_found"] = True
        return data

    # ── MODE 2: AI PICKS THE TOPIC ───────────────────────────────────────────
    # Use focus_angle if supplied by the GUI dropdown; otherwise pick randomly.
    if focus_angle.strip():
        chosen_angle = focus_angle.strip()
        print(f"   → Focus angle (GUI selected): {chosen_angle}")
    else:
        chosen_angle = random.choice(FOCUS_ANGLES)
        print(f"   → Focus angle (random): {chosen_angle}")

    print(f"   → Asking Gemini for topic ideas within: {chosen_angle}")

    prompt = f"""You are a top YouTube content strategist for a viral science/tech channel.

Channel description:
{channel_description}

CRITICAL INSTRUCTIONS FOR THIS RUN:
1. Focus entirely on this specific theme: >>> {chosen_angle} <<<
2. BANNED TOPICS: Do NOT suggest any of the following — we already made videos about them: {banned_str}. You must give me a brand new, highly original concept.
3. Cache Bust ID: {time.time()} (Ensure completely unique output).

Your mission:
1. Think of 3-4 highly compelling video topic ideas within that specific theme.
2. Select the single BEST topic that is genuinely mind-blowing, timely, and explainable in 6-8 minutes.

Respond with ONLY a valid JSON object. No markdown fences, no explanation:

{{
  "topic": "The specific video topic",
  "why_now": "Why this topic is hitting the zeitgeist right now",
  "video_title": "MIND-BLOWING YouTube title under 70 characters",
  "description": "2-sentence YouTube description optimised for SEO and curiosity",
  "hook_question": "The single most mind-blowing question this video answers",
  "key_points": [
    "First key concept or revelation",
    "Second key concept — the twist or surprise",
    "Third key concept — deeper implication",
    "Fourth key concept — real-world consequence",
    "Fifth key concept — the philosophical angle"
  ],
  "target_audience": "Exactly who will watch and share this",
  "tags": ["tag1","tag2","tag3","tag4","tag5","tag6","tag7","tag8"],
  "thumbnail_concept": "Describe the perfect YouTube thumbnail",
  "estimated_virality": "high"
}}"""

    raw = generate(prompt)
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$",          "", raw).strip()

    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        raise ValueError(f"Researcher returned no JSON.\nRaw:\n{raw[:600]}")

    data = json.loads(match.group())
    for field in ["topic", "video_title", "key_points", "tags"]:
        if field not in data:
            raise ValueError(f"Research JSON missing field: '{field}'")
    return data
