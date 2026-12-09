# updater

An offline library updater: a publisher distributes a **signed catalogue of files** over **Tor onion services** to
a USB drive that carries its own launcher. The person holding the drive picks what they want, the launcher fetches it,
checks every byte, and never leaves the library half-written.

It is built for people who need books and learning material kept up to date while the network around them is watched
or unreliable: the server never learns who is asking, and nothing a drive receives is trusted unless a signature chain
and a hash prove it.

> **Setting up, testing, building or publishing?** See **[docs/SETUP.md](docs/SETUP.md)** (environments, running the
> suites, release process, Windows build, operator steps) and the
> [operator runbook](docs/operator-runbook.md) (server and key procedures).

## Features

- **Signed manifests with a key chain.** Offline root keys sign a delegation to a day-to-day signing key; the signing
  key signs each manifest. Every file is also checked by SHA-256, so any channel (Tor, a USB stick, a friend's drive)
  can carry a release safely.
- **Crash-safe, journaled imports.** One verifying importer serves online updates, "Add from USB" and friends' packs.
  A bad signature, a newer format or too little disk space stops the run and changes nothing; a power cut mid-import is
  recovered on the next start.
- **A chooser for what to download.** Lazy tree of collections and folders, name search, file-type filters, and a fit
  bar that shows whether the selection fits the free space.
- **Check modes.** "Check my drive" in quick, sample, full and resumable modes, with plain-language statements of what
  each mode does and does not prove, plus repair.
- **Change handling.** Updated files, moved files and files the publisher removed are shown on their own screens; moves
  apply by themselves, removed files are kept unless the user ticks them for deletion.
- **Self-updating launcher with rollback.** A root-signed launcher release is fetched file by file, staged, swapped in
  by renames at the next start, and rolled back automatically if the new version does not start cleanly.
- **Tor-only transport.** The publisher runs a v3 onion service with client authorization behind nginx; drives carry
  a bundled Tor and public bridges. There are no per-user identifiers in requests, packs or logs.
- **English and Spanish UI**, with notices the publisher can sign and show inside the launcher.

## How it works

```mermaid
flowchart LR
    SRC["Source tree + spec"] -->|"libsync build / release"| PACK["Signed pack<br/>manifest + store/sha256"]
    ROOT["Offline root keys"] -->|"sign delegation"| DEL["Delegated signing key"]
    DEL -->|"signs manifest"| PACK
    PACK -->|"push"| PI["Publisher server<br/>nginx + Tor onion service"]
    PI -->|"Tor"| L["Launcher on a USB drive"]
    PACK -.->|"USB stick / friend's pack"| L
    L -->|"verify, journaled import"| LIB[("Library on the drive")]
```

## Project status

- The core library, the downloader and the launcher are covered by three `unittest` suites (about 1,400 tests) that run
  against local fakes, with throwaway keys and scratch trees.
- The Windows launcher is built on GitHub's Windows runners from `.github/workflows/build-windows.yml`; the tests pass
  there. `docs/windows-test-checklist.md` lists what still needs a hands-on pass on real Windows machines.
- A Linux launcher kit can be built too (`docs/SETUP.md`, "The Linux build"); it has not had a checklist pass like the Windows one.
- One end-to-end run against a real onion service exists (`tools/pi-e2e/`, test content only).
- The source stays Python 3.8-compatible; a second, best-effort build targets Windows 7/8.

## Repository layout

| Path | What |
|---|---|
| `core/libsync/` | The library and CLI (`python -m libsync`): keys, manifests, build, import, check/repair, notices, release. |
| `core/fetch/` | The Tor/SOCKS/HTTP downloader. |
| `core/tests/`, `core/fetch_tests/` | Core and downloader test suites. |
| `launcher/` | The Tk launcher: model, chooser, online update, self-update; tests in `launcher/tests/`. |
| `packaging/` | PyInstaller build driver, pinned requirements, and the built-kit leak check. |
| `server/` | Hardened configs and scripts for the publisher machine (Tor, nginx, firewall, SSH, systemd). |
| `tools/` | Publisher helpers, the test runner `run_tests.py`, and the real-Tor end-to-end harness. |
| `samples/` | A tiny sample library, `spec.json`, `spec-example.json` and a demo script. |
| `docs/` | Setup guide, operator runbook, Windows checklist, and the end-user README. |

## Quick start

```bash
git clone https://github.com/<your-account>/updater.git && cd updater
python3 -m venv .venv && . .venv/bin/activate
pip install "pynacl>=1.4"
python tools/run_tests.py          # core, fetcher and launcher suites
sh samples/demo.sh                 # publisher -> new drive -> friend pack, in a scratch directory
```

The launcher's Tk smoke tests are skipped when no usable Tk is installed. More commands: [docs/SETUP.md](docs/SETUP.md).

## Documentation

| Document | For |
|---|---|
| [docs/SETUP.md](docs/SETUP.md) | Environments, running tests, releases, the Windows build, operator-only steps. |
| [docs/operator-runbook.md](docs/operator-runbook.md) | Server setup, hardening, publishing, key rotation, notices, launcher releases. |
| [core/README.md](core/README.md) | Developer reference: formats, modules, CLI, state and manifest fields. |
| [docs/drive-readme.md](docs/drive-readme.md) | The end-user README (English and Spanish), identical to the in-app Help. |
| [docs/windows-test-checklist.md](docs/windows-test-checklist.md) | Manual test list for real Windows machines. |
| [tools/pi-e2e/README.md](tools/pi-e2e/README.md) | End-to-end test against a real onion service. |
| [samples/release-inputs/README.md](samples/release-inputs/README.md) | Example publisher inputs (bridges, notices, launcher collection). |

## Security model in brief

- Two **root keys** (root and backup root, equal power) stay offline; both public keys are embedded on every drive.
  They sign a **delegation** (signing key, serial, expiry); clients refuse a lower serial or an expired delegation.
- The delegated **signing key** signs manifests only. It cannot sign endpoint changes, launcher releases or notices
  that contain an address: a stolen signing key can publish content but cannot redirect users or ship a program.
- Every file is verified by hash, every manifest by signature, before anything is written; failures change nothing.
- The server sees only Tor traffic to an onion service with client authorization, keeps no logs, and holds no
  root-key material.
- Real names, host names and onion addresses stay out of repository files; release and build checkers refuse packs or
  kits that carry forbidden names or key files. The `release/` and `local/` folders are git-ignored for your own
  private inputs.

## Contributing

Issues and pull requests are welcome. Keep the source Python 3.8-compatible, add a test with a change, and run
`python tools/run_tests.py` (also under a Python 3.8 interpreter when you touch code) before sending it. Do not commit
keys, real onion addresses, host names or private catalogue specs; see `.gitignore` and [docs/SETUP.md](docs/SETUP.md).

## License

MIT, see [LICENSE](LICENSE).
