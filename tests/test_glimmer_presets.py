"""Every Qwen4 profile is ready for Muse Glimmer 1.5, and summaries use little reasoning."""
import asyncio
from pathlib import Path

import pytest
import yaml

from app import Settings
from backend import resolve_profile
from compaction import minimize_thinking

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = Settings.model_validate(yaml.safe_load((ROOT / "profiles.yaml").read_text()))
PROFILES = [n for n, p in SETTINGS.profiles.items() if "qwen4-35b-a3b" in p.backend_presets]


def resolve(name, model):
    return asyncio.run(resolve_profile(None, SETTINGS.profiles[name], {model: {"id": model, "max_model_len": 131072}}))


@pytest.mark.parametrize("name", PROFILES)
def test_glimmer_preset_matches_qwen4_limits(name):
    muse, qwen = resolve(name, "muse-glimmer-1.5-30b"), resolve(name, "qwen4-35b-a3b")
    assert (muse.temperature, muse.top_p, muse.backend_options["top_k"]) == (1.0, 0.95, 64)
    kwargs = muse.backend_options["chat_template_kwargs"]
    assert kwargs == {"reasoning_effort": qwen.backend_options["chat_template_kwargs"]["reasoning_effort"]}
    assert kwargs["reasoning_effort"] in {"low", "medium", "high", "xhigh"}
    assert muse.backend_options.get("thinking_token_budget") == qwen.backend_options.get("thinking_token_budget")
    assert muse.thinking_budget_ratio == qwen.thinking_budget_ratio
    assert muse.context_window == qwen.context_window and muse.max_images == qwen.max_images


@pytest.mark.parametrize("name", PROFILES)
def test_summaries_use_the_least_reasoning_each_model_allows(name):
    for model in ("muse-glimmer-1.5-30b", "qwen4-35b-a3b"):
        profile = resolve(name, model)
        payload = {"max_tokens": 1024, **yaml.safe_load(yaml.safe_dump(profile.backend_options))}
        minimize_thinking(payload, profile)
        if model.startswith("qwen"):
            assert payload["chat_template_kwargs"] == {"enable_thinking": False, "preserve_thinking": False}
            assert "thinking_token_budget" not in payload
        else:
            capped = profile.thinking_budget_ratio or "thinking_token_budget" in profile.backend_options
            assert payload["chat_template_kwargs"] == {"reasoning_effort": "low"}
            assert payload.get("thinking_token_budget") == (256 if capped else None)
