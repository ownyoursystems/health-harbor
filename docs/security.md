# Security

What leaves the phone:

- Daily totals for the types you selected, with their dates. Nothing else: no raw samples, no timestamps of single events, no device names, no identifiers.
- Destination: only the receiver address you type into the app. The app talks to that address only: one call to upload and one to pair. It does not follow redirects: an answer with a redirect counts as a failed send and the days stay queued.

**More types means more sensitive data.** With the default four types, a leak shows sleep, steps and heart numbers. With everything switched on it also shows cycle data, blood glucose, heart rhythm findings, blood pressure, weight, alcohol and nutrition. Daily totals are less detailed than raw samples, but they are still health data about one person. Points to keep in mind:

- Types marked "Sensitive" in the app (cycle tracking, blood glucose, AFib history, irregular rhythm notifications, alcoholic drinks) are off by default.
- Cycle tracking data can have legal consequences in some places. Select it only if your receiver, its disk and its backups are under your control.
- Selecting a type copies its values to the queue file on the phone and to the SQLite file on your computer. Switching a type off stops new reads and removes that type from the days still waiting on the phone. It does not delete rows already stored on the computer: remove them from `daily_health` yourself.
- Backups of the computer contain the SQLite file. If they go to a cloud service, so does the data.

What is stored, and where:

| Place | Content | Protection |
|---|---|---|
| Phone, Secure Enclave | private half of the device key | cannot be read or exported, not by the app either |
| Phone, Keychain | a reference to that key, usable only by this phone's Secure Enclave | this device only, not synced to iCloud Keychain |
| Phone, app settings | receiver address, receiver id, selected types, time of last send, the fact that you agreed | no health values, no secrets; part of a device backup |
| Phone, queue file | daily totals that have not been delivered yet (at most 60 days) | iOS file protection "until first user authentication": readable after the first unlock of the phone, which background sending needs; folder excluded from device backups; deleted after delivery, and when you tap "Forget pairing and delete key" |
| Computer, SQLite file | all daily totals received | file mode 0600 and folder mode 0700, set again at every start; disk encryption is up to you |
| Computer, `health-harbor-auth.db` | public half of the device key, receiver id, request numbers seen in the last 5 minutes | file mode 0600 and folder mode 0700, set again at every start; contains nothing that can sign a request |

What the receiver does to limit damage:

- Binds to `127.0.0.1` unless you pass `--host`.
- Accepts an upload only with a valid signature from the paired device key (see below). With no paired key it refuses every upload and says how to pair.
- Accepts only metric names from the catalog, values inside the range the catalog gives, and dates from the last 400 days up to tomorrow. One bad entry rejects the whole request.
- Refuses request bodies over 1 MiB.
- Logs method, path and status. It never logs bodies, signatures or pairing codes.
- `GET /v1/status` needs a signed request too. It returns counts and dates, never health values.

## Device key and signed requests

There is no password, token or other shared secret. The phone creates a P-256 key inside its Secure Enclave. The private half cannot be read or copied, not even by the app. The receiver stores only the public half.

Every request carries a signature over: the HTTP method, the path, the SHA-256 of the body, the time, a random number used once, the key id and the id of the receiver. The receiver refuses a request when the signature does not match the paired key, when the time is more than 5 minutes off, or when it has already seen the number. Seen numbers are kept in a file, so a restart does not reopen the window.

What this protects against:

| Situation | Result |
|---|---|
| Someone reads the receiver's files, its backups, its process list or its environment | They find a public key. It cannot sign anything. |
| Someone records an upload on the network | They cannot send it again (the number is used), change it (the body hash is signed) or reuse the signature for another path or another receiver. |
| Someone copies a backup of the phone, or its Keychain, to another device | The key reference only works inside the Secure Enclave of the original phone. |
| Someone guesses at the pairing code | 100 random bits, valid for 5 minutes, discarded after 5 wrong attempts and after one use. |
| Someone sits between phone and receiver during pairing | The code itself is never sent. Each side proves it knows the code, so a key swapped in transit is refused by the receiver, and an answer from a fake receiver is refused by the phone. |
| A second phone tries to pair | Refused. One key at a time; replacing it needs `pair --replace` on the computer. |

What it does not protect against:

- **It signs, it does not encrypt.** Over plain HTTP the health values are readable on the network. Use an encrypted tunnel or an HTTPS proxy as before.
- **The receiver does not prove itself after pairing.** The phone sends to the address in its settings. If someone can answer at that address (and passes TLS, if you use it), they receive the uploads. They cannot store anything in your receiver, but they can read what the phone sends. Changing the address in the app asks for Face ID for this reason.
- **Signing does not ask for Face ID.** The key is usable once the phone has been unlocked after a restart, without anyone holding it. This is on purpose: a background sync could not sign otherwise. So Face ID is not what stops a forged upload; the Secure Enclave is. Code running as this app on your phone (for example on a jailbroken phone) can ask the key to sign while the phone is in that state. It still cannot take the key away.
- **Face ID guards the settings screen, not the key.** It is asked before pairing, before a new receiver address is saved and before the key is deleted. If the phone has no passcode at all, these actions are refused.
- **Someone with access to your user account on the computer** can read the SQLite file directly and can run `pair --replace`. The signature scheme does not help there.
- **Availability.** There is no rate limiting. Someone who can reach the port can keep it busy, and can use up the 5 pairing attempts while a code is open, so that you have to run `pair` again.
- **Clocks.** A phone or computer whose clock is more than 5 minutes off gets every upload refused.
- On the iOS simulator there is no Secure Enclave and the key is an ordinary software key. That build is for development only.

Revoking: `python3 -m health_harbor_receiver revoke --db <path>` removes the paired key at once, also while the receiver is running. In the app, "Forget pairing and delete key" destroys the key on the phone.

## Optional: Tailscale identity check

If the receiver sits behind [Tailscale Serve](https://tailscale.com/kb/1312/serve), you can add a second check with `--require-tailscale-login <login>` (repeat it for more logins). It is off by default. With it, a request is refused unless the `Tailscale-User-Login` header that Serve adds names one of the given logins. The signature is still required.

- What it shows: the request came through Serve from a tailnet device that belongs to that user.
- What it does not show: which device. Serve identifies the user, not the phone. Requests from tagged devices carry no login and are refused.
- It is only as good as the bind address. Serve removes these headers from incoming requests, but anything that reaches the receiver without going through Serve can set them freely. The receiver therefore refuses this option unless it listens on `127.0.0.1`, and any other program or user on the same computer can still set the header. Treat it as a filter in front of the signature, never as a replacement.

## Post-quantum notes

- The app signs requests. It does not encrypt them.
- Confidentiality in transit comes only from the HTTPS proxy or VPN that you set up.
- Recorded traffic that used a classical key exchange could be decrypted by a future quantum computer.
- On iOS 26 or later the system TLS offers the hybrid X25519MLKEM768 key exchange by default and uses it when the server side supports it (source: Apple support article 122756). You can check a server with `nscurl --tls-diagnostics`.
- Plain WireGuard is not post-quantum by default. A pre-shared key adds that protection (source: wireguard.com, known limitations).
- The P-256 request signatures cannot be broken retroactively. A later scheme version can replace them by pairing again.
- This app is not described as post-quantum secure.

## Known gaps

- **No TLS in the receiver.** Over plain HTTP the values are readable by anyone on the same network. Use it only inside an encrypted tunnel (for example a WireGuard-based VPN between the phone and the computer), or put an HTTPS proxy in front and keep the receiver on `127.0.0.1`.
- No rate limiting. Answers from the receiver are not signed.
- **No request deadline and no connection cap.** The receiver has no total time limit per request and no limit on open connections, so a slow client can hold connections open. Anything other than loopback needs a buffering reverse proxy in front of it.
- The SQLite file is not encrypted by the receiver.
- The receiver does not know which types you selected. The paired phone can write any catalog metric.
- The signing code has tests, including a shared test vector checked by both the Swift and the Python side, but the Secure Enclave path itself can only run on a real phone.
- No independent review has been done.
