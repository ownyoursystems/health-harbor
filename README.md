# health-harbor

Local-first Apple Health collector.

An iPhone app reads the Apple Health types you select, turns them into daily totals on the phone, and sends them to a receiver that you run on your own computer. The receiver stores them in a SQLite file. There is no cloud service, no account, no analytics and no third-party service in between. Uploads are signed by a key that never leaves the phone; there is no shared password or token.

**Status: early, not audited.** It builds, the tests pass and it has run end to end on the iOS simulator with a synthetic value. An earlier version ran on one real iPhone; the device key described below has not been exercised on a real phone yet. Do not rely on it for anything important.

## Data flow

```
iPhone                                           your computer
+--------------------------------------+         +----------------------------------+
| Apple Health (HealthKit, read only)  |         | receiver (Python)                |
|        |                             |         |                                  |
|        v                             |         |  POST /v1/days  (signed request) |
| daily aggregation, last 7 days       |  HTTP   |        |                         |
|        |                             | ------> |        v                         |
|        v                             |  your   |  verify signature, then validate |
| queue file on the phone              |  own    |        |                         |
| (a day waits here until it is sent)  | network |        v                         |
+--------------------------------------+         |  SQLite: daily_health            |
                                                 +----------------------------------+
```

- The phone starts every connection. The receiver never contacts the phone.
- Each run sends the last 7 days as whole days. Sending the same day again replaces the stored values, so repeats are harmless.
- If the receiver cannot be reached, the days stay in a queue on the phone and go out with the next run.

## What is collected

Only the types you select are collected. The app starts with four types switched on (steps, resting heart rate, HRV, sleep). On the "Choose data types" screen you can switch each type on or off, a whole group at once, or all and none. The app asks Apple Health for read access to the selected types only.

The catalog has 82 types that give 91 daily metrics. It is defined once, in `metrics.json`, which both the app and the receiver read.

**Activity**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Steps (default) | `steps` | count | sum |
| Walking and running distance | `distance_walking_running_km` | km | sum |
| Cycling distance | `distance_cycling_km` | km | sum |
| Swimming distance | `distance_swimming_m` | m | sum |
| Wheelchair distance | `distance_wheelchair_km` | km | sum |
| Wheelchair pushes | `wheelchair_pushes` | count | sum |
| Flights climbed | `flights_climbed` | count | sum |
| Active energy | `active_energy_kcal` | kcal | sum |
| Resting energy | `basal_energy_kcal` | kcal | sum |
| Exercise minutes | `exercise_min` | min | sum |
| Stand minutes | `stand_min` | min | sum |
| Move minutes | `move_min` | min | sum |
| Stand hours | `stand_hours` | count | number of events |
| Swimming strokes | `swimming_strokes` | count | sum |
| Time in daylight | `daylight_min` | min | sum |
| Cardio fitness (VO2 max) | `vo2max_ml_kg_min` | mL/kg/min | latest value |
| Walking speed | `walking_speed_kmh` | km/h | average |
| Walking step length | `walking_step_length_cm` | cm | average |
| Double support time | `walking_double_support_pct` | % | average |
| Walking asymmetry | `walking_asymmetry_pct` | % | average |
| Walking steadiness | `walking_steadiness_pct` | % | latest value |
| Six-minute walk distance | `six_minute_walk_m` | m | latest value |
| Stair speed up | `stair_ascent_speed_ms` | m/s | average |
| Stair speed down | `stair_descent_speed_ms` | m/s | average |
| Running speed | `running_speed_kmh` | km/h | average |
| Running power | `running_power_w` | W | average |
| Cycling speed | `cycling_speed_kmh` | km/h | average |
| Cycling power | `cycling_power_w` | W | average |
| Cycling cadence | `cycling_cadence_rpm` | per minute | average |
| Number of falls | `falls` | count | sum |

**Heart**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Resting heart rate (default) | `resting_hr_bpm` | per minute | average |
| HRV (SDNN) (default) | `hrv_sdnn_ms` | ms | average |
| Heart rate | `heart_rate_avg_bpm`, `heart_rate_min_bpm`, `heart_rate_max_bpm` | per minute | average, lowest, highest |
| Walking heart rate average | `walking_hr_avg_bpm` | per minute | average |
| Cardio recovery | `hr_recovery_1min_bpm` | per minute | average |
| AFib history (sensitive) | `afib_burden_pct` | % | average |
| Blood pressure, systolic | `bp_systolic_mmhg` | mmHg | average |
| Blood pressure, diastolic | `bp_diastolic_mmhg` | mmHg | average |
| High heart rate notifications | `high_hr_events` | count | number of events |
| Low heart rate notifications | `low_hr_events` | count | number of events |
| Irregular rhythm notifications (sensitive) | `irregular_rhythm_events` | count | number of events |

**Respiratory**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Respiratory rate | `respiratory_rate_bpm` | per minute | average |
| Blood oxygen | `spo2_avg_pct`, `spo2_min_pct` | % | average, lowest |
| Forced vital capacity | `fvc_l` | L | latest value |
| Forced expiratory volume, 1 s | `fev1_l` | L | latest value |
| Peak expiratory flow | `peak_flow_l_min` | L/min | latest value |
| Inhaler usage | `inhaler_uses` | count | sum |
| Breathing disturbances in sleep | `breathing_disturbances` | count | average |

**Body measurements**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Weight | `body_mass_kg` | kg | latest value |
| Body mass index | `bmi` | count | latest value |
| Body fat | `body_fat_pct` | % | latest value |
| Lean body mass | `lean_body_mass_kg` | kg | latest value |
| Height | `height_cm` | cm | latest value |
| Waist circumference | `waist_cm` | cm | latest value |
| Body temperature | `body_temperature_c` | deg C | average |
| Wrist temperature in sleep | `wrist_temperature_c` | deg C | average |
| Blood glucose (sensitive) | `blood_glucose_avg_mg_dl`, `blood_glucose_min_mg_dl`, `blood_glucose_max_mg_dl` | mg/dL | average, lowest, highest |

**Sleep**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Sleep (default) | `sleep_total_min`, `sleep_core_min`, `sleep_deep_min`, `sleep_rem_min`, `sleep_awake_min` | min | time asleep and per stage, overlaps counted once |

**Mindfulness**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Mindful minutes | `mindful_min` | min | minutes, overlaps counted once |

**Hearing**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Environmental sound level | `environmental_audio_db` | dB | average |
| Headphone audio level | `headphone_audio_db` | dB | average |

**Cycle tracking**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Menstrual flow (sensitive) | `menstrual_flow_level` | 0 to 3 | highest level of the day |
| Spotting (sensitive) | `intermenstrual_bleeding_events` | count | number of events |
| Basal body temperature (sensitive) | `basal_body_temperature_c` | deg C | average |

**Nutrition**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Dietary energy | `dietary_energy_kcal` | kcal | sum |
| Protein | `protein_g` | g | sum |
| Carbohydrates | `carbs_g` | g | sum |
| Total fat | `fat_g` | g | sum |
| Saturated fat | `saturated_fat_g` | g | sum |
| Fiber | `fiber_g` | g | sum |
| Sugar | `sugar_g` | g | sum |
| Dietary cholesterol | `cholesterol_mg` | mg | sum |
| Sodium | `sodium_mg` | mg | sum |
| Potassium | `potassium_mg` | mg | sum |
| Calcium | `calcium_mg` | mg | sum |
| Iron | `iron_mg` | mg | sum |
| Magnesium | `magnesium_mg` | mg | sum |
| Vitamin C | `vitamin_c_mg` | mg | sum |
| Vitamin D | `vitamin_d_mcg` | mcg | sum |
| Water | `water_ml` | mL | sum |
| Caffeine | `caffeine_mg` | mg | sum |
| Alcoholic drinks (sensitive) | `alcoholic_drinks` | count | sum |

Notes on aggregation:

- Quantity types use HealthKit statistics queries with one bucket per day. HealthKit merges overlapping sources, so steps counted by both a phone and a watch are not added twice.
- Sleep and mindful minutes have no statistics query. The app merges overlapping samples itself: time covered by two sources is counted once.
- A night belongs to the day you wake up on. The sleep window for a day runs from 18:00 the evening before to 18:00 that day, in the phone's time zone. Every other type uses midnight to midnight.
- Percent values are stored as 0 to 100.
- Menstrual flow is stored as a level: 0 none, 1 light or unspecified, 2 medium, 3 heavy.
- A metric with no data is left out of the payload. It is never sent as zero.

### Not supported

| Apple Health data | Reason |
|---|---|
| Clinical records | Documents, not numbers. They need a separate entitlement and a stricter review. |
| ECG recordings, heartbeat series | Waveforms and beat-by-beat series, not one daily value. |
| Workouts and workout routes | Structured sessions, and routes contain location. Their energy, distance and minutes are covered by the activity types. |
| Audiograms, vision prescriptions | Structured test results, not one daily value. |
| State of Mind | Labels and associations behind a separate API. Not in this version. |
| Symptoms (about 40 types) | A severity per event, not a daily number. Not in this version. |
| Other cycle tracking entries (ovulation tests, cervical mucus, sexual activity, contraceptives, pregnancy, lactation) | Categorical and especially sensitive. Left out on purpose until there is a clear need. |
| Medications | Dose events with drug names, not a daily number. |
| Date of birth, sex, blood type and other characteristics | Identity data, not daily values. |
| Activity rings summary | Derived from active energy, exercise and stand data, which are covered. |
| Blood pressure and food correlations | Read as their separate values (systolic, diastolic, nutrients) instead. |
| Remaining quantity types (other micronutrients, UV exposure, insulin delivery and similar) | Not in the catalog yet. Each one is a single line in `metrics.json`. |

## Threat notes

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

### Device key and signed requests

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

### Optional: Tailscale identity check

If the receiver sits behind [Tailscale Serve](https://tailscale.com/kb/1312/serve), you can add a second check with `--require-tailscale-login <login>` (repeat it for more logins). It is off by default. With it, a request is refused unless the `Tailscale-User-Login` header that Serve adds names one of the given logins. The signature is still required.

- What it shows: the request came through Serve from a tailnet device that belongs to that user.
- What it does not show: which device. Serve identifies the user, not the phone. Requests from tagged devices carry no login and are refused.
- It is only as good as the bind address. Serve removes these headers from incoming requests, but anything that reaches the receiver without going through Serve can set them freely. The receiver therefore refuses this option unless it listens on `127.0.0.1`, and any other program or user on the same computer can still set the header. Treat it as a filter in front of the signature, never as a replacement.

### Post-quantum notes

- The app signs requests. It does not encrypt them.
- Confidentiality in transit comes only from the HTTPS proxy or VPN that you set up.
- Recorded traffic that used a classical key exchange could be decrypted by a future quantum computer.
- On iOS 26 or later the system TLS offers the hybrid X25519MLKEM768 key exchange by default and uses it when the server side supports it (source: Apple support article 122756). You can check a server with `nscurl --tls-diagnostics`.
- Plain WireGuard is not post-quantum by default. A pre-shared key adds that protection (source: wireguard.com, known limitations).
- The P-256 request signatures cannot be broken retroactively. A later scheme version can replace them by pairing again.
- This app is not described as post-quantum secure.

### Known gaps

- **No TLS in the receiver.** Over plain HTTP the values are readable by anyone on the same network. Use it only inside an encrypted tunnel (for example a WireGuard-based VPN between the phone and the computer), or put an HTTPS proxy in front and keep the receiver on `127.0.0.1`.
- No rate limiting. Answers from the receiver are not signed.
- **No request deadline and no connection cap.** The receiver has no total time limit per request and no limit on open connections, so a slow client can hold connections open. Anything other than loopback needs a buffering reverse proxy in front of it.
- The SQLite file is not encrypted by the receiver.
- The receiver does not know which types you selected. The paired phone can write any catalog metric.
- The signing code has tests, including a shared test vector checked by both the Swift and the Python side, but the Secure Enclave path itself can only run on a real phone.
- No independent review has been done.

## Apple limits you should know

- **No reads while the phone is locked.** The Health store is encrypted when the device locks. A run that starts while the phone is locked cannot read anything. Days already in the queue can still be sent.
- **Background delivery is best effort.** The app asks for a background refresh about once an hour. iOS decides if and when it runs, and may never run it if the app was force-quit or background refresh is off. The reliable trigger is opening the app.
- **A refused permission looks like no data.** HealthKit does not tell an app that reading was denied. The app therefore shows "No access, or no data in 7 days" for a type that returned nothing. Check Health > Sharing > Apps if you expected data.
- **The permission sheet is shown once per type.** When you select more types, the sheet lists only the new ones. An answer already given is changed in the Health app.
- **Some types need hardware.** Many types stay empty without a watch or another device that records them.
- **Limited history.** Recent iOS versions let you share only the past 30 days. The app reads 7 days, so this does not affect it.
- HealthKit needs a paid Apple developer team to run on a real device.

## Setup

### Receiver (Python 3.12 or newer, one dependency)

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

### iOS app (Xcode, iOS 18 or newer)

1. Install [XcodeGen](https://github.com/yonaskolb/XcodeGen).
2. In `ios/`, copy `Config.example.xcconfig` to `Config.xcconfig` and set your own bundle id and team id. This file is not committed.
3. Run `xcodegen generate` in `ios/` and open `HealthHarbor.xcodeproj`.
4. Run the app on your phone. Open "Choose data types" if you want more than the default four, then tap "Allow reading in Apple Health".
5. Open Settings in the app, enter the receiver address (for example `https://my-computer.example` or `http://<vpn address>:8787`) and save it. Then type the pairing code from the receiver and tap "Pair with receiver". Both steps ask for Face ID or your passcode.
6. Tap "Send now".

The app accepts plain `http` only when the host is one of these: loopback (`127.0.0.0/8`, `::1`), a private IPv4 range (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), `100.64.0.0/10` (VPN and carrier-grade NAT addresses), IPv4 link-local (`169.254.0.0/16`), IPv6 link-local (`fe80::/10`) or unique local (`fc00::/7`), a name ending in `.local`, or a single-word host name. Any other host needs `https`; the app refuses to save such an http address and says so. The check is in the app code (`HostPolicy`). The App Transport Security setting `NSAllowsLocalNetworking` is broader on its own, so it is not the rule that applies.

## API

`POST /v1/days`, signed:

```json
{
  "schema": 1,
  "source": "apple_health",
  "days": [
    {"date": "2026-03-09", "metrics": {"steps": 8124, "sleep_total_min": 431, "hrv_sdnn_ms": 41.9}}
  ]
}
```

Answers: `200 {"ok": true, "stored": 3, "days": ["2026-03-09"]}`, `400` with a reason for an invalid payload, `401` for a missing, wrong, stale or repeated signature, `403` when no key is paired. Errors are `{"error": "<text>", "code": "<short name>"}`.

A metric that is present replaces the stored value for that date and source. A metric that is absent leaves the stored value untouched.

`GET /v1/status`, signed over an empty body, returns row count, day count, first and last date, and the time of the last accepted request.

### Signature

Four headers:

| Header | Value |
|---|---|
| `X-Harbor-Key-Id` | first 32 hex characters of the SHA-256 of the public key |
| `X-Harbor-Timestamp` | Unix time in seconds |
| `X-Harbor-Nonce` | 16 random bytes, base64url without padding |
| `X-Harbor-Signature` | ECDSA P-256 with SHA-256, as `r` and `s` (64 bytes), base64url without padding |

The signed text is eight lines joined by a line feed, with no line feed at the end:

```
health-harbor-v1
POST
/v1/days
<SHA-256 of the body, hex>
<timestamp>
<nonce>
<key id>
<receiver id>
```

The public key is the uncompressed P-256 point (65 bytes). The receiver id is a random value the receiver creates once and returns at pairing.

### Pairing

`POST /v1/pair`, not signed:

```json
{"schema": 1, "public_key": "<base64url>", "name": "iPhone", "proof": "<hex>"}
```

`proof` is HMAC-SHA256 with the pairing code (upper case, no separators) as key over `health-harbor-pair-v1\ndevice\n<public_key>`. The answer is `{"ok": true, "receiver_id": ..., "key_id": ..., "confirm": ...}`, where `confirm` is the same HMAC over `health-harbor-pair-v1\nreceiver\n<receiver_id>\n<key_id>`. The phone stores the receiver id only when `confirm` is correct.

## Development

```
cd receiver && .venv/bin/python -m unittest discover -s tests -t .
cd ios/HarborCore && swift test
cd ios && xcodegen generate && xcodebuild -project HealthHarbor.xcodeproj -scheme HealthHarbor \
  -sdk iphonesimulator -destination 'platform=iOS Simulator,name=<a simulator you have>' \
  CODE_SIGNING_ALLOWED=NO build
```

Layout:

- `receiver/health_harbor_receiver/`: `validation.py` (payload rules), `storage.py` (SQLite), `auth.py` (paired key, signature check, pairing), `server.py` (HTTP), `__main__.py` (command line).
- `ios/HarborCore/`: Swift package. Target `HarborCore` has the catalog, aggregation, payload, queue, request signing and the sync run, without HealthKit. Target `HarborHealthKit` has the HealthKit queries; its tests check every catalog entry (identifier, unit, kind of statistic) against the HealthKit of the Mac that runs them.
- `ios/HealthHarbor/`: the SwiftUI app, the Secure Enclave key and the network calls.
- `metrics.json`: the catalog. The source is `ios/HarborCore/Sources/HarborCore/Resources/metrics.json`; `receiver/health_harbor_receiver/metrics.json` is a copy, and tests on both sides fail when the two differ.

To add a type: add one line to the app's `metrics.json` (HealthKit identifier, unit, statistic, range), copy the file to the receiver folder, run both test suites, and restart the receiver before the app sends the new metric.

All test values in this repository are synthetic. The key in the signing tests is a throwaway that protects nothing. Never commit real health data or a real key.

## App Store status

The app is not in the App Store yet. Version 0.1 is in TestFlight testing and was submitted for App Review on 2026-12-20. The store name will be "Health Harbor Sync".

The app has a built-in demo mode ("Try with sample data") that needs no Apple Health access and no receiver.

Privacy policy: [docs/PRIVACY.md](docs/PRIVACY.md), also at <https://tanya.engineer/health-harbor/privacy/>. Support page: <https://tanya.engineer/health-harbor/>.

## License

Apache-2.0, see [LICENSE](LICENSE).
