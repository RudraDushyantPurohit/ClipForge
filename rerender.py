"""Re-render the video from existing outputs with (new) manual images or cards.

Skips research/script/narration — reuses script.json and narration.mp3
from the specified run directory or output/.

Run:
    python rerender.py --run pep-q3-2026
    python rerender.py --images-dir "assets/pep-q3-2026"
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from pipeline import _load_manual_images
import video.creator as _vc
from video.creator import create_video


def main():
    ap = argparse.ArgumentParser(description="Re-render video with manual images or section cards")
    ap.add_argument("--image-provider", choices=("inherit", "openai", "google"), default=None)
    ap.add_argument("--image-model", default=None)
    ap.add_argument("--run", default="",
                    help="Run tag to re-render, e.g. 'pep-q3-2026' (looks in output/<run> and assets/<run>)")
    ap.add_argument("--images-dir", default="",
                    help="Folder of per-section images (1.png, 2.png, ...)")
    ap.add_argument("--script", default="",
                    help="Path to script.json override")
    ap.add_argument("--audio", default="",
                    help="Path to narration.mp3 override")
    ap.add_argument("--regen-cards", action="store_true",
                    help="Regenerate 1.png/2.png/3.png from output/<run>/research.json before rendering")
    ap.add_argument("--device", default="",
                    choices=["", "auto", "gpu", "cpu"],
                    help="Render device toggle: auto (GPU if available), gpu (NVENC/CUDA), or cpu (libx264)")
    args = ap.parse_args()
    if args.image_provider is not None:
        config.IMAGE_PROVIDER = args.image_provider
    if args.image_model is not None:
        config.IMAGE_MODEL = args.image_model
    _vc._PROGRESS_EVERY = 5  # progress print every 5s of video

    run_tag = args.run
    if not run_tag and args.images_dir:
        candidate = os.path.basename(os.path.normpath(args.images_dir))
        if os.path.isdir(os.path.join(config.OUTPUT_DIR, candidate)):
            run_tag = candidate

    # Determine paths
    if run_tag:
        run_output = os.path.join(config.OUTPUT_DIR, run_tag)
        script_path = args.script or os.path.join(run_output, "script.json")
        audio_path  = args.audio  or os.path.join(run_output, "narration.mp3")
        images_dir  = args.images_dir or os.path.join("assets", run_tag)
        target_out  = run_output
    else:
        script_path = args.script or os.path.join(config.OUTPUT_DIR, "script.json")
        audio_path  = args.audio  or os.path.join(config.OUTPUT_DIR, "narration.mp3")
        images_dir  = args.images_dir
        target_out  = config.OUTPUT_DIR

    if not os.path.isfile(script_path):
        sys.exit(f"script not found: {script_path} — run pipeline.py first")
    if not os.path.isfile(audio_path):
        sys.exit(f"audio not found: {audio_path} — run pipeline.py first")

    if args.regen_cards:
        research_path = os.path.join(target_out, "research.json")
        if not os.path.isfile(research_path):
            sys.exit(f"research.json not found for --regen-cards: {research_path}")
        with open(research_path, encoding="utf-8") as f:
            research = json.load(f)
        from video.cards import generate_section_cards
        os.makedirs(images_dir, exist_ok=True)
        generate_section_cards(research, images_dir, force=True)

    if not images_dir or not os.path.isdir(images_dir):
        sys.exit(f"images dir not found: {images_dir}")

    with open(script_path, encoding="utf-8") as f:
        script = json.load(f)

    image_map = _load_manual_images(script, images_dir)
    out = create_video(script, audio_path, target_out, image_map, render_device=args.device or None)
    print(f"\n  [OK] Re-rendered: {os.path.abspath(out)}")


if __name__ == "__main__":
    main()
