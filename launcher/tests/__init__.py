# Test speed: the suites write thousands of small files, and real fsync calls
# (a disk flush each) were ~85% of the run time. No test observes durability
# (crashes are simulated by exceptions), so make os.fsync a no-op here.
# Set UPDATER_TEST_REAL_FSYNC=1 to run with the real thing.
import os as _os

if not _os.environ.get("UPDATER_TEST_REAL_FSYNC"):
    _os.fsync = lambda fd: None

# A Tk interpreter freed by the garbage collector on a worker thread aborts Python ("Tcl_AsyncDelete: async handler
# deleted by the wrong thread"). The launcher now does its slow work on worker threads, so keep every root the tests
# create alive until the process exits.
try:
    import tkinter as _tk
except ImportError:                                              # no Tk on this interpreter: the Tk tests skip
    _tk = None
if _tk is not None:
    _tk_all = []
    _tk_init = _tk.Tk.__init__

    def _tk_keep(self, *args, **kw):
        _tk_init(self, *args, **kw)
        _tk_all.append(self)

    _tk.Tk.__init__ = _tk_keep
