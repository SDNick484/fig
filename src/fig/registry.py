"""Load the "module:name" strings that the registries list."""

from importlib import import_module


def resolve(spec: str) -> object:
    module, _, name = spec.partition(":")
    value: object = getattr(import_module(module), name)
    return value
