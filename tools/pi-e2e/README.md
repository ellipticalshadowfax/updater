# End-to-end test of the updater against the publisher Pi over real Tor

Not part of any build (`tools/` is on the build checker's never-ship list). Everything here uses TEST keys and
random test content; your real keys, library and onion address never go through it.

What it proves that the fake-server suites cannot: real Tor timing, onion client authorization, nginx ranges and
keep-alive, block hashes over the real wire, resume after a killed download, notices, and the real Python 3.8
build with real PyNaCl and stem.

## Files

| File | Use |
|---|---|
| `make_release.sh <scratch> <1-4>` | Build a cumulative test release (1: books, 5 MiB and 12 MiB files; 2: + a book and a plain notice; 3: + a root-signed notice with an address; 4: + a 25 MiB file). Creates test root, backup root and signing keys, trust.json and a delegation on first run. |
| `pi_online_test.py <drive> fast\|slow [--preview-only]` | Drives the launcher model (no Tk) over real Tor. |
| `run_measure.sh` | Operator-run: idle baseline, fast, slow keep-alive, slow reconnect, via `tools/measure_modes.py`. About 20 minutes. |

## Rules

1. Get approval for each class of change on the Pi, and list every change in your report. Read-only
   recon needs none.
2. Back up a config before replacing it; run `nginx -t` before the reload and restore on failure.
3. Never read the Pi's password file when keys work. Never print the onion address, client keys or the contents of
   `authorized_clients`: write the hostname to a mode-600 file and mask it in any output.
4. Keys live in a scratch directory outside the repo and are never reused for a real release. Names that identify
   you, the host or the user must not appear in a built pack (the release leak scan refuses them).
5. Run anything over a few minutes in the background; after any killed run, check
   for leftover tor processes (`pgrep -x tor`) and partial files.
6. Never run two Tor measurements at once; they share the uplink and the Pi.

## Procedure

1. Recon (read-only): `ssh <ADMIN_USER>@<PI_IP>`: tor@default and nginx active, `HiddenServiceDir` exists,
   `authorized_clients` empty, only 127.0.0.1:8080 and ssh listening, free space.
2. Local tools: a tor binary and the Python 3.8 environment with real PyNaCl and stem. If the package manager is
   blocked, a hash-checked `.deb` extract of tor works without root.
3. `sh make_release.sh <scratch> 1`; copy `<scratch>/trust.json` into the test drive.
4. Client authorization: `server/scripts/gen-client-auth.sh test01 <onion-base-name> <scratch>/auth`. Put only
   `test01.auth` on the Pi (mode 600, owner `debian-tor`, into
   `/var/lib/tor/library_hs/authorized_clients/`) and `sudo systemctl reload tor@default`. `test01.auth_private`
   goes only into the test drive's `ClientAuth/`.
5. If the Pi's nginx.conf predates the `/blocks/` location, install the repo's `server/nginx/nginx.conf` (diff
   first, back up, `nginx -t`, reload).
6. Create `/srv/library` (and `releases/`, which `push.sh` does not create) and push:
   `PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER> sh server/scripts/push.sh -n <scratch>/server_root_1`, then without `-n`.
   Check on the Pi with curl to 127.0.0.1:8080: manifest 200, a `/blocks/<hash>` 200, a Range request 206.
7. Test drive: `trust.json`, `Library/`, `online.json` (`{"onion": "<address>.onion"}`), `ClientAuth/*.auth_private`,
   `Tor/tor` (a symlink to the tor binary). Run `pi_online_test.py <drive> fast` with the 3.8 interpreter; compare
   files with `cmp` against the sources; `python -m libsync check --lib <drive>/Library --trust <drive>/trust.json`.
8. In order, each with the next release pushed: fresh install (fast); slow mode on a second fresh drive;
   release 2 (plain notice appears at the update check); release 3 (root-signed address notice appears);
   release 4, killing the run mid-download (`timeout -s KILL`), expecting a partial file of a whole number of 2 MiB
   blocks and no tor left, then rerunning to completion with a byte-identical file.
9. Optional measurement with `run_measure.sh`; always include the idle baseline.

## Pitfalls seen

- Cold-start connects to an onion often exceed the 60 s SOCKS timeout once. The real fetcher retries; any ad hoc
  client needs a first-connection retry. Warm Tor state (the data directory kept on the drive) cut a first
  connect from over a minute to about ten seconds.
- A single tool call that hits its time limit leaves unknown state: use background runs and check afterwards.
- Tests whose result depends on the interpreter fail only on the other interpreter: run the suites under every
  shipped Python.
- The preview shows the full download size even when a partial file exists; it does not subtract it.
