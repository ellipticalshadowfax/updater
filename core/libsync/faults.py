"""Fault-injection hook. Production code calls tick() at every crash-relevant step; tests install a
hook that raises to simulate power loss at exactly that step."""
_hook = None


def set_hook(fn):
    global _hook
    _hook = fn


def tick(label):
    if _hook is not None:
        _hook(label)
