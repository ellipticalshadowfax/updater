# PyInstaller spec: one folder, windowed. Run via build.py (modern or py38) on the OS the build is for; no cross-compiling.
import os

ROOT = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[ROOT, os.path.join(ROOT, "core")],
    # stem is imported lazily by fetch.tor, so PyInstaller cannot see it
    hiddenimports=["stem", "stem.control", "nacl", "_cffi_backend", "tkinter", "tkinter.ttk",
                   "tkinter.filedialog", "tkinter.messagebox", "tkinter.simpledialog"],
    excludes=["launcher.tests", "tests", "fetch_tests", "unittest", "pydoc", "doctest"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Launcher", console=False,
          upx=False,                 # UPX raises antivirus false positives
          uac_admin=False)           # must not require admin
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="Launcher")
