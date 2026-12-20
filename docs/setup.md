# Setup

You need a computer that runs the receiver, an iPhone, and an encrypted link between them.

## Receiver (Python 3.12 or newer, one dependency)

The receiver uses the standard library for everything except one thing: Python cannot verify ECDSA signatures on its own. For that it uses [`cryptography`](https://cryptography.io), pinned to one exact version in `receiver/requirements.txt`. Nothing else is installed.

1. In the `receiver` folder, create an environment and install the pinned dependency:

   ```
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

2. Start it:

   ```
   .venv/bin/python -m health_harbor_receiver serve --db ~/health-harbor/health.db
   ```

   This listens on `127.0.0.1:8787`. To accept connections from the phone, either put an HTTPS proxy from your VPN in front of that port, or bind to the VPN address of the computer:

   ```
   .venv/bin/python -m health_harbor_receiver serve --db ~/health-harbor/health.db --host <vpn address of this computer>
   ```

   Do not bind to `0.0.0.0` on a network you do not control.

   **The receiver speaks plain HTTP and does not encrypt.** Requests are signed, so nobody can store forged values, but over plain HTTP anyone on the path can read your health values. Send only through an encrypted link: an HTTPS proxy in front of the receiver, or a VPN between the phone and the computer. Do not use plain `http` over shared or public Wi-Fi.

3. Pair the phone. With the receiver running, in a second terminal:

   ```
   .venv/bin/python -m health_harbor_receiver pair --db ~/health-harbor/health.db
   ```

   It prints a code such as `XXXX-XXXX-XXXX-XXXX-XXXX`. Type it into the app (step 5 of the app setup below) within 5 minutes.

4. Check which key is paired, and compare the key id with the one the app shows in Settings:

   ```
   .venv/bin/python -m health_harbor_receiver devices --db ~/health-harbor/health.db
   ```

Other commands:

| Command | Effect |
|---|---|
| `pair --replace` | Let a new phone take the place of the paired one. The old key stays valid until the new phone completes pairing. |
| `revoke` | Remove the paired key. Uploads are refused until a phone is paired again. |

The paired key is kept in `health-harbor-auth.db` next to the health database (`--auth-db` to put it elsewhere).

**Coming from a version with a token:** the token is gone and there is no fallback. Remove `HEALTH_HARBOR_TOKEN` from your environment or service definition, delete the stored token, install the new app build and pair. Until then the receiver refuses every upload.

Read the data with any SQLite tool:

```
sqlite3 ~/health-harbor/health.db "SELECT * FROM daily_health ORDER BY date DESC, metric LIMIT 20"
```

Table: `daily_health(date, metric, source, value)`, primary key `(date, metric, source)`. The app sends `source = apple_health`.

## iOS app (Xcode, iOS 18 or newer)

1. Install [XcodeGen](https://github.com/yonaskolb/XcodeGen).
2. In `ios/`, copy `Config.example.xcconfig` to `Config.xcconfig` and set your own bundle id and team id. This file is not committed.
3. Run `xcodegen generate` in `ios/` and open `HealthHarbor.xcodeproj`.
4. Run the app on your phone. Open "Choose data types" if you want more than the default four, then tap "Allow reading in Apple Health".
5. Open Settings in the app, enter the receiver address (for example `https://my-computer.example` or `http://<vpn address>:8787`) and save it. Then type the pairing code from the receiver and tap "Pair with receiver". Both steps ask for Face ID or your passcode.
6. Tap "Send now".

The app accepts plain `http` only when the host is one of these: loopback (`127.0.0.0/8`, `::1`), a private IPv4 range (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), `100.64.0.0/10` (VPN and carrier-grade NAT addresses), IPv4 link-local (`169.254.0.0/16`), IPv6 link-local (`fe80::/10`) or unique local (`fc00::/7`), a name ending in `.local`, or a single-word host name. Any other host needs `https`; the app refuses to save such an http address and says so. The check is in the app code (`HostPolicy`). The App Transport Security setting `NSAllowsLocalNetworking` is broader on its own, so it is not the rule that applies.
