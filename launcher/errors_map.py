"""Map every failure to a plain-language, picture-first message. Raw libsync/OS text is kept only in
`detail` (behind a 'More details' button); it is never written anywhere.

Each ErrorView has an `icon` name (drawn by icons.py) so the picture carries the message."""
import errno

from . import _libsync  # noqa: F401
from libsync import errors as E
from libsync.endpoints import EndpointsRefused
from libsync.launcher_release import LauncherReleaseRefused
from fetch import errors as FE


class SetupProblem(Exception):
    """The drive's own files are missing (trust.json) - not the user's fault, not a pack problem."""


class OnlineSetupProblem(SetupProblem):
    """The drive is set up for online updates but a needed file (server address, access key, Tor) is missing."""


class OnlineSettingsProblem(OnlineSetupProblem):
    """Online.json has a download setting that is not allowed or makes no sense (the detail says which)."""


class FetchUnavailable(Exception):
    """The online fetcher is not installed yet (stub) or has no way to reach the network."""


class FetchFailed(Exception):
    """The online fetcher could not connect or finish."""


class ErrorView(object):
    def __init__(self, key, icon, title, body, hint="", detail="", free_up=False, shortfall=0):
        self.key, self.icon, self.title, self.body, self.hint = key, icon, title, body, hint
        self.detail, self.free_up, self.shortfall = detail, free_up, shortfall

    def __repr__(self):
        return "<ErrorView %s>" % self.key


# (exception class, strings key stem, icon); first isinstance match wins, so subclasses go first.
_TABLE = [
    (E.BadSignature, "fake", "lock"),
    (E.ExpiredKey, "expired", "clock"),
    (E.KeyRevoked, "revoked", "old"),
    (E.UnsupportedFormat, "newer", "newer"),
    (E.TrustFileMissing, "setup", "pack_broken"),      # before InvalidPack-style generics
    (E.InvalidPack, "pack", "pack_broken"),
    (E.InvalidManifest, "pack", "pack_broken"),
    (E.InvalidRequest, "request", "pack_broken"),
    (E.UnsafePath, "unsafe", "stop"),
    (E.ImportConflict, "conflict", "stop"),
    (E.AtomicCollectionError, "atomic", "whole_set"),
    # Publisher-side only; a user should never see them, but never show a stack trace if they do.
    (LauncherReleaseRefused, "release", "lock"),     # a program update that was not accepted: calm, nothing was changed
    (EndpointsRefused, "endpoints", "lock"),         # a list that was not accepted: calm, nothing was changed
    (E.InvalidSpec, "pack", "pack_broken"),
    (E.KeyMismatch, "fake", "lock"),
    (OnlineSettingsProblem, "online_settings", "pack_broken"),    # before its parent
    (OnlineSetupProblem, "online_setup", "pack_broken"),
    (SetupProblem, "setup", "pack_broken"),
    (FetchUnavailable, "offline", "offline"),
    (FetchFailed, "offline", "offline"),
    # core/fetch failures: the server answered badly (not a connection problem) vs everything else
    (FE.Cancelled, "stopped", "stop"),               # the user pressed Cancel: not an error, a calm screen
    (FE.ServerError, "server", "offline"),
    (FE.HashMismatch, "server", "offline"),
    (FE.Unavailable, "server", "offline"),
    (FE.FetchError, "offline", "offline"),
]


def describe_error(exc, t):
    """Exc: any exception. t: strings.Translator. Returns an ErrorView."""
    detail = str(exc)
    if isinstance(exc, E.InsufficientSpace):
        return ErrorView("space", "nospace", t("err.space.title"),
                         t("err.space.body", need=t.size(exc.needed + exc.reserve), free=t.size(exc.free)),
                         t("err.space.hint"), detail, free_up=True, shortfall=exc.shortfall)
    for cls, stem, icon in _TABLE:
        if isinstance(exc, cls):
            return ErrorView(stem, icon, t("err.%s.title" % stem), t("err.%s.body" % stem),
                             t("err.%s.hint" % stem), detail)
    if isinstance(exc, E.LibsyncError):          # remaining generic ones (e.g. damaged library records)
        stem = "library" if "damaged" in detail else None
        if stem:
            return ErrorView(stem, "pack_broken", t("err.library.title"), t("err.library.body"),
                             t("err.library.hint"), detail)
        return _default(detail, t)
    if isinstance(exc, OSError):
        code = getattr(exc, "errno", None)
        if code in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            return ErrorView("disk_full", "nospace", t("err.disk_full.title"), t("err.disk_full.body"),
                             t("err.disk_full.hint"), detail, free_up=True)
        if isinstance(exc, PermissionError) or code in (errno.EACCES, errno.EPERM, errno.EROFS):
            return ErrorView("denied", "lock_drive", t("err.denied.title"), t("err.denied.body"),
                             t("err.denied.hint"), detail)
        return ErrorView("drive", "unplugged", t("err.drive.title"), t("err.drive.body"),
                         t("err.drive.hint"), detail)
    return _default(detail, t)


def _default(detail, t):
    return ErrorView("default", "warn", t("err.title.default"), t("err.default.body"), "", detail)


def all_known_stems():
    return sorted(set(s for _c, s, _i in _TABLE) | {"space", "library", "disk_full", "denied", "drive"})
