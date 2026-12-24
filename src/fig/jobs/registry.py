# One job kind per line, as "kind": "module:handler". Append at the end.
from collections.abc import Callable
from typing import Any

from fig.registry import resolve

HANDLERS: dict[str, str] = {
    # "example": "fig.example:run_example",
}


def load_handlers() -> dict[str, Callable[..., None]]:
    handlers = {}
    for kind, spec in HANDLERS.items():
        handler: Any = resolve(spec)
        if not callable(handler):
            raise TypeError(f"{spec} is not callable")
        handlers[kind] = handler
    return handlers
