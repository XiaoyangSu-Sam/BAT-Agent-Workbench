"""Read packaged role and capability guidance, with per-installation overrides."""
import re
from pathlib import Path

from ..errors import HarnessError
from ..runtime.paths import inside, text_file


def prompt_path(name, root=None):
    if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
        raise ValueError("Invalid prompt name")
    filename = name + ".md"
    if root is not None:
        override = inside(root, f"config/prompts/{filename}")
        if override.exists():
            return override
    return Path(__file__).with_name(filename)


def prompt_text(name, root=None):
    """Load a named Markdown prompt from the Agentlab installation or its packaged defaults."""
    try:
        _, body = text_file(prompt_path(name, root))
        return body.strip()
    except (HarnessError, OSError) as exc:
        raise HarnessError("invalid_prompt", f"Cannot read prompt {name}.md. Check the prompt file and its UTF-8 encoding.",
                           "configuration") from exc
