# Setup

You need a computer that runs the receiver, an iPhone with iOS 26 or newer, and a network path from the phone to the computer: the same Wi-Fi, a VPN, or a proxy of yours.

## Receiver (Python 3.12 or newer, one dependency)

The receiver uses the standard library for everything except cryptography: signatures (ECDSA P-256, ML-DSA-65), opening sealed uploads (HPKE with X-Wing) and its TLS certificate. For that it uses [`cryptography`](https://cryptography.io), pinned to one exact version in `receiver/requirements.txt`. Nothing else is installed.

1. In the `receiver` folder, create an environment and install the pinned dependency:

   ```
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

2. Start it:

   ```
   .venv/bin/python -m health_harbor_receiver serve --db ~/health-harbor/health.db
   ```

   The first start creates the database, a key that encrypts the stored values, and the secret behind the receiver's own keys (TLS, sealing, answer signing). That secret is kept the same way as the storage key: in the login keychain on macOS, or in `<key file>.identity` next to the key file. On macOS the key goes into your login keychain as the item `health-harbor-receiver`; normally nothing is asked, but if the keychain is locked, macOS shows its own dialog. Without that key the values cannot be read, so keep a copy of it (see "Encrypted storage" below). On other systems add `--key-file <path>`.

   This listens on `127.0.0.1:8787`, which the phone cannot reach. To accept connections from the phone, bind to the address of the computer on your home network or VPN:

   ```
   .venv/bin/python -m health_harbor_receiver serve --db ~/health-harbor/health.db --host <address of this computer>
   ```

   Do not bind to `0.0.0.0` on a network you do not control.

   **The receiver speaks TLS 1.3 with its own key.** At start it prints the fingerprint of that key; the phone remembers it at pairing and accepts no other afterwards. No certificate authority, host name or proxy is needed, and the address may be an IP address, a `.local` name or a VPN address. It also prints whether the OpenSSL version of your Python supports the post-quantum key exchange (3.5 or newer does); the receiver runs without it.

   **Behind a proxy with a public certificate** (for example Tailscale Serve or Caddy on the same computer): start the receiver with `--behind-proxy`, keep it on `127.0.0.1`, and choose "Public authority" under "Certificate" in the app before pairing. The receiver then speaks plain HTTP to the proxy on the loopback interface only. Uploads stay sealed for the receiver, so the proxy cannot read them.

3. Pair the phone. With the receiver running, in a second terminal:

   ```
   .venv/bin/python -m health_harbor_receiver pair --db ~/health-harbor/health.db
   ```

   It prints a code such as `XXXX-XXXX-XXXX-XXXX-XXXX` and, below it, a QR code. Scan the QR code in the app, or type the code (step 5 of the app setup below), within 5 minutes.

   The QR code holds the receiver address, the one-time code and the fingerprint of the receiver's TLS key, so nothing has to be typed. Where the address comes from:

   | Receiver was started with | Address in the QR code |
   |---|---|
   | `--host <address or name>` | That host and the port, noted at the last start. |
   | The default `127.0.0.1`, or `0.0.0.0` / `::` | None: the receiver cannot know which address the phone uses. Pass `pair --address https://<address>:<port>`. |
   | `--behind-proxy` | None: pass `pair --address https://<name of the proxy>`. The code then says "public certificate" and holds no fingerprint. |

   `--address` always wins. Without an address the command prints the code only and says why. `--no-qr` prints the code only; `--public-certificate` marks an address given with `--address` as a proxy with a certificate of a public authority.

   Treat the QR code like the typed code: whoever photographs it within those 5 minutes can pair in place of your phone. Use a terminal with a dark-on-light or light-on-dark theme of normal contrast; the code is drawn in black on white.

4. Check which key is paired, and compare the key id with the one the app shows in Settings:

   ```
   .venv/bin/python -m health_harbor_receiver devices --db ~/health-harbor/health.db
   ```

Other commands:

| Command | Effect |
|---|---|
| `pair --replace` | Let a new phone take the place of the paired one. The old phone stays valid until the new phone completes pairing. |
| `pair --address URL` | Put this address into the QR code instead of the one noted at the last start. |
| `revoke` | Remove the paired key. Uploads are refused until a phone is paired again. |

The paired key is kept in `health-harbor-auth.db` next to the health database (`--auth-db` to put it elsewhere).

Options of `serve` that limit what a client can do. The defaults fit one phone; all counts are kept in memory and start again when the receiver restarts.

| Option | Default | Effect |
|---|---|---|
| `--rate-limit N` | 60 | Requests accepted per client address per minute. More get `429` with `Retry-After`. `0` switches it off. |
| `--failure-limit N` | 4 | Refused signatures and pairing attempts per client address in 5 minutes. After that the address gets `429` for every request until the oldest failure is 5 minutes old. `0` switches it off. |
| `--trusted-proxy-header NAME` | not set | Count the two limits above per address named in this header (the last one in it), for example `X-Forwarded-For`. Without it the connecting address counts, which behind a reverse proxy is the proxy for every client. Set it only when a proxy in front sets this header itself; the receiver refuses the option unless it listens on `127.0.0.1`. |
| `--request-timeout SECONDS` | 30 | Time a client has to send a whole request, headers and body. Then `408` and the connection is closed. |
| `--socket-timeout SECONDS` | 10 | Time one read or write may wait for the client. |
| `--max-connections N` | 32 | Open connections in total. More get `503` at once. |
| `--max-connections-per-address N` | 8 | Open connections from one address. Behind a reverse proxy this is the limit for all clients together. |
| `--allow-metrics NAMES` | not set | Accept only these catalog metrics, separated by commas, for example `--allow-metrics steps,resting_hr_bpm`. May be repeated. An upload with any other metric is refused as a whole. Without it every catalog metric is accepted. If you select more types in the app later, add them here too, or the uploads are refused. |
| `--allow-metrics-file PATH` | not set | The same, read from a file with one name per line. Lines that start with `#` are ignored. |

The metric names are the `metric` values in `receiver/health_harbor_receiver/metrics.json`. A name that is not in the catalog stops the receiver at start with a message.

**Coming from version 1:** version 2 is a hard cut. Update the receiver and the app together, then run `pair --replace` and pair again; an old app gets `426` from a new receiver, and a new app says that it cannot reach an old one securely. If the receiver ran behind an HTTPS proxy, either remove the proxy and enter the receiver's own address, or add `--behind-proxy` and choose "Public authority" in the app.

**Coming from a version with a token:** the token is gone and there is no fallback. Remove `HEALTH_HARBOR_TOKEN` from your environment or service definition, delete the stored token, install the new app build and pair. Until then the receiver refuses every upload.

### Encrypted storage

Metric names and values are encrypted in the SQLite file. What that does and does not protect is on the [security page](security.md).

Read the data with the `export` command. It prints CSV on standard output and works the same on an encrypted and on a plain database:

```
.venv/bin/python -m health_harbor_receiver export --db ~/health-harbor/health.db --from 2026-03-01 --to 2026-03-31
```

```
date,metric,source,value
2026-03-09,sleep_total_min,apple_health,431.0
2026-03-09,steps,apple_health,8124.0
```

Both dates are included and both options can be left out. The exact format and the exit codes are on the [API page](api.md). The app sends `source = apple_health`.

**A database from an older version is not encrypted.** The receiver keeps working with it and says so at every start. To convert it:

1. Stop the receiver.
2. Run:

   ```
   .venv/bin/python -m health_harbor_receiver encrypt --db ~/health-harbor/health.db
   ```

   It writes the encrypted records, reads every one back and compares it with the stored values, and only then removes the plain table and rebuilds the file. If anything fails, the database stays as it was.
3. Start the receiver again.

After the conversion a direct query such as `sqlite3 health.db "SELECT * FROM daily_health"` no longer works: the table is gone. Anything that read the file that way has to call `export` instead. The conversion cannot be undone by a command. Backups made before it still hold the plain values.

The key:

| System | Where | Notes |
|---|---|---|
| macOS | login keychain, item `health-harbor-receiver` | Used when `--key-file` is not given. To copy it, print it with `security find-generic-password -s health-harbor-receiver -w` and store the 64 characters somewhere safe. A receiver that runs without a logged-in session (for example over SSH or as a system service) may find the keychain locked and then stops with a message. |
| other systems | a file, `--key-file <path>` | There is no keychain the receiver can use without a further dependency. The file is created at the first start, with mode 0600. It must not be in the database folder, and the receiver refuses a file that other users can read. Give the same option to `serve`, `encrypt` and `export`. |

If the key is lost, the stored values cannot be read by anyone.

## iOS app (Xcode, iOS 26 or newer)

1. Install [XcodeGen](https://github.com/yonaskolb/XcodeGen).
2. In `ios/`, copy `Config.example.xcconfig` to `Config.xcconfig` and set your own bundle id and team id. This file is not committed.
3. Run `xcodegen generate` in `ios/` and open `HealthHarbor.xcodeproj`.
4. Run the app on your phone. Open "Choose data types" if you want more than the default four, then tap "Allow reading in Apple Health".
5. Open Settings in the app, enter the receiver address (for example `https://192.168.1.20:8787`) and save it. Leave "Certificate" on "The receiver's own" unless you use a proxy as described above. Then type the pairing code from the receiver and tap "Pair with receiver". Both steps ask for Face ID or your passcode.
   Or skip the typing: tap "Scan QR code" and point the camera at the QR code of the pair command. The app asks for the camera at that moment only, shows the address it read, and after your confirmation and Face ID fills in the address and the certificate mode and pairs. It connects only if the receiver at that address shows the key named in the code.
6. Compare "Receiver key" in Settings with the start of the fingerprint the receiver printed at start. Tap "Send now".

The first connection to an address on your home network makes iOS ask whether Health Harbor may use the local network. Allow it and try again: the attempt that raised the question fails. If it was refused, switch it on in the Settings app under Privacy & Security, Local Network. The app says so when iOS reports that reason; when iOS reports nothing, the message is the general "The receiver could not be reached".

The app accepts only `https` addresses. It needs no App Transport Security exception: the pinned connection is made with the Network framework and checks the receiver's key itself.

## Export to a file

The app can also write daily totals to a file, with or without a receiver.

1. On the main screen, tap "Export to a file".
2. Choose the data types. The list starts with the types selected for sync; sensitive types are off until you switch each one on.
3. Choose the period: the last 7, 30 or 90 days, this year, or your own start and end date. The longest period is one year.
4. Choose the format and tap "Export". The share sheet opens and you decide where the file goes.

| Format | Content |
|---|---|
| CSV | One row per day and metric: `date,metric,value,unit`. UTF-8, ISO dates, dot as decimal mark. |
| Markdown | One file with front matter (period, source) and a table: a row per day, a column per metric, units in the header. |
| PDF | Title, period and one table per group. Tables only. |

A day or metric without data has no row in the CSV and an empty cell in the tables. Metric names are the same as in the receiver database. See [Apple limits](limits.md) for what can make older days come out empty.
