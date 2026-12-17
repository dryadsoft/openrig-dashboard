"""Explicit registration is required before enabling runtime-specific changes."""
from runtime_base import Runtime
import runtime_agy
import runtime_codex


RUNTIMES = {**runtime_codex.RUNTIMES, **runtime_agy.RUNTIMES}
UNKNOWN = Runtime('unknown', '?', '', frozenset({'inspect'}))


def adapter(row):
    return RUNTIMES.get(row.get('runtime'), UNKNOWN)


def family(row):
    return adapter(row).family


def label(row):
    runtime = adapter(row)
    return runtime.label if runtime is not UNKNOWN else (row.get('runtime') or '?')
