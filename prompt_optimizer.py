"""Where a translation prompt stops being the same for every message.

The instructions themselves live in ``plant_handbook`` (meanings, plant terms,
style) and ``translation_brief`` (what belongs to one message). This module
only marks the boundary, so a provider can reuse the unchanged part.
"""
from __future__ import annotations

import re
from typing import Tuple

PROMPT_OPTIMIZER_VERSION = "2026-12-26.1-cache-boundary-only"


def split_cache_prefix(prompt: str) -> Tuple[str, str]:
    """Split a compiled prompt without altering a single character.

    Only compiler-owned principles and an immediately adjacent configured
    preset are reusable. Never scan past message-specific style/context to
    collect a later block, even if it happens to use the same tag name.
    """
    if not isinstance(prompt, str) or "<translation_principles>" not in prompt:
        return "", prompt
    boundary = prompt.find("</translation_principles>")
    if boundary < 0:
        return "", prompt
    end = boundary + len("</translation_principles>")
    preset = re.match(r"\s*<translation_preset>.*?</translation_preset>", prompt[end:], re.S)
    if preset:
        end += preset.end()
    return prompt[:end], prompt[end:]
