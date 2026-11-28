"""Fixed dispatch table of job kinds. A job whose kind is not registered goes to dead."""

from collections.abc import Callable

HANDLERS: dict[str, Callable] = {}


def register(kind: str):
    def decorate(func: Callable) -> Callable:
        if kind in HANDLERS and HANDLERS[kind] is not func:
            raise ValueError(f"job kind {kind!r} is already registered")
        HANDLERS[kind] = func
        return func

    return decorate
