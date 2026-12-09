# Windows test checklist

Tick each box, or write what happened instead. Use a spare drive, never your master library.
Report: Windows version, which antivirus, and a photo of any error.

## Build with GitHub Actions instead (no Windows PC needed)
On the Windows runners both builds succeed, `check_build` passes on both, and the core, fetch and launcher tests pass under Python 3.12 and 3.8.
No one has recorded starting `Launcher.exe` on a real Windows PC yet; that is what the lists below are for.
`.github/workflows/build-windows.yml` builds both launchers on a Windows runner, runs the tests there, adds the hash-checked
Tor Expert Bundle under `Tor/`, and uploads `drive-kit-modern` and `drive-kit-py38`. Run it from
Actions > "Build Windows launcher", download the artifact and copy its **contents** to the top of the drive next to `trust.json`,
`online.json` and `ClientAuth/` (those are never in the repo). Then run
`python packaging/check_build.py <unpacked Launcher folder> --forbid <your name> --forbid <your host>` on your own machine, because the
runner cannot know which names must not appear. The manual steps below still work.

## Build (once per build, on a Windows PC)
Two builds come from one tree. PyInstaller cannot cross-compile, so each is built on Windows with its own Python
in its own virtualenv. Only Linux builds and the GitHub runner builds have been run so far; nothing here has been built by hand on Windows.
- Modern build (for Windows 10/11): a current 64-bit Python (3.12 was used on Linux), a new virtualenv, then
  - [ ] `python -m pip install -r packaging/requirements-build-modern.txt` installs without errors (stem is source-only: if it cannot fetch setuptools, run `python -m pip install setuptools wheel` first and add `--no-build-isolation`)
  - [ ] `python packaging/build.py modern` ends with `OK`
  - [ ] Copy the **contents** of `dist\modern\Launcher\` (the program and its `_internal` folder) to the top of an NTFS drive, next to `trust.json`
- Python 3.8 build (best effort, Windows 7/8/8.1): Python 3.8 exactly, a new virtualenv, then
  - [ ] `python -m pip install -r packaging/requirements-build-py38.txt` installs without errors (same stem note)
  - [ ] `python packaging/build.py py38` ends with `OK`
  - [ ] Copy the **contents** of `dist\py38\Launcher\` to the top of an NTFS drive, next to `trust.json`

## Windows 10 and 11 (modern build)
- [ ] Double-click `Launcher.exe` as an ordinary user: no administrator prompt appears
- [ ] No black console window appears
- [ ] Unplug, plug into another PC (different drive letter): it still starts and shows the same library
- [ ] Import from USB: the size shown before importing looks right, the bar moves, files open afterwards
- [ ] Import the same update again: it says everything is already there
- [ ] Pull the USB stick (the update source) during an import, then run it again: it finishes cleanly
- [ ] Browse the library with the network switched off (Tor-less browse)
- [ ] Remove a file, then restore it, then import: it comes back
- [ ] "Check my drive" runs, shows progress and a plain result; change one file and check again
- [ ] Make a request file, then "pack for a friend": size preview, bar, and the pack imports elsewhere
- [ ] Try a stick with too little room: it says how much more is needed and writes nothing
- [ ] A book with a very long folder and file name opens (260-character limit)
- [ ] Screen scaling 100% and 150%: all text and buttons are fully visible
- [ ] Spanish (switch language): no cut-off or English text
- [ ] "Update online" without `online.json` says it is not ready or not set up
- [ ] After use, no new files appear outside the drive that carry the library's names
      (Windows itself keeps traces such as recent-file lists; note what you see)

## Antivirus
- [ ] Microsoft Defender: full scan of the drive, nothing flagged or removed
- [ ] One other scanner (write which): nothing flagged
- [ ] SmartScreen: note exactly what it says on first run

## Download modes and Tor state
- [ ] After an online update (Normal, then once Slow): the only Tor files are under `Library\.library\tor` on the drive; none under `%APPDATA%`, `%LOCALAPPDATA%`, `%TEMP%` or the user profile, and that folder is still there after the update, after Cancel and after closing the launcher (it keeps Tor's choice of entry nodes between runs)
- [ ] Slow: the progress shows "Waiting (slow mode)" with a counting-down number between pieces, and Cancel during a wait stops within about a second

## Free up space, streams, status lines and resume (not yet run on Windows)
Needs a test library with about 100 collections for the first item, and an online server (or test setup) with a few files to fetch. Not the master library.
- [ ] Free up space (from the Updates screen and from My library): at 100 collections the window opens, the list can be opened down to folders and files, the search box works, nothing is ticked for you, and Remove and Cancel stay visible at 100% and 150% scaling
- [ ] Free up space: ticking updates the running total against what is needed; Remove asks for a confirmation that names the count and size; after Confirm a progress line counts "Removing files... n of m" and the space is freed; Cancel at the confirmation changes nothing
- [ ] Streams: the 1 / 2 / 4 choice is visible in the preview only with Normal selected, is hidden with Slow, and is back at its default the next time (not saved); Spanish text fits
- [ ] Update online, status lines in order: "Connecting to the network", "Getting the list of what is new", "Comparing it with your library", then (after Download) "Checking your choices" and the download; none stays stuck without moving
- [ ] Kill the launcher (End task) part way through a download, start it again and press Update online: only the remaining part is fetched (watch the progress and `Library\.library`), and `Check my drive` in Full mode finds nothing wrong
- [ ] A file the server refuses or cannot send (remove one file from the server's store): the update finishes, the message says how many files could not be fetched and to press Update online again, and the other files arrived
- [ ] `flushbench.exe` (the "flushbench" artifact of `.github/workflows/build-flushbench.yml`, no Python needed): run it on an NTFS drive with the path of a NEW EMPTY folder you made on that drive as its only argument (it creates and deletes only its own `_flushbench_<pid>` folder inside it); it prints a time per mode, ends with "cleaned up: True", and writes `flushbench_results.txt` next to the exe, not into the target folder; send that file back. The `volume` mode is skipped unless the prompt is run as administrator

## Notices
Needs a test library whose System collection carries a `notices.json` (build one with `libsync notice`; a second with an address and a root signature).
- [ ] A notice without an address, in the update check: the window opens before the download question, shows the title, the date and the text in the chosen language, and has only "Remind me later" and "Got it"
- [ ] Switch to Spanish: title and text show in Spanish; a notice written in one language only shows in that language in both
- [ ] "Got it": the same notice does not appear again, not after closing and restarting the launcher, and not after plugging the drive into another PC
- [ ] "Remind me later" or the window's X: it appears again at the next check
- [ ] A notice that came in on a USB stick or friend pack appears after the import finishes
- [ ] No network (Wi-Fi off, press Update online): the error appears, then the notice stored on the drive
- [ ] A notice with an address and a root signature shows the address as plain text; clicking or double-clicking it does nothing (no browser, no program starts)
- [ ] A notice with an address and NO root signature (or signed only by the signing key) is never shown, and the update still works
- [ ] The update check also shows "Last checked: ..." and how long ago the drive's list of files was installed; after a check the first line says "today"
- [ ] An expired notice is not shown; a notice with markup such as `<b>` is not shown
- [ ] The notice window and the update check make no connection beyond the usual update server (watch with the firewall or Resource Monitor)

## Change screens, check modes and Help (nothing here has been run on Windows yet)
Needs a test library installed from one pack, and a second, newer pack (or an online server) in which one file has a new edition, one
file was moved to another folder, and one file was dropped from the list. Do not use the master library.
Updates screen
- [ ] After choosing what to download and pressing Download, a window "New editions of files you have" lists the changed file, every line ticked, with its size and "was ..." note
- [ ] Space, a click on the tick column and a double-click each tick or untick a line; the keyboard alone (Tab, arrows, Space, Return on Continue) is enough
- [ ] Search narrows the lines; Tick all and Untick all affect only the lines found, and the line under the search says so
- [ ] With many lines (hundreds), the list stays responsive and a note says how many more there are
- [ ] Untick the file and continue: the old edition stays and is not downloaded (nothing is asked of the server for it); tick it: the new edition replaces it
- [ ] Not enough free space for the ticked updates: a message offers "Free up space" and "Back"; unticking some lets it go on
- [ ] Cancel on this screen changes nothing on the drive
Removed screen
- [ ] A window "No longer offered" lists the dropped file, NOT ticked; the text says ticked files go to the _Removed folder and are not erased
- [ ] Continue with nothing ticked: the file stays in the library and now shows as "Kept" in My library (under "Kept, no longer offered")
- [ ] Tick the file and continue: a confirmation names the count and size and says _Removed; Back returns to the list; Move them puts the file under `Library\_Removed`, not erased
- [ ] The next update does not list the kept file again
Moved summary
- [ ] After the update, the finished message shows "Moved to new places" and a "Show what moved" button; the list shows From and To, has a search box, and nothing can be ticked
- [ ] The moved file cost no download (watch the progress and the free space)
Check my drive modes
- [ ] The button opens a picker with Quick (preselected), Sample and Full, each with its sentence; "Continue the full check" is NOT there on a drive that was never fully checked
- [ ] Quick finishes in seconds, shows "n of n" file counts (not bytes) while it runs, and the result says the contents were not read and it does not prove the files are undamaged
- [ ] Delete one file and cut another short: Quick finds both; change one byte without changing the size: Quick does not see it (expected), Full does
- [ ] Sample says how many files it read in full and that it does not prove the drive is undamaged
- [ ] Start Full, press Cancel (it asks first) part way; open the picker again: "Continue the full check" is offered and, when run, the result says how many files were not read again
- [ ] Repair still asks for confirmation and works after a Quick, Sample or Full result with problems
Help
- [ ] The Help button on the home screen opens a window with six topics (the sixth is "Updating the program itself"); each shows its text; Escape closes it
- [ ] The privacy topic says the server can see which files are asked for but not who asks; the text matches `docs/drive-readme.md`
Both languages and scaling
- [ ] Switch to Spanish: every window above shows Spanish text only, nothing cut off, buttons fully visible
- [ ] Screen scaling 100% and 150%: the three lists, the picker and the Help window are fully usable

## Program self-update in the launcher window (not yet checked on Windows)
Needs a drive whose launcher folder differs from a signed `System/launcher-release.json` the server holds (see the runbook, "Releasing a launcher update"), and a Windows VM for the rename questions.
- [ ] Update online, after the list arrives, a question appears BEFORE anything is downloaded: it names the new version, the number of files and the size, says the old version is kept and that your files are not touched, and has "Not now" and "Download now"; closing the window counts as "Not now"
- [ ] "Not now": nothing new appears in `Launcher.staged`, the library update goes on to the chooser as usual
- [ ] "Download now": a progress window says the program update is downloading; then the note "Restart to finish the update" appears with "Later" and "Restart now"
- [ ] "Later": the chooser appears and the library update works; close the program, open it again: the new version is in place (`Launcher.release.json` exists, `Launcher.previous` holds the old files, a `Restore-Launcher-<version>.bat` sits in the top folder)
- [ ] "Restart now": the window closes and the program starts again by itself (frozen exe, same folder, same language), with no tor.exe left running from the old one; the new version is in place
- [ ] Press Update online again after downloading but before restarting: the restart note comes back instead of a second download
- [ ] Press Cancel during the program download: nothing is changed, `Launcher.staged` is gone, the screen is calm
- [ ] A release the program refuses (wrong signer, expired, or the PC clock set far ahead): a calm message says the update was not accepted, nothing was changed, and to check the date and time; the library update still carries on afterwards
- [ ] A new version that crashes on start: the next start puts the old version back and the program starts; a window says the new version did not work and the old one was put back (shown once, not on every start); the same release is not offered again
- [ ] After two clean starts of a new version, `Launcher.previous` and the Restore file are gone
- [ ] In Spanish: the question, the progress text, the restart note, the "not accepted" message and the start-up note are in Spanish only (the details button may show the English reason), nothing cut off
- [ ] Help has the sixth topic "Updating the program itself" / "Actualizar el programa mismo", and its text matches `docs/drive-readme.md`

## Python 3.8 build and the clearnet items (not yet checked on Windows)
- [ ] With a clearnet backup server listed and the main servers unreachable, a warning window appears naming the server and who can see what, with "Do not connect" and "Connect"; closing the window counts as "Do not connect"; the warning is in both languages
- [ ] The Python 3.8 build (Windows 7/8): a listed clearnet mirror is NOT used by default; with `"clearnet": true` in `online.json` it asks first; note the Windows version
- [ ] The Python 3.8 build with a clearnet mirror and `"clearnet": true`: the HTTPS connection to the mirror works with a real certificate, or note the exact error (Windows 7 root certificates may be stale)
- [ ] Certificates in the modern build (Python 3.9+): the packaged launcher can verify a real mirror's certificate (the CA bundle ssl uses inside the build is unverified); try a mirror with an ordinary certificate and note the result

## Windows 7 / 8 / 8.1 (Python 3.8 build, best effort)
- [ ] The launcher starts (if not, photograph the missing-DLL message)
- [ ] Import from USB works
- [ ] The library browser works
- [ ] Online update: note whether Tor starts (it is allowed to fail here)
