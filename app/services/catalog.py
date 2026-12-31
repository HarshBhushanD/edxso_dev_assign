from dataclasses import dataclass


@dataclass(frozen=True)
class StylePreset:
    key: str
    label: str
    cost_credits: int
    system_prompt: str


# Prompts and pricing rules live strictly on the server and are never sent to the browser bundle.
STYLE_CATALOG: dict[str, StylePreset] = {
    "fast": StylePreset(
        key="fast",
        label="Fast Draft",
        cost_credits=3,
        system_prompt="INTERNAL_PROMPT_FAST: Produce a concise structured summary focused on clarity.",
    ),
    "standard": StylePreset(
        key="standard",
        label="Standard Report",
        cost_credits=5,
        system_prompt="INTERNAL_PROMPT_STANDARD: Produce a balanced report with key highlights and actions.",
    ),
    "hd": StylePreset(
        key="hd",
        label="Deep Analysis",
        cost_credits=10,
        system_prompt="INTERNAL_PROMPT_HD: Produce a detailed technical brief with risks and mitigations.",
    ),
}


def get_style_preset(style_key: str) -> StylePreset | None:
    return STYLE_CATALOG.get(style_key.strip().lower())


def list_public_presets() -> list[dict[str, str | int]]:
    """Return ONLY safe display fields (never system prompts)."""
    return [
        {"key": p.key, "label": p.label, "cost_credits": p.cost_credits}
        for p in STYLE_CATALOG.values()
    ]
