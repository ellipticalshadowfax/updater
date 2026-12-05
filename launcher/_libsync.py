"""Make `import libsync` work both when installed/bundled and when running from the repo checkout."""
import os
import sys

try:
    import libsync  # noqa: F401
except ImportError:
    _core = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core")
    if _core not in sys.path:
        sys.path.insert(0, _core)
    import libsync  # noqa: F401,E402
