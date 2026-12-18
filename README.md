# health-harbor

Local-first Apple Health collector.

An iPhone app reads a small set of Apple Health types, turns them into daily totals on the phone, and sends them to a receiver that you run on your own computer. The receiver stores them in a SQLite file. There is no cloud service, no account, no analytics and no third-party code in between.

**Status: early, not audited.** It builds, the tests pass and it has run end to end on the iOS simulator with a synthetic value and on one real iPhone, sending to the receiver over HTTPS inside a private VPN. Do not rely on it for anything important.

## Data flow

```
iPhone                                           your computer
+--------------------------------------+         +----------------------------------+
| Apple Health (HealthKit, read only)  |         | receiver (Python, stdlib only)   |
|        |                             |         |                                  |
|        v                             |         |  POST /v1/days  (bearer token)   |
| daily aggregation, last 7 days       |  HTTP   |        |                         |
|        |                             | ------> |        v                         |
|        v                             |  your   |  validate: metrics, dates, range |
| queue file on the phone              |  own    |        |                         |
| (a day waits here until it is sent)  | network |        v                         |
+--------------------------------------+         |  SQLite: daily_health            |
                                                 +----------------------------------+
```

- The phone starts every connection. The receiver never contacts the phone.
- Each run sends the last 7 days as whole days. Sending the same day again replaces the stored values, so repeats are harmless.
- If the receiver cannot be reached, the days stay in a queue on the phone and go out with the next run.

## What is collected

| Apple Health type | Metric name | Unit | How one day is built |
|---|---|---|---|
| Steps | `steps` | count | statistics query, sum |
| Resting heart rate | `resting_hr_bpm` | beats per minute | statistics query, average |
| Heart rate variability (SDNN) | `hrv_sdnn_ms` | milliseconds | statistics query, average |
| Sleep analysis | `sleep_total_min` | minutes | time asleep, overlaps counted once |
| Sleep stages, when recorded | `sleep_core_min`, `sleep_deep_min`, `sleep_rem_min`, `sleep_awake_min` | minutes | per stage, overlaps counted once |

Notes on aggregation:

- Statistics queries let HealthKit merge overlapping sources, so steps counted by both a phone and a watch are not added twice.
- Sleep has no statistics query. The app merges overlapping sleep samples itself: time covered by two sources is counted once.
- A night belongs to the day you wake up on. The window for a day runs from 18:00 the evening before to 18:00 that day, in the phone's time zone.
- A metric with no data is left out of the payload. It is never sent as zero.

## Threat notes

What leaves the phone:

- Daily totals for the metrics above, with their dates. Nothing else: no raw samples, no timestamps of single events, no device names, no identifiers.
- Destination: only the receiver address you type into the app. The app contains exactly one network call.

What is stored, and where:

| Place | Content | Protection |
|---|---|---|
| Phone, Keychain | receiver token | this device only, not synced to iCloud Keychain |
| Phone, app settings | receiver address, time of last send | no health data |
| Phone, queue file | daily totals that have not been delivered yet (at most 60 days) | iOS file protection, folder excluded from device backups, deleted after delivery |
| Computer, SQLite file | all daily totals received | file mode 0600; disk encryption is up to you |

What the receiver does to limit damage:

- Binds to `127.0.0.1` unless you pass `--host`.
- Requires a bearer token of at least 24 characters, read from an environment variable and compared in constant time.
- Accepts only known metric names, values in a plausible range, and dates from the last 400 days up to tomorrow. One bad entry rejects the whole request.
- Logs method, path and status. It never logs bodies or the token.
- `GET /v1/status` returns counts and dates, never health values.

Known gaps:

- **No TLS in the receiver.** Over plain HTTP the token and the values are readable by anyone on the same network. Use it only inside an encrypted tunnel (for example a WireGuard-based VPN between the phone and the computer), or put an HTTPS proxy in front and keep the receiver on `127.0.0.1`.
- One shared token, no rotation, no rate limiting.
- The SQLite file is not encrypted by the receiver.
- No independent review has been done.

## Apple limits you should know

- **No reads while the phone is locked.** The Health store is encrypted when the device locks. A run that starts while the phone is locked cannot read anything. Days already in the queue can still be sent.
- **Background delivery is best effort.** The app asks for a background refresh about once an hour. iOS decides if and when it runs, and may never run it if the app was force-quit or background refresh is off. The reliable trigger is opening the app.
- **A refused permission looks like no data.** HealthKit does not tell an app that reading was denied. The app therefore shows "No access, or no data in 7 days" for a type that returned nothing. Check Health > Sharing > Apps if you expected data.
- **The permission sheet is shown once.** After that, changes are made in the Health app.
- **Limited history.** Recent iOS versions let you share only the past 30 days. The app reads 7 days, so this does not affect it.
- HealthKit needs a paid Apple developer team to run on a real device.

## Setup

### Receiver (Python 3.12 or newer, no dependencies)

The receiver uses only the standard library (`http.server`, `sqlite3`), so there is nothing to install and nothing to audit besides this repository.

1. Create a token and keep it somewhere safe, for example a password manager:

   ```
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Put the token in the environment variable `HEALTH_HARBOR_TOKEN` (`export HEALTH_HARBOR_TOKEN=...` in bash or zsh, `set -x HEALTH_HARBOR_TOKEN ...` in fish).

3. Start it from the `receiver` folder:

   ```
   python3 -m health_harbor_receiver --db ~/health-harbor/health.db
   ```

   This listens on `127.0.0.1:8787`. To accept connections from the phone, either put an HTTPS proxy from your VPN in front of that port, or bind to the VPN address of the computer:

   ```
   python3 -m health_harbor_receiver --db ~/health-harbor/health.db --host <vpn address of this computer>
   ```

   Do not bind to `0.0.0.0` on a network you do not control.

4. Check it:

   ```
   curl -H "Authorization: Bearer $HEALTH_HARBOR_TOKEN" http://127.0.0.1:8787/v1/status
   ```

Read the data with any SQLite tool:

```
sqlite3 ~/health-harbor/health.db "SELECT * FROM daily_health ORDER BY date DESC, metric LIMIT 20"
```

Table: `daily_health(date, metric, source, value)`, primary key `(date, metric, source)`. The app sends `source = apple_health`.

### iOS app (Xcode, iOS 18 or newer)

1. Install [XcodeGen](https://github.com/yonaskolb/XcodeGen).
2. In `ios/`, copy `Config.example.xcconfig` to `Config.xcconfig` and set your own bundle id and team id. This file is not committed.
3. Run `xcodegen generate` in `ios/` and open `HealthHarbor.xcodeproj`.
4. Run the app on your phone. Tap "Allow reading in Apple Health" and choose the types to share.
5. Open Settings in the app, enter the receiver address (for example `https://my-computer.example` or `http://<vpn address>:8787`) and the token.
6. Tap "Send now".

The app allows plain `http` only for local network addresses (an App Transport Security rule). Any other address needs `https`.

## API

`POST /v1/days` with `Authorization: Bearer <token>`:

```json
{
  "schema": 1,
  "source": "apple_health",
  "days": [
    {"date": "2026-03-09", "metrics": {"steps": 8124, "sleep_total_min": 431, "hrv_sdnn_ms": 41.9}}
  ]
}
```

Answers: `200 {"ok": true, "stored": 3, "days": ["2026-03-09"]}`, `400` with a reason for an invalid payload, `401` for a missing or wrong token.

A metric that is present replaces the stored value for that date and source. A metric that is absent leaves the stored value untouched.

`GET /v1/status` with the same header returns row count, day count, first and last date, and the time of the last accepted request.

## Development

```
cd receiver && python3 -m unittest discover -s tests -t .
cd ios/HarborCore && swift test
cd ios && xcodegen generate && xcodebuild -project HealthHarbor.xcodeproj -scheme HealthHarbor \
  -sdk iphonesimulator -destination 'platform=iOS Simulator,name=<a simulator you have>' \
  CODE_SIGNING_ALLOWED=NO build
```

Layout:

- `receiver/health_harbor_receiver/`: `validation.py` (payload rules), `storage.py` (SQLite), `server.py` (HTTP), `__main__.py` (command line).
- `ios/HarborCore/`: Swift package with aggregation, payload, queue and the sync run. No HealthKit, so its tests run on macOS.
- `ios/HealthHarbor/`: the SwiftUI app, the HealthKit queries, the Keychain and the network call.

All test values in this repository are synthetic. Never commit real health data or a real token.

## License

Apache-2.0, see [LICENSE](LICENSE).
