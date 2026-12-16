"""Adapter for the existing Google integrations."""
import config
from agents import gemini_client


def generate_text(prompt, model="", use_search=False, connection="agy"):
    if connection == "agy":
        return gemini_client._generate_via_agy(prompt, model=model or None, enable_tools=use_search)
    if connection == "gemini_api":
        from google.genai import types
        selected = model or config.GEMINI_MODEL
        options = {"temperature": 0.3 if use_search else 0.9}
        if use_search:
            options["tools"] = [types.Tool(google_search=types.GoogleSearch())]
        response = gemini_client._get_client().models.generate_content(
            model=selected, contents=prompt, config=types.GenerateContentConfig(**options))
        if not response.text:
            raise RuntimeError("Gemini returned an empty response")
        return response.text.strip()
    raise ValueError("Google connection must be agy or gemini_api")


def generate_image(prompt, output_path, model, target_size, connection="agy"):
    if connection == "agy":
        gemini_client._generate_via_agy(
            f"Use your image-generator to generate a 9:16 image: {prompt}. Save it to {output_path}",
            enable_tools=True, timeout=180)
        import os
        if not os.path.isfile(output_path) or not os.path.getsize(output_path):
            raise RuntimeError("Antigravity did not produce an image")
        return True
    if connection != "gemini_api":
        raise ValueError("Google connection must be agy or gemini_api")
    from google.genai import types
    client = gemini_client._get_client()
    response = client.models.generate_content(model=model or gemini_client._IMAGE_MODELS[0], contents=prompt,
        config=types.GenerateContentConfig(response_modalities=["IMAGE"], image_config=types.ImageConfig(aspect_ratio="9:16")))
    for candidate in response.candidates or []:
        for part in candidate.content.parts or []:
            if getattr(part, "inline_data", None) and part.inline_data.data:
                gemini_client._save_cover_image(part.inline_data.data, output_path, target_size)
                return True
    raise RuntimeError("Gemini did not return an image")
