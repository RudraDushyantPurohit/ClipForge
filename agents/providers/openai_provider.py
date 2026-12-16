"""Codex text and OpenAI image generation."""
import base64
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import requests
import config


def generate_text(prompt, model="", use_search=False):
    executable = shutil.which("codex.cmd" if os.name == "nt" else "codex")
    if not executable:
        raise RuntimeError("Codex CLI is not installed or is not on PATH")
    command = [executable]
    if use_search:
        command.append("--search")
    command += ["exec", "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check"]
    if model:
        command += ["--model", model]
    command.append("-")
    env = os.environ.copy()
    env.pop("OPENAI_API_KEY", None)
    env.pop("CODEX_API_KEY", None)
    try:
        result = subprocess.run(command, input=prompt, text=True, encoding="utf-8",
                                errors="replace", capture_output=True, timeout=240, env=env)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Codex generation timed out") from exc
    if result.returncode:
        raise RuntimeError(f"Codex generation failed: {result.stderr[-1000:]}")
    if not result.stdout.strip():
        raise RuntimeError("Codex returned an empty response")
    return result.stdout.strip()


def generate_image_via_codex(prompt, output_path, target_size):
    """Use the image tool available to the signed-in Codex CLI."""
    executable = shutil.which("codex.cmd" if os.name == "nt" else "codex")
    if not executable:
        raise RuntimeError("Codex CLI is not installed or is not on PATH")
    from agents.gemini_client import _save_cover_image
    with tempfile.TemporaryDirectory(prefix="clipforge-image-") as directory:
        destination = Path(directory) / "image.png"
        instructions = ("Use your image generation tool to create one vertical 9:16 image. "
                        "Copy the generated image to the absolute path below. "
                        "Do not create a placeholder or use a different image. "
                        f"Output path: {destination}\nImage description: {prompt}")
        command = [executable, "exec", "--ephemeral", "--sandbox", "workspace-write", "--skip-git-repo-check", "--cd", directory, "-"]
        env = os.environ.copy()
        env.pop("OPENAI_API_KEY", None)
        env.pop("CODEX_API_KEY", None)
        try:
            result = subprocess.run(command, input=instructions, text=True, encoding="utf-8",
                                    errors="replace", capture_output=True, timeout=420, env=env)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Codex image generation timed out") from exc
        if result.returncode or not destination.is_file():
            raise RuntimeError(f"Codex image generation failed: {result.stderr[-1200:]}")
        _save_cover_image(destination.read_bytes(), output_path, target_size)
    return "codex_cli"


def generate_image(prompt, output_path, model, target_size):
    if not config.OPENAI_API_KEY:
        print("OpenAI image API key missing; using Codex image generation.")
        return generate_image_via_codex(prompt, output_path, target_size)
    try:
        response = requests.post("https://api.openai.com/v1/images/generations",
            headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
            json={"model": model, "prompt": prompt, "size": "1152x2048", "quality": "high", "output_format": "png"},
            timeout=240)
        if response.status_code in (401, 403):
            print(f"OpenAI image API returned HTTP {response.status_code}; using Codex image generation.")
            return generate_image_via_codex(prompt, output_path, target_size)
        response.raise_for_status()
        image_bytes = base64.b64decode(response.json()["data"][0]["b64_json"], validate=True)
    except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
        raise RuntimeError("OpenAI image generation failed; check API access and model availability") from exc
    from agents.gemini_client import _save_cover_image
    directory = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(suffix=".png", dir=directory)
    os.close(fd)
    try:
        _save_cover_image(image_bytes, temp_path, target_size)
        os.replace(temp_path, output_path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    return "openai_image_api"
