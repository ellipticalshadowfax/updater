# Setup and operator guide

Detailed setup, test, release and build instructions for people who publish a catalogue or work on the code. For an
overview of the project see the [README](../README.md); for step-by-step publisher procedures see
[operator-runbook.md](operator-runbook.md); for formats and library internals see [../core/README.md](../core/README.md).

Placeholders in `<ANGLE_BRACKETS>` and paths such as `/path/to/updater` are yours to fill in. Keep real names, host names,
onion addresses and keys out of any file you commit: use your own shell, a git-ignored `local/` or `release/` folder, or
the signing machine.

## 1. Environment setup

Two virtualenvs exist on the build machine; the only runtime dependency of the core is PyNaCl (`core/requirements.txt`,
`pynacl>=1.4`); the launcher build also needs `stem` and PyInstaller.

| Env | Interpreter | Use |
|---|---|---|
| `$HOME/.local/share/updater-build-modern` | Python 3.12 | Daily driver: tests, CLI, tools. Also the "modern" build environment. |
| `$HOME/.local/share/updater-build-py38` | Python 3.8 | The floor. Run the tests here too: some tests depend on the interpreter and fail only on the other one. |

Recreate one from scratch (the pins are in `packaging/`; if `stem`, which is source-only, cannot fetch setuptools,
install `setuptools wheel` first and add `--no-build-isolation`):

```bash
python3.12 -m venv ~/.local/share/updater-build-modern
~/.local/share/updater-build-modern/bin/python -m pip install -r packaging/requirements-build-modern.txt
python3.8 -m venv ~/.local/share/updater-build-py38
~/.local/share/updater-build-py38/bin/python -m pip install -r packaging/requirements-build-py38.txt
```

Shell setup used in every command below:

```bash
REPO=/path/to/updater
PY=$HOME/.local/share/updater-build-modern/bin/python
export PYTHONPATH=$REPO/core
LS="$PY -m libsync"        # or: cd $REPO/core && $PY -m libsync ...
```

Code rule: keep all source Python 3.8-compatible (no `match`, no `X | Y` types, no 3.9+ stdlib calls), since the py38
build and the real-Tor 3.8 run exist to catch exactly that.

`$LS --help` lists the subcommands: `keygen trust delegate build amend adopt pairs release endpoints launcher-release notice
preview import request fill remove remove-collection restore status check repair`. `$LS <sub> --help` shows each one's
flags; use it before copying any command from a document.

## 2. Running the tests

Three suites, all `unittest`, no network, throwaway test keys and scratch trees. Last run: core 664, fetch 329, launcher 443, all OK, under both Python 3.12 and 3.8; the 3.8 run was made without `DISPLAY` and so skipped 29 launcher tests (the Tk tests); the 3.12 run had the nested display below. Counts change as tests are added. `python tools/run_tests.py [interpreter]` runs the three suites in parallel and prints the counts (about 30 s on the last run); the raw commands follow.

```bash
cd $REPO/core && $PY -m unittest discover -s tests -t .          # core
cd $REPO/core && $PY -m unittest discover -s fetch_tests -t .    # fetcher (local fake servers)
cd $REPO      && $PY -m unittest discover -s launcher/tests -t . # launcher (model, chooser, self-update; includes a Tk smoke test)
```

The Tk tests need a display and are skipped without one. To run them without windows appearing on your desktop, use a nested
X server (never your real display):

Xephyr must be installed first (the package name depends on your distribution). It needs a moment to start before the first test run uses it.

```bash
Xephyr :99 -screen 1280x900 -ac -no-host-grab &
DISPLAY=:99 $PY tools/run_tests.py $PY
```

Repeat all three with `PY=$HOME/.local/share/updater-build-py38/bin/python` before any release or build. The
Windows workflow runs the same three commands (below). A single test file: add its module, for example
`cd core && $PY -m unittest tests.test_release -v`.

Quick sanity walkthrough of the whole publisher-to-drive-to-friend flow on the sample library (scratch dir, deleted after):

```bash
sh $REPO/samples/demo.sh        # uses python3 on PATH; needs PyNaCl importable
```

### The example spec

`samples/spec-example.json` is a spec over invented placeholder collections. It shows the optional keys `default`
(what the chooser ticks first), `include` (several collections sharing one source folder), `sidecars` (cover and `.opf`
linking) and the build-only `exclude` / `exclude_dirs`. It has no source tree of its own: `libsync build` needs one folder
per collection under `--source`. Make a scratch tree and build it with throwaway keys:

```bash
W=$(mktemp -d); S=$W/src
mkdir -p "$S/Example Favorites" "$S/Example Manuals" "$S/Example Library/Author/Book (1)" "$S/Example Videos" "$S/System"
echo a > "$S/Example Favorites/a.txt"; echo b > "$S/Example Manuals/m.epub"; echo c > "$S/Example Manuals/m.pdf"
echo d > "$S/Example Manuals/index.csv"; echo e > "$S/Example Library/Author/Book (1)/Book.epub"
echo f > "$S/Example Library/Author/Book (1)/cover.jpg"; echo g > "$S/Example Videos/v.txt"; echo h > "$S/System/notes.txt"
for k in root backup signing; do $LS keygen $W/$k.key | tail -1 > $W/$k.pub; done
$LS delegate --root-key $W/root.key --signing-pub "$(cat $W/signing.pub)" --serial 1 --days 30 --out $W/d/delegation.json
$LS build --spec samples/spec-example.json --source "$S" --key $W/signing.key --delegation $W/d/delegation.json --out $W/pack
```

The build test in `core/tests/test_stage_launcher.py` does the same on every run.

## 3. Trust chain and what stays offline

```text
 root key  ─┐ (equal power; both public keys are embedded on every drive in trust.json)
 backup root┘──signs──► delegation.json (signing key, serial, expiry)
                              └─ signing key ──signs──► manifest.json
 root or backup root ALSO sign, and the delegated signing key can NOT:
     System/endpoints.json(.sig)          onion/mirror/client-key changes
     System/launcher-release.json(.sig)   program (self-)updates
     System/notices.json.sig              any notice that contains an address
```

Clients reject a delegation with a serial below the highest they have seen (this retires a leaked signing key) and past
its expiry (judged by the PC's clock). A stolen signing key can publish content but cannot redirect users, ship a program,
or push persuasive text with a link.

| Item | Where it lives | Never |
|---|---|---|
| Root key, backup root key | **Offline machine only**; two offline backups | in this repo, on the signing machine's network, on the Pi, in any chat or tool output |
| Delegated signing key | The signing machine (rotatable) | on the Pi |
| Onion identity (`hs_ed25519_secret_key`) | The Pi, plus an encrypted offline backup | in the repo or on the signing machine |
| Client-auth private lines (`*.auth_private`) | Offline vault and each batch's drives (`ClientAuth/`) | in the repo |
| Public: `trust.json` and the delegation file (`delegation.json` + `.sig`) | Wherever you publish them; they hold public data only | n/a |

Any `*.key` is git-ignored, but do not rely on that: keys, hash lists, packs and built manifests stay under `local/` or on
the signing machine. Real names, host names and onion addresses go only into your own shell (`--forbid` values, `PI_HOST`),
never into a file in the repo. `verify.sh`, the release leak scan and `check_build.py` all refuse a pack or kit that
carries forbidden names or key files.

Making keys and the trust file (do it once, offline; `keygen` writes the key to the path and prints the public key as its
last line):

```bash
$LS keygen <ROOT_KEY_PATH>            # repeat for the backup root and the signing key
$LS trust --root <ROOT_PUB_HEX> --backup-root <BACKUP_PUB_HEX> <OUT>/trust.json
$LS delegate --root-key <ROOT_KEY> --signing-pub <SIGNING_PUB_HEX> --serial 1 --days 365 --out <DIR>/delegation.json
```

Lost or stolen root, key rotation and delegation renewal: runbook section 11 ("Renewing the delegation", "Rotating the
signing key", "Root key lost or compromised"). Renew the delegation at least a month before it expires.

## 4. Making a release, end to end

Procedures are in `docs/operator-runbook.md` section 5 (publishing) and section 11 (release and key procedures). The
outline:

1. **Source and spec.** A spec (for example `samples/spec-example.json`, or your own under the git-ignored `release/` or `local/`) names collections (`id`, titles, `type`, `lang`, `dest`, `atomic`,
   `version`, optional `src`, `include`, `default`, `sidecars`) and build-only `exclude`, `exclude_dirs`, `exclude_paths`.
   Raise the spec `version` and the `version` of every collection whose files changed. Details: runbook section 5, `core/README.md`.
2. **Build, verify, leak-scan, push (one command).** On the signing machine, into a NEW EMPTY output folder:

   ```bash
   server/scripts/release.sh --spec <SPEC> --source <SOURCE> --key <SIGNING_KEY> --delegation <DELEGATION_FILE> \
       --trust <TRUST_JSON> --out <NEW_EMPTY_DIR> --forbid <YOUR_NAME> --forbid <YOUR_HOSTNAME>
   ```
   Without `--push` it builds the pack, verifies it with client code (signature chain, serial, expiry, every store hash, block
   lists) and scans for names. Add `--push --dry-run`, then `--push`, with `PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER>` in the
   environment. For a rehearsal without a Pi use `--local-dest <FOLDER>` (a folder with empty `store/` and `releases/`).
   Other flags: `--warn-days`, `--min-serial`.
3. **Or the steps separately** (what `release` wraps):

   ```bash
   $LS build --spec <SPEC> --source <SOURCE> --key <SIGNING_KEY> --delegation <DELEGATION> --out <PACK> [--workers 4] [--progress]
   sh server/scripts/verify.sh <PACK>
   PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER> sh server/scripts/push.sh -n <PACK>   # dry run
   PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER> sh server/scripts/push.sh <PACK>      # real: atomic switch of the `current` symlink
   ```
   `push.sh` uploads new `store/<sha256>` and `blocks/` by content, the four signed files into a new `releases/<id>`, checks
   that every listed file is present on the Pi, then switches `current` in one step. The previous release is kept; roll back
   with `ln -sfn releases/<OLD_ID> current` as the deploy user. Options: `PI_PORT`, `PI_BASE`, `PI_SSH_KEY`, `-n` (dry run),
   `-p` (partial, for manifest-only releases).
4. **Drive already holds the files (a large existing library).** `build --manifest-only` (optionally `--known-hashes FILE`
   computed on the machine that holds the files) hashes and signs without copying; push with `verify.sh --partial` / `push.sh -p`; refresh the drive
   itself with `$LS adopt --lib <DRIVE>/Library --pack <PACK> --trust <TRUST_JSON> [--verify] [--refresh]`. Runbook section 5,
   "A drive that already holds its files".
5. **Verify afterwards.** On the Pi, the curl checks in runbook section 4 (200 manifest, 206 on a Range request, 404 on
   directory listings, no `Server:` version). On a drive: `$LS check --lib <DRIVE>/Library --trust <TRUST_JSON> [--quick|--sample [PERCENT]|--full|--resume]`.
   Quick (the default) reads no file and cannot prove the bytes; only `--full` (or `--resume`) does. For a real-Tor check of
   the published release use `tools/pi-e2e/` (section 9).
6. **Data-only changes** that ride in the System collection (raise its `version` and the spec's, then release as above):
   - bridges: edit `System/bridges.json` (runbook "Rotating bridges"; "When every bridge is dead" for the offline route);
   - notices: `$LS notice --out <DIR> --id <ID> --date <YYYY-MM-DD> --title-en ... --text-en ... [--title-es ... --text-es ...]`;
     a notice containing an address needs `--root-key` and `--trust` (offline root signature);
   - endpoints/mirrors/client key: `$LS endpoints --draft <DRAFT> --root-key <ROOT_KEY> --trust <TRUST_JSON> --serial <N> --days <D> --out <DIR>` (offline root);
   - small additions without the source tree: `$LS amend --pack <OLD_PACK> --add <ADD.json> --source <DIR> --key <SIGNING_KEY> --trust <TRUST_JSON> --out <NEW_EMPTY_DIR>`.
7. **Pi-side work** (onion service, nginx, firewall, pfSense, backups, client-auth batches, maintenance window, hardening
   checklist): runbook sections 2 to 9. Client authorization pair for a batch: `server/scripts/gen-client-auth.sh <batch> <onion-without-.onion> <outdir>`
   on the signing/admin machine, public half to the Pi, private half into that batch's drives.

Do not prune `store/` on the Pi automatically; runbook section 5, "Pruning".

## 5. The Windows build and `check_build.py`

PyInstaller cannot cross-compile, so `Launcher.exe` is built on a Windows runner.

- Workflow: `.github/workflows/build-windows.yml`, `workflow_dispatch` only. Matrix: `modern` (Python 3.12, Windows 10/11)
  and `py38` (Python 3.8, Windows 7/8/8.1, best effort). Steps: install pinned requirements, run the three test suites
  (`continue-on-error`, so a failure does not withhold the exe: read the run summary line "tests on Windows"), `python
  packaging/build.py <name>`, then download the Tor Expert Bundle, check it against the pinned `TOR_BUNDLE_SHA256`, and copy
  `tor.exe` and the pluggable-transport exes into `Tor/`. Artifacts: `drive-kit-modern` and `drive-kit-py38`, each the
  contents of `Launcher/` (`Launcher.exe`, `_internal/`, `Tor/`).
- Run it: the code must be on your GitHub repository first. Then
  `gh workflow run build-windows.yml`, `gh run watch`, and
  `gh run download <RUN_ID> -n drive-kit-modern -D <DIR>` (and `-n drive-kit-py38`).
- **Always run `check_build.py` on the downloaded folder, on your machine:**

  ```bash
  $PY packaging/check_build.py <KIT_FOLDER> --forbid "<YOUR_NAME>" --forbid "<YOUR_HOSTNAME>"
  ```
  Exit 0 and a last line `OK` is a pass; otherwise `FAILED: n problem(s)` and a list. It also adds this machine's user
  name, host name, home folder and repo path itself; each `--forbid` value must be 3 or more characters. It reads inside the
  files including `Tor/`. (`build.py` only checks before the Tor bundle is copied in, so this run is the one that counts.)
  On a fail, do not stage or ship the kit.
- Building by hand on a Windows PC works too: `python packaging/build.py modern|py38` from the matching venv
  (modern needs a Python newer than 3.8; py38 needs 3.8 exactly). Output: `dist/<name>/Launcher/`.
- What goes on a drive: the kit's contents at the top of the NTFS drive, next to `trust.json`, `online.json`, `ClientAuth/`
  and `Library/`. Those four are never in the repo or the build; you add them. A drive's `online.json` holds the onion
  address (and, for the first update, bridge lines; apply them with `tools/release_v5.py online-bridges`).
- Tor Expert Bundle upgrades: change `TOR_VERSION` and `TOR_BUNDLE_SHA256` in the workflow together, after checking the hash
  against Tor's `sha256sums-signed-build.txt`, then re-check the bridge lines (`samples/release-inputs/README.md` shows the format).

Use `docs/windows-test-checklist.md` on a spare drive and a VM (Windows 10/11 modern; Windows
7/8 for py38). Record what passed and what did not so the docs list only what was tested.

### The Linux build

PyInstaller builds for the OS it runs on, so build on Linux. Python, `stem` and PyNaCl are bundled into the program; Tor
is added beside it (needs `python3-tk` on the build machine; the target needs only a desktop):

```bash
$PY -m pip install -r packaging/requirements-build-modern.txt
$PY packaging/build.py modern                    # dist/modern/Launcher/{Launcher,_internal/}; runs check_build.py on it (no Tor yet)
$PY packaging/linux_tor.py dist/modern/Launcher  # pinned, checksummed Linux Tor Expert Bundle into Launcher/Tor/
$PY packaging/check_build.py dist/modern/Launcher --forbid "<YOUR_NAME>" --forbid "<YOUR_HOSTNAME>"
```

Run them in this order: build, then `linux_tor.py`, then `check_build.py` by hand. The check inside `build.py` runs before
Tor is copied in, so only the last run covers `Tor/`. Then add `trust.json`, `online.json`, `ClientAuth/` and `Library/` next to
`Launcher`, as on Windows. A drive mounted
`noexec`, or a `Tor/tor` without the executable bit, is reported by name when you press Update online; a `tor` on `PATH`
is used if `Tor/tor` is absent. Bump `TOR_VERSION` and `TOR_BUNDLE_SHA256` in `linux_tor.py` together with the Windows pins.
From source, `python -m launcher --app-dir <FOLDER>` works too (needs `pynacl` and `stem` installed).

## 6. Launcher releases, self-update and the first hop

**Later updates (self-update, root-signed).** A launcher release is `System/launcher-release.json` plus a detached
`.sig` from the offline root (or backup root): version, serial, expiry, and every launcher-folder file with its SHA-256 and
size. A client fetches only the changed files (a code-only update is a few MB), asks the user first, stages into
`Launcher.staged/`, swaps by renames on the next start (old files to `Launcher.previous/`), and rolls back by itself if the
new version does not start cleanly. `Restore-Launcher-<old version>.bat` sits beside the program while an update is on
trial. Tor binaries are in the list but updating them is out of scope.

```bash
$LS launcher-release issue  --folder <LAUNCHER_FOLDER> --version <NAME> --serial <HIGHEST_PLUS_1> --days <D> \
      --root-key <ROOT_KEY> --trust <TRUST_JSON> --out <NEW_DIR> --forbid <NAME> --forbid <HOST>     # offline machine
$LS launcher-release verify --release <DIR>/launcher-release.json --sig <DIR>/launcher-release.json.sig \
      --trust <TRUST_JSON> --folder <LAUNCHER_FOLDER>
```
Then put both files in the System collection's source folder, make the launcher folder's files available to the server as
an optional `Launcher update` collection (`tools/stage_launcher_folder.py`, below), raise versions, and release. Details,
expiry choice and caveats: runbook, "Releasing a launcher update". The swap has not been run on Windows; test each release
on a real drive first.

**The first hop: a drive already in the field.** That drive runs a launcher with no updater, so it cannot verify a
launcher release. It receives the new launcher folder as ordinary library files of an optional collection, plus a
root-signed notice that states the SHA-256 of `SHA256SUMS.txt` and the manual install steps. This is a deliberate trade-off for that one
drive (a stolen signing key could swap that folder; the root-signed notice is how the user catches it). Every update after
it is verified against the root by the new launcher.

```bash
mkdir -p <STAGING>/launcher-store
PYTHONPATH=$REPO/core $PY $REPO/tools/stage_launcher_folder.py <LAUNCHER_FOLDER> --source <SPEC_SOURCE_ROOT> --store <STAGING>/launcher-store
```
It copies the folder to `<SPEC_SOURCE_ROOT>/Launcher update/`, writes `SHA256SUMS.txt`, copies each file once as
`launcher-store/<sha256>` and prints the SHA-256 of `SHA256SUMS.txt` (the value for the notice token `@SUMS_SHA256@`). It
refuses an existing target; if the launcher folder changes, delete the staged folder and re-run, and re-issue the notice.
Example notice texts: `samples/release-inputs/notice-first-hop-en.txt`, `-es.txt`.

**The whole v5 sequence** (commit, build kits, check, bridges, stage, root signing, v5 manifest, push, fresh-client test,
refresh your drive) is numbered in runbook section 11, "Release v5 and the first hop: operator steps". Everything in that list
needs your keys, drive, Pi, GitHub or real Tor. Helpers for it (`tools/release_v5.py`, no keys,
no network):

```bash
$PY tools/release_v5.py merge-spec --spec <SPEC> --add samples/release-inputs/launcher-collection.json --out <SPEC_OUT>
$PY tools/release_v5.py online-bridges --online <DRIVE>/online.json --bridges samples/release-inputs/online-bridges-snippet.json
$PY tools/release_v5.py summary <PACK>/manifest.json            # files per collection, default flags, thumbnails left
$PY tools/release_v5.py leak-scan <FILE>... --forbid "<NAME>"   # exit 1 on any hit
```

## 7. Testing against the publisher Pi over real Tor (optional)

`tools/pi-e2e/` proves what the fake-server suites cannot (real Tor timing, onion client auth, nginx ranges, resume after a
killed download, notices, the real Python 3.8 build). It uses TEST keys and random test content only; never your real keys,
library or onion address. Read `tools/pi-e2e/README.md` fully before running it: it lists the rules (approval before
each class of change on the Pi, back up configs, `nginx -t` before reload, never print the onion address or client keys,
check for leftover `tor` processes). Entry points:

```bash
sh tools/pi-e2e/make_release.sh <SCRATCH> <1|2|3|4>                              # cumulative test releases, test keys
$PY tools/pi-e2e/pi_online_test.py <DRIVE_DIR> fast|slow [--preview-only] [--chooser]
sh tools/pi-e2e/run_measure.sh     # needs ONION, TOR, AUTH, BIGFILE, OUT (see its header); ~20 min; one Tor measurement at a time
```
`tools/measure_modes.py` is the measurement tool behind `run_measure.sh`; it requires `--confirm-test-onion` and is never
pointed at the production service. `tools/` is on the build checker's never-ship list.

### Flush benchmark (Windows)

`tools/flushbench.py` measures how long writing the same files takes with different flush strategies (`none`, `per-file`,
`threads-N`, `big-only`, `volume`) on a given drive; it writes a results text file. Windows keeps a flush per file in the staging
step, because it has no such call that works without administrator rights (the volume mode is the closest candidate); this tool is meant to show what that costs. Run it as
`python tools/flushbench.py <TARGET_FOLDER> [--small N] [--big MB] [--runs R] [--out FILE]`. It only creates one new folder,
`_flushbench_<pid>`, inside the folder you give it, writes there and deletes it again; it touches nothing else on the drive and
refuses to run if the folder does not exist. The `volume` mode needs an administrator prompt and is skipped if not permitted.
`.github/workflows/build-flushbench.yml` builds a one-file `flushbench.exe` on a Windows runner (artifact `flushbench`) so the
drive's PC needs no Python. No Windows results exist yet.

## 8. Operator-only steps

Treat these as manual, human-approved work, not something to automate:

- Anything that touches the root or backup root key: creating, backing up, signing a delegation, endpoints, address-bearing
  notices, launcher releases.
- Anything on the Pi or the firewall: pushes, config changes, client-auth keys, backups.
- Pushing to GitHub and running the Windows workflow; downloading its artifacts into your tree.
- Real-Tor tests and Windows VM tests; a full library hash run; refreshing a real drive with `adopt --refresh`.
- Deciding what ships: collection ids, default flags, key custody, co-signers.
