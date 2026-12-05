# Test speed: the suites write thousands of small files, and real fsync calls
# (a disk flush each) were ~85% of the run time. No test observes durability
# (crashes are simulated by exceptions), so make os.fsync a no-op here.
# Set UPDATER_TEST_REAL_FSYNC=1 to run with the real thing.
import os as _os

if not _os.environ.get("UPDATER_TEST_REAL_FSYNC"):
    _os.fsync = lambda fd: None
