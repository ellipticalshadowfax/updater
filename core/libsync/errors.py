"""All user-facing failures derive from LibsyncError; str(e) is a plain-language message."""


class LibsyncError(Exception):
    pass


class BadSignature(LibsyncError):
    def __init__(self, msg=None):
        LibsyncError.__init__(self, msg or "This update is not genuine. Nothing was changed.")


class ExpiredKey(LibsyncError):
    def __init__(self, msg=None):
        LibsyncError.__init__(self, msg or "This update was signed with a key that has expired. "
                              "Check the date on this computer, or get a newer update. Nothing was changed.")


class KeyRevoked(LibsyncError):
    def __init__(self, msg=None):
        LibsyncError.__init__(self, msg or "This update was signed with an old key that is no longer "
                              "accepted. Nothing was changed.")


class UnsupportedFormat(LibsyncError):
    def __init__(self, msg=None):
        LibsyncError.__init__(self, msg or "This update needs a newer version of the program. "
                              "Nothing was changed.")


class InvalidPack(LibsyncError):
    """A pack/update folder is missing files or unreadable."""


class TrustFileMissing(LibsyncError):
    """Trust.json (the drive's built-in public keys) is missing or cannot be read."""

    def __init__(self, msg=None):
        LibsyncError.__init__(self, msg or "This drive is missing a file the program needs to check updates "
                              "(trust.json). Nothing was changed.")


class InvalidManifest(LibsyncError):
    pass


class InvalidSpec(LibsyncError):
    pass


class KeyMismatch(LibsyncError):
    pass


class InvalidRequest(LibsyncError):
    pass


class UnsafePath(LibsyncError):
    pass


class ImportConflict(LibsyncError):
    pass


class AtomicCollectionError(LibsyncError):
    pass


class InsufficientSpace(LibsyncError):
    def __init__(self, needed, free, reserve=0):
        self.needed, self.free, self.reserve = needed, free, reserve
        self.shortfall = max(0, needed + reserve - free)
        LibsyncError.__init__(
            self, "There is not enough free space: this needs %.1f MB but only %.1f MB is free. "
                  "Nothing was changed." % (needed / 1e6, free / 1e6))
