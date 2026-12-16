"""Select providers and models for each generation stage."""
import config
from agents.providers import google_provider, openai_provider

PROVIDERS = {"openai": openai_provider, "google": google_provider}


def resolve(stage):
    override = getattr(config, stage.upper() + "_PROVIDER", "inherit")
    provider = config.LLM_PROVIDER if override in ("", "inherit") else override
    if provider not in PROVIDERS:
        raise ValueError("Provider must be openai or google")
    model = getattr(config, stage.upper() + "_MODEL", "")
    if not model and stage != "image" and provider == config.LLM_PROVIDER:
        model = config.LLM_MODEL
    connection = config.LLM_CONNECTION if provider == config.LLM_PROVIDER else ("codex_cli" if provider == "openai" else config.GOOGLE_CONNECTION)
    allowed = {"openai": ("codex_cli",), "google": ("agy", "gemini_api")}
    if connection not in allowed[provider]:
        raise ValueError(f"Invalid connection {connection!r} for {provider}; choose {', '.join(allowed[provider])}")
    return provider, connection, model


def generate(prompt, starting_model=None, enable_tools=False, use_search=False, stage="script"):
    provider, connection, model = resolve(stage)
    model = starting_model or model
    print(f"   {stage}: {provider} / {connection} / {model or 'default'}")
    if provider == "google":
        return google_provider.generate_text(prompt, model, use_search or enable_tools, connection)
    return openai_provider.generate_text(prompt, model, use_search or enable_tools)


def generate_image(prompt, output_path, aspect_ratio="9:16", target_size=(1080, 1920)):
    provider, connection, model = resolve("image")
    if aspect_ratio != "9:16":
        raise ValueError("Only 9:16 backgrounds are supported")
    if provider == "google":
        return google_provider.generate_image(prompt, output_path, model, target_size, connection)
    return openai_provider.generate_image(prompt, output_path, model or config.OPENAI_IMAGE_MODEL, target_size)
