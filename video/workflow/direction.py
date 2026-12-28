"""Shot intent shared by local generation and explicitly selected external adapters."""

from . import spec

LOOKS = {
    "action": (
        "A single continuous action. Show preparation, contact and recovery in order. "
        "Weight shifts before acceleration. Keep the axis of travel and convincing inertia."
    ),
    "dialogue": (
        "A coherent eyeline, subtle breathing, a brief reaction before the reply. "
        "Face and wardrobe remain consistent. Natural skin texture and restrained motion."
    ),
    "product": (
        "A controlled product detail. Consistent silhouette, contact shadow, fine edges "
        "and physically coherent reflections. One deliberate focus change."
    ),
    "tracking": (
        "Continuous camera tracking with a clear foreground, subject and distant horizon. "
        "Foreground passes faster. Ease into a steady finish."
    ),
    "locked": (
        "Locked-off camera. Stable horizon and background. The demonstrated object alone moves. "
        "Hold the result long enough to read it."
    ),
    "portrait": (
        "Soft directional light. Fine hair, fabric weave and skin texture. "
        "Maintain face shape and natural imperfections through a small gesture."
    ),
    "natural": "",
}
FIELDS = ("subject", "setting", "camera", "lighting", "materials", "preserve", "avoid")


def validate(raw):
    spec.fields(raw, (*FIELDS, "mode"), "direction")
    if raw.get("mode", "natural") not in LOOKS:
        raise ValueError("Unknown shot mode")
    for key in FIELDS:
        if key in raw:
            spec.text(raw[key], key)
    return dict(raw)


def compile_prompt(prompt, direction, negative=""):
    d = validate(direction)
    parts = [
        d.get("subject"),
        d.get("setting"),
        spec.text(prompt, "prompt"),
        d.get("camera"),
        d.get("lighting"),
        d.get("materials"),
        LOOKS[d.get("mode", "natural")],
    ]
    if d.get("preserve"):
        parts.append("Maintain " + d["preserve"])
    return (
        " ".join(p.strip() for p in parts if p),
        ", ".join(p for p in (negative, d.get("avoid")) if p),
    )
