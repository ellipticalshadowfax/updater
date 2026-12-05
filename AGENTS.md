# Instructions for coding agents and contributors

This is the **public** repository. It is the only one to work in. Anything pushed here may be read by anyone, so
treat every file, commit message and author identity as published.

## Never commit private material

- Real keys, key files, `.env` files, tokens, onion addresses, client authorization data.
- Operator-private inputs: real release specs, trust and delegation files, rename plans, hash lists, built packs.
  Keep them in `release/` or `local/` (both git-ignored) or outside the repository.
- Planning notes, session handoffs, chat transcripts, scratch files (`plans/`, `notes/`, `scratch/` are git-ignored).
- Personal details: real names, user names and home-directory paths, host names and domains, LAN addresses, device
  names, e-mail addresses, and the titles of any private catalogue. Use placeholders (`$HOME`, `/path/to/venv`,
  `<your-host>`, `example.com`, the alphabet-placeholder onion address used in the tests).

## Audit before every push

1. Run `python tools/audit_pii.py --all` (everything tracked) or `--staged` before committing, and
   `python tools/audit_pii.py --range <remote>..HEAD` before pushing. It also checks commit author and committer
   identities; the only accepted identity is `<name> <...@users.noreply.github.com>`.
2. Put your own personal terms (name, host names, domains, catalogue titles), one regular expression per line, in the
   untracked file `.pii-terms` at the repository root; the audit then flags them too.
3. Run `sh tools/install_hooks.sh` once per clone to install a pre-push hook that runs the audit and blocks the push on
   any finding.
4. Read the diff of what will be pushed yourself as well: the script catches patterns, not judgement (a catalogue title
   in a test, a private path in a comment, a name in a docstring).
5. If something private was pushed, tell the owner immediately. Do not just delete it in a later commit: the history
   still holds it and the history has to be rewritten.

Commit with the neutral identity (`git config user.name "updater contributors"`,
`git config user.email "noreply@users.noreply.github.com"`) unless the owner says otherwise.

## Working rules

- Python 3.8 compatible, standard library plus PyNaCl for `core`. Do not reformat code wholesale.
- Tests: `python tools/run_tests.py [interpreter]` runs the three suites in parallel (about 12 s). Run it after code
  changes under the modern interpreter and the 3.8 floor interpreter. Documentation-only changes do not need a test run,
  except an edit to `docs/drive-readme.md` or the launcher help strings (a launcher test keeps them identical).
- Do not commit or push unless the owner asks. Never rewrite history on a shared branch without asking.
- Setup and operator procedures: `docs/SETUP.md`, `docs/operator-runbook.md`. Developer reference: `core/README.md`.
