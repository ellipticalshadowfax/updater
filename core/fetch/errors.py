"""Fetcher failures. Subclass LibsyncError so one `except LibsyncError` covers the whole stack."""
from libsync.errors import LibsyncError


class FetchError(LibsyncError):
    pass


class NetworkError(FetchError):
    """Connection failed or dropped. Retrying/resuming later is expected to work."""


class SocksError(NetworkError):
    pass


class ServerError(FetchError):
    """The server answered, but not in a way we accept (wrong status, wrong length, redirect...)."""


class Unavailable(FetchError):
    """The server does not have this file (404)."""


class HashMismatch(FetchError):
    pass


class Cancelled(FetchError):
    def __init__(self, msg=None):
        FetchError.__init__(self, msg or "Cancelled. Nothing was changed.")


class TorError(FetchError):
    pass


class BootstrapTimeout(TorError):
    pass


class AllTransportsFailed(TorError):
    def __init__(self, reasons):
        self.reasons = list(reasons)
        FetchError.__init__(self, "Could not connect to the network. Tried: " +
                            ", ".join("%s (%s)" % r for r in self.reasons))
