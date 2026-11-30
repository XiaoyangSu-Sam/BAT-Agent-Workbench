"""Read packaged role and capability guidance, with per-installation overrides."""
import re
from pathlib import Path

from ..errors import HarnessError
from ..runtime.paths import inside, text_file


def prompt_text(name, root=None):
    """Load a named Markdown prompt from the BAT installation or its packaged defaults."""
    if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
        raise ValueError("Invalid prompt name")
    filename = name + ".md"
    path = Path(__file__).with_name(filename)
    try:
        if root is not None:
            override = inside(root, f"config/prompts/{filename}")
            if override.exists():
                path = override
        _, body = text_file(path)
        return body.strip()
    except (HarnessError, OSError) as exc:
        raise HarnessError("invalid_prompt", f"Cannot read prompt {filename}. Check the prompt file and its UTF-8 encoding.",
                           "configuration") from exc
