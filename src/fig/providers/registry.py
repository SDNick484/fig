# One provider per line, as "module:name" of an instance, best first. Append at the end.
from fig.registry import resolve

PROVIDERS: list[str] = [
    # "fig.providers.example:PROVIDER",
    "fig.providers.wikipedia:PROVIDER",
]


def load_providers() -> list[object]:
    return [resolve(spec) for spec in PROVIDERS]
