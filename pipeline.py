#!/usr/bin/env python3
"""
YouTube AI Agent — Main Pipeline
Uses: Antigravity CLI (agy) / Gemini API · Edge TTS · Pexels · MoviePy · Flask · YouTube Data API

Run:  python pipeline.py --shorts --topic "PEP Q3 2026"
"""
import os
import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import config
from agents.researcher   import research_topic, extract_earnings_tags
from agents.scriptwriter import write_script
from video.narrator      import generate_narration
from video.stock         import download_images
from video.creator       import create_video
from review.app          import start_review_server
from agents.publish_metadata import prepare_youtube_metadata, market_expired
from publishing import publish_youtube, require_youtube_setup, upload_request, validate_short
from uploader.router import UploadRejected
from uploader.youtube import PRIVACY_CHOICES


def banner(text: str):
    print("\n" + "─" * 62)
    print(f"  {text}")
    print("─" * 62)


def _parse_args():
    import argparse
    ap = argparse.ArgumentParser(description="Beat or Miss video pipeline")
    for option in ("provider", "connection", "model", "research-provider", "research-model", "script-provider", "script-model", "image-provider", "image-model"):
        ap.add_argument("--" + option, default=None, help="Override " + option + " for this run")
    ap.add_argument("--topic", default="",
                    help="Topic or earnings query, e.g. 'PEP Q3 2026' or 'NVDA Q3 FY2026'")
    ap.add_argument("--ticker", default="",
                    help="Stock ticker override, e.g. 'PEP'")
    ap.add_argument("--quarter", default="",
                    help="Quarter override, e.g. 'Q3'")
    ap.add_argument("--fy", default="",
                    help="Fiscal year override, e.g. '2026' or 'FY26'")
    ap.add_argument("--shorts", action="store_true",
                    help="Render a 60-120s vertical Short instead of the default 6-8 min video")
    ap.add_argument("--images-dir", default="",
                    help="Folder of per-section images (e.g. 1.png, 2.png). Skips card generation & Pexels.")
    ap.add_argument("--regen-cards", action="store_true",
                    help="Force regeneration of 1.png/2.png/3.png and missing backgrounds even if they exist")
    ap.add_argument("--skip-ai", action="store_true",
                    help="Reuse existing research.json and script.json from the run directory")
    ap.add_argument("--resume", action="store_true",
                    help="Resume pipeline from existing artifacts without re-running earlier steps")
    ap.add_argument("--from-step", default="",
                    choices=["research", "script", "visuals", "narration", "video", "review", "1", "2", "3", "4", "5", "6"],
                    help="Resume pipeline directly from step: 1 (research), 2 (script), 3 (visuals), 4 (narration), 5 (video), 6 (review)")
    publish_mode = ap.add_mutually_exclusive_group()
    publish_mode.add_argument("--no-review", action="store_true",
                              help="Stop after rendering without review or upload")
    publish_mode.add_argument("--auto-upload", choices=["youtube"],
                              help="Upload this Short after rendering without opening review")
    ap.add_argument("--upload-existing", type=Path, metavar="MP4",
                    help="Use an existing Short with script.json and research.json beside it")
    ap.add_argument("--upload-privacy", choices=PRIVACY_CHOICES,
                    help=f"YouTube visibility. Defaults to {config.VIDEO_PRIVACY}")
    ap.add_argument("--upload-thumbnail", type=Path, metavar="IMAGE", help="Optional YouTube cover image")
    ap.add_argument("--upload-metadata", type=Path, metavar="JSON",
                    help="Override generated YouTube title, description, or tags from a JSON object")
    ap.add_argument("--made-for-kids", action="store_true", help="Declare this video made for kids")
    ap.add_argument("--synthetic-media", action="store_true", help="Disclose realistic altered or synthetic content")
    ap.add_argument("--device", default="",
                    choices=["", "auto", "gpu", "cpu"],
                    help="Render device toggle: auto (GPU if available), gpu (NVENC/CUDA), or cpu (libx264)")
    args = ap.parse_args()
    if (args.auto_upload or args.upload_existing) and not args.shorts:
        ap.error("--auto-upload and --upload-existing require --shorts")
    if args.upload_existing and args.no_review:
        ap.error("--upload-existing opens review unless --auto-upload youtube is set")
    return args


def _publish_video(video_path, script, research, args):
    override = {}
    if args.upload_metadata:
        override = json.loads(args.upload_metadata.read_text(encoding="utf-8-sig"))
        if not isinstance(override, dict) or set(override) - {"title", "description", "tags"}:
            raise UploadRejected("Upload metadata JSON can contain title, description, and tags.")

    def prepare():
        if args.shorts:
            fields = asdict(prepare_youtube_metadata(script, research))
        else:
            tags = script.get("tags", [])
            description = (script.get("description", "") + "\n\nSubscribe for new explainers every week!\n\n"
                           + " ".join(f"#{tag.replace(' ', '')}" for tag in tags))
            fields = {"title": script["title"], "description": description, "tags": tags}
        return {**fields, **override,
                "privacy": args.upload_privacy or config.VIDEO_PRIVACY,
                "made_for_kids": args.made_for_kids, "contains_synthetic_media": args.synthetic_media}

    fields = prepare()
    data = {"research": research, "script": script, "upload": fields, "video_path": video_path,
            "is_short": args.shorts, "thumbnail_path": args.upload_thumbnail}
    review_file = Path(video_path).parent / "review_data.json"

    def save_review():
        saved = {k: v for k, v in data.items() if k not in ("video_path", "thumbnail_path")}
        review_file.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")

    save_review()
    if fields.get("warning"):
        print(fields["warning"])
    if args.auto_upload:
        if market_expired(fields.get("market_published_at")):
            raise UploadRejected("The market coverage expired while preparing the upload. Run the upload again.")
        confirmed = upload_request(video_path, fields, is_short=True, thumbnail_path=args.upload_thumbnail)
    else:
        confirmed = start_review_server(data, prepare if args.shorts else None)
        if confirmed is None:
            print("Review rejected. Video kept locally.")
            return
        data["upload"].update({key: getattr(confirmed, key) for key in
                              ("title", "description", "tags", "privacy", "made_for_kids", "contains_synthetic_media")})
        save_review()

    print(f"Sending to YouTube via {config.YOUTUBE_UPLOAD_PROVIDER} with {confirmed.privacy} visibility.")
    result = publish_youtube(confirmed, lambda percent: print(f"Upload progress: {percent}%"))
    if result.status == "submitted":
        print(result.message)
        return
    if result.status != "uploaded":
        raise UploadRejected(result.message)
    print(f"YouTube upload: {result.url} ({result.privacy or 'visibility unconfirmed'})")
    if result.message:
        print(result.message)


def _resolve_run_tag(topic: str, args) -> str:
    """Resolve standard run tag e.g. 'pep-q3-2026' for directory segregation."""
    if args.ticker and args.quarter:
        fy = args.fy or "2026"
        return f"{args.ticker.lower()}-{args.quarter.lower()}-{fy.lower()}"
    
    tags = extract_earnings_tags(topic)
    if tags:
        ticker, quarter, fy = tags
        return f"{ticker.lower()}-{quarter.lower()}-{fy.lower()}"
    
    return ""


def _load_manual_images(script: dict, images_dir: str) -> dict:
    """Map user-supplied images to script sections.

    Tries the section id first (e.g. hook_q1_reaction.png), then falls back
    to 1-based position (1.png, 2.png, ...) since the scriptwriter sometimes
    emits string ids. 1-based position: section 1 -> 1.png, etc.
    """
    image_map = {}
    sections = script.get("sections", [])
    for pos, s in enumerate(sections, start=1):
        sid = s["id"]
        paths = []
        for ext in ("png", "jpg", "jpeg", "webp"):
            for cand in (f"{sid}.{ext}", f"{pos}.{ext}", f"section_{pos:02d}.{ext}"):
                p = os.path.join(images_dir, cand)
                if os.path.isfile(p):
                    paths.append(p)
        image_map[sid] = sorted(set(paths))
    found = sum(1 for v in image_map.values() if v)
    print(f"   → manual images: {found}/{len(image_map)} sections covered")
    return image_map


def run():
    args = _parse_args()
    if args.provider and args.connection is None and args.provider != config.LLM_PROVIDER:
        config.LLM_CONNECTION = "codex_cli" if args.provider == "openai" else config.GOOGLE_CONNECTION
    for name in ("provider", "connection", "model", "research_provider", "research_model", "script_provider", "script_model", "image_provider", "image_model"):
        value = getattr(args, name)
        if value is not None:
            setattr(config, {"provider": "LLM_PROVIDER", "connection": "LLM_CONNECTION", "model": "LLM_MODEL"}.get(name, name.upper()), value)

    if args.auto_upload:
        require_youtube_setup()
    if args.upload_existing:
        video_path = args.upload_existing.resolve()
        if not video_path.is_file() or video_path.suffix.lower() != ".mp4":
            raise UploadRejected("Choose an existing Short in MP4 format.")
        validate_short(video_path)
        script = json.loads(video_path.with_name("script.json").read_text(encoding="utf-8-sig"))
        research = json.loads(video_path.with_name("research.json").read_text(encoding="utf-8-sig"))
        _publish_video(str(video_path), script, research, args)
        return
    
    # ── Resolve segregation directories ───────────────────────
    topic_text = args.topic or (f"{args.ticker} {args.quarter} {args.fy}" if args.ticker else "")
    run_tag = _resolve_run_tag(topic_text, args)

    if run_tag:
        run_output_dir = os.path.join(config.OUTPUT_DIR, run_tag)
        run_assets_dir = os.path.join("assets", run_tag)
    else:
        run_output_dir = config.OUTPUT_DIR
        run_assets_dir = config.IMAGES_DIR

    Path(config.OUTPUT_DIR).mkdir(exist_ok=True)
    Path(run_output_dir).mkdir(parents=True, exist_ok=True)
    Path(run_assets_dir).mkdir(parents=True, exist_ok=True)

    from agents.generation import resolve
    generation_metadata = {}
    for stage in ("research", "script", "image"):
        provider, connection, model = resolve(stage)
        generation_metadata[stage] = {"provider": provider, "connection": connection,
                                      "model": model or (config.OPENAI_IMAGE_MODEL if stage == "image" and provider == "openai" else "provider default")}

    backend_label = config.LLM_PROVIDER.upper()
    step_order = {
        "research": 1, "1": 1,
        "script": 2, "2": 2,
        "visuals": 3, "3": 3,
        "narration": 4, "4": 4,
        "video": 5, "5": 5,
        "review": 6, "6": 6,
    }
    from_step_num = step_order.get(str(args.from_step).lower(), 1) if args.from_step else 1

    print("\n🎬  YouTube AI Agent Studio  ·  Video Pipeline")
    if run_tag:
        print(f"    Target: {run_tag.upper()}  |  Output: {run_output_dir}")
    else:
        print(f"    Output: {run_output_dir}")
    if args.resume or from_step_num > 1:
        print(f"    Mode  : Resume from step {from_step_num}\n")
    else:
        print()

    # ── 1. Research ───────────────────────────────────────────
    banner(f"1 / 6  ·  Researching topic  [{backend_label}]")
    research_file = os.path.join(run_output_dir, "research.json")
    skip_research = (args.skip_ai or args.resume or from_step_num > 1) and os.path.isfile(research_file)
    if skip_research:
        print(f"   → [RESUME] Loading existing {research_file}")
        with open(research_file, encoding="utf-8") as f:
            research = json.load(f)
    else:
        research = research_topic(config.CHANNEL_DESCRIPTION, topic_override=topic_text)
        print(f"\n  [OK] Topic : {research['topic']}")
        print(f"       Title : {research['video_title']}")
        print(f"       Hook  : {research.get('hook_question', '')[:90]}")
        with open(research_file, "w", encoding="utf-8") as f:
            json.dump(research, f, indent=2)
        # Root copy for convenience
        with open(os.path.join(config.OUTPUT_DIR, "research.json"), "w", encoding="utf-8") as f:
            json.dump(research, f, indent=2)

    # ── 2. Script ─────────────────────────────────────────────
    banner(f"2 / 6  ·  Writing script  [{backend_label}]")
    script_file = os.path.join(run_output_dir, "script.json")
    skip_script = (args.skip_ai or args.resume or from_step_num > 2) and os.path.isfile(script_file)
    if skip_script:
        print(f"   → [RESUME] Loading existing {script_file}")
        with open(script_file, encoding="utf-8") as f:
            script = json.load(f)
    else:
        script = write_script(research, video_type="shorts" if args.shorts else "normal")
        print(f"\n  [OK] {len(script['sections'])} sections written")
        for s in script["sections"]:
            words = len(s.get("narration", "").split())
            title = s.get("title", "Untitled") 
            print(f"       [{s.get('id', 9):02d}] {title:<42} {words:3d} words")
        with open(script_file, "w", encoding="utf-8") as f:
            json.dump(script, f, indent=2)
        # Root copy for convenience
        with open(os.path.join(config.OUTPUT_DIR, "script.json"), "w", encoding="utf-8") as f:
            json.dump(script, f, indent=2)

    # ── 3. Visuals / Images ───────────────────────────────────
    if args.images_dir and os.path.isdir(args.images_dir):
        banner("3 / 6  ·  Loading manual images  [--images-dir]")
        image_map = _load_manual_images(script, args.images_dir)
    elif args.shorts or run_tag:
        banner("3 / 6  ·  Beat or Miss section cards  [1.png, 2.png, 3.png]")
        needed_cards = [os.path.join(run_assets_dir, f"{i}.png") for i in (1, 2, 3)]
        all_exist = all(os.path.isfile(p) for p in needed_cards)

        if all_exist and (args.resume or args.skip_ai or from_step_num > 3) and not args.regen_cards:
            print(f"   → Reusing existing section cards from {run_assets_dir}")
        else:
            print(f"   → Preparing section cards in {run_assets_dir}…")
            from video.cards import generate_section_cards
            generate_section_cards(research, run_assets_dir, force=args.regen_cards)

        image_map = _load_manual_images(script, run_assets_dir)
    elif args.images_dir:
        banner("3 / 6  ·  Downloading stock images  [Pexels]")
        print(f"   ⚠ --images-dir not found: {args.images_dir} — falling back to Pexels")
        image_map = download_images(script, run_output_dir)
    else:
        banner("3 / 6  ·  Downloading stock images  [Pexels]")
        image_map = download_images(script, run_output_dir)

    found = sum(1 for v in image_map.values() if v)
    print(f"\n  [OK] {found}/{len(image_map)} section visual paths configured")

    # ── 4. Narration ──────────────────────────────────────────
    banner("4 / 6  ·  Generating voiceover  [Edge TTS — free]")
    audio_path = os.path.join(run_output_dir, "narration.mp3")
    srt_path = os.path.join(run_output_dir, "narration.srt")
    skip_audio = (args.resume or from_step_num > 4) and \
                 os.path.isfile(audio_path) and os.path.getsize(audio_path) > 0 and \
                 os.path.isfile(srt_path) and os.path.getsize(srt_path) > 0

    if skip_audio:
        print(f"   → [RESUME] Reusing existing voiceover: {audio_path}")
    else:
        audio_path = generate_narration(script, run_output_dir)
    if args.shorts:
        from video.narrator import _get_audio_duration_ms
        duration = _get_audio_duration_ms(audio_path) / 1000
        if not config.SHORTS_MIN_SECONDS <= duration <= config.SHORTS_MAX_SECONDS and not (args.skip_ai or args.resume or from_step_num > 2):
            script = write_script(research, video_type="shorts", duration_feedback=f"Previous narration lasted {duration:.1f} seconds. Rewrite it to fit {config.SHORTS_MIN_SECONDS}-{config.SHORTS_MAX_SECONDS} seconds.")
            for path in (script_file, os.path.join(config.OUTPUT_DIR, "script.json")):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(script, f, indent=2)
            audio_path = generate_narration(script, run_output_dir)
            duration = _get_audio_duration_ms(audio_path) / 1000
        if not config.SHORTS_MIN_SECONDS <= duration <= config.SHORTS_MAX_SECONDS:
            raise ValueError(f"Short narration is {duration:.1f}s; required range is {config.SHORTS_MIN_SECONDS}–{config.SHORTS_MAX_SECONDS}s. Regenerate the script and narration.")
    print(f"\n  [OK] Audio: {audio_path}")
    generation_metadata["narration_seconds"] = duration if args.shorts else None
    generation_metadata["sources"] = research.get("earnings_call", {}).get("sources", [])
    image_results = []
    for idx in (1, 2, 3):
        try:
            with open(os.path.join(run_assets_dir, f"bg_{idx}.png.json"), encoding="utf-8") as image_meta:
                image_results.append(json.load(image_meta))
        except (OSError, ValueError):
            pass
    if image_results:
        generation_metadata["image"]["artifacts"] = image_results
    with open(os.path.join(run_output_dir, "generation.json"), "w", encoding="utf-8") as metadata_file:
        json.dump(generation_metadata, metadata_file, indent=2)

    # ── 5. Video ──────────────────────────────────────────────
    banner("5 / 6  ·  Building video  [MoviePy]")
    video_filename = "final_short.mp4" if args.shorts else "final_video.mp4"
    video_path = os.path.join(run_output_dir, video_filename)
    skip_video = (args.resume or from_step_num > 5) and os.path.isfile(video_path) and os.path.getsize(video_path) > 0
    if skip_video:
        print(f"   → [RESUME] Reusing existing video: {video_path}")
    else:
        video_path = create_video(
            script, audio_path, run_output_dir, image_map,
            video_type="shorts" if args.shorts else "normal",
            render_device=args.device or None,
        )
    video_path = os.path.abspath(video_path)
    if args.shorts:
        validate_short(video_path)

    # ── 6. Review ─────────────────────────────────────────────
    if args.no_review:
        print(f"\n  [OK] Final video generated at: {video_path}")
        print("  → Skipping review dashboard (--no-review set). Pipeline complete!\n")
        return

    banner("6 / 6  ·  YouTube upload" if args.auto_upload else "6 / 6  ·  Human review")
    _publish_video(video_path, script, research, args)


if __name__ == "__main__":
    try:
        run()
    except UploadRejected as error:
        sys.exit(str(error))
