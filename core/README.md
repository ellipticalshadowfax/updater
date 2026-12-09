# core: the libsync library and CLI

Python 3.8-compatible, only dependency PyNaCl (`pip install -r requirements.txt`).

    cd core && python3 -m unittest discover -s tests -t .      # full suite
    sh samples/demo.sh                                          # CLI walkthrough on the sample library

Run the CLI from `core/` as `python3 -m libsync <subcommand> ...` (or put `core/` on `PYTHONPATH`). Sections: [Module map](#module-map) ·
[CLI reference](#cli-reference) · [Worked example](#worked-example-scratch-data) · [State and manifest fields](#state-and-manifest-field-reference) ·
[Crash safety and the journal](#crash-safety-and-the-journal) · [Tests](#test-layout) · [Python 3.8 floor](#python-38-floor-rules). The feature
sections that follow (adopt, check, defaults and sidecars, selection, changes, System files, notices, block hashes, download modes) are the
detailed reference for each area.

## Module map

`libsync/` (publisher and library logic, one dependency: PyNaCl):

| Module | Role |
|---|---|
| `paths` | NTFS-safe relative path validation; names `META` (`.library`), `REMOVED` (`_Removed`), `.yours` |
| `keys` | root + backup root -> delegated signing key; serial, expiry; `verify_root_signature` (root/backup root only) |
| `manifest` | format v1 parsing, strict collection checks, `collection_default`, `valid_links`, `load_verified` |
| `build` | publisher: spec + source tree -> signed pack (`store/`, optional `blocks/`), `--manifest-only`; one read per file (see "Publisher side: one-pass build and fill") |
| `amend` | add collections/files to an existing signed manifest and re-sign; delta output (new files only) |
| `blocks` | block-hash lists (`bs`/`bh`) served at `/blocks/<hash>` |
| `release` | publisher gate: build, verify with client code, scan for forbidden names, optional push |
| `request` / `fill` | friend request and donor pack (offline sharing) |
| `fastcopy` | publisher-side streaming copy (`copy_hashing`, `sync_all`) used by `build` and `fill` |
| `plan` / `commit` / `importer` | reconcile; crash-safe journaled commit; import, preview, `recover`, `changes` |
| `selection` | what the drive wants (`wanted`, `wanted_known`); statuses, defaults, `freeze_current` |
| `changes` | `Changes` lists (new/updated/moved/removed) and the apply `Summary`; `kept_files` |
| `supersedes` / `pairs` / `report` | publisher pair files and notes (`read_pairs`, `build_entries`); the `pairs` suggestion helper; the drive's `_Removed/WHAT CHANGED.txt` |
| `adopt` | record files already on a drive as installed |
| `library` | user removal (tombstones), restore, status; `remove_batch` removes many files and collections in one pass |
| `check` | "Check my drive": quick / sample / full / resume verify, and repair; `check-state.json` |
| `state` | `.library/state.json` load/save/validate; `live_entries`, `present` |
| `endpoints` | root-signed server list (`System/endpoints.json`) |
| `notices` | plain-text notices (`System/notices.json`) |
| `launcher_release` | root-signed launcher file list (`System/launcher-release.json`): issue, verify |
| `faults` | `tick(label)` fault-injection hook; tests install a raising hook to simulate power loss |
| `errors`, `util` | plain-sentence error classes; `atomic_write`, `canonical` JSON, hashing helpers |
| `cli`, `__main__` | `argparse` front end for everything above |

`fetch/` (online client, Tor; no GUI): `downloader` (resumable, block-checked downloads, fast/slow modes, `Fetcher`) · `httpget` (HTTP
transport, TLS) · `socks5` · `tor` / `torrc` (Tor control and config) · `bridges` (`System/bridges.json`) · `endpoints` (client use of the
server list) · `notices` (`choose`, last-check helpers) · `launcher_update` (client side of launcher releases: `find_offer`,
`download_changed`) · `errors`. The Tk launcher is in `../launcher/` (`selfupdate.py` does the swap and rollback).

Trust chain: clients embed `root` and `backup_root` public keys. Either root signs a delegation
`{key, serial, expires}`; the delegated key signs `manifest.json`. A pack is `manifest.json`, `.sig`,
`delegation.json`, `.sig`, `store/<sha256>`. Clients reject delegations below the highest serial seen
(this retires a compromised signing key) and past `expires`.

Crash safety: an import stages files in `.library/staging/` (hashing each against the manifest while it is copied), makes the
staged data durable, writes `.library/journal.json` atomically, then replays idempotent steps. Interrupted before the journal: nothing
changed. After: finished by `importer.recover(lib)`, which every entry point calls first. User files in the way become `<name>.yours`.
Details in "Crash safety and the journal".

## CLI reference

`python3 -m libsync <subcommand> [flags]` from `core/`. Flags below are the real ones (`libsync <sub> --help` is authoritative). A
`LibsyncError` prints one plain sentence on stderr and exits 1; `check`, `repair` (damage found without `--yes`), `preview` (does not fit)
and `launcher-release verify --folder` (folder differs) also return 1. Keys are never printed except the public half from `keygen`.
`--now`, `--min-serial` and `--progress` exist for tests, rollback checks and long runs. `--trust` is always a `trust.json` file.

**Keys and trust**

| Command | Flags | What it does |
|---|---|---|
| `keygen OUT` | positional `out` | Writes a new private key file (refuses to overwrite) and prints the public key as the last line. Use for root, backup root and signing key |
| `trust OUT` | `--root HEX --backup-root HEX` | Writes `trust.json` (the two root public keys clients embed) |
| `delegate` | `--root-key F --signing-pub HEX --serial N --out F [--days D=365] [--expires UNIX]` | Root signs a delegation `{key, serial, expires}`; `--expires` overrides `--days`. Writes `delegation.json` + `.sig` |

**Publisher**

| Command | Flags | What it does |
|---|---|---|
| `build` | `--spec F --source DIR --key F --delegation F --out DIR [--manifest-only] [--workers N=1] [--known-hashes F] [--progress]` | Spec + source -> signed pack (`manifest.json`, `.sig`, `delegation.json`, `.sig`, `store/`, optional `blocks/`). `--known-hashes` is a file of `<sha256>  <manifest path>` lines computed elsewhere. Optional `[--supersedes F --prev-pack DIR] [--notes F]`: see "Supersedes and notes" |
| `amend` | `--pack DIR --add JSON --source DIR --key F --trust F --out DIR [--now UNIX]` | Adds collections/files to a verified pack and re-signs (version + 1, delegation kept; `supersedes` and `notes` are carried over unchanged). Output holds only the new files (a delta). Nothing is changed or removed. `--add` is a JSON file: `{"collections": {id: {...}}, "files": [{"col", "path", "from", "prio"?}]}` |
| `release` | `--spec F --source DIR --key F --delegation F --trust F --out DIR [--warn-days N=30] [--min-serial N] [--now UNIX] [--forbid NAME]... [--push] [--local-dest DIR] [--dry-run] [--push-script F] [--supersedes F --prev-pack DIR] [--notes F]` | Build, verify with client code, check key expiry, scan for the publisher's names, optionally push via `server/scripts/push.sh` (`--local-dest` pushes into a local folder; `--dry-run` passes `-n`). Without `--push`/`--local-dest` it only builds and verifies |
| `pairs` | `--prev-pack DIR --next-pack DIR --out CSV [--moves F]` | Offline helper for a reorganization: compares two (possibly manifest-only) packs and proposes which old file each new file replaces. Writes `CSV` (`old,new,confidence,reason`) and `pairs-unmatched.txt` beside it; a person edits the CSV and passes it to `--supersedes`. Nothing is applied automatically. `--moves` rows (`old,new`, CSV or JSON) win over the name guess |
| `endpoints` | `--draft F --root-key F --trust F --serial N --out DIR [--days D=180] [--expires UNIX] [--forbid NAME]...` | Builds and root-signs `endpoints.json` + `.sig` (see "Endpoints") |
| `launcher-release {issue,verify}` | `--trust F`; issue: `--root-key --folder --version --serial --out [--days D=180 / --expires]`; verify: `--release F --sig F [--folder DIR] [--now] [--min-serial]`; both: `[--forbid NAME]...` | `issue` lists a launcher folder and root-signs it; `verify` checks a release as a client would and, with `--folder`, says whether that folder matches |
| `notice` | `--out DIR [--id ID] [--date YYYY-MM-DD] [--expires YYYY-MM-DD] [--title-en] [--text-en] [--title-es] [--text-es] [--remove ID] [--root-key F] [--trust F] [--forbid NAME]...` | Creates or edits `notices.json`; signs it (`--root-key` and `--trust`) only when a notice holds an address. A new notice needs `--id` and `--date` |

**Drive (client side, offline)**

| Command | Flags | What it does |
|---|---|---|
| `preview` | `--lib DIR --pack DIR --trust F` | Verifies, then reports bytes to add vs free space; exit 1 if it does not fit |
| `import` | `--lib DIR --pack DIR --trust F [--progress]` | Verified, crash-safe import (recovers an interrupted one first). Prints `Added N, replaced N, reorganized N, retired N, still missing N, skipped (removed by you) N` (the report it writes is English; the launcher passes its language) |
| `adopt` | `--lib DIR --pack DIR --trust F [--verify] [--refresh] [--progress]` | Records files already on a drive as installed; see "Describing a drive that already holds its files" |
| `request` | `--lib DIR --out F [--types T...] [--langs L...] [--collections C...] [--max-gb G=32]` | Writes a friend's request: what is wanted, a size cap and short hash prefixes of what the drive already has (no paths or identifiers) |
| `fill` | `--lib DIR --request F --out DIR --trust F [--progress] [--yes]` | Donor side: builds a pack for a request from the donor's drive. Without `--yes` it first shows the size and stops (exit 1) if it does not fit. Prints per-collection `complete`/`partial` |
| `remove` | `--lib DIR PATH...` | Removes files and records a tombstone by hash, so they are not fetched again |
| `remove-collection` | `--lib DIR COLLECTION` | Same for a whole collection (the only way to remove an atomic one) |
| `restore` | `--lib DIR PATH...` | Drops tombstones; the files come back with the next update or pack |
| `status` | `--lib DIR` | Per collection: have / total / removed-by-you |
| `check` | `--lib DIR --trust F [--progress] [--quick \| --sample [PERCENT=5] \| --full \| --resume]` | Verifies the drive against its records, never repairs; default `--quick`; exit 1 if anything is damaged or missing. See "Check my drive" |
| `repair` | as `check`, plus `--yes` | Re-runs the check, then without `--yes` only says what it would do (exit 1); with `--yes` sets damaged files aside as `<name>.yours`, drops damaged/missing records so the next update or pack supplies them |

There is no CLI subcommand for selection (`wanted`), `changes`, or `launcher_update`: those are library calls used by the launcher
(see "Selection", "Changes" and "Launcher releases"). `import`/`preview` through the CLI use the drive's recorded selection, or none.

## Worked example (scratch data)

Run in a scratch folder; every key here is throwaway. Paths: `S` is the repo's `samples/` (spec + placeholder source), `W` a scratch dir.
Output below is from an actual run of these commands (sizes are tiny because the sample files are).

    cd core && export PYTHONPATH=$PWD; L="python3 -m libsync"; S=../samples; W=$(mktemp -d)

    # 1. keys: root and backup root stay offline; the signing key is the delegated one
    for k in root backup signing; do $L keygen $W/$k.key | tail -1 > $W/$k.pub; done
    $L trust --root "$(cat $W/root.pub)" --backup-root "$(cat $W/backup.pub)" $W/trust.json
    $L delegate --root-key $W/root.key --signing-pub "$(cat $W/signing.pub)" --serial 1 --days 365 --out $W/d/delegation.json
    #   -> Delegation serial 1 valid until unix time ...

    # 2. publish: sign the sample library; the pack is what a server serves
    $L build --spec $S/spec.json --source $S/source --key $W/signing.key --delegation $W/d/delegation.json --out $W/server_root
    #   -> built version 1 with 10 files
    $L release --spec $S/spec.json --source $S/source --key $W/signing.key --delegation $W/d/delegation.json \
        --trust $W/trust.json --out $W/rel --dry-run       # build + verify + leak scan, nothing pushed

    # 3. a new drive: preview, import, look
    mkdir $W/drive
    $L preview --lib $W/drive --pack $W/server_root --trust $W/trust.json     # -> This will add ... OK, it fits.
    $L import  --lib $W/drive --pack $W/server_root --trust $W/trust.json     # -> Added 10, reorganized 0, retired 0, ...
    $L status  --lib $W/drive

    # 4. check: quick (default), sample, full, resume (resume writes .library/check-state.json)
    $L check --lib $W/drive --trust $W/trust.json
    $L check --lib $W/drive --trust $W/trust.json --sample 20
    $L check --lib $W/drive --trust $W/trust.json --resume

    # 5. user removal and restore
    $L remove  --lib $W/drive Video/480p/lesson.mp4
    $L restore --lib $W/drive Video/480p/lesson.mp4

    # 6. damage a file, detect, repair
    echo x >> $W/drive/Books/History/ancient/rome.txt
    $L check  --lib $W/drive --trust $W/trust.json --full      # -> 1 damaged, exit 1
    $L repair --lib $W/drive --trust $W/trust.json --full      # shows the plan only
    $L repair --lib $W/drive --trust $W/trust.json --full --yes   # rome.txt.yours kept; record dropped

    # 7. a friend's drive gets a pack from this one
    mkdir $W/friend
    $L request --lib $W/friend --out $W/request.json --max-gb 1
    $L fill    --lib $W/drive --request $W/request.json --out $W/pack --trust $W/trust.json --yes
    $L import  --lib $W/friend --pack $W/pack --trust $W/trust.json          # fewer files: the damaged one was dropped

    # 8. publisher extras: amend (delta pack), launcher release, notice
    mkdir -p $W/extra $W/lf; echo hi > $W/extra/new.txt; echo a > $W/lf/app.py
    echo '{"collections":{"extra":{"title":{"en":"Extra"},"type":"books","lang":"en","dest":"Extra","atomic":false,"version":1,"default":true}},
           "files":[{"col":"extra","path":"Extra/new.txt","from":"new.txt"}]}' > $W/add.json
    $L amend --pack $W/server_root --add $W/add.json --source $W/extra --key $W/signing.key --trust $W/trust.json --out $W/amended
    #   -> amended to version 2 with 11 files; ... holds the new files only
    $L launcher-release issue  --trust $W/trust.json --root-key $W/root.key --folder $W/lf --version 1.0 --serial 1 --days 30 --out $W/lr
    $L launcher-release verify --trust $W/trust.json --release $W/lr/launcher-release.json --sig $W/lr/launcher-release.json.sig --folder $W/lf
    $L notice --out $W/nt --id n1 --date 2030-01-01 --title-en Hi --text-en "Plain text"   # no address, so no signature
    rm -rf $W

(`endpoints` needs a draft list and `adopt` a drive that already holds the files; both are covered in their own sections.)
`samples/demo.sh` runs steps 1 to 3, 5 and 7 as one script.

## State and manifest field reference

**`manifest.json`** (format 1, canonical JSON, signed by the delegated key; parsers ignore unknown fields):
`{"format":1, "version":N>=1, "collections":{id: C}, "files":[F, ...]}`.
- Collection `C`: `title` (non-empty `{lang: text}`), `type` (`books` | `data` | `audio` | `video`, the default fill priority order),
  `lang`, `dest` (a valid relative folder), `atomic` (bool: all or nothing), `version` (int >= 0), optional `default` (bool, see
  "Default flags..."). Ids match `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`. Every file path must start with its collection's `dest + "/"`.
- File `F`: `path` (NTFS-safe, `/`-separated, unique), `h` (SHA-256 hex), `size` (int), `prio` (int; lower is fetched and filled first within a
  type; `build` default 100, `_priority.json` overrides per path), `col` (a collection id), optional `with` (sidecar link, see above), optional `bs` + `bh` for files over
  2 MiB (block size and SHA-256 of the block list). `_priority.json` in a source folder is build metadata and never a file entry.
- Optional top-level `supersedes` and `notes` (advisory like `with`; the parser drops a bad value, never errors): see "Supersedes and notes".
- Pack folder: `manifest.json`, `manifest.json.sig`, `delegation.json`, `delegation.json.sig`, `store/<sha256>`, optional
  `blocks/<sha256>`. `delegation.json`: `{"format":1, "key":<signing pubkey hex>, "serial":N, "expires":<unix>}` signed by root or backup root.

**`.library/` on a drive** (everything the updater keeps; `META = ".library"`):

| File | Written by | Content |
|---|---|---|
| `state.json` | every commit, last | `{"format":1, "version", "delegation_serial", "have": {path: [sha256, size, collection]}, "removed": [sha256...]}`; `removed` = user tombstones, hashes only. Optional: `wanted`, `wanted_known`, `notices_seen` |
| `manifest.json`, `.sig`, `delegation.json`, `.sig` | commit | the last accepted, already verified pack metadata |
| `journal.json`, `staging/` | commit | exist only during an import; see below |
| `check-state.json` | `check --resume` only | `{"format":1, "files": {path: [size, mtime_ns, sha256]}}` |
| `endpoints-state.json` | `fetch/endpoints.py` | highest endpoint serial, a few retired endpoints; never a key |
| `launcher-release-state.json` | `fetch/launcher_update.py` | highest accepted launcher-release serial and its file hash |
| `last-check.json` | `fetch/notices.py` | `{"format":1, "at": unix}`, last successful update check |

**`state.json` optional fields in one place** (old code ignores them; the format number stays 1; `state.state_bytes` sorts and de-duplicates the lists):
- `wanted` (list of strings): collection ids, folder prefixes ending in `/`, or manifest paths the user ticked. Absent = no selection =
  everything wanted. Present = a selection: only what its entries cover (plus sidecars and atomic completion) is wanted.
- `wanted_known` (list of collection ids): already offered. A manifest collection not in it is "New" and downloads nothing until ticked.
- `notices_seen` (list, newest last, max 100): notice ids already shown.
- `default` (a manifest collection field, not state): the publisher's suggestion for the initial ticks; `default_selection(man)` turns
  it into a `Selection`. `with` (a manifest file field) links a sidecar to its main file; a ticked main file wants its sidecars.

`load_state` returns an empty state when `state.json` is absent and raises "This library's records are damaged. Run 'Check my drive'." when
it is malformed (bad format, bad hash, bad path).

## Crash safety and the journal

`libsync/commit.py`, in this order:
1. Stage. New files are copied (or hard-linked, `link=True`) into `.library/staging/<n>`, metadata into `staging/meta-<n>`. Each copied
   file is hashed against the manifest hash while it streams (one read; `util.copy_file(digest=...)`). A linked pack file is read once
   to check it, unless the verified-file record vouches for it (see "The verified-file record"). A mismatch deletes the staged file and
   raises `BadStagedFile` before any journal exists.
2. Make the staged data durable. Where `os.sync` exists (`_BATCH_SYNC`, POSIX) the staged copies are written without a flush each and one
   `os.sync()` covers the whole batch; the meta files are still fsynced one by one. Where it does not (Windows) every copied file is
   fsynced as it is written, and `_make_durable` also tries to fsync the staging folder (best effort: `util._fsync_dir` ignores an `OSError`, and this was not tested on Windows, so a directory-entry flush there is not confirmed). Windows has no one-call equivalent
   of `os.sync()`; a flush benchmark for it (`tools/flushbench.py`) has not produced results yet. Hard-linked pack files are not
   flushed by `commit`; the downloader fsyncs each file's content in `Fetcher._transfer` and the caller renames it into `store/` (`core/fetch/downloader.py`), and on POSIX the
   single `os.sync()` flushes linked files too.
3. Write `.library/journal.json` (`{"format":1,"ops":[...]}`) with `util.atomic_write` (temp file, fsync, `os.replace`, directory fsync).
   The journal records paths and sizes only, no file hashes.
4. Replay the ops in this order, each idempotent because it checks whether its source still exists: `aside` (repair only: damaged file
   -> `<name>.yours`), `retire` (to `_Removed/`), `move`, `place` (staging file -> final path, `old` = size of what it replaces), `meta`
   (metadata files, `state.json` last).
5. Remove the journal and `staging/`.

Op shapes: `["aside"|"retire", rel, size]`, `["move", src, dst, old|null]`, `["place", "<n>", rel, old|null]`,
`["meta", "meta-<n>", final]`, where `final` is one of the five names in `commit.META_TARGETS`. Paths are re-validated and the
structure is checked before replay.

What a power cut leaves: before the journal exists, `recover` discards `staging/` and the library is untouched (the staged data may
or may not have reached the disk; it does not matter). Once the journal exists, the staged data was already made durable first, so
`recover` finishes the moves. This holds only if the drive and the operating system honour the flush: a drive that reports data as
written when it is still in its cache can lose staged data that the journal then names. The journal does not record hashes, so
replay cannot detect that; `check --full` is what finds it afterwards.

`recover(lib)` (called first by every entry point, including `make_request` and the launcher's `online.py`): removes a stray `journal.json.tmp`; if
`journal.json` exists it finishes the replay (returns True); else it discards a leftover `staging/` (returns False). An unreadable or invalid
journal raises "An earlier update was interrupted and its record is damaged. Use 'Check my drive'...". Whatever is in the way of a `place` that
is not the expected managed file is renamed to `<name>.yours` (`.yours2`, ... if taken), never overwritten or deleted. `check.repair_library` uses the
same journal. State and records are only ever replaced atomically, so a reader sees the old or the new file.

Testing it: production code calls `faults.tick(label)` at `stage`, `synced` (after the durability step), `journal-tmp`, `journal-written`, `op` and `cleanup`;
`faults.set_hook(fn)` lets a test raise at exactly one of those points (power loss) and then call `recover`. `tests/test_interrupt.py` does this.

## Import: space check, damaged files, the verified-file record

`importer.import_pack` does the cheap checks first. Planning and the free-space check use sizes only (`need_bytes_for(link)` plus the
reserve against `shutil.disk_usage`), so a pack that cannot fit raises `InsufficientSpace` before any file is read or copied.

**Damaged files.** `commit.execute` hashes each file against `plan.stage_hash` while staging. A mismatch raises `commit.BadStagedFile`
(`.rel`, `.h`, `.from_pack`) before the journal exists, so nothing live has changed. If the bytes came from the pack's store and the
store has not already marked that hash as missing (`store.memo`), `import_pack` calls `store.mark_damaged(h)`, plans again without that file
(it is reported in `ImportResult.damaged` and counts as missing) and stages again. If the damaged bytes were a file already on the drive
(`from_pack` false), the error is raised with a pointer to "Check my drive".

**The verified-file record, `<pack>/.verified.json`.** `{"format":1, "manifest": sha256 of the manifest bytes in force, "files":
{sha256: [size, mtime_ns, st_ino, st_dev]}}`. Only the online downloader writes it (`Fetcher._note_verified` when a file has passed its
whole-file hash, `_save_verified` through `importer.write_verified`, atomic). It is cleared when `download_needed` starts; staging the metadata (`stage_metadata`, after the download in `run()`) rewrites it from the files
verified so far, which binds it to the staged manifest, and it is written again when the call ends, so it lists only files verified in the current run; with no files it is
removed. The importer reads it (`_load_verified`, `_trusted`) only for `consume=True` imports that hard-link: USB and friend packs and
copied files are always hashed. An entry is used only when the record's manifest hash equals the manifest being imported, the file comes
from `<pack>/store/<hash>` for exactly the hash the plan expects (never a library file or local duplicate), the recorded size equals the
plan's, and `commit.same_file_stat` finds on the staged link that size, mtime_ns, inode and device still match (`lstat`, a regular file,
any doubt means read it). Then the file is not read a second time. A missing or damaged record is the same as no record. The record
saves a second read of data the program hashed minutes earlier; it proves nothing about the bytes afterwards (a flipped bit on the disk
after the download, a forged record by someone who can write to the pack folder), which is why `check --full` stays the safety net.

## Test layout

Three suites; run each from the directory shown. All use scratch folders and throwaway keys (`tests/helpers.py`: fresh `SigningKey`s,
fixed `NOW`, the sample library under `samples/`, constants for its collections and paths); none touches a real key or a network.

| Suite | Command (from repo root) | Covers |
|---|---|---|
| `core/tests/` | `cd core && python3 -m unittest discover -s tests -t .` | libsync: paths, keys, build, amend, adopt, import, interrupt (fault injection), selection, changes, check, sidecars, notices, endpoints, launcher_release, release, request/fill, tombstones, space, CLI (`test_cli.py`) |
| `core/fetch_tests/` | `cd core && python3 -m unittest discover -s fetch_tests -t .` | online client against local fake servers (`servers*.py`): downloader, partial/resume, blocks, modes, SOCKS, Tor, endpoints, notices, selection, launcher update |
| `launcher/tests/` | `python3 -m unittest discover -s launcher/tests -t .` (repo root) | the Tk launcher: model, chooser, change screens, cancel, online, self-update, strings, build check, Tk smoke test (skipped without a usable Tk) |

Some test files carry a suffix such as `_s7` or `_s12` (an older numbering of feature batches; the name has no other meaning); `tests/test_cli.py` exercises the CLI through
`libsync.cli.main(argv)`. For Python 3.8 runs see the last section.

## Python 3.8 floor rules

The source stays Python 3.8-compatible (`libsync/__init__.py`); the modern build uses 3.9+, and a separate py38 build is
best effort for Windows 7/8/8.1. When changing code:
- No `match`, walrus (`:=`), `str.removeprefix`/`removesuffix`, `dict | dict`, parenthesised multi-`with`, or `list[int]`/`dict[str, x]`
  generics in annotations (use `typing` or none). The code base uses `%` formatting and `os.path`; keep to that style.
- Do not use APIs added after 3.8 (for example `zoneinfo`, `math.lcm`, `functools.cache`) without a version guard.
- The only third-party dependencies are PyNaCl (`libsync`) and, for Tor control, `stem` (`fetch`); nothing else without a decision.
- Clearnet endpoints are the one deliberate version gate: they need Python 3.9+ unless `online.json` overrides (`clearnet_allowed`).
- Windows rules apply to every path the code writes: use `paths.validate_rel` for anything from a manifest, never trust a path from a pack.
- Verify with an actual 3.8 interpreter before finishing (commands in the last section); a newer Python hides these mistakes.

## Describing a drive that already holds its files

`libsync build --manifest-only` hashes and signs without copying into `store/` (spec keys `src`, `exclude`, `exclude_dirs`,
`exclude_paths`; options `--workers`, `--known-hashes`). `libsync adopt --lib <drive>/Library --pack <pack> --trust trust.json`
records the files as installed after checking names and sizes (`--verify` hashes too); `--refresh` takes a newer release of
files already on the drive. Code: `libsync/adopt.py`, tests `tests/test_adopt.py`; procedure in `docs/operator-runbook.md`
(section 5).

## Publisher side: one-pass build and fill, removal, indexes

- `build` (`libsync/build.py`, `stored()`) and `fill` (`fill_pack`) read each source file once through `libsync/fastcopy.copy_hashing`:
  the file is hashed (and, over the block size, its block list taken) while it is written to `store/.<pid>-<n>.tmp` (build) or
  `store/<hash>.tmp` (fill), then renamed to `store/<hash>`. In `build`, a hash already in `store/` keeps the stored file; `fill` always replaces it (`os.replace`). `fill` does not hash
  (`hash_it=False`): the donor's files are copied as they are, then imported by the friend's drive, which hashes them against the manifest.
  `--known-hashes` skips hashing for the paths it lists.
- Durability rule (`fastcopy` docstring): the data must be on disk before the manifest that names it. Files over `FSYNC_ABOVE` (1 MiB)
  are fsynced one by one; for the small ones a single `fastcopy.sync_all()` (`os.sync()`) runs before the manifest is written, where
  `os.sync` exists. Without it (Windows) every file is fsynced, as before.
- `library.remove_batch(lib, rels, collections, progress)` (also behind `remove_files`, `remove_collections`, `remove_collection`)
  reads the records once, runs every check (unmanaged file, unknown collection, atomic set) before deleting anything, deletes, and
  writes `state.json` once. It reports `progress("remove", done, total)` every 50 files.
- `build.link_sidecars` builds a per-folder index of main files (first main file by stem) once, so linking is not a scan per sidecar;
  `pairs.suggest` buckets its candidate names by length (`_NameIndex`) and builds one matcher per new name, skipping pairs whose
  `difflib` upper bound is under the threshold (the `_NameIndex` docstring says this cannot change a result).
- Measured, SSD, warm cache, synthetic 10,000-file library, before and after these changes: import 122.8 s to 1.1 s; build with store 63.5 s to 0.7 s; fill 97.8 s
  to 1.75 s; removing 100 collections 17-21 s to under 0.5 s. These runs were fsync-heavy and on an SSD; the behaviour of the import and
  build changes on a USB drive and over real Tor was not measured. Estimated, not measured: a 300 GB read pass on a USB drive takes
  50 minutes to 2.8 hours, and a per-file flush costs 20 to 100 ms on a USB drive.

## Check my drive: quick, sample, full, resume

`libsync check --lib L --trust T [--quick | --sample [PERCENT] | --full | --resume]`; `repair` takes the same flags for the check it
re-runs. Hashing a whole drive takes hours (about 38 MB/s on a USB 2 drive), so the default is **quick**: names and sizes from
`lstat`, no file is read; it finds missing, replaced and cut-short files in seconds. **sample** is quick plus the content of a
random share (default 5 percent, by files, chosen with `random.SystemRandom`) hashed. **full** hashes every file. **resume** is
full, but skips a file an earlier `--resume` run verified when its size, modified time and expected hash all match; the record is
`.library/check-state.json` (`{"format":1,"files":{path:[size,mtime_ns,sha256]}}`, never in `state.json`), written only by `--resume`
runs, as a checkpoint (`check.CHECKPOINT_SECONDS` = 60 s or `CHECKPOINT_FILES` = 2000 newly hashed files, whichever comes first, each
an atomic save) and again when the run ends or is cancelled. The time test runs only after a file finishes hashing, so one very large file can take longer than that between saves, and a file counts only after it hashed OK in a `--resume` run. A power cut therefore loses the files verified since the last save, not a fixed amount of work; a damaged or missing file loses
its entry. Quick and sample cannot prove the
bytes of files they did not hash (a flipped byte outside the sample is not seen); the output and `--help` say so. The report
carries `mode`, `hashed_files`, `hashed_bytes`, `hashed` and `skipped_verified`. `verify_library(lib, anchors, progress=None, mode="full",
sample=0.05, resume=False, rng=None)` keeps `full` as its default. The launcher's "Check my drive" shows a picker with
the same modes, Quick preselected, each with a plain sentence on what it proves and does not prove. Its Full option runs `full` with
`resume=True` after forgetting the old record, so a stopped full check can be continued; "Continue the full check" appears only when
`check-state.json` holds files. The result screen says the mode and, for quick and sample, that the bytes were not proven.
The same text, in English and Spanish, is the in-app Help and `docs/drive-readme.md` (the README for the drive); a launcher test
keeps the two identical.

## Default flags, sidecar links and collection splits (optional fields)

Two optional manifest fields, both ignored by parsers that do not know them (format number stays 1, like `bs`/`bh`):
- collection `"default": true|false` — the publisher's suggestion for the chooser: ticked or unticked before the first
  download (the user may change anything). Absent means not default. A non-boolean value is ignored by readers and refused
  by `build`/`amend`. Read it with `manifest.collection_default(c)`.
- file `"with": "<manifest path of the main file>"` — marks a sidecar (cover image, `.opf`, `.xmp`) that belongs to a book.
  The link must point to a listed file of the same collection that is not itself a sidecar. `build` refuses a link to a
  missing path, a cycle, a self link or a link to another sidecar; the reader drops any such link silently
  (`manifest.valid_links`) and shows the file as its own line. Clients never guess links.

Build-only spec keys (never reach the manifest): per collection `default` (goes to the manifest), `include` (file name
patterns, so two or three collections can share one `src` and one `dest`: an EPUB / PDF / index split), and
`sidecars` as `{"exts": [".opf", ".jpg", ...], "rules": ["calibre-folder", "same-stem"]}` at spec level (a collection's own
`sidecars` key wins; `null` switches it off). With no `sidecars` key nothing is linked. Rules: `calibre-folder` (a folder
holding `metadata.opf`: its sidecars link to the folder's first main file by name) then `same-stem` (`Book.jpg` next to
`Book.pdf`). Everything else stays unlinked, which keeps real images (for example in a video folder) visible.
`libsync build` prints the counts linked and left unlinked; `build_pack(stats={})` fills `sidecars_linked` and
`sidecars_unlinked`. Overlapping `include` patterns that claim one path fail as a duplicate path. A file matching no
collection's `include` is not published (check the counts). Tests: `tests/test_sidecars.py`; a worked spec is `samples/spec-example.json`.

## Selection (what the drive wants)

`libsync/selection.py`. The user's ticks live in `.library/state.json` as two optional fields (old code ignores them, like
`notices_seen`; the format number stays 1):
- `wanted`: a list of entries. An entry is a collection id, a folder prefix ending in `/` (manifest paths, for example
  `Books/History/ancient/`), or one manifest path. A collection id wins over a path of the same spelling.
- `wanted_known`: the collection ids the drive has already been offered. A collection in the manifest and not in this list
  is "New": `new_collections(man, sel)` returns it, and it downloads nothing until the user ticks it.

A file is wanted when a ticked entry covers its path or it is a sidecar (`with` link) of a wanted file; a ticked sidecar
does not pull its main file. An atomic collection is all or nothing: one wanted file wants the whole collection.

`Selection(wanted, known)`, `wanted_files(man, sel)`, `new_collections(man, sel)`, `statuses(man, sel, have, removed=())`
(counts and bytes `have` / `queued` / `not_wanted` / `removed` / `total` per collection and per folder prefix, for the
have/total labels), `default_selection(man)` (the publisher's default collections ticked, everything offered),
`load_selection` / `save_selection` (touch `state.json` only; `None` clears) and `freeze_current(lib)`.

No `wanted` field means no selection: `make_plan`, `plan_pack`, `preview_pack`, `import_pack` and the `Fetcher` then
treat every file as wanted, exactly as before. That includes a drive imported before the chooser, which would therefore
pick up new files on its next update; call `freeze_current(lib)` first to record "exactly what it has now, nothing new".

`plan_pack`, `preview_pack`, `import_pack` and `Fetcher(selection=...)` accept a `Selection`: the preview plans for
it, and `import_pack` records it in `state.json` in the same commit as the import. Without one they use the recorded one.

The selection only decides what is downloaded. In the plan a file that is not wanted and not on the drive is simply
absent (not fetched, not tombstoned); one that is on the drive stays as it is, even when the manifest has a newer edition
of it, and a file whose content the drive already holds elsewhere still moves into place. Unticking never deletes: that
stays in the free-up-space flow (`libsync.library`). Tombstones still win over ticks. The selection rides along through
import, repair, remove, restore and `adopt`. Tests: `tests/test_selection.py`, `fetch_tests/test_selection_s4.py`.

## Changes (updated, moved, server-removed)

An update is two steps: look, then apply the user's choices. `importer.changes(lib, pack, anchors, now=None,
selection=None)` verifies the pack (a manifest-only folder is enough), changes nothing, and returns a `Changes` with four
lists of dicts (fields: `path`, `title` = file name, `type` = extension, `col`, `col_title`, `size`):

- `new`: in the manifest, not on the drive (adds `wanted`, `atomic`). Nothing downloads on its own.
- `updated`: same path, different content, on the drive (adds `old_size`, `atomic`). The Updates list, ticked by default.
- `moved`: same content, new path (`src`, `dst`). Always applied, no bytes, shown afterwards.
- `removed`: on the drive, listed by the drive's current manifest, not by this one. The Removed list, KEEP by default.

`import_pack(..., accept_updates=None, delete_removed=())` (also `plan_pack`, `preview_pack` and `Fetcher`) takes the choices.
`accept_updates=None`: every new edition of a wanted file replaces the old one (as before; an unticked file keeps its
edition). A set of paths: exactly those are replaced, ticked or not, and the old edition of every other changed file stays
on the drive, recorded and managed; in an atomic collection refusing one keeps the whole collection. `delete_removed`:
paths that move to `_Removed/` (recoverable by hand). Every other server-dropped file **stays** and stays recorded in
`state.json` `have`; the old automatic retire is gone. A kept file is not listed as removed again (it is in neither
manifest) and is never re-fetched. The one exception is a kept file that sits where a new file or folder must go: it
goes to `_Removed/` anyway (reported as `summary.retired`).

`ImportResult.summary` (`changes.Summary`) lists what the apply did: `moved` (`src`, `dst`), `updated`, `refused`, `kept`,
`deleted`, `retired`; `.counts()` gives the numbers. `changes.kept_files(lib)` lists live managed files that no manifest
lists: the same notion as the launcher's `_kept_files`. Interrupt safety is unchanged (journal, `recover`). An older pack
never rolls the drive back; against it `removed` is empty.

The launcher's screens for these lists: after the chooser, `Launcher.review_changes(pack_dir, selection)` wraps `changes`
into a `ChangeSet`; the Updates screen (all ticked) and the Removed screen (none ticked; ticked means delete, after a confirmation) hand
`accept_updates` (always a set once the Updates screen was shown) and `delete_removed` to `online_apply` / `run_import`; the Moved list
is shown from `summary.moved` after the apply. The publisher's System files never appear in the lists: a new edition of one is always
accepted and one that goes away is always kept.

## Supersedes and notes (renamed or changed files)

When a release renames a file and changes its bytes, the drive sees a new file and an old one it no longer offers, and by default keeps the old one. The publisher can declare the replacement in the signed manifest (format number unchanged):

```json
{"supersedes": [{"old": "<path>", "h": "<sha256 of the old file>", "by": "<new path>"}],
 "notes": {"en": "...", "es": "..."}}
```

- `old` is a valid path not listed in `files`, unique across entries; `h` is the 64-hex hash the drive recorded for it (an exact edition); `by` is listed in `files`. Many `old` may share one `by`. At most 20,000 entries; each note at most 2000 characters, shown in the launcher's language, falling back to `en`. Strict checks (publisher side) name the path; the client parser silently drops a violating entry.
- Publisher: `build`/`release` take `--supersedes FILE` (JSON `[["old","new"],...]` or CSV `old,new`) with `--prev-pack DIR` (the previous pack gives each old file's hash; `--supersedes` without it is an error) and `--notes FILE` (`{"en": "...", "es": "..."}`). `amend` carries both keys over. Keep the entries for at least the next two releases (a drive that skips a release still needs them; the rule is state-based).
- Drive: an entry applies in an import when the old path is on the drive at hash `h` and the replacement `by` is on the drive at its manifest hash after that import. Then the old copy moves to `_Removed/` in the same journal as the placement (power cut: both files or neither; no new journal op). It does not apply when the old file differs (edited or another edition), the replacement is declined, unticked, tombstoned, deferred or still missing (the old copy stays; a later plan applies the entry), and an old path also ticked for deletion is retired once. Files with no entry keep the "No longer offered" behaviour. Atomic collections need no special case.
- `changes`: a replacement that is not yet on the drive appears in `Changes.updated` with `replaces` (old paths) and `old_size`, ticked by default; unticking keeps the old file and downloads nothing. `Summary.replaced` is `[{old, new}]`, `counts()` has `replaced`, and `Summary.retired` excludes replaced and deleted paths. `ImportResult.replaced` is the number replaced (its `retired` still counts every retire op). `Summary.refused` can hold a declined replacement that was never on the drive.
- Report: after the commit, `report.write_report` puts a dated section on top of `<lib>/_Removed/WHAT CHANGED.txt` (UTF-8, LF, `util.atomic_write`, capped at 200 KB with the oldest sections cut; `_Removed/` is reserved and skipped by `check`). A section holds the publisher's note, `Replaced: old -> new`, `Moved: old -> new` and files newly "no longer offered but kept" (announced once, in the import after the manifest dropped them), plus a line saying `_Removed/` can be deleted by hand. It is written only when something was replaced, moved or newly kept, best effort (a failure never fails the import), not journaled (an import finished by `recover()` leaves no report). `import_pack(..., lang="en")` picks the language (en/es). The launcher's done screen offers "Open the report".
- `pairs` (above) proposes the pairs: `--moves` rows first, then exact duplicates sharing their kept twin's `by`, then a file-name guess (stem similarity >= 0.85, size ratio 0.5 to 2).

## The System collection (bridge list)

A publisher spec may carry a collection whose `dest` is `System` (the sample uses id `placeholder-system`,
type `books`, `atomic: false`). Its source folder holds `bridges.json`, which the online fetcher reads from the
imported library at `System/bridges.json` (`fetch/bridges.py` documents the format: `format` 1 plus lists of
public `snowflake`, `obfs4` and `webtunnel` bridge lines). It is an ordinary manifest file, so it is signed,
hash-checked and carried by every pack: online, USB or friend fill. A client whose bridges are all dead gets a
newer list from any pack imported offline. The loader ignores the file if its hash no longer matches the
recorded state (hand edits), and a non-empty list replaces the built-in list per transport.
Use only the reserved example addresses in samples; real bridge lines belong in the publisher's private source.

## Endpoints and client keys (root-signed, data only)

`System/endpoints.json` (format in `libsync/endpoints.py`) lists where clients reach the update server: `onion`,
`clearnet-via-tor` (HTTPS through Tor) and `clearnet-direct` (HTTPS, no Tor) entries, plus an optional client-auth line on
an onion entry (a replacement key). Its DETACHED signature `System/endpoints.json.sig` must be the root's or the backup
root's: `keys.verify_root_signature(anchors, data, sig)` returns `"root"` or `"backup_root"` or raises `BadSignature`, and a
signature by the delegated signing key alone never passes (notices reuse that function). Both files are
ordinary System-collection files, so USB and friend packs carry them too. `libsync endpoints` builds and signs the pair
(`--draft`, `--root-key`, `--trust`, `--serial`, `--days` or `--expires`, `--out`, `--forbid`); `release` re-checks them
with client code and scans them for the publisher's names.

Client (`fetch/endpoints.py`): the imported file is hash-checked against `state.json`, then signature, size (16 KiB),
format, expiry and serial are checked; the highest serial and a few retired endpoints (at most five, oldest dropped
first) are remembered in `.library/endpoints-state.json` (never a client key). Order of use: onion, then
`clearnet-via-tor`, then `clearnet-direct`; `Fetcher(endpoints=..., confirm=..., clearnet=...)` moves to the next endpoint
after one failed reconnect, or when a file's bad blocks / whole-file hash failures run out, and a clearnet kind is used
only if `clearnet` is on AND `confirm(kind, endpoint)` says yes (asked once per kind per run; no `confirm` = never).
`online.json` never overrides a verified list: its address is kept as the last fallback and a conflict note is reported.
A delivered client key is written only from a verified file, as `ClientAuth/ep-<first 16 characters of the address>.auth_private`,
one line, never logged or shown. Clearnet kinds need Python 3.9 or later by default (`clearnet_allowed(version, override)`;
`online.json` `"clearnet": true|false` overrides). TLS (`httpget.Transport(..., tls=ctx)`) checks certificate and name.

## Launcher releases (root-signed program updates)

`System/launcher-release.json` (format in `libsync/launcher_release.py`) is a list of the launcher folder's files, each with its
SHA-256 and size, plus `version`, `serial` and `expires`. Its DETACHED signature `System/launcher-release.json.sig` must be the
root's or the backup root's (`keys.verify_root_signature`, the same function endpoints and notices use); a signature by the delegated
signing key alone never passes. Paths are relative, `/`-separated and checked hard: no `..`, drive letters, device names, case-only
duplicates, and never the drive's own files (`trust.json`, `online.json`, `ClientAuth/`, `Library/`, keys) or the update machinery's
work names. Caps: 1 MiB list, 5000 files, 300 MiB per file, 1 GiB in all. `libsync launcher-release issue|verify` builds, root-signs
and checks a release (`--folder`, `--version`, `--serial`, `--days` or `--expires`, `--root-key`, `--trust`, `--out`, `--forbid`);
it prints no key and scans the list for the publisher's names.

Client side (`fetch/launcher_update.py`): the file is taken from `Fetcher.fetch_small_files(wanted())` or from the imported library
copy (hash-checked against `state.json`), verified, and its serial remembered in `.library/launcher-release-state.json` (an older
serial, or a different file under the same serial, is refused with a plain sentence and nothing changes). `find_offer` compares
the list with the running folder (size, then hash) and returns an `Offer` with only the files that differ. `download_changed`
fetches just those through the existing `Fetcher.download_one` (Tor, resume, hash check) and refuses unless the caller passes
`accepted=True`: the user is asked first. The swap, rollback and start-up step live in `launcher/selfupdate.py`.

## Notices (plain text, shown at update check and after imports)
`System/notices.json` (+ optional `System/notices.json.sig`) in the System collection; code in `libsync/notices.py` (format, the one
address pattern `find_address`, `verify_notices`, the publisher `issue_notices`, `seen_ids`/`mark_seen`) and `fetch/notices.py` (`choose`,
last-check helpers). `{"format": 1, "notices": [{"id", "date", "expires"?, "title": {"en","es"}, "text": {"en","es"}}]}`; caps: id 64, title 100,
text 2000 characters, 5 notices, 64 KB. Plain text: `<`, `>`, control and direction characters are refused. A file that holds an address anywhere
(`://`, `.onion`, `www.`, or a dotted name ending in two or more letters, found after JSON decoding and Unicode normalisation) needs a detached root or
backup-root signature, checked by `keys.verify_root_signature`; a delegated signing key never passes, and a file with an address and no valid signature
is refused whole. Anything else wrong also means "no notice", silently. `Fetcher.fetch_small_files({path: cap})` is the preview's one extra request (only for
a file whose manifest hash the drive does not hold; length and sha-256 checked; no retry, no new header). The ids shown are kept in the one optional field
`notices_seen` of `.library/state.json` (list, newest last, at most 100): import, check, repair, remove/restore and the journal carry it, older code ignores it.
`.library/last-check.json` ({"format":1,"at":unix}) records the last successful update check for the "last checked" line. `libsync notice --out DIR ...` creates
or edits the file and signs it when an address needs it; `release` re-checks it with client code. See the runbook, "Sending a notice to users".

## Block hashes (optional, early detection of bad data)

A manifest file entry larger than 2 MiB may carry `bs` (block size, bytes) and `bh` (SHA-256 of its block list). The list
is served at `/blocks/<file hash>` (`libsync/blocks.py`): the first 16 bytes of the SHA-256 of each block, in order, last
block short, exactly `ceil(size/bs)*16` bytes. Format number stays 1; parsers that do not know the fields ignore them.
`build_pack(..., block_size=None)` omits them. The fetcher checks each block as it arrives (the block reaches the `.part`
file only after it passes), cuts back to the last good block on a bad one (3 tries per file, then the old
"damaged file" error), and on resume keeps the longest good prefix on a block boundary. A missing, wrong-length or
wrong-hash list, or absent fields, means plain whole-file checking. The whole-file SHA-256 is still checked last and
remains the authority. Packs for USB and friends carry no lists.

## Download modes (fast and slow)

`fast` (the default, and what a missing setting means) is one request per file. `slow` fetches a file larger
than one block in bounded `Range` requests of whole blocks (`bs` from the manifest, or 2 MiB when the entry has no block
fields; then only the final whole-file hash checks it) with a random pause between the pieces: 16 blocks (32 MiB at the 2 MiB
block size) and 5 to 15 seconds in the one built-in preset, from `random.SystemRandom`. That averages 3.2 MiB/s, about
12 GB an hour (300 GB in about 25 hours, pauses only; transfer time comes on top). The earlier preset, 1 to 4 blocks and 2
to 30 s, is 0.33 MB/s and ten days for 300 GB; an operator who wants it sets those numbers as `custom`. A file no larger than one block is a single request in
either mode. Slow mode spreads load and makes a smaller burst of traffic; it takes longer and does not change how much is
downloaded, and it is not a privacy feature. Both modes keep one HTTP/1.1 connection open across requests and files (a request carries no `Connection`
header), so ten thousand small files cost a handful of Tor streams, not ten thousand. The client replaces a connection the
server dropped, silently and once per request, and does not reuse one idle for more than 90 s (nginx's `keepalive_timeout`
is 120 s). The connection is closed after the metadata (the user may take minutes over the preview), after the small-file fetch and when a run ends. Chunks are verified like any other download (block
tags, `.part` file, 416 and wrong `Content-Range` handling are unchanged).

Parallel streams (fast mode only): `Fetcher(streams=N)`, `N` 1 to 4 (`MAX_STREAMS`; larger numbers are clamped, a non-integer is a
`ValueError`), default 1. Slow mode, the metadata fetches and the notice fetch always use one stream: slow mode exists to look
like a quiet visitor, and a parallel download is the opposite. With `N > 1`, `download_needed` starts `min(N, files)` worker
threads that take files, one at a time and in the manifest's order (small and important first), from ONE shared queue, so no
file is given out twice and no two workers touch one `.part` file (a hash listed twice is fetched once). Each worker is a copy
of the fetcher with its own HTTP connection, its own retry counters and, when `stream_connect(auth)` is given, its own random
SOCKS username and password (new per run, never sent to the server; Tor keeps connections with different credentials on
different circuits, `IsolateSOCKSAuth` being on by default). Everything per file is the single-stream code: hash and block
checks before a file is recorded, `.part` resume by whole blocks, retries and backoff, the failed list. What the workers share
goes through one lock: the endpoint in use (a switch by one worker applies to all; a worker that fails on the endpoint the pool
has already left follows it instead of moving on), the primary cooldown counters, the aggregate progress (the callback sees
bytes that never go back, throttled as before) and the results. `MAX_FAILED_STREAK` counts failed files in a row across the
pool. The first fatal error (Cancel, a full disk, that streak) stops the other workers (their connections are closed so a
worker stuck in a read wakes up) and the same exception is re-raised from `download_needed`; the `.part` files stay for the
next run. `failed` and `unavailable` are in the order of the file list, and `.verified.json` is cleared when the call starts and written once, from every
worker's verified files, when it ends. More streams help when one Tor circuit is the
limit; on a fast link one stream already fills it, and every extra stream is more load on the onion service.
The launcher's preview offers 1, 2 or 4 streams beside Normal/Slow (Normal only; per update, never saved).
Measured, local test setup only (a local Tor onion service and a stand-in HTTP server on one machine, 49 MB of random files, 155 files,
two runs per setting, run-to-run variance 30 to 40 percent): about 100 KB/s with 1 stream, about 160 KB/s with 2 and about 167 KB/s with 4.
That is about 1.5 times faster with 2 or more streams in this test; 4 was not clearly better than 2. Nothing was tested against the
real server or real Tor.

Settings, in the drive's `online.json` (operator only; users choose Normal or Slow per update in the preview):

    "download": {"mode": "fast"}                      # or "slow"; absent = fast
    "download": {"mode": "custom", "custom": {"blocks_min": 1, "blocks_max": 4, "delay_min": 2, "delay_max": 30}}

A `circuit` key, any per-chunk key or an unknown key is refused with a plain error screen. There is no per-chunk new-circuit
mode. Circuit handling is "never send NEWNYM", plus one recovery rule: after three timeouts in a row in slow mode the fetcher
sends one NEWNYM through the Tor controller (at most one per ten seconds) and retries.

Retries and failed files (`Fetcher`): the retry count is of failures IN A ROW that moved no byte; any request that
transferred something resets it, so a file that drops every few chunks over days still completes, and only a stuck file or
server gives up (`retries`, 3 in core, 6 in the launcher: `TOR_RETRIES`). The wait doubles from `backoff` (2 s) to a cap of 45 s, and is
slept in one-second slices above 5 s so Cancel stays quick; after `SWITCH_RETRIES` such failures with another endpoint
left the fetcher moves on. A file that still fails (retries out, or a copy that keeps coming damaged) goes into
`Fetcher.failed` (hash prefixes) and the run continues; `MAX_FAILED_STREAK` (3) failed files in a row stop it. `run()` then
installs what arrived (`FetchResult.status == "partial"`, `.failed`) and raises the file's error only when nothing could be
installed; the launcher adapter raises `FilesFailed` (a `NetworkError`) after the loop, so the usual salvage applies. The
partial downloads stay, and the next run resumes them. After `primary_retry_after` (25) files from a backup endpoint the
fetcher tries the first endpoint again (the wait doubles, to 8x, while it stays down); clearnet is never used without its
confirmation. The download progress callback fires at most four times a second and once at the end of each file. Resuming: a download
stopped at 37 of 49 MB in the same local test fetched only the remaining 13 MB when run again, and `check --full` then reported all
155 files fine (measured, one run).
The launcher's time estimate for Slow mode is the mode's pauses (`average_rate`) plus the transfer itself at
`Fetcher.transfer_rate()`: `FLOOR_RATE` (100 KB/s), or the speed measured while the file list arrived when that was lower (a
transfer under `RATE_SAMPLE_MIN`, 256 KiB, is ignored). The bytes counted are those still to fetch: `Fetcher.partial_bytes` credits
valid `.part` files (whole good blocks only when block tags exist) so a resumed download is not counted again. It is a rough
estimate, not a promise; the preview adds a warning above `SLOW_WARN_SECONDS` (24 hours). With the default slow preset the pauses alone
come to about 12 GB an hour. On a
filesystem without hard links (exFAT, FAT32; `Fetcher.can_link()`), the import copies every downloaded file, so the
space check counts the download twice (`Fetcher.extra_copy_bytes`, `CoreFetcher.space_note`).

How Tor relates (reasoning, not a measurement): a circuit is the multi-hop path, a stream is one connection inside it, and
several streams share a circuit. A new connection per chunk would cost a new stream (a SOCKS handshake and a round trip), not
a new circuit; slow mode avoids even that by keeping the connection. Tor itself moves to fresh circuits after about ten
minutes of use, so `reuse` does not pin one circuit. Whether reconnecting per chunk can really be avoided, and how many
streams and circuits a gigabyte costs, is what `tools/measure_modes.py` is for (see below).

## Measurement harness (operator-run, not shipped)

`tools/measure_modes.py` is run by hand against a TEST onion service, never the production one. It is outside every shipped
package; `packaging/check_build.py` fails a build that contains `tools/`. It takes the onion address only on its command
line, refuses to write inside a drive or library folder, stores no relay fingerprints and no onion addresses, and writes
one small JSON file per run that the operator deletes after reading it. Per run it records streams opened, circuits built
(counted from Tor's CIRC events), bytes, total seconds and, if given, the Pi's CPU percentage. Compare: fast against
slow, and keep-alive against a reconnect per chunk (`--connection reconnect`), on the same file. No result of this harness (streams or circuits
per gigabyte) is claimed anywhere in this repository; the measurements quoted in this file come from other runs and are labelled where they appear.

`tools/flushbench.py` (Windows NTFS; also runs on Linux) times the staging flush strategies: none, per file (what Windows does
today), worker threads, big files only, and one volume flush (needs an administrator prompt). It creates and deletes one folder named
`_flushbench_<pid>` inside the target folder and touches nothing else. It is built to `flushbench.exe` by
`.github/workflows/build-flushbench.yml`; run it manually from the Actions tab (`workflow_dispatch`). It has not produced results yet.

## Running the tests under Python 3.8

    uv python install 3.8
    uv venv --python 3.8 py38 && uv pip install --python py38/bin/python pynacl stem
    (cd core && ../py38/bin/python -m unittest discover -s tests -t . && ../py38/bin/python -m unittest discover -s fetch_tests -t .)
    py38/bin/python -m unittest discover -s launcher/tests -t .

uv's standalone Linux Python has a Tk that skips the Tk smoke test (and can abort in Xlib when
TCL_LIBRARY is forced), so check the GUI with a python.org build on Windows.
