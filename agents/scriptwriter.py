"""
Script Writer Agent — uses shared Gemini client with model fallback chain.
"""
import hashlib
import json
import re
import config
from agents.generation import generate


def write_script(research: dict, video_type: str = "normal", duration_feedback: str = "") -> dict:
    """
    Generates a narrated script for a YouTube video or YouTube Short.
    video_type: "normal" (6-8 min, 9 sections) | "shorts" (60-120 sec, 3 sections)
    Returns structured JSON with sections, each containing narration + image_query.
    """
    if video_type == "shorts":
        return _write_shorts_script(research, duration_feedback)
    if "scorecard" in research or "price_trend" in research:
        return _write_earnings_long_script(research)

    key_points_str = "\n".join(f"  {i+1}. {p}" for i, p in enumerate(research["key_points"]))

    prompt = f"""You are the lead scriptwriter for a viral science YouTube channel (think Kurzgesagt, Veritasium, Vsauce).

Video topic: {research["topic"]}
Title: {research["video_title"]}
Core hook question: {research.get("hook_question", "")}
Key points to cover:
{key_points_str}

Write a GRIPPING, cinematic 6-8 minute script. Non-negotiable rules:

PACING RULES (survival against the YouTube 2-minute drop):
- Section 4 MUST open with a pattern-break re-hook: "But here's where it gets REALLY weird…"
  or "Wait — everything I just told you is only HALF the story." This re-hooks viewers at ~90s.
- Section 6 MUST open with a second re-hook: a sudden gear-shift ("So why does any of this matter?
  Let me show you something that will change how you see the world.") This catches the 3-min drop.
- Use OPEN LOOPS: pose a specific question in section 2 or 3 ("You might wonder: X.") and answer
  it in section 5 or 6 — this forces viewers to stay for the payoff.
- Vary sentence length: punchy 4-word sentences followed by longer ones. Never three long sentences in a row.
- Use "But wait.", "Here's the thing.", "Stay with me." to reset attention.

VISUAL RULES:
- Each section needs 3 distinct image queries (image_query, image_query_2, image_query_3).
  These are used for B-roll cuts every 8-12 seconds within the section. Make them visually different:
  wide shot → close-up → abstract or concept art. NOT three variations of the same thing.

Respond with ONLY a valid JSON object. No markdown fences, no extra text:

{{
  "title": "{research['video_title']}",
  "description": "{research.get('description', '')}",
  "tags": {json.dumps(research.get('tags', []))},
  "sections": [
    {{
      "id": 1,
      "section_type": "hook",
      "title": "Short, punchy on-screen title — NOT 'The Hook'",
      "narration": "Open with an impossible statement or visceral question that stops the scroll. 3-4 sentences. End on an open question that section 2 will tease but section 5 will answer.",
      "image_query": "dramatic wide establishing shot matching the topic",
      "image_query_2": "close-up detail or human reaction shot",
      "image_query_3": "abstract or cosmic concept matching the mood",
      "bullet_points": [],
      "caption_text": "Short punchy caption shown on screen",
      "duration_seconds": 25
    }},
    {{
      "id": 2,
      "section_type": "intro",
      "title": "On-screen title — NOT 'Setting the Stage'",
      "narration": "Establish context and scale. Pose the open-loop question explicitly: 'Here is the question we need to answer: [question].' Promise the viewer the answer is coming and it will change everything. 4-5 sentences.",
      "image_query": "scale or size comparison dramatic wide shot",
      "image_query_2": "scientists or researchers at work close-up",
      "image_query_3": "data visualization or diagram concept",
      "bullet_points": ["The open question we will answer", "Why the scale matters", "What most people get wrong"],
      "caption_text": "What we'll explore today",
      "duration_seconds": 40
    }},
    {{
      "id": 3,
      "section_type": "content",
      "title": "On-screen title — NOT 'First Revelation'",
      "narration": "First deep explanation. Use a concrete analogy ('Imagine if…'). Build simple → complex. 5-7 sentences. End with a setup that makes section 4 feel inevitable.",
      "image_query": "specific concept matching this section — dramatic wide",
      "image_query_2": "close-up detail of the concept",
      "image_query_3": "abstract or metaphorical visual for the analogy used",
      "bullet_points": ["Core fact A", "Core fact B — the surprising part"],
      "caption_text": "The first mind-blowing fact",
      "duration_seconds": 70
    }},
    {{
      "id": 4,
      "section_type": "re_hook",
      "title": "On-screen title — a gear-shift title like 'But Wait.' or 'The Twist Nobody Sees'",
      "narration": "MANDATORY: Open with a re-hook line like 'But here's where it gets REALLY weird…' or 'Wait — everything I just said is only half the story.' Then deliver the counterintuitive twist. The viewer who almost dropped off at 90 seconds just got pulled back. 5-7 sentences.",
      "image_query": "dramatic reveal or twist — light breaking through darkness",
      "image_query_2": "shocked or awed human expression or reaction",
      "image_query_3": "abstract visual representing a paradigm shift",
      "bullet_points": ["What you thought was true", "What is actually true — the twist"],
      "caption_text": "Nothing is what it seems",
      "duration_seconds": 70
    }},
    {{
      "id": 5,
      "section_type": "content",
      "title": "On-screen title — NOT 'Going Deeper'",
      "narration": "The deeper layer. MANDATORY: answer the open-loop question posed in section 2 here. 'Remember the question I asked earlier? Here is the answer — and it's stranger than you imagined.' Then the implications. 5-7 sentences.",
      "image_query": "the answer or resolution concept — dramatic and clear",
      "image_query_2": "scientific or mathematical concept close-up",
      "image_query_3": "wide cosmic or civilizational scale shot",
      "bullet_points": ["The answer to the open question", "Implication A", "Implication B"],
      "caption_text": "The rabbit hole goes deeper",
      "duration_seconds": 70
    }},
    {{
      "id": 6,
      "section_type": "re_hook",
      "title": "On-screen title — a second gear-shift like 'And It Gets Worse.' or 'The Part Nobody Talks About'",
      "narration": "MANDATORY: Second re-hook at the 3-minute mark. Open with a sudden gear-shift: 'So why does any of this actually matter? Let me show you something that changes everything.' Then hit the real-world human stakes hard. 5-6 sentences.",
      "image_query": "human civilization or society wide shot dramatic",
      "image_query_2": "technology or infrastructure close-up",
      "image_query_3": "individual human face or hands — personal scale",
      "bullet_points": ["Why this affects YOU personally", "The consequence most people ignore", "What happens if we do nothing"],
      "caption_text": "What this means for all of us",
      "duration_seconds": 65
    }},
    {{
      "id": 7,
      "section_type": "content",
      "title": "On-screen title — a philosophical or existential angle",
      "narration": "The existential dimension. Make the viewer feel the scale of what this means. What question does this leave unanswered? What do the smartest experts disagree on? 4-6 sentences. End with a rhetorical question that leads into the conclusion.",
      "image_query": "cosmos or infinite space — awe-inspiring wide",
      "image_query_2": "lone human figure against vast landscape or sky",
      "image_query_3": "philosophical or abstract concept — light or shadow",
      "bullet_points": ["The big unanswered question", "What experts disagree on"],
      "caption_text": "The question that keeps scientists up at night",
      "duration_seconds": 60
    }},
    {{
      "id": 8,
      "section_type": "conclusion",
      "title": "On-screen title — a satisfying payoff title",
      "narration": "Bring it home. Three punchy takeaways. Callback to the opening hook ('Remember how I asked…? Now you know.'). End with a direct question for the comments — one that every viewer has a personal answer to.",
      "image_query": "hope or breakthrough — light emerging from darkness",
      "image_query_2": "discovery or revelation — close-up of something revealed",
      "image_query_3": "forward-looking future technology or cosmos",
      "bullet_points": ["Core truth #1 — punchy and memorable", "Core truth #2 — the twist payoff", "Core truth #3 — the call to think"],
      "caption_text": "What have we learned?",
      "duration_seconds": 50
    }},
    {{
      "id": 9,
      "section_type": "cta",
      "title": "On-screen title — e.g. 'Join the Journey'",
      "narration": "We drop a new mind-bending video every week. If this changed how you see the world, subscribe — and hit the bell so you never miss one. Drop your answer in the comments: [specific question from the video]. I read every single one.",
      "image_query": "space stars infinite universe night sky",
      "image_query_2": "community or crowd united by curiosity",
      "image_query_3": "cosmic overview shot — earth from space",
      "bullet_points": [],
      "caption_text": "New video every week",
      "duration_seconds": 18
    }}
  ]
}}

IMPORTANT:
- image_query / image_query_2 / image_query_3 must be VISUALLY DISTINCT from each other (wide → close → abstract).
- Use SPECIFIC Pexels search strings (e.g. "black hole accretion disk simulation" not just "space").
- Narration for sections 4 and 6 MUST start with the mandatory re-hook lines as described.
- The open-loop question from section 2 MUST be answered in section 5.
- Every narration field must contain COMPLETE, broadcast-ready sentences — no placeholders.
- The entire script must feel like Kurzgesagt wrote it: cinematic, urgent, human."""

    print("   → Writing script...")
    raw = generate(prompt)
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$", "", raw).strip()

    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        raise ValueError(f"Scriptwriter returned no JSON.\n\nRaw:\n{raw[:600]}")

    script = json.loads(match.group())

    if "sections" not in script or len(script["sections"]) < 4:
        raise ValueError("Script returned too few sections.")

    return script


def _write_earnings_long_script(research: dict) -> dict:
    """
    Generates a deep 6-8 minute earnings breakdown script (8 sections) covering
    verified headline numbers, segment breakdowns, cash flow/one-offs, and
    earnings call transcript takeaways & guidance.
    """
    key_points_str = "\n".join(f"  {i+1}. {p}" for i, p in enumerate(research.get("key_points", [])))
    ticker = research.get("ticker", "")
    company = research.get("company_name", ticker)

    prompt = f"""You are the lead financial scriptwriter for 'Beat or Miss', breaking down quarterly earnings into crisp plain-English analysis.

Company: {company} ({ticker})
Video topic: {research.get("topic", "")}
Title: {research.get("video_title", "")}
Core hook question: {research.get("hook_question", "")}
Key points:
{key_points_str}

VERIFIED EARNINGS DATA:
- Price Trend: {json.dumps(research.get("price_trend", {}))}
- Scorecard (Headline & Segments): {json.dumps(research.get("scorecard", {}))}
- Takeaway & Guidance: {json.dumps(research.get("takeaway", {}))}
- Earnings Call Transcript & Quotes: {json.dumps(research.get("earnings_call", {}))}

Write an authoritative, engaging 6-8 minute narrated script (8 sections) tailored specifically to {company}'s business model, segment dynamics, and earnings call commentary.
- Never use generic filler; cite the exact segment figures, margins, CapEx/FCF, one-off items, and call quotes.
- Each section needs 3 visually distinct Pexels image queries (image_query, image_query_2, image_query_3).

Respond with ONLY a valid JSON object. No markdown fences:
{{
  "title": "{research['video_title']}",
  "description": "{research.get('description', '')}",
  "tags": {json.dumps(research.get('tags', []))},
  "sections": [
    {{
      "id": 1,
      "section_type": "hook",
      "title": "Short punchy hook title",
      "narration": "Open with the immediate beat/miss verdict, after-hours move, and the central paradox of this quarter. 3-4 punchy sentences.",
      "image_query": "{company} corporate headquarters or stock chart reaction",
      "image_query_2": "stock market trading monitors close up",
      "image_query_3": "financial skyline dusk moody",
      "bullet_points": [],
      "caption_text": "The market reaction",
      "duration_seconds": 25
    }},
    {{
      "id": 2,
      "section_type": "content",
      "title": "The Headline Scorecard",
      "narration": "Walk through exact Revenue and EPS vs consensus estimates, YoY growth, and how the stock traded into the print (YTD, 1M, 52-week range). 5-6 sentences.",
      "image_query": "financial earnings report numbers analysis",
      "image_query_2": "wall street analyst desk screens",
      "image_query_3": "candlestick price chart close up",
      "bullet_points": ["Revenue actual vs consensus", "EPS actual vs consensus", "Pre-print price setup"],
      "caption_text": "Actual vs expectations",
      "duration_seconds": 55
    }},
    {{
      "id": 3,
      "section_type": "content",
      "title": "Inside the Segments",
      "narration": "Break down the company's actual reporting segments, growth rates, deceleration/acceleration, and operating margins. 6-7 sentences.",
      "image_query": "{company} core technology infrastructure",
      "image_query_2": "cloud data center server racks",
      "image_query_3": "enterprise software analytics screen",
      "bullet_points": ["Core segment performance", "Growth engine segment", "Segment margin trends"],
      "caption_text": "Where the growth came from",
      "duration_seconds": 75
    }},
    {{
      "id": 4,
      "section_type": "re_hook",
      "title": "Beneath the Surface",
      "narration": "Open with a gear-shift ('But look closer at the cash flow statement...'). Explain the hidden driver: CapEx, Free Cash Flow, one-off charges/gains, or balance sheet shifts. 5-7 sentences.",
      "image_query": "corporate financial statement audit close up",
      "image_query_2": "semiconductor or data center construction scale",
      "image_query_3": "abstract capital flow glowing lines",
      "bullet_points": ["CapEx & Free Cash Flow", "One-off charges or adjustments"],
      "caption_text": "What moved the needle",
      "duration_seconds": 65
    }},
    {{
      "id": 5,
      "section_type": "content",
      "title": "On the Earnings Call",
      "narration": "Share what management actually said on the call: CEO/CFO remarks, specific quantitative guidance numbers, and what analysts pressed them on during Q&A. 6-7 sentences.",
      "image_query": "executive earnings conference call boardroom",
      "image_query_2": "financial microphone earnings briefing",
      "image_query_3": "institutional investors reviewing notes",
      "bullet_points": ["Forward guidance numbers", "Key CEO/CFO quote", "Analyst Q&A focus"],
      "caption_text": "From the earnings call",
      "duration_seconds": 75
    }},
    {{
      "id": 6,
      "section_type": "content",
      "title": "Capital Returns & Balance Sheet",
      "narration": "Cover dividends, share buybacks (or pauses), cash vs debt, and how management is funding growth. 4-5 sentences.",
      "image_query": "institutional banking vault finance concept",
      "image_query_2": "capital allocation chart dark screen",
      "image_query_3": "modern financial district night",
      "bullet_points": ["Dividends & buybacks", "Liquidity & capital priorities"],
      "caption_text": "How shareholders get paid",
      "duration_seconds": 45
    }},
    {{
      "id": 7,
      "section_type": "conclusion",
      "title": "The Verdict & What to Watch",
      "narration": "Synthesize the bull case vs bear case and give the exact 2-3 catalysts to watch next quarter. No stock picks or price targets. 4-5 sentences.",
      "image_query": "sunrise over financial district skyline",
      "image_query_2": "investor checking portfolio on tablet",
      "image_query_3": "clean minimal dark compass concept",
      "bullet_points": ["Bull case catalyst", "Key risk to watch", "Next-quarter benchmark"],
      "caption_text": "The bottom line",
      "duration_seconds": 45
    }},
    {{
      "id": 8,
      "section_type": "cta",
      "title": "Beat or Miss",
      "narration": "Not investment advice — always do your own due diligence. Subscribe to Beat or Miss for clear, verified earnings breakdowns, and drop which ticker you want covered next in the comments.",
      "image_query": "financial market ticker lights bokeh",
      "image_query_2": "clean studio workspace monitor",
      "image_query_3": "night city financial skyline",
      "bullet_points": [],
      "caption_text": "Subscribe for verified earnings breakdowns",
      "duration_seconds": 18
    }}
  ]
}}"""

    print("   → Writing Earnings Long-Form script...")
    raw = generate(prompt)
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$", "", raw).strip()

    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        raise ValueError(f"Earnings scriptwriter returned no JSON.\n\nRaw:\n{raw[:600]}")

    script = json.loads(match.group())
    if "sections" not in script or len(script["sections"]) < 4:
        raise ValueError("Earnings script returned too few sections.")
    return script


_LEGAL_SUFFIX_RE = re.compile(
    r",?\s+(?:Incorporated|Corporation|Company|Holdings|Group|Limited|Corp\.?|Inc\.?|Ltd\.?|LLC|PLC|Co\.?|N\.V\.?|S\.A\.)\.?$",
    re.IGNORECASE,
)


def _short_company_name(research: dict) -> str:
    raw = (research.get("company_name") or "").strip()
    if raw:
        cleaned = _LEGAL_SUFFIX_RE.sub("", raw).strip(" ,.")
        if cleaned:
            return cleaned
    return (research.get("ticker") or "").strip()


def _select_shorts_frame(research: dict) -> tuple[str, str]:
    seed = "-".join(
        part for part in (
            (research.get("ticker") or "").strip().upper(),
            (research.get("quarter") or "").strip().upper(),
            (research.get("fy") or "").strip().upper(),
        )
        if part
    ) or (research.get("topic") or research.get("video_title") or "").strip()
    digest = hashlib.sha256(seed.encode("utf-8")).digest()

    is_earnings = "scorecard" in research or "price_trend" in research or bool(research.get("ticker"))
    company = _short_company_name(research) if is_earnings else ""
    if company:
        intro_tpl = config.SHORTS_INTRO_TEMPLATES[digest[0] % len(config.SHORTS_INTRO_TEMPLATES)]
        intro = intro_tpl.format(company=company).strip()
    else:
        intro = config.SHORTS_INTRO_FALLBACK.strip()

    outro_tpl = config.SHORTS_OUTRO_TEMPLATES[digest[1] % len(config.SHORTS_OUTRO_TEMPLATES)]
    outro = outro_tpl.format(channel_name=config.CHANNEL_NAME).strip()
    return intro, outro


def _apply_shorts_framing(script: dict, research: dict) -> dict:
    intro, outro = _select_shorts_frame(research)
    sections = script["sections"]

    s1 = sections[0]["narration"].strip()
    if not s1.lower().startswith(intro.lower()):
        s1_clean = re.sub(r"^(?:welcome\b[^.!?]*[.!?]\s*)", "", s1, flags=re.IGNORECASE).strip()
        s1_body = s1_clean or s1
        sections[0]["narration"] = f"{intro} {s1_body}".strip()

    s3 = sections[-1]["narration"].strip()
    if not s3.lower().endswith(outro.lower()):
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", s3) if p.strip()]
        channel_l = config.CHANNEL_NAME.lower()
        if len(parts) > 1 and channel_l in parts[-1].lower() and any(k in parts[-1].lower() for k in ("subscribe", "follow")):
            parts.pop()
        s3_body = " ".join(parts) if parts else s3
        sections[-1]["narration"] = f"{s3_body} {outro}".strip()

    return script


def _write_shorts_script(research: dict, duration_feedback: str = "") -> dict:
    """
    Generates a 60-120 second YouTube Shorts script (3 sections, vertical format)
    with deterministic humanized intro and outro framing.
    """
    key_points_str = "\n".join(f"  {i+1}. {p}" for i, p in enumerate(research.get("key_points", [])[:5]))
    intro_text, outro_text = _select_shorts_frame(research)
    frame_words = len(intro_text.split()) + len(outro_text.split())
    min_secs = config.SHORTS_MIN_SECONDS
    max_secs = config.SHORTS_MAX_SECONDS

    earnings_fact_section = ""
    if "scorecard" in research or "price_trend" in research:
        earnings_fact_section = f"""
VERIFIED FINANCIAL FACTS:
- Price Trend: {json.dumps(research.get('price_trend', {}))}
- Scorecard (Headline, Segments & Operating KPIs): {json.dumps(research.get('scorecard', {}))}
- Takeaway (Story Sections, Guidance & Capital Return): {json.dumps(research.get('takeaway', {}))}
- Earnings Call Transcript & Guidance: {json.dumps(research.get('earnings_call', {}))}

RULES FOR FINANCIAL SHORTS:
- Section 1 (Hook/Verdict): Start straight with whether the quarter was a BEAT or MISS (or MIXED), the immediate stock price reaction, and the core tension (e.g., why the stock moved that way). Do NOT write a welcome or greeting line; code adds the channel intro automatically.
- Section 2 (The Numbers + Segment Breakdown): Report exact Revenue and EPS vs consensus, PLUS at least 2 company-specific segment / KPI / cash-flow / one-off numbers (e.g., Cloud growth, Search, CapEx, FCF, one-off charges, backlog) — NOT just top-line revenue and EPS!
- Section 3 (Call Takeaway / Guidance / Watch Item): Deliver at least 1 specific earnings-call takeaway or quantitative guidance number and the key watch item. Do NOT write a subscribe/follow sign-off; code adds the channel outro automatically.
"""

    prompt = f"""You are a viral YouTube Shorts scriptwriter for the finance channel 'Beat or Miss'. You write engaging, human-sounding {min_secs}-{max_secs} second vertical videos.

Video topic: {research.get("topic", "")}
Title: {research.get("video_title", "")}
Hook question: {research.get("hook_question", "")}
Key points:
{key_points_str}
{earnings_fact_section}
Write the core body of a crisp, conversational {min_secs}-{max_secs} second Shorts script. Rules:
- A reusable intro and outro ({frame_words} words total) are added automatically in code. Do NOT include any welcome/greeting in section 1 or any subscribe/follow sign-off in section 3.
- Sound like a sharp human host, never robotic or AI-written. Avoid cliches such as "dive in", "buckle up", "unpack", "let's break it down", "here's what you need to know", "without further ado", and "stay tuned".
- Short, natural spoken sentences with contractions where natural. Every second counts.
- Vertical video style: concrete verified numbers, zero fluff.
- 3 sections ONLY: hook, content, cta.
- Body-only target: 122-155 words across the 3 sections (plus {frame_words} auto-added intro/outro words).
- NEVER name the section in the title field — title is INTERNAL only, not shown on screen.

Respond with ONLY a valid JSON object. No markdown fences, no extra text:

{{
  "title": "{research['video_title']} #Shorts",
  "description": "Short, punchy 2-sentence description for the Short.",
  "tags": {json.dumps(research.get('tags', []) + ["Shorts", "YouTubeShorts"])},
  "sections": [
    {{
      "id": 1,
      "section_type": "hook",
      "title": "hook_internal",
      "narration": "Verdict, stock reaction, and sharpest tension from the print. No greeting or welcome line. About 22-30 words.",
      "image_query": "financial stock chart reaction dark background",
      "image_query_2": "trading desk monitors stock price move",
      "image_query_3": "corporate glass building dusk",
      "image_query_4": "stock ticker screen close up",
      "bullet_points": [],
      "caption_text": "",
      "duration_seconds": 24
    }},
    {{
      "id": 2,
      "section_type": "content",
      "title": "content_internal",
      "narration": "Exact revenue & EPS vs consensus, followed by segment breakdowns, margins, CapEx/FCF, or one-off drivers. About 75-90 words.",
      "image_query": "data center server aisle glowing lights",
      "image_query_2": "financial earnings spreadsheet metrics",
      "image_query_3": "high tech semiconductor hardware",
      "image_query_4": "corporate revenue breakdown chart",
      "bullet_points": [],
      "caption_text": "",
      "duration_seconds": 45
    }},
    {{
      "id": 3,
      "section_type": "cta",
      "title": "cta_internal",
      "narration": "Key earnings call takeaway or guidance number and what to watch next. No subscribe or follow CTA. About 25-35 words.",
      "image_query": "executive conference call boardroom",
      "image_query_2": "financial district night skyline",
      "image_query_3": "market analyst reviewing earnings call notes",
      "image_query_4": "minimalist dark finance background",
      "bullet_points": [],
      "caption_text": "",
      "duration_seconds": 26
    }}
  ]
}}

IMPORTANT:
- Total narration including the auto-added {frame_words}-word intro/outro should fit {min_secs}-{max_secs} seconds at a natural pace.
- Each section narration must be complete, broadcast-ready sentences.
- image_query and image_query_2/3/4 must all be DIFFERENT specific Pexels visual search strings.
- title fields are INTERNAL labels only — they are never shown on screen."""

    print("   → Writing Shorts script...")
    feedback_note = (
        f"\nDuration correction (the fixed {frame_words}-word intro/outro stay attached; adjust only the 3 body sections): {duration_feedback}"
        if duration_feedback else ""
    )
    raw = generate(prompt + feedback_note)
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$", "", raw).strip()

    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        raise ValueError(f"Shorts scriptwriter returned no JSON.\n\nRaw:\n{raw[:600]}")

    script = json.loads(match.group())

    if len(script.get("sections", [])) != 3 or any(not s.get("narration", "").strip() for s in script["sections"]):
        raise ValueError("Shorts script must contain three narrated sections.")

    _apply_shorts_framing(script, research)

    # Tag it so the video creator knows
    script["video_type"] = "shorts"
    return script
