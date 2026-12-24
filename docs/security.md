# Security

To report a vulnerability, see the [security policy](https://github.com/ownyoursystems/health-harbor/blob/main/SECURITY.md).

What leaves the phone:

- Daily totals for the types you selected, with their dates. Nothing else: no raw samples, no timestamps of single events, no device names, no identifiers.
- Destination: only the receiver address you type into the app or scan from the receiver's pairing QR code. The app talks to that address only: one call to upload and two to pair. Always over TLS 1.3; the app has no plain HTTP mode. It does not follow redirects: an answer with a redirect counts as a failed send and the days stay queued. Tests check this against a loopback server for both calls.

**More types means more sensitive data.** With the default four types, a leak shows sleep, steps and heart numbers. With everything switched on it also shows cycle data, blood glucose, heart rhythm findings, blood pressure, weight, alcohol and nutrition. Daily totals are less detailed than raw samples, but they are still health data about one person. Points to keep in mind:

- Types marked "Sensitive" in the app (cycle tracking, blood glucose, AFib history, irregular rhythm notifications, alcoholic drinks) are off by default.
- Cycle tracking data can have legal consequences in some places. Select it only if your receiver, its disk and its backups are under your control.
- Selecting a type copies its values to the queue file on the phone and to the SQLite file on your computer. Switching a type off stops new reads and removes that type from the days still waiting on the phone. It does not delete rows already stored on the computer: remove them from `daily_health` yourself.
- Backups of the computer contain the SQLite file. If they go to a cloud service, so does the data.

**An exported file is a copy the app cannot take back.** "Export to a file" hands the file to the system share sheet. That sheet offers more than saving: Copy puts the content on the clipboard, AirDrop sends it to a nearby device, Print sends it to a printer, and any app listed there receives its own copy. From that moment the file has the protection of the place it went to, not of this app. An export that could not read one of the selected types makes no file and names the type, so a file never has a gap that looks like a day without data.

What is stored, and where:

| Place | Content | Protection |
|---|---|---|
| Phone, Secure Enclave | private half of the P-256 device key, and of the ML-DSA-65 device key when the phone's enclave can make one | cannot be read or exported, not by the app either |
| Phone, Keychain | references to the enclave keys, usable only by this phone's Secure Enclave; on a phone whose enclave has no ML-DSA, the ML-DSA-65 key itself | this device only, readable after the first unlock, not synced to iCloud Keychain and not restored to another device |
| Phone, Keychain | the receiver's public keys, the hash of its TLS key and the connection mode | this device only, not synced and not restored to another device, so a changed backup cannot change whom the phone trusts; nothing in it is secret |
| Phone, app settings | receiver address, selected types | part of a device backup; a changed address still has to show the pinned key |
| Phone, app settings | receiver address, receiver id, selected types, time of last send, the fact that you agreed | no health values, no secrets; part of a device backup |
| Phone, queue file | daily totals that have not been delivered yet (at most 60 days) | iOS file protection "until first user authentication": readable after the first unlock of the phone, which background sending needs; folder excluded from device backups; deleted after delivery, and when you tap "Forget pairing and delete key" |
| Phone, export file | daily totals of the types and period you exported, as CSV, Markdown or PDF | temporary folder, iOS file protection "complete" (readable only while the phone is unlocked), excluded from device backups; removed when the share sheet closes, or at the next app start if the app was closed first |
| Computer, SQLite file | all daily totals received | metric names and values encrypted with a key that is not in the file (see "Stored values" below); file mode 0600, set again at every start; a folder the receiver creates gets mode 0700; an existing folder is never changed, and the receiver refuses to start when other users can open it |
| Computer, login keychain (macOS) or key file | the 32-byte key for the SQLite file | keychain item of your user account; or a file with mode 0600 outside the database folder |
| Computer, login keychain (macOS) or key file | the 32-byte secret behind the receiver's own keys: TLS key, sealing key, answer signing keys | keychain item of your user account; or `<key file>.identity` with mode 0600, refused when it is in the folder of either database. On systems other than macOS `--key-file` is required. |
| Computer, `health-harbor-auth.db` | public halves of the two device keys, receiver id, request numbers seen in the last 15 minutes | same file and folder rules; contains nothing that can sign a request |

What the receiver does to limit damage:

- Binds to `127.0.0.1` unless you pass `--host`.
- Speaks TLS 1.3 only, with its own key. A plain HTTP request to its port gets `426` and nothing else. The one exception is `--behind-proxy`, which works on `127.0.0.1` only.
- Accepts an upload only when both signatures of the paired device verify (see below). With no paired key it refuses every upload; the receiver prints how to pair when it starts.
- Accepts only metric names from the catalog, values inside the range the catalog gives, and dates from the last 400 days up to tomorrow. One bad entry rejects the whole request.
- Refuses content over 1 MiB. A request, which carries the content sealed and in base64url, may be about 1.4 MiB; a longer one is refused by its announced length, before any of the body is read.
- Limits requests per client address: 60 per minute, and 4 refused signatures or pairing attempts per 5 minutes. Over the limit it answers `429` with `Retry-After` and does no other work for that address.
- Gives a client 30 seconds from the moment the connection is accepted to finish the TLS handshake and send a whole request, and 10 seconds for any single read or write. A client that is late with its request gets `408`; one that is late with the handshake is closed without an answer.
- Keeps at most 32 connections open, 8 per address. Further connections get `503` at once and are closed.
- With `--allow-metrics`, accepts only the catalog metrics you list. A request with any other metric is refused as a whole and nothing from it is stored.
- Logs method, path and status. It never logs bodies, signatures or pairing codes.
- `POST /v2/status` needs a sealed, signed request too. It returns counts and dates, never health values.
- Signs its answer to every accepted request, and to an upload it refuses for its content, so the phone can tell the receiver's answer from anyone else's.

## Stored values

A database that the receiver creates is encrypted from the start. A database from an older version stays plain until you convert it with the `encrypt` command; until then the receiver says so in one line at every start.

- **What is encrypted:** metric names and values. Each day and source is one record that holds all metrics of that day, sealed with AES-256-GCM and a fresh random nonce at every write. The date and the source are bound into the record, so a record that is changed, or moved to another day, fails its check and is refused.
- **What stays readable in the file:** the dates, the source name (`apple_health`), how many days there are, the time of the last upload, and the size of each record. Records are padded to steps of 1024 bytes, so the size shows only roughly how many metrics a day has.
- **Where the key is:** on macOS in the login keychain, as the item `health-harbor-receiver` with an account name that is a random id stored in the database. On other systems in a file you name with `--key-file`. The key is never written to the database folder or to a log.
- **What this protects:** a copy of the SQLite file without the key: a backup, a synced folder, a disk that is read on another computer, a file sent by mistake.
- **What it does not protect:** the key is on the same computer. Anyone who can run programs as your user can ask the keychain for it, or read the key file, the same way the receiver does. A backup that holds both the file and the keychain or key file protects nothing by this.
- **Losing the key loses the data.** There is no second way in. Keep a copy of the key somewhere safe, for example in a password manager. Deleting the keychain item, or restoring the database on a computer without it, leaves the values unreadable.
- **Conversion leaves traces outside the file.** `encrypt` rebuilds the file so that none of its pages holds plain values, but SQLite deletes its journal file without wiping it, and the disk may keep the old blocks until they are reused. Copies, snapshots and backups made before the conversion still hold the plain values.
- The receiver holds the key in memory while it runs.

## Transport: TLS with the receiver's own key

The receiver makes a P-256 key once and a self-signed certificate for it at every start. No authority signs it and no name has to match. What the phone checks is the key itself.

- **Pinned mode (default).** At pairing the phone sees the receiver's TLS key and puts its hash into the pairing proof. The receiver refuses the pairing when that hash is not its own key, so something that answers in the receiver's place during pairing is found out, by a party that knows the pairing code. From then on the phone accepts that key and no other, for any address: an IP address, a `.local` name, a VPN address. A connection that shows another key is closed before any request is sent.
- **Public certificate mode.** For a receiver behind a reverse proxy of yours that has a certificate from a public authority. You choose this mode in the app before pairing and start the receiver with `--behind-proxy`. The phone checks the proxy the usual way, with the system's trust store and the host name. There is no pin in this mode.
- **TLS 1.3 is the minimum** on both sides, in both modes. OpenSSL has the hybrid key exchange X25519MLKEM768 in its default list from version 3.5 on. The receiver cannot ask its TLS library which groups it offers, so at start it reports only whether the OpenSSL version of its Python supports that group. Whether a connection uses it is decided in each handshake. The app does not require that group: with an older OpenSSL the connection uses a classical key exchange.
- **The key is checked on every connection.** The app switches TLS session resumption off for these connections and compares the key again right before the first byte of a request is written.

TLS is the outer layer only. Uploads are also sealed for the receiver inside it (next section), so in public certificate mode the proxy sees sealed content, and in both modes the confidentiality of an upload does not rest on the TLS key exchange alone.

## Device keys, sealed requests and signed answers

There is no password, token or other shared secret. The phone holds two signing keys: a P-256 key made inside its Secure Enclave, and an ML-DSA-65 key that is made inside the Secure Enclave too when the phone supports it and is kept in the Keychain of the phone otherwise. The receiver stores only the public halves. It accepts a request only when both keys signed it.

Every request is sealed with HPKE for a key of the receiver (X-Wing: ML-KEM-768 with X25519, then AES-256-GCM). Both signatures cover: the HTTP method, the path, the SHA-256 of the sealed content, the time, a random number used once, the key id, the id of the receiver and the id of its sealing key. The receiver refuses a request when either signature does not match the paired keys, when the time is more than 5 minutes off, or when it has already seen the number. Seen numbers are kept in a file for 15 minutes, so a restart does not reopen the window, and neither does revoking the key, pairing the same phone again, or a receiver clock that steps back by up to 10 minutes.

The receiver signs its answers with two keys of its own, P-256 and ML-DSA-65, over the status, the request it answers and the answer text. The phone learned those keys at pairing. It removes days from its queue only after both signatures verify.

A caller without two valid signatures gets one and the same refusal, whatever the reason: the same status, code and text. From the answer it does not learn whether a phone is paired, whether a pairing code is open, what the receiver clock says or which key id is the paired one. The reason is in the receiver log. Two limits apply:

- Someone who replays a recorded, validly signed request gets `stale` or `replay` instead, because the signatures on it are valid. That tells them the recording came from the paired phone and roughly what the receiver clock says. It stores nothing.
- The time an answer takes is not made equal. For an unknown key id the receiver runs the same signature checks against keys nobody holds, which removes the largest difference, but database work and the order of the two checks still differ slightly between cases.

What this protects against:

| Situation | Result |
|---|---|
| Someone reads the receiver's auth file, its backups, its process list or its environment | They find public keys. They cannot sign anything. |
| Someone records an upload on the network | Inside TLS it is sealed for the receiver. They cannot send it again (the number is used), change it (the hash of the sealed content is signed) or reuse it for another path or another receiver. |
| Someone answers at the receiver's address | Pinned mode: the connection is closed, nothing is sent. Public certificate mode: they would need a certificate for that name; even then they cannot open the upload or sign an answer, so the phone keeps the days. |
| A proxy in front of the receiver | It sees the address, the sizes, the times, the key ids and the receiver's answers, which hold counts and dates. It cannot read the values, and it cannot make the phone believe a day was stored. |
| Someone copies a backup of the phone, or its Keychain, to another device | The key references only work inside the Secure Enclave of the original phone. An ML-DSA key kept in the Keychain is marked for this device only and is not restored elsewhere; alone it is not enough, both signatures are needed. |
| Someone guesses at the pairing code | 100 random bits, valid for 5 minutes, discarded after 5 wrong attempts and after one use. |
| Someone sits between phone and receiver during pairing | The code itself is never sent. Each side proves it knows the code over everything the other side sent, so a swapped key on either side is refused. The phone becomes the paired device only after it has proved that it holds both private keys. |
| Someone shows the phone a QR code that names another receiver key | The phone compares the key in the code with the key of the TLS connection before it sends anything, and closes the connection when they differ. Tests check that no byte of the request reaches the server. |
| Someone changes a pairing QR code | A code with a missing, repeated or unknown part, an address that is not plain https, or a malformed key or code is refused as a whole. A changed one-time code fails at the receiver. |
| A second phone tries to pair | Refused. One device at a time; replacing it needs `pair --replace` on the computer. |

What it does not protect against:

- **The receiver's keys are on the computer.** Whoever reads the secret behind them (the keychain item or the `.identity` file) can impersonate the receiver to the phone and open recorded uploads. A new key means pairing again: there is no rotation without it in this version.
- **Recorded uploads stay openable with that secret.** The sealing key is long lived, so uploads recorded on the network can be opened later by someone who has both the recording and the secret. TLS adds forward secrecy in pinned mode, between the phone and the receiver; in public certificate mode only up to the proxy.
- **Signing does not ask for Face ID.** The keys are usable once the phone has been unlocked after a restart, without anyone holding it. This is on purpose: a background sync could not sign otherwise. So Face ID is not what stops a forged upload; the keys are. Code running as this app on your phone (for example on a jailbroken phone) can ask the keys to sign while the phone is in that state. It cannot take a Secure Enclave key away. It can copy an ML-DSA key that is kept in the Keychain; that key alone signs nothing the receiver accepts.
- **Face ID guards the settings screen, not the keys.** It is asked before pairing, before a new receiver address is saved and before the keys are deleted. If the phone has no passcode at all, these actions are refused.
- **The pairing QR code is as secret as the typed code.** It holds the receiver address, the one-time code and the hash of the receiver's public TLS key. Whoever photographs the terminal, or reads its scrollback or a screen recording, within the 5 minutes can pair in place of your phone, exactly as with the code printed as text above it. Then your own pairing fails, or, if yours came first, theirs does. Run `devices` and compare the key id with the app, as after any pairing. After use or expiry the code is worth nothing; the address and the key hash in it are not secrets.
- **A QR code from someone else pairs the phone with their receiver.** That is the same as typing their address and code, and the uploads would then go to them. The app shows the address from the code and asks before it pairs, and Face ID is asked as for typed pairing. Scan only the code on your own computer.
- **The camera.** The app asks for it only when you tap "Scan QR code". The system's scanner looks for QR codes in the live picture on the phone; the app receives the text of the code and nothing else, and keeps no picture. Without camera access, pairing by typing works as before.
- **Someone with access to your user account on the computer** can read the SQLite file directly, can read the receiver's secret and can run `pair --replace`. None of the above helps there.
- **Availability.** The limits above are counted per address and slow an attacker down; they do not stop one who has several addresses. Such a client can still fill the 32 connection slots, and can still use up the 5 pairing attempts while a code is open, so that you have to run `pair` again. A single address cannot: it is refused after 4 failed attempts.
- **Clocks.** A phone or computer whose clock is more than 5 minutes off gets every upload refused.
- On the iOS simulator there is no Secure Enclave and both keys are ordinary software keys. That build is for development only.

Revoking: `python3 -m health_harbor_receiver revoke --db <path>` removes the paired device at once, also while the receiver is running. In the app, "Forget pairing and delete key" destroys the keys on the phone.

## Optional: Tailscale identity check

If the receiver sits behind [Tailscale Serve](https://tailscale.com/kb/1312/serve), started with `--behind-proxy` and paired in public certificate mode, you can add a second check with `--require-tailscale-login <login>` (repeat it for more logins). It is off by default. With it, a request is refused unless the `Tailscale-User-Login` header that Serve adds names one of the given logins. Both signatures are still required.

- What it shows: the request came through Serve from a tailnet device that belongs to that user.
- What it does not show: which device. Serve identifies the user, not the phone. Requests from tagged devices carry no login and are refused.
- It is only as good as the bind address. Serve removes these headers from incoming requests, but anything that reaches the receiver without going through Serve can set them freely. The receiver therefore refuses this option unless it listens on `127.0.0.1`, and any other program or user on the same computer can still set the header. Treat it as a filter in front of the signatures, never as a replacement.

## Post-quantum notes

What uses a post-quantum scheme, always together with a classical one:

| Part | Classical | Post-quantum | Needs both? |
|---|---|---|---|
| Sealing of every upload | X25519 | ML-KEM-768 (X-Wing) | Opening needs both to be broken |
| Request signatures | ECDSA P-256 | ML-DSA-65 | The receiver requires both |
| Answer signatures | ECDSA P-256 | ML-DSA-65 | The phone requires both |
| TLS key exchange | X25519 | ML-KEM-768 (X25519MLKEM768) | Only when the receiver's OpenSSL is 3.5 or newer; not required |

What does not:

- **The TLS certificate key is P-256 only.** A quantum computer that exists at the time of a connection could impersonate the receiver at the TLS layer. It still could not open an upload or sign an answer.
- **Pairing rests on HMAC-SHA256 with the pairing code** and, in pinned mode, on the P-256 TLS key. The code has 100 random bits and lives 5 minutes.
- **The answers are signed, not sealed.** They hold counts and dates and are protected by TLS only.
- **In public certificate mode** the connection to the proxy is whatever the proxy and the system negotiate.
- **Stored values** on the computer are sealed with AES-256-GCM under a key on the same computer. That is a different question from the ones above.

The schemes are the standard ones as implemented by Apple CryptoKit on the phone and by the `cryptography` package with OpenSSL on the computer. This project adds no cryptographic primitive of its own; the way they are combined here has not been reviewed by anyone independent.

Health Harbor is not described as post-quantum secure. The statement that can be made is narrower: the content of an upload and the authenticity of requests and answers each rest on a classical and a post-quantum scheme at once, and the parts listed under "What does not" rest on classical schemes only.

## Known gaps

- **The QR scan was checked in the simulator and by tests, not with a camera.** Tests decode the receiver's QR codes with the QR reader of macOS and feed the text to the app's parser; reading a code off a terminal window with a phone camera depends on the font, the line spacing and the colours of that terminal.
- **No rotation of the receiver's keys.** They change only when the secret behind them is deleted, and then the phone has to pair again.
- **The sealing key is long lived.** There is no forward secrecy at that layer; see "What it does not protect against".
- **The hybrid TLS key exchange depends on the OpenSSL of your Python.** The receiver warns at start when it is missing and runs anyway.
- **No pin in public certificate mode.** Any certificate the system trusts for that name is accepted for the connection. Sealing and signed answers still hold.
- **Answers are not sealed, and only two kinds are signed:** `200` on the sealed paths, and `400` for content the receiver refuses. Every other answer is unsigned: `401` (`unauthorized`, `stale`, `replay`), `403`, `408`, `409`, `411`, `413`, `426`, `429`, `431`, `503`, and `400` for a request that could not be read or opened. A party inside the TLS connection could fake one of those; the app treats each as a failed send, so the effect is that days stay in the queue.
- **The pinned TLS path has run on one real iPhone only**, over one home network: pairing and sending. The refusal of a receiver with a different key, and public certificate mode, have run in tests and in the iOS simulator only.
- **A day the receiver refuses for its content leaves the phone's queue.** It is reported on the main screen once. The value is still in Apple Health.
- **When the queue folder cannot be kept out of device backups, waiting days are held in memory only** and are lost when the app closes. The app says so.
- **An ML-DSA key outside the Secure Enclave** on phones whose enclave has none. It is in the Keychain for this device only.
- **Hard cut from version 1.** A version 1 app and a version 2 receiver do not talk to each other, in either direction. Every phone pairs again.
- **The limits are per process, in memory and per address.** Rate limits, the failure limit and the connection cap are forgotten at a restart and are not shared between two receiver processes. They count by address (IPv6 by /64), and at most 4096 addresses are remembered, the least recently seen dropped first. A client with many addresses gets a fresh allowance for each one.
- **Behind a reverse proxy every client has the proxy's address.** All clients then share one allowance, so one misbehaving client can get the phone refused with `429` or `503`. `--trusted-proxy-header` counts by the address the proxy reports instead; it is only as reliable as that proxy, and it does not apply to the connection cap, which is checked before any header is read.
- **The request deadline bounds a slow client, it does not remove it.** A client can hold a connection for up to 30 seconds and open it again. With enough addresses it can keep all 32 slots taken. The deadline covers receiving the request; there is no limit on the total number of connections per minute.
- **The key for the stored values is on the same computer as the values.** Encryption protects copies of the SQLite file, not the running computer or your user account. Dates, the source name and record sizes are not encrypted. A database from an older version is plain until you run `encrypt`. On systems other than macOS the key is a file that you have to place and protect yourself.
- The receiver does not know which types you selected in the app. Unless you start it with `--allow-metrics`, the paired phone can write any catalog metric. That list is written by hand and is not kept in step with the app.
- The protocol code has tests, including shared test vectors checked by both the Swift and the Python side, and runs from the app to a receiver, in the simulator and on one real iPhone. The Secure Enclave paths can only run on a real phone. They have run on that one phone only, and it was not recorded whether its ML-DSA-65 key is in the enclave or in the Keychain.
- No independent review has been done.
