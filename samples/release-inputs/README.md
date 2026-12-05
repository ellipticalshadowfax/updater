# Release inputs (examples)

Placeholder inputs for the publisher helpers in `tools/release_v5.py` and for their tests. Nothing here is live: the bridge
lines use documentation addresses (`192.0.2.x`, `.invalid` hosts) and made-up fingerprints.

| File | What it is |
|---|---|
| `bridges.json` | Example `System/bridges.json` (format 1). |
| `online-bridges-snippet.json` | The same lines as the `"bridges"` object of a drive's `online.json`. |
| `launcher-collection.json` | One optional extra collection, `launcher-update`, to merge into a spec with `tools/release_v5.py merge-spec`. |
| `notice-first-hop-en.txt`, `notice-first-hop-es.txt` | Example notice text with the token `@SUMS_SHA256@`. Needs the offline root signature (it contains address-like words). |

Your real inputs belong in `release/` or `local/`, both git-ignored.
