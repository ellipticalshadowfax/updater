"""Online fetcher (M3): Tor process manager + resumable downloader that feeds libsync.importer.

Python 3.8 compatible. Standard library only; `stem` is imported lazily by tor.py, and only when the
real Tor controller is used (tests inject a fake).

Onion client authorization (decided: per-batch keys) is Tor configuration, not protocol code here:
put the private key file `<anything>.auth_private`, content `<56-char-onion-address-without-.onion>:descriptor:x25519:<base32 key>`,
in the folder passed as `client_auth_dir`; torrc.build_torrc points `ClientOnionAuthDir` at it. Without a
valid key Tor refuses the connection and socks5 reports it ("needs an access key" / "access key rejected").
"""
