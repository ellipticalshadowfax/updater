# Operator runbook: publisher server

Audience: the publisher, applying everything by hand on a Raspberry Pi. Files referenced live in
`server/`. The steps were written and checked against the configs and the test suites, not on every possible
hardware combination, so treat each "check" line as the real test. Every step that matters has a "check" line. If a check fails, stop and fix it
before going on.

Words in `<ANGLE_BRACKETS>` are values you choose or must supply (list in section 0).

## 0. Values you need to decide

| Value | Used in | Notes |
|---|---|---|
| Pi OS and version | everything | Assumed: Raspberry Pi OS Lite (Debian 12 "Bookworm"), 64-bit. Paths and unit names (`tor@default`, `debian-tor`, `www-data`) are Debian's. Adjust if yours differs. |
| Pi model and storage | section 2 | A large catalogue does not fit a typical SD card. Assumed: a USB SSD/HDD for `/srv/library`; size it for the catalogue plus growth. |
| pfSense version | section 6 | Instructions are written in version-neutral terms (Firewall > Rules, Aliases). |
| VLAN layout | sections 4, 6 | Assumed: a management VLAN (`<MGMT_NET>`, e.g. 192.0.2.0/28) and an isolated publisher VLAN (`<PUB_NET>`, Pi at `<PI_IP>`). |
| Time/DNS source | firewall | `<INFRA_NTP>`, `<INFRA_DNS>`: normally the pfSense address on the publisher VLAN. |
| Signing machine address | firewall, ssh | `<MGMT_NET>` must contain it. |
| Admin and deploy usernames | ssh | `<ADMIN_USER>` (sudo) and `<DEPLOY_USER>` (push only, no sudo). |
| Disk encryption on the Pi? | section 2 | Your choice. Pro: seizure of the Pi shows nothing readable. Con: needs a passphrase at each boot, so no unattended restart. The onion secret key is the sensitive file. |
| Spare Pi / failover | section 7 | Your choice. A cold spare makes recovery fast if the onion key backup is on hand. |

## 1. Security properties this setup is built for

The hard requirement: a compromised client must not be able to trace back to the publisher. So:

- The only thing a client learns is the onion address, the per-batch auth key, and the signed files. The Pi's IP,
  location and ISP never appear in any file, header or error page.
- No logs: nginx `access_log off`, error log to `/dev/null`, tor `Log err file /dev/null`, journald in RAM only.
- No identifiers in responses: no `Server` version, no ETag/Last-Modified that reveals build time (the push
  script sets all file times to 2000-01-01), mounted with `noatime` so even file access times are not recorded.
- Outbound-only: pfSense and nftables both drop every inbound connection except SSH from the management VLAN.
  The onion service makes only outbound connections to the Tor network.
- The signing keys never touch the Pi: the push script refuses to upload anything except the four signed files
  and `store/<sha256>`. The onion service key is the only secret on the Pi, and it is backed up offline.
- A compromised Pi cannot forge updates (clients verify signatures) but it could go offline or serve old files,
  and it could reveal its own network position to whoever seizes it. Keep the VLAN and ISP side anonymous
  on your end; that is outside this runbook (see section 9 questions).

## 2. Base Pi (you do this part, as you planned)

1. Flash Raspberry Pi OS Lite 64-bit. Create `<ADMIN_USER>` with a long random password you will not use over SSH.
   Do not set a hostname that identifies you or the project. Disable Wi-Fi and Bluetooth (`dtoverlay=disable-wifi`,
   `dtoverlay=disable-bt` in `/boot/firmware/config.txt`); use Ethernet on the publisher VLAN only.
2. Set a static IP `<PI_IP>` (DHCP reservation in pfSense is fine). Disable IPv6 (see `server/sysctl/99-publisher.conf`).
3. Put your SSH public key on `<ADMIN_USER>` and verify you can log in with it. Create the push account:
   ```bash
   sudo adduser --disabled-password --gecos "" <DEPLOY_USER>
   sudo -u <DEPLOY_USER> mkdir -m 700 ~<DEPLOY_USER>/.ssh
   # paste the signing machine's PUBLIC key into ~<DEPLOY_USER>/.ssh/authorized_keys (mode 600)
   ```
   `<DEPLOY_USER>` has no sudo. A dedicated ssh key for pushing is recommended (separate from your admin key).
4. Storage for the library (assumed USB disk at `/dev/sda1`; check with `lsblk`):
   ```bash
   sudo mkfs.ext4 -L library /dev/sda1          # or LUKS first, see section 0
   sudo mkdir -p /srv/library
   # /etc/fstab line (noatime matters: no access times recorded; nodev,nosuid,noexec for safety):
   LABEL=library /srv/library ext4 defaults,noatime,nodev,nosuid,noexec 0 2
   sudo mount /srv/library
   sudo mkdir -p /srv/library/store /srv/library/releases
   sudo chown -R <DEPLOY_USER>:<DEPLOY_USER> /srv/library
   sudo chmod 755 /srv/library /srv/library/store /srv/library/releases
   ```
   Check: `findmnt /srv/library` shows `noatime`.
5. Remove things that write logs or listen: `sudo apt purge rsyslog avahi-daemon triggerhappy` (if present);
   `sudo systemctl disable --now bluetooth` (if present). Make /var/log RAM-backed: add
   `tmpfs /var/log tmpfs defaults,noatime,nosuid,nodev,noexec,size=8m,mode=0755 0 0` to `/etc/fstab`
   (note: tor and nginx are configured not to need it). Reboot once and confirm the Pi still comes up.
6. Install packages (needs the temporary internet access in section 8, "maintenance window"):
   `sudo apt update && sudo apt install tor nginx rsync nftables`. Confirm tor is from the Debian repo
   (`apt policy tor`); for a newer tor use the Tor Project repository.

## 3. Tor onion service

1. Copy `server/tor/torrc` to `/etc/tor/torrc` (root:root, 0644).
2. Copy `server/systemd/tor@default.service.d/hardening.conf` to
   `/etc/systemd/system/tor@default.service.d/hardening.conf` and `server/systemd/journald.conf.d/no-persistent-logs.conf`
   to `/etc/systemd/journald.conf.d/`. Then `sudo systemctl daemon-reload && sudo systemctl restart systemd-journald`.
3. Start tor *before* any client keys exist, just to create the onion identity:
   `sudo systemctl enable --now tor@default`. Wait a minute, then:
   `sudo cat /var/lib/tor/library_hs/hostname` gives `<ONION>.onion`. Write this down (it is not secret from your users).
4. **Back up the onion identity now, offline (section 7).**
5. Checks:
   - `sudo ls -ld /var/lib/tor/library_hs` is `drwx------ debian-tor`.
   - `sudo journalctl -u tor@default --no-pager | wc -l` is 0 or near 0 (nothing logged). If tor still logs, see
     "No logs: how to verify" below.
   - `sudo ls /var/log/tor 2>/dev/null` shows no log files being written.
6. Client authorization (per batch). Do this on the **signing/admin machine**, never on the Pi:
   ```bash
   server/scripts/gen-client-auth.sh batch01 <ONION-without-.onion> ./auth
   ```
   - `auth/batch01.auth` is the PUBLIC half: `descriptor:x25519:<key>`. Copy it to the Pi:
     `scp auth/batch01.auth <ADMIN_USER>@<PI_IP>:/tmp/` then
     `sudo install -o debian-tor -g debian-tor -m 0600 /tmp/batch01.auth /var/lib/tor/library_hs/authorized_clients/batch01.auth && rm /tmp/batch01.auth && sudo systemctl reload tor@default`.
   - `auth/batch01.auth_private` is the PRIVATE half: `<ONION>:descriptor:x25519:<key>`. It goes into the launcher
     bundle for that batch (the launcher writes it into its `ClientOnionAuthDir`). Keep a copy in the offline vault.
   - One pair per batch (not per person). Name batches without personal meaning (`batch01`, `batch02`).
7. Rotate / revoke a batch: generate a new pair (`batch02`), add its `.auth` on the Pi, ship the private line in the
   launcher bundle for new drives and (via the signed update channel, once the launcher supports it) to existing
   drives. Leave the old `.auth` in place until old drives have migrated, then delete it
   (`sudo rm /var/lib/tor/library_hs/authorized_clients/batch01.auth && sudo systemctl reload tor@default`). After
   deletion, drives holding only the old key can no longer reach the service. They still can be updated by USB packs.
   Note: with only per-batch keys, one leaked batch key lets that batch's key holder (and anyone they give it to)
   fetch the public, signed files. They cannot see the server's IP and cannot alter files. Rotate if that matters.
8. Real test from a client: install Tor Browser (or the Expert Bundle) on a separate machine, add
   `ClientOnionAuthDir` and the `.auth_private` file (or in Tor Browser: Settings > Connection > Onion Services
   authentication > Add key, paste the base32 part), then open `http://<ONION>.onion/manifest.json` once nginx is up
   (section 4) and a release is pushed (section 5). Also confirm that **without** the key the address cannot be reached.

### No logs: how to verify
`/usr/share/tor/tor-service-defaults-torrc` (Debian) may contain a default `Log notice syslog` line. Our `Log err file /dev/null`
in `/etc/tor/torrc` replaces it; the drop-in also sends stdout/stderr to null. Confirm with
`sudo -u debian-tor tor --verify-config -f /etc/tor/torrc --defaults-torrc /usr/share/tor/tor-service-defaults-torrc | head`
and `sudo journalctl -b | grep -ci tor`. If tor lines still appear, switch to an explicit
`--defaults-torrc /dev/null` ExecStart override.

## 4. nginx and the firewall

1. nginx: `sudo rm -f /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*; sudo cp server/nginx/nginx.conf /etc/nginx/nginx.conf`
   then `sudo nginx -t` (must say "syntax is ok"; this is the first real test of the config on your machine).
   Install `server/systemd/nginx.service.d/hardening.conf` the same way as the tor drop-in, then
   `sudo systemctl daemon-reload && sudo systemctl enable --now nginx`.
2. Checks (on the Pi, after a push in section 5; before it you will get 404 for everything, which is expected):
   ```bash
   curl -sI http://127.0.0.1:8080/manifest.json | head -20     # 200; no "Server: nginx/x.y"; Accept-Ranges: bytes; Last-Modified 2000
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/               # 404
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/store/          # 404
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/store/../etc/passwd   # 404
   curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8080/manifest.json # 405
   H=<one hash from manifest>; curl -s -r 0-9 -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/store/$H   # 206
   ss -ltnp | grep nginx     # only 127.0.0.1:8080
   B=<one "bh"-bearing file's hash, see section 5>; curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/blocks/$B   # 200 (404 if you publish no block lists)
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/blocks/                                                # 404
   ```
   Download modes : `keepalive_timeout 120s;` in `server/nginx/nginx.conf` must stay above the longest pause of slow
   mode (the client allows at most 100 s and reuses a connection only if it was idle less than 90 s; the built-in preset pauses
   5 to 15 s), because the client keeps one connection open between requests (fast mode too). If you want to limit load on the Pi, the simple tool is nginx itself and needs no client change: add
   `limit_rate 400k;` (bytes per second per connection) in the `location ~ "^/store/..."` block, `sudo nginx -t`, reload. That
   spreads load; it does not make downloads private. It is untested on a real Pi.
   Load on the server: in Normal mode the user can choose 2 or 4 streams, so one client may hold up to 4 connections at once (Slow mode
   and the list and notice fetches always use one). Each stream is a separate Tor circuit and so a separate connection to nginx. The
   config sets `keepalive_timeout 120s`, `worker_processes 1` and `worker_connections 256`; it sets no `keepalive_requests`, `limit_conn` or
   `limit_req`, so nginx's own default for `keepalive_requests` applies (verify what it is for your installed nginx version). A long
   connection carries many requests, so if that default is low, check that the client's silent reconnect
   (once per request) is enough, or raise `keepalive_requests`. This was never tested against the real server or a real Pi: no load
   figures exist beyond a local test setup, so watch the first real updates (`ss -tn state established '( sport = :8080 )' | wc -l` on the Pi).
3. Firewall: edit the `define` lines at the top of `server/firewall/nftables.conf` (`MGMT_NET`, `INFRA_NTP`, `INFRA_DNS`, `SSH_PORT`),
   copy to `/etc/nftables.conf`. **Lockout guard**: keep a second SSH session open, run
   `sudo nft -c -f /etc/nftables.conf` (syntax check), then
   `sudo nft -f /etc/nftables.conf; sleep 90; sudo nft flush ruleset` in the first session. If you can still log in with
   a *new* session during those 90 seconds, the rules are right: `sudo systemctl enable --now nftables`.
   Remember you may have a monitor/keyboard fallback if you do lock yourself out.
   Check from the signing machine: `nmap -Pn -p- <PI_IP>` shows only the SSH port (and only from the management VLAN).
   Check on the Pi: `curl -m 5 https://example.org` must fail (no general outbound); `sudo -u debian-tor`'s tor still bootstraps.
4. Time: Tor needs a correct clock. Use `systemd-timesyncd` pointed at `<INFRA_NTP>` (`NTP=<INFRA_NTP>` in
   `/etc/systemd/timesyncd.conf`); confirm with `timedatectl`.
5. If you use public bridges for the Pi's own outbound path (only if its ISP blocks Tor): add the `Bridge` lines in `torrc`
   and extend the nftables output rule to the bridge addresses (UDP too for Snowflake).

## 5. Publishing (every update)

On the signing machine, after `libsync build ... --out server_root` (see `samples/demo.sh` for the commands):

```bash
server/scripts/verify.sh server_root                     # names are sha256 of contents, manifest and sigs present
PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER> server/scripts/push.sh -n server_root   # dry run: shows what would upload
PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER> server/scripts/push.sh server_root      # real push
```

What `push.sh` does, in order: verify locally; upload new `store/<sha256>` files (resumable, existing files are skipped);
upload the four small files into a new release directory; check on the Pi that every file the manifest lists
is present; switch the `current` symlink in one atomic step. nginx follows `current`, so a client sees either the
old complete release or the new complete one, never a mix. The previous release is kept for roll-back
(`ln -sfn releases/<old> current` as `<DEPLOY_USER>`), older ones are deleted. Keys: only the four named files and
hex-named store files are accepted by `verify.sh`, so a stray key file in `server_root/` aborts the push.
Extra options: `PI_PORT`, `PI_BASE`, `PI_SSH_KEY`. First connection: run `ssh <DEPLOY_USER>@<PI_IP>` once by hand
and check the host key fingerprint against the Pi's console (the script uses strict host key checking).

Block lists (optional): `libsync build` (and `release`) write `blocks/<file sha256>` next to `store/` for every file
larger than 2 MiB and add the fields `bs` and `bh` to that file's manifest entry. A list is 16 bytes per 2 MiB block (the first
16 bytes of each block's SHA-256), and `bh` is the SHA-256 of the list, so a server cannot hand out hashes of its own garbage.
Clients that find the list use it to catch a bad block as it arrives and to keep the good start of an interrupted download;
clients that do not find it, or find a wrong one, quietly check the whole file as before. `verify.sh` checks `blocks/` against the
manifest, `push.sh` uploads it (by content, since lists are tiny) and links it into each release as `releases/<id>/blocks -> ../../blocks`.
To find a hash for the nginx check above: `grep -o '"bh":"[0-9a-f]*"' manifest.json | head -1` shows that a list exists; the file
name is the entry's `"h"` value. Packs for USB drives and friends never contain `blocks/`. To publish without lists, build with
`block_size=None` (library call); there is no switch in the command line yet.

Pruning: store files no longer referenced by any manifest are NOT deleted automatically (clients on an older
manifest may still need them, and a wrong delete is a lot of re-upload over a slow link). When disk gets tight,
compare `ls /srv/library/store` with the hashes in the current and previous `manifest.json` by hand and
delete only files in neither. Write a prune script with a dry-run first if you need one.

Build and fill notes (what changed for the publisher): `libsync build` reads each source file once, hashing it while it writes it into
`store/`; there is no separate copy pass after hashing. On POSIX one `os.sync()` runs before the manifest is written; files above 1 MiB
are flushed one by one, and where `os.sync` does not exist (Windows) every file is. A build that is refused after the copying (for
example a bad `--supersedes` row or a bad sidecar link) can leave complete files in the output folder's `store/`. They are not harmful. `build` does not check the output folder (`release` does refuse a non-empty one): use a new, empty folder for each build, because files already in `store/` are kept, and a reused folder also keeps `store/` files and `blocks/` lists that the new manifest does not reference; `push.sh` uploads the whole `store/` and `blocks/` folders, so a later push would send them. `pairs` is quicker on large
trees than it was (indexed name matching, same results); no timing of it on a real catalogue was taken. Timings: measured on an SSD with a
synthetic 10,000-file library, build with store went from 63.5 s to 0.7 s; USB drives were not measured, and a per-file flush on USB is
estimated, not measured, at 20 to 100 ms.

### A drive that already holds its files (manifest-only build, `adopt`, partial push)

For a drive filled by hand or from a master copy, where copying a very large library into `store/` is neither possible nor wanted.
1. Spec (keep it outside the repo or in a git-ignored folder; it names your real folders): each collection may carry `"src"` (folder under `--source`, default the
   collection id), and the spec may carry build-only lists `"exclude"` (file name patterns, case-insensitive), `"exclude_dirs"`
   (folder names) and `"exclude_paths"` (exact manifest paths, for files whose names cannot be published, for example paths over
   200 characters). None of these reach the manifest.
2. `python3 -m libsync build --spec SPEC --source SRC --key SIGNING_KEY --delegation DELEG --out PACK --manifest-only --workers 4 --progress`
   hashes and signs but copies nothing (`PACK/store/` stays empty). `--known-hashes FILE` takes `<sha256>  <manifest path>` lines
   computed elsewhere (for example `sha256sum` on the machine that holds the master copy, which is much faster than reading a slow USB
   drive); those entries get no block fields (`bs`, `bh`), which are optional. You vouch that the hash is of the file being published.
3. `python3 -m libsync adopt --lib <DRIVE>/Library --pack PACK --trust trust.json` checks that every file the manifest lists is on
   the drive with the recorded size (add `--verify` to hash them all: slow), then writes `.library/` as if the files had been
   imported. It refuses a library that already has records, and writes nothing unless every file is there. Size-only adopt cannot see a
   file whose bytes changed but whose size did not; `libsync check` or `adopt --verify` does.
4. A manifest-only release lists files that the Pi does not hold. `server/scripts/push.sh -p` (and `verify.sh --partial`) accepts that.
   Until a file is uploaded to `store/`, a client that lacks it gets an error for it; drives that adopted the release need nothing.
   To make a file downloadable, put it in a normal (non-manifest-only) release, or copy it into `store/<sha256>` and block list.

Chooser inputs (optional fields, any build): a collection may carry `"default": true|false` (what the chooser ticks before the
first download; `samples/spec-example.json` sets it on two collections), the spec may carry
`"sidecars": {"exts": [...], "rules": ["calibre-folder", "same-stem"]}` so covers and `.opf` files are linked to their book with a
signed `"with"` field (counts are printed by `build`; no key means no links), and a collection may carry `"include"` patterns so
several collections share one folder (an EPUB / PDF / index split, as in `samples/spec-example.json`). Thumbnail junk folders can be excluded through
`exclude` and `exclude_dirs`. Old clients ignore all of it. Details: `core/README.md`, "Default flags, sidecar links and collection splits".

### Publishing a reorganization (renamed or changed files)

Use this when a release moves files to new paths AND changes their bytes, so the drive cannot tell the new file is the old one. Without it, drives keep the old copies next to the new ones. `core/README.md`, "Supersedes and notes", has the details.

1. Keep the previous release's pack folder (at least its `manifest.json`).
2. Build a manifest-only pack of the new tree: `python3 -m libsync build --spec SPEC --source SRC --key SIGNING_KEY --delegation DELEG --out NEXT_PACK --manifest-only --workers 4`.
3. Propose the pairs: `python3 -m libsync pairs --prev-pack PREV_PACK --next-pack NEXT_PACK --out pairs.csv`. Optionally add `--moves MAP.csv` (your own `old,new` list; those rows win). It writes `pairs.csv` (`old,new,confidence,reason`) and `pairs-unmatched.txt` beside it.
4. Open `pairs.csv` in a spreadsheet. Delete wrong rows and fix `new` cells; a row is a replacement only if you are sure the new file is the old one. Anything in `pairs-unmatched.txt` with no row keeps today's behaviour (the drive keeps the old copy). Keep two columns, `old,new` (extra columns and a header line are fine).
5. Build or release the real pack with the pairs: add `--supersedes pairs.csv --prev-pack PREV_PACK` to your usual `build` or `release` command, and optionally `--notes notes.json` (`{"en": "...", "es": "..."}`, at most 2000 characters each). A path that is wrong (old not in the previous pack, new not in this one, a duplicate old, an old that is still listed) stops the build and names the path.
6. Push as above. On the drive the replacement shows on the Updates screen as "replaces ...", ticked; after the update the old file is in `_Removed/` and `_Removed/WHAT CHANGED.txt` tells the holder what happened. Nothing is erased; the holder may delete `_Removed/` by hand.
7. Keep the `--supersedes` pairs in every release for at least the next two releases (a drive that skips one still needs them). Drives must run a launcher that has the chooser and Updates screen first (see the first-hop procedure in section 11).

### Rotating bridges

Bridges live in one signed file, `System/bridges.json`, in the collection whose `dest` is `System` (in the sample spec:
`placeholder-system`; format described in `core/README.md`). Public bridges only.

1. Edit `<source>/<system collection folder>/bridges.json` on the signing machine: replace dead lines, keep at most 20
   per transport, each line starting with its transport name.
2. Raise that collection's `version` in the spec (and the overall spec `version`), then rebuild:
   `python3 -m libsync build --spec spec.json --source <source> --key signing.key --delegation delegation.json --out server_root`
3. Push as above (`server/scripts/verify.sh`, then `push.sh`). Clients pick up the new list on their next online
   update, after the manifest is verified and imported.
4. Sneakernet fallback: copy `server_root` (or a `fill` pack built from a drive that already has the new list) to a USB
   stick; the user imports it with "Add from USB". Nothing else is needed.

### When every bridge is dead

A client whose bridges all fail cannot reach the onion service to learn new ones, so the new list must arrive offline.
1. Do the rotation above so the new list is in the current release.
2. Give the user a pack by any offline route: a USB stick with `server_root`, or a friend's drive running `fill`
   for the user's `request` file. Any pack that carries the newer manifest and `System/bridges.json` is enough.
3. The user imports the pack. The launcher's next "Update online" tries the new bridges first-to-last by transport.
4. If the new list is also blocked, repeat with other bridges; there is no self-hosted bridge by design.
This has only been tested with local fakes, not on real Tor.

### Adding files to an existing release without the source tree (`amend`)

`python3 -m libsync amend --pack <OLD_PACK> --add <ADD.json> --source <FOLDER_WITH_NEW_FILES> --key <SIGNING_KEY> --trust <TRUST_JSON> --out <NEW_EMPTY_DIR>`
verifies the old manifest, adds the collections and files named in `ADD.json` (`{"collections": {...}, "files": [{"col", "path", "from"}]}`;
see `core/libsync/amend.py`), raises the version by one, keeps the delegation, and signs with the signing key. The output holds
only the new files in `store/` (and `blocks/`): a delta for a partial push or an update, not a stand-alone pack. It only adds: an
existing path or collection id is refused. Use it for notices and test files; build from the spec for anything bigger. A `supersedes` list and `notes` in the old manifest are carried over unchanged.

## 6. pfSense (prose; adapt names to your version)

1. Interfaces/VLANs: put the Pi on its own VLAN (`<PUB_NET>`, "PUBLISHER") with nothing else on it. A separate
   management VLAN (`<MGMT_NET>`) holds your admin PC and the signing machine. A *dumb* switch or a managed
   switch with the Pi's port set as an access port (untagged) on the publisher VLAN only.
2. Aliases: `PI` = `<PI_IP>`; `MGMT` = `<MGMT_NET>`; `INFRA` = the pfSense address on the PUBLISHER interface.
3. Rules on the **PUBLISHER** interface (rules are evaluated top to bottom, first match wins; pfSense applies
   rules to traffic entering the interface):
   1. Pass: source `PI`, destination `INFRA`, UDP 123 (NTP) and UDP/TCP 53 (DNS). (Or use pfSense's built-in NTP/DNS.)
   2. Pass: source `PI`, destination *any*, TCP any port: this is Tor (guards listen on many ports). To tighten:
      limit to ports 443, 9001, 9030 and the common ORPorts, accepting that some guards will be unreachable.
      Add UDP only if you adopt Snowflake bridges.
   3. Block (default, no logging) everything else, in particular destination RFC1918/`MGMT`/any other VLAN
      ("block to private networks" alias placed *above* the Tor pass rule, so Tor cannot be used to touch your LAN).
4. Rules on the **MGMT** interface: pass `MGMT` to `PI` TCP `<SSH_PORT>`; the rest of that VLAN's rules are your normal ones.
5. WAN: no port forwards to the Pi. There are none to add. Check Firewall > NAT > Port Forward is empty for `PI`.
   UPnP/NAT-PMP off. The Pi should be unreachable from the internet, so there is nothing for a scanner to find.
6. Logging: untick "Log packets matched by default block rules" for the PUBLISHER interface rules (pfSense logs are
   otherwise a record of the Pi's traffic). Keep system logs in RAM (Status > System Logs > Settings > "Store log files
   in RAM" is under System > Advanced > Miscellaneous in recent versions) and limit retention.
7. DHCP/DNS on the PUBLISHER VLAN: static mapping for the Pi (DHCP lease logs are also logs: consider a static IP on the
   Pi and turning DHCP off for that VLAN).
8. Outbound: do not route the Pi through a VPN that is tied to your identity. Decide your own exposure story (section 9).

## 7. Offline backups and recovery

- **Onion identity** (the file that decides the .onion address): `/var/lib/tor/library_hs/hs_ed25519_secret_key`, plus
  `hs_ed25519_public_key` and `hostname`. Copy them once, as root, to an encrypted USB stick that is stored offline:
  `sudo tar -C /var/lib/tor -cf - library_hs/hs_ed25519_secret_key library_hs/hs_ed25519_public_key library_hs/hostname | age -p > onion-identity.tar.age`
  (or `gpg -c`). Keep two copies in two places. Never email it, never put it in the repo, never on the signing machine's
  network. **Do not back up `authorized_clients/` to the Pi's own disk image**; regenerate from the batch records instead.
- Restoring onto a new Pi: install tor, stop it, put the three files back into `/var/lib/tor/library_hs/` (owner
  `debian-tor`, dir 0700, files 0600), re-add the `authorized_clients/*.auth` files (the public halves), start tor.
  The address is identical, so existing drives keep working.
- Signing keys (root, backup root, delegated key) are **not** handled by this runbook: they stay offline.
- The content itself is reproducible from the signing machine: `push.sh` rebuilds a blank Pi's `store/`.
- Keep a list of batch names with their `.auth_private` copies in the same offline vault.

## 8. Maintenance window (OS updates)

The firewall blocks general internet access on purpose. For `apt upgrade` (monthly, or on security news):
1. In pfSense add a temporary pass rule `PI` > any, TCP 80/443 on PUBLISHER, with a clear description and a reminder to remove it.
2. On the Pi: `sudo nft add rule inet filter output tcp dport {80,443} accept` and `sudo nft add rule inet filter output udp dport 53 accept` (live only; a reboot or `sudo systemctl restart nftables` removes them).
3. `sudo apt update && sudo apt full-upgrade`, reboot if the kernel changed.
4. Remove the pfSense rule. `sudo systemctl restart nftables`. Re-run the section 4 checks.
Enable `unattended-upgrades` only if you accept leaving that access permanently open: the default here is no.

## 9. Hardening checklist (tick each)

Host
- [ ] SSH: `server/ssh/99-hardening.conf` applied; `ssh -o PreferredAuthentications=password <PI_IP>` is refused; root login refused.
- [ ] SSH reachable only from the management VLAN (pfSense and nftables both); `AllowTcpForwarding no`.
- [ ] `<DEPLOY_USER>` has no sudo and no password; separate key from the admin key.
- [ ] Default `pi`/`raspberry` user does not exist; no shared accounts.
- [ ] Only these listening sockets: sshd on the management address; nginx on 127.0.0.1:8080 (`ss -ltnup`). Tor makes only outbound connections.
- [ ] `sudo systemctl list-unit-files --state=enabled` contains no mail, avahi, cups, bluetooth, rsyslog.
- [ ] `systemd-analyze security tor@default nginx` scores "OK" or better; no unit shows "UNSAFE" because of our drop-ins.
- [ ] Wi-Fi and Bluetooth off; IPv6 off; `/var/log` is tmpfs; journald is volatile.
- [ ] `/srv/library` mounted `noatime,noexec,nosuid,nodev`.
- [ ] Hostname, MOTD, SSH banner and `/etc/issue` carry no project or personal name.

No-trace
- [ ] `curl -sI` on every URL shows no `Server:` version and no build-specific headers; 404 pages are plain.
- [ ] `find /var/log -type f -newer /etc/hostname` is empty or only tiny system files; `journalctl -b` has no tor/nginx request lines.
- [ ] Nothing in the manifest, delegation or store files mentions the Pi, your hostname, your timezone or your ISP (also check
      `samples`-style source folders for author metadata, EXIF, PDF properties, file mtimes: the **build** step strips what it can; check the rest).
- [ ] No analytics, no monitoring agent, no remote syslog, no email alerts from the Pi.
- [ ] Onion secret key backup exists, is offline, was test-restored once on a spare machine.
- [ ] Signing keys have never been copied to the Pi (`grep -r` for key files on the Pi finds only `hs_ed25519_*`).

Operations
- [ ] Per-batch `.auth` files documented offline; old batches revoked when retired.
- [ ] Pi powered from a UPS or an SD-safe shutdown plan; SD wear: only the OS lives on it (consider read-only root later).
- [ ] You can re-create the Pi from this runbook, the offline onion backup and the signing machine in under a day.

## 10. Open questions for you

1. OS, Pi model and storage size/type (SSD size for the catalogue, and growth).
2. pfSense version; exact VLAN IDs and subnets; where the signing machine sits (management VLAN assumed).
3. Does the Pi's ISP block Tor? (If yes, public bridges on the Pi's own outbound path, firewall adjusted.)
4. Disk encryption on the Pi (passphrase on each boot) or not? Cold spare Pi?
5. How should rotation of onion client auth keys reach *existing* drives: a field in a signed manifest/launcher update
   (needs a core/launcher change, M3/M4) or only on new batches?
6. Should the Pi's own internet path be separated from your identity (different uplink, or not on your home line)?
   Hosting may face pressure; this runbook cannot hide the Pi's ISP from the ISP.
7. Is `rsync` over SSH from the signing machine acceptable, given the signing machine then holds a deploy key
   (it can overwrite the content, but cannot forge signatures)?
8. Should `sntrup761x25519` key exchange stay in the SSH config? It needs OpenSSH 9.0+ (Bookworm has it); remove the line on older Pi OS.

## 11. Release and key procedures (publisher, on the signing machine)

Everything here runs on the signing machine. The root and backup root private keys are used only on an offline
machine and only to sign a delegation; never copy them, or any `.key` file, to the Pi. These steps were rehearsed
only with local test folders and a local fake destination (`core/tests/test_release.py`); none of it has been
run against the real Pi. Replace the `<...>` placeholders with your own paths.

### One-command release

1. Make sure the source folder and spec are final, and pick a NEW EMPTY output folder (the command refuses a used one).
2. `server/scripts/release.sh --spec <SPEC> --source <SOURCE> --key <SIGNING_KEY> --delegation <DELEGATION_FILE> --trust <TRUST_JSON> --out <NEW_EMPTY_DIR> --forbid <YOUR_NAME> --forbid <YOUR_HOSTNAME>`
   (no `--push`: build and verify only). It builds the pack, verifies it with the same code a client uses
   (signature chain, delegation serial, expiry, every store file's hash), and scans the pack for names.
3. Names scanned: this machine's user name and host name (in the manifest, delegation and file names) plus every
   `--forbid` value (also inside the book files). Any hit stops the release before anything is sent; fix the source and start again with a new folder.
4. A warning on stderr means the delegation has fewer than `--warn-days` days left (default 30). Renew it (below).
   For files over 2 MiB it also checks `blocks/` (right set of lists, length, `bh`, and tags recomputed from the stored file).
5. Add `--push --dry-run` with `PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER>` set to see what would upload, then `--push` for real.
   The push is `server/scripts/push.sh` unchanged (section 5): atomic switch, only the four named files plus `store/` are sent.
   For a rehearsal without a Pi: create a folder with empty `store/` and `releases/` inside and use `--local-dest <THAT_FOLDER>`.

### Renewing the delegation (before it expires)

Clients refuse updates after the expiry date, judged by the client PC's clock. Renew at least a month early.
1. On the offline machine with the root key: `python3 -m libsync delegate --root-key <ROOT_KEY> --signing-pub <SIGNING_PUB_HEX> --serial <OLD_SERIAL_PLUS_1> --days 365 --out <NEW_DIR>/delegation.json`
   (same signing key, new serial, new expiry; a higher serial is the safe default).
2. Carry `<NEW_DIR>/delegation.json` and `delegation.json.sig` to the signing machine.
3. Run the one-command release with `--delegation <NEW_DIR>/delegation.json` and a higher version in the spec.
4. Check: the output line shows the new serial and about 365 days left. Clients pick up the new delegation with the next update or pack.

### Rotating the signing key (routine, or if you think it leaked)

1. On the signing machine: `python3 -m libsync keygen <NEW_SIGNING_KEY>`; note the public key it prints.
2. On the offline machine: `python3 -m libsync delegate --root-key <ROOT_KEY> --signing-pub <NEW_SIGNING_PUB_HEX> --serial <OLD_SERIAL_PLUS_1> --days 365 --out <NEW_DIR>/delegation.json`
3. Back on the signing machine: release with `--key <NEW_SIGNING_KEY> --delegation <NEW_DIR>/delegation.json --min-serial <NEW_SERIAL>`.
4. Effect: each client remembers the highest serial it has accepted, so after its first update under the new
   serial it refuses anything signed under the old key. A client that has not updated yet still accepts the old key
   until it does. Packs made by friends keep working as file sources.
5. Delete the old signing key from the signing machine after the release is live.

### Changing endpoints, mirrors or the client key (data only, root-signed)

What this does: clients learn new onion addresses, mirrors and a replacement client-authorization key from one file,
`System/endpoints.json`, with a DETACHED signature `System/endpoints.json.sig` made by the OFFLINE root (or the backup root).
The delegated signing key on the signing machine cannot sign it, and a list signed only by that key is refused by every client
(a stolen signing key must not be able to redirect clients). Code and exe updates are NOT part of this (deferred). Nothing here
was run against real Tor, the Pi or a real mirror; the tests use local fakes only.

1. Write a draft on the offline machine, for example `draft.json`:
   `{"endpoints": [{"kind": "onion", "host": "<56 characters>.onion"}, {"kind": "clearnet-via-tor", "host": "<MIRROR_HOST>"}, {"kind": "clearnet-direct", "host": "<MIRROR_HOST>"}]}`.
   Kinds: `onion` (port 80); `clearnet-via-tor` (HTTPS through Tor; the mirror does not learn the user's address, an exit relay sees
   that a Tor user reached the mirror); `clearnet-direct` (HTTPS, no Tor, for people where Tor is blocked; the mirror, and the user's
   ISP through the name lookup and the TLS server name, can see the connection). Mirrors need a plain lower-case host name and
   port 443 or 8443; plain HTTP is refused. Clients try onion entries first and a clearnet kind only after every onion entry failed AND
   the user confirmed a warning for that kind. A new client key goes in an onion entry as `"auth": "<56 characters>:descriptor:x25519:<52 characters>"`
   (the `.auth_private` line `server/scripts/gen-client-auth.sh` writes; the address must be the entry's own).
2. Sign: `python3 -m libsync endpoints --draft <DRAFT> --root-key <ROOT_KEY_OR_BACKUP_ROOT_KEY> --trust <TRUST_JSON> --serial <HIGHEST_SERIAL_PLUS_1> --days <DAYS> --out <NEW_DIR> --forbid <YOUR_NAME> --forbid <YOUR_HOSTNAME>`.
   The serial must be higher than any list you published before (clients remember the highest and refuse lower ones, so an old list cannot
   be replayed). The command refuses a key that is not a trusted root, a malformed draft, and any name you pass with `--forbid` (plus this machine's user and host name)
   appearing in the list. It never prints a key line.
3. Carry `<NEW_DIR>/endpoints.json` and `endpoints.json.sig` to the signing machine and copy both into the System collection's source folder
   (next to `bridges.json`). Raise that collection's `version` and the spec `version`, then run the one-command release (section above). The release
   re-checks the root signature with client code and stops if the list is unsigned, signed by the signing key, expired or names you.
4. Clients take the list with their next update, or from any pack carrying the System collection (a USB stick or a friend's `fill` pack).
   Old endpoints stay on each client as fallbacks (at most five, oldest dropped first), so a bad list never leaves a client with nothing. Each
   endpoint gets a short per-attempt timeout (30 s after the first) and one retry before the next is tried.
5. Expiry: choose `--days` so a client that updates now and then still sees a valid list; an expired list is refused and the client keeps its remembered servers.

Be aware (a deliberate trade-off):
- Every drive carries this file in plain text. Anyone holding one drive learns every onion address, every mirror and any new client key listed.
  The onion address and client key were already on every drive; the new exposure is the mirror list, which a seizure lets someone block or pressure.
  Do NOT list a mirror that must stay hidden.
- A client key delivered this way can be read by every holder of the old key. That is fine for hygiene rotation (new Pi authorization, same batch).
  If a key LEAKED, do not rotate through the channel: the leaker can read the new key too. Use new drives or a sneakernet pack to the people who must keep access, and remove the leaked key's `.auth` file on the Pi.
- Catching up: the manifest is a full snapshot, so a client that missed content releases loses nothing. The one thing a long-offline client can lose is its
  endpoints (every address it knows is dead). Routes back: a sneakernet or friend pack that carries `System/endpoints.json`, and the retained fallbacks.
- The Python 3.8 build (Windows 7/8, best effort) keeps clearnet kinds OFF by default (old TLS stack, stale Windows 7 root certificates; both unverified); onion entries work as before. The operator can set `"clearnet": true` in that build's `online.json`.
- Clients show an end-user warning, in English and Spanish, and ask every time before a clearnet kind is used. Integrity never depends on TLS (hash and signature checks gate every file);
  TLS only hides which files are requested from the network.

### Sending a notice to users

What this does: a short plain-text message (for example "new bridges are out", "the server moved", "update soon") that every
client shows when the user checks for updates, and after any import (so it also travels in a USB or friend pack). It is one file,
`System/notices.json`, in the System collection, so the signed manifest already hashes it. At update-check time the launcher
fetches only that one file (hard cap 64 KB) if the manifest names a hash the drive does not hold, checks it against the manifest
hash, and shows it before offering any download. Showing it sends nothing: no identifier, no read receipt, no extra header. A drive
remembers which notice ids it has shown, in its own `state.json` only. Nothing here was run against real Tor or the Pi; the tests use
local fakes.

What a notice is: an id, a date (`YYYY-MM-DD`), an optional last day to show it, a title and a text in English and/or Spanish (one
language is enough; the other is the fallback), and the file's format number (1). Caps: id 64 characters, title 100, text 2000,
at most 5 notices, 64 KB for the file. Plain text only: no markup (`<` and `>` are refused), no control or hidden characters, no
links the launcher opens, no buttons that act, no attachments. A notice never changes a setting. Anything unreadable, oversized or
malformed is ignored silently by clients and the update still works, so check your own file with the command below.

1. Write it: `python3 -m libsync notice --out <NOTICE_DIR> --id <ID> --date <YYYY-MM-DD> [--expires <YYYY-MM-DD>] --title-en "<TITLE>" --text-en "<TEXT>" --title-es "<TITULO>" --text-es "<TEXTO>" --forbid <YOUR_NAME> --forbid <YOUR_HOSTNAME>`.
   Running it again with an id already in `<NOTICE_DIR>/notices.json` replaces that notice; a new id adds one; `--remove <ID>` drops one.
   It applies the same leak scan as the release command (this machine's user and host name plus every `--forbid`) and writes nothing if anything is refused.
2. **If the text contains an address, the OFFLINE root (or backup root) must sign it.** The command looks for addresses itself with
   one fixed pattern, the same one every client uses, and you cannot declare a notice address-free. When it finds one it refuses to
   build unless you add `--root-key <ROOT_KEY_OR_BACKUP_ROOT_KEY> --trust <TRUST_JSON>`; it then writes `notices.json.sig` beside the
   notice. The delegated signing key cannot sign it, and a notice with an address and no root signature is refused whole by every client
   (a stolen signing key must not be able to push persuasive text that sends users somewhere else). Editing a file that already holds an
   address needs the root key again, because the whole file is signed. Do the signing step on the offline machine.
3. What counts as an address: anything containing `://`, `.onion` or `www.`, or a dotted name that ends in two or more letters
   (`example.com`, but also `notes.txt` or `Ok.Thanks` with no space). Version numbers (`1.2.3`), sentence-ending full stops followed by a space and ordinary
   words do not match. A false alarm costs only the root signature. **What the pattern cannot catch:** addresses written to dodge it
   ("example dot com", spaced-out letters, a bare IP number). The second line of defence is that nothing in a notice is ever opened,
   run or made clickable: a user would have to read it and type it. Do not write such addresses; if you must say where to go, write a real
   address and sign it.
4. Carry `<NOTICE_DIR>/notices.json` (and `notices.json.sig` if it was made) to the signing machine and copy them into the System collection's
   source folder next to `bridges.json` (delete an old `notices.json.sig` there if the new notice has none). Raise that collection's `version`
   and the spec `version`, then run the one-command release. The release re-checks the notice with client code and stops if it is malformed,
   holds an address without a root signature (or with only the signing key's), has a signature but no notice, or names you.
5. Withdrawing: `--remove <ID>` (or run again with an empty list) and release again; a client that updates then shows nothing from the old file.
   Notices already seen stay recorded on the drive by id, so do not reuse an id for different text: clients would treat it as seen.
6. Timing: clients show the newest notice that is not expired and not yet seen. "Expires" is the last day it is shown (UTC date on the user's computer).
   A user who presses "Remind me later" or closes the window sees it again next time; "Got it" is remembered on that drive.

Be aware: every drive carries the file in plain text, so a notice is public to anyone holding one drive. An older pack never brings back an old
notice (the importer keeps the newer list the drive already has). The update screen also says when the user last checked and how long ago the
drive's own list of files was installed; both come from the drive and this computer's clock, nothing from the network.

### Releasing a launcher update (program self-update, root-signed)

What this does: drives that already run a launcher with the self-update step (the first such
release reaches a drive that predates the updater by the library-file route, see "First hop" below) can take a new program version from the server.
A release is `System/launcher-release.json` (version, serial, expiry and every file of the launcher folder with its SHA-256 and size)
plus the DETACHED signature `System/launcher-release.json.sig` made by the OFFLINE root or backup root. The delegated signing key cannot
sign it and clients refuse a release it signed alone (a stolen signing key must not be able to put its own program on every drive).
A client fetches only the files that differ from its own folder, so a code-only update is a few MB although the list names every
file (Tor, Python and Tk included; updating the Tor binaries is out of scope). The tests use local fakes and a scratch folder.

1. Build the launcher folder (`packaging/build.py`, it runs `check_build.py`). The folder you list must be exactly what belongs on a drive:
   no `trust.json`, `online.json`, `ClientAuth/` or keys (the command refuses them), and `check_build.py` must pass (it reads inside the files for your names).
2. On the offline machine: `python3 -m libsync launcher-release issue --folder <LAUNCHER_FOLDER> --version <NAME_E.G._5.1> --serial <HIGHEST_SERIAL_PLUS_1> --days <DAYS> --root-key <ROOT_KEY_OR_BACKUP_ROOT_KEY> --trust <TRUST_JSON> --out <NEW_DIR> --forbid <YOUR_NAME> --forbid <YOUR_HOSTNAME>`.
   The serial must be higher than any release before it (clients remember the highest, so an old release cannot be replayed). The command refuses a key that is
   not a trusted root, any file name that must never be in a release, a link in the folder, and a publisher name in the list. It prints no key. Check the result with
   `python3 -m libsync launcher-release verify --release <NEW_DIR>/launcher-release.json --sig <NEW_DIR>/launcher-release.json.sig --trust <TRUST_JSON> --folder <LAUNCHER_FOLDER>`
   (it also says whether the folder still matches the list).
3. Carry `launcher-release.json` and `.sig` to the signing machine and copy both into the System collection's source folder. The launcher folder's files must
   be in the library the server hands out (clients fetch each changed file by its SHA-256 from `/store/`), for example a `Launcher` collection in the spec
   that reads the folder; mark it optional so ordinary users do not download it into their library. Raise the collection and spec versions and release as usual.
4. What clients do: after an update check they read the list, compare it with their folder, and ask the user first (size and a plain sentence). On a yes the changed
   files are downloaded into `Launcher.staged/` and checked. At the NEXT start the new files are swapped in by renames (the old ones go to `Launcher.previous/`),
   and the program starts again. If the new version does not start cleanly the start after it puts the old version back by itself. The old version is
   deleted only after the new one has started cleanly twice. `Restore-Launcher-<old version>.bat` sits beside the program while an update is on trial: run it by hand if the program will not start at all.
5. Expiry: choose `--days` so a drive that is opened now and then still sees a valid release. A client with a wrong clock sees "expired" and nothing changes.
6. A release that was tried and rolled back on a drive is not offered to it again; publish a higher serial to try again.

Be aware:
- A bad release can still do harm on one drive for one start before the automatic rollback. Test each release on a real drive first (a Windows VM works).
- Windows lets a running program and its loaded DLLs be RENAMED but not overwritten; the swap relies on that and on renaming files into another folder on the same drive.
  Test it on your Windows versions. If a rename is refused the swap undoes itself and the drive stays on the old version.
- Files a release stops listing are left on the drive (harmless), never deleted.
- The very first hop to a drive that predates the updater is not this mechanism.

### First hop to a drive that predates the updater: preparation

A drive in the field may run a launcher with no updater, so nothing on it can verify a launcher release. Its user
gets the new launcher by the library-file route: the launcher folder arrives as ordinary files of an optional collection, and a
root-signed notice tells the user what to check and how to install. Every update after that is the mechanism in "Releasing a launcher
update". Accepted risk: the notice states the hash, but the files travel under the signing key, so a stolen signing key could swap the folder
before the user compares; the root-signed notice is what lets the user catch that. This is for that first hop only.

The helper and the example input files are covered by `core/tests/test_stage_launcher.py`
(scratch trees and throwaway test keys). Where the real versions of the files named below are produced, and on which
machine, is stated per step.

**Layout.** The folder you stage is exactly the built launcher folder: the contents of the `drive-kit-modern` artifact (`Launcher.exe`,
`_internal/`, `Tor/`), after `packaging/check_build.py --forbid ...` has passed on it (operator steps below, step 2). It holds no `trust.json`, `online.json`,
`ClientAuth/` or key (the stager refuses them, same rules as `libsync launcher-release issue`). It becomes one collection:

```text
<SPEC_SOURCE_ROOT>/Launcher update/           the collection's src folder, dest "Launcher update" (spec fragment below)
    Launcher.exe, _internal/..., Tor/...      the launcher folder, byte for byte, same relative paths
    SHA256SUMS.txt                            `<sha256>  <relative path>` per file, LF line ends (sha256sum's layout)
```

Spec fragment: `samples/release-inputs/launcher-collection.json` (one collection, `launcher-update`, `default: false`, `"sidecars": null` so the
spec-wide cover/`.opf` linking cannot attach a launcher `.png` to another file). Merge it into a copy of your spec (command in the
operator steps below), or fold it into the spec yourself. Old launchers ignore `default` and fetch everything new, so such a drive receives this collection like any other file; new launchers show it as an optional collection, unticked.

**What the root-signed notice says.** One value is named: the SHA-256 of `SHA256SUMS.txt`, which in turn names every file. Steps for the user: close
the launcher; hash `SHA256SUMS.txt` with `certutil` and compare with the number in the notice; check every file against `SHA256SUMS.txt` with the one PowerShell
line; copy all files except `SHA256SUMS.txt` over the launcher files at the top of the drive (never `trust.json`, `online.json`, `ClientAuth/`); start again.
Example texts: `samples/release-inputs/notice-first-hop-en.txt` and `-es.txt` (token `@SUMS_SHA256@`, one per file; 2000-character limit checked by the test; the
the Spanish is a draft: have a native speaker review it). The notice contains addresses by the notice code's own rule (`SHA256SUMS.txt`, `.Hash.ToLower()` look like names), so it needs the root signature
whatever you do; that is intended here. The PowerShell line and `certutil` steps have NOT been run on Windows by the project: do it in a VM first (needs PowerShell 4 or newer,
that is Windows 8.1 and later; on Windows 7 the user has only the `certutil` step, so say so in the notice or use the `py38` kit differently).
Also check that the launcher on the drive in the field shows notices at all (the notices feature): if its build predates it, give the instructions by hand instead.

**Helper (no keys, stdlib plus `core/`):**

```bash
PYTHONPATH=$REPO/core $PY $REPO/tools/stage_launcher_folder.py <LAUNCHER_FOLDER> --source <SPEC_SOURCE_ROOT> --store <STAGING>/launcher-store
```

It scans the folder, copies it to `<SPEC_SOURCE_ROOT>/Launcher update/`, writes `SHA256SUMS.txt`, copies each file once as `<STAGING>/launcher-store/<sha256>` (create
that folder first; it is copied into `<PACK>/store/` after the build so `push.sh -p` uploads it) and prints the SHA-256 of `SHA256SUMS.txt`: that is `<SUMS_SHA256>`
below. `--name` changes the folder name, `--known-hashes-out FILE` writes `libsync build --known-hashes` lines (not needed: the build hashes these small files itself and also
writes their block lists). It refuses an existing target and never merges. If the launcher folder changes, delete the staged folder and `launcher-store` and run it again; the notice
must then be made again with the new hash.

**Offline root signing.** On the offline machine, with this repo's `core/` and your public `trust.json`:

```bash
# 1. the notice (both languages; $SUMS is <SUMS_SHA256> from the helper; <NOTICE_DIR> is a new folder)
SUMS=<SUMS_SHA256>
python3 -m libsync notice --out <NOTICE_DIR> --id launcher-first-hop --date <YYYY-MM-DD> --expires <YYYY-MM-DD> \
  --title-en "New program version: install it by hand" --text-en "$(sed "s/@SUMS_SHA256@/$SUMS/" samples/release-inputs/notice-first-hop-en.txt)" \
  --title-es "Nueva versión: instálela a mano"          --text-es "$(sed "s/@SUMS_SHA256@/$SUMS/" samples/release-inputs/notice-first-hop-es.txt)" \
  --root-key <ROOT_KEY_OR_BACKUP_ROOT_KEY> --trust <TRUST_JSON> --forbid <YOUR_NAME> --forbid <YOUR_HOSTNAME>
# (an older notice: put the Pi's current System/notices.json into <NOTICE_DIR> first to keep it, or drop it with
#  `python3 -m libsync notice --out <NOTICE_DIR> --remove <OLD_NOTICE_ID> --root-key <ROOT_KEY> --trust <TRUST_JSON>`)

# 2. the launcher release for later updates (same folder as staged; first serial is 1 unless you issued one before)
python3 -m libsync launcher-release issue --folder <LAUNCHER_FOLDER> --version 5.0 --serial <HIGHEST_SERIAL_PLUS_1> --days 180 \
  --root-key <ROOT_KEY_OR_BACKUP_ROOT_KEY> --trust <TRUST_JSON> --out <RELEASE_OUT_DIR> \
  --forbid <YOUR_NAME> --forbid <YOUR_HOSTNAME>
python3 -m libsync launcher-release verify --release <RELEASE_OUT_DIR>/launcher-release.json --sig <RELEASE_OUT_DIR>/launcher-release.json.sig \
  --trust <TRUST_JSON> --folder <LAUNCHER_FOLDER>
```

Carry `notices.json`, `notices.json.sig`, `launcher-release.json` and `launcher-release.json.sig` to the signing machine and put them in the System collection's source
folder (next to `bridges.json`; delete a stale `.sig` whose notice no longer has an address). The notice command prints no key. The `launcher-release` step is
what lets the new launcher (once installed by hand) offer the next update by itself; it lists the same folder the first hop installs, so the new launcher sees nothing to change
on day one. It changes nothing for a drive in the field until the user installs the folder.

**Be aware.** (1) The chooser lists "Launcher update" as an optional collection (only the System collection is hidden): a user who ticks it downloads about the size of
the launcher folder into the library, harmless but noise. (2) `adopt --refresh` needs the staged folder on the drive: copy `Launcher update/` and `System/` into `<DRIVE>/Library/` first.
(3) Nothing here tests that a hand-copied folder starts on Windows; do it on the VM.

### Release with a launcher update and the first hop: operator steps

Everything below needs your keys, a drive, the Pi, GitHub or real Tor. Every step names the command; placeholders are in `<ANGLE_BRACKETS>`;
your real name and host name go ONLY into your own shell, never into a file in the repo. Order matters. Stop at the first failure and keep the output.

```bash
REPO=/path/to/updater
PY=$HOME/.local/share/updater-build-modern/bin/python
REL=$REPO/local/updater-release            # inputs and outputs, git-ignored
export PYTHONPATH=$REPO/core
LS="$PY -m libsync"
```

1. **Put the code where the workflow can build it.** Push to your GitHub repository, then
   `gh workflow run build-windows.yml` and `gh run watch`. The run's summary lists "tests on Windows: success|failure" per build; read it before using the artifacts (it does not stop the build).
2. **Download and check both kits.**
   ```bash
   gh run download <RUN_ID> -n drive-kit-modern -D $REL/kit-modern
   gh run download <RUN_ID> -n drive-kit-py38   -D $REL/kit-py38
   $PY $REPO/packaging/check_build.py $REL/kit-modern --forbid "<YOUR_NAME>" --forbid "<YOUR_HOSTNAME>"
   $PY $REPO/packaging/check_build.py $REL/kit-py38   --forbid "<YOUR_NAME>" --forbid "<YOUR_HOSTNAME>"
   ```
   Exit code 0 and the last line `OK` is a pass (`FAILED: n problem(s)` lists them above; it also adds this machine's user name, host name, home folder and repo path by itself; each `--forbid` value must be 3 or more characters).
   It reads the built folder including `Tor/`; `packaging/build.py` checked only the folder before the Tor bundle was copied in, so this run is the one that counts. A fail: stop, do not stage.
3. **Bridges.** Review your `System/bridges.json` (format: `samples/release-inputs/bridges.json`) against the `pt_config.json` of the Tor Expert Bundle pinned in the workflow. Then:
   ```bash
   mkdir -p $REL/src/System && cp <YOUR_BRIDGES_JSON> $REL/src/System/bridges.json
   # first-update list into a drive's online.json (edits it in place, keeps the other settings, prints no address)
   $PY $REPO/tools/release_v5.py online-bridges --online <DRIVE_OR_TEST_KIT>/online.json --bridges <YOUR_BRIDGES_SNIPPET_JSON>
   ```
   A real-Tor check that snowflake runs from lyrebird needs a Windows machine (step 8).
4. **Stage the launcher folder** (section above). `mkdir -p $REL/launcher-store`, then
   `$PY $REPO/tools/stage_launcher_folder.py $REL/kit-modern --source $REL/src --store $REL/launcher-store` and write down the printed `<SUMS_SHA256>`.
5. **Offline root signing:** the two command blocks above (notice, then `launcher-release issue` and `verify`). Carry the four outputs back and copy them to `$REL/src/System/`.
6. **Build the manifest (the drive must be plugged in if it already holds the files; nothing is pushed here).**
   - Hashes: if neither the drive nor the master copy changed since the last build, reuse the earlier known-hashes file; otherwise rebuild it on the machine that holds the master copy (for example `sha256sum` over the tree, in parallel), and keep a hash only where the size agrees with the drive.
   - Merged spec (keeps your spec itself untouched; the tool refuses to overwrite):
     `$PY $REPO/tools/release_v5.py merge-spec --spec <YOUR_SPEC> --add $REPO/samples/release-inputs/launcher-collection.json --out $REL/spec-merged.json`
   - The source root `$REL/src` holds symlinks to the drive's collection folders plus the real folders `System/` and `Launcher update/`. If `System/` must keep other files that an earlier release published
     (for example `endpoints.json` and `.sig`), put them there too: compare with the previous manifest's `System/` paths.
   - Build (new empty output folder; the signing key and delegation are yours):
     ```bash
     $LS build --spec $REL/spec-merged.json --source $REL/src --key <SIGNING_KEY> --delegation <DELEGATION_FILE> \
        --out $REL/new --manifest-only --workers 4 --progress --known-hashes $REL/known-hashes.txt
     ```
   - Check it: `$PY $REPO/tools/release_v5.py summary $REL/new/manifest.json` prints files per collection, the default flags and the thumbnails left (exit 1 if any).
     Compare the counts with what you expect; when several collections share one source folder, a file matching none of their `include` patterns is silently not published, so the counts must add up to the folder's file count.
   - Leak scan (this machine's user and host name plus yours; exit 1 on a hit): `$PY $REPO/tools/release_v5.py leak-scan $REL/new/manifest.json $REL/src/System/* --forbid "<YOUR_NAME>" --forbid "<YOUR_HOSTNAME>"`
7. **Copy the launcher files into the pack and push to the Pi (`-p`, partial: the library files stay on the drive).**
   ```bash
   cp -n $REL/launcher-store/* $REL/new/store/
   sh $REPO/server/scripts/verify.sh --partial $REL/new
   PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER> sh $REPO/server/scripts/push.sh -n -p $REL/new      # dry run: lists the launcher files and block lists to upload
   PI_HOST=<PI_IP> PI_USER=<DEPLOY_USER> sh $REPO/server/scripts/push.sh -p $REL/new         # real: atomic switch; the old release stays as the previous one
   ```
   Roll back: `ln -sfn releases/<OLD_ID> current` as `<DEPLOY_USER>` on the Pi (the previous release is kept).
8. **Fresh client over real Tor (scratch folder, not your drive).** Folder layout and the client-auth steps are in `tools/pi-e2e/README.md`, with your `trust.json`, an empty `Library/`,
   the `online.json` from step 3 and a `ClientAuth/*.auth_private` for your Pi. A Linux tor cannot run the Windows lyrebird.exe, so this proves the connection, authorization, signatures, notice and chooser, not snowflake; the real
   transport test is a Windows machine (below).
   ```bash
   $PY $REPO/tools/pi-e2e/pi_online_test.py <SCRATCH_CLIENT> fast --preview-only --chooser
   pgrep -x tor || echo "no tor left"
   ```
   Expect `preview ok=True`, a notice line, and the `chooser:` lines with only your default collections `[on]`. Then, on a Windows machine or VM (the kit from
   step 2 plus `trust.json`, `online.json`, `ClientAuth/`, empty `Library/`): Update online, the chooser opens with only the default collections ticked and no "Launcher update" ticked, the notice shows; then force the bridge route (block direct Tor on that network, or use a network that does) and watch obfs4 and then snowflake (run by lyrebird) connect; note which line of `bridges.json` worked. Walk the new sections of `docs/windows-test-checklist.md`.
   Do not download the whole catalogue: the Pi holds only the manifest, so a fresh client stops at the space check; fetch one launcher file if you want to see a real download.
9. **Refresh your drive (after step 8 passed).**
   ```bash
   cp -a "$REL/src/System" "$REL/src/Launcher update" "<DRIVE>/Library/"      # adopt needs every listed file present (copy the real folders, not symlinks)
   $LS adopt --lib "<DRIVE>/Library" --pack $REL/new --trust <TRUST_JSON> --refresh --progress
   $LS check --lib "<DRIVE>/Library" --trust <TRUST_JSON> --quick
   ```
   `adopt --refresh` writes nothing unless every listed file is on the drive with the recorded size, and keeps tombstones and shown notices. Install the new launcher on a test drive by the notice's steps first, and on drives already in the field only after that worked.
   Record what passed on Windows and what did not, so the docs list only what was tested.

### Root key lost or compromised (using the backup root)

The root and backup root have equal power to sign a delegation, and every drive already trusts both.
1. Lost the root (key unrecoverable, but not stolen): fetch the backup root key from its offline backup and follow
   "Rotating the signing key" using `--root-key <BACKUP_ROOT_KEY>`. Nothing changes on the drives. Make a new offline backup copy immediately.
2. Root key stolen or suspected: do the same with the backup root, and use a serial well above the old one, and
   rotate the signing key too (step 1 of "Rotating the signing key"). This retires the old signing key on every
   client that updates. It does NOT stop whoever holds the stolen root from signing a delegation that clients
   still trust: the drives embed both root public keys and this version has no way to retire one. Treat the compromise
   as ongoing: tell your co-publishers, plan new drives or a launcher update with fresh trust anchors, and keep the
   backup root offline and unused otherwise.
3. Both roots lost: no delegation can be issued; existing drives cannot be updated by any key. Plan new drives with new anchors.
4. Rehearse steps 1-2 with throwaway keys and a scratch library at least once before you need them
   (the tests in `core/tests/test_release.py` do exactly this).
