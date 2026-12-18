# health-harbor

Local-first Apple Health collector.

An iPhone app reads the Apple Health types you select, turns them into daily totals on the phone, and sends them to a receiver that you run on your own computer. The receiver stores them in a SQLite file. There is no cloud service, no account, no analytics and no third-party code in between.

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
- Destination: only the receiver address you type into the app. The app contains exactly one network call.

**More types means more sensitive data.** With the default four types, a leak shows sleep, steps and heart numbers. With everything switched on it also shows cycle data, blood glucose, heart rhythm findings, blood pressure, weight, alcohol and nutrition. Daily totals are less detailed than raw samples, but they are still health data about one person. Points to keep in mind:

- Types marked "Sensitive" in the app (cycle tracking, blood glucose, AFib history, irregular rhythm notifications, alcoholic drinks) are off by default.
- Cycle tracking data can have legal consequences in some places. Select it only if your receiver, its disk and its backups are under your control.
- Selecting a type copies its values to the queue file on the phone and to the SQLite file on your computer. Switching a type off stops new reads. It does not delete rows already stored: remove them from `daily_health` yourself.
- Backups of the computer contain the SQLite file. If they go to a cloud service, so does the data.

What is stored, and where:

| Place | Content | Protection |
|---|---|---|
| Phone, Keychain | receiver token | this device only, not synced to iCloud Keychain |
| Phone, app settings | receiver address, selected types, time of last send | no health values |
| Phone, queue file | daily totals that have not been delivered yet (at most 60 days) | iOS file protection, folder excluded from device backups, deleted after delivery |
| Computer, SQLite file | all daily totals received | file mode 0600; disk encryption is up to you |

What the receiver does to limit damage:

- Binds to `127.0.0.1` unless you pass `--host`.
- Requires a bearer token of at least 24 characters, read from an environment variable and compared in constant time.
- Accepts only metric names from the catalog, values inside the range the catalog gives, and dates from the last 400 days up to tomorrow. One bad entry rejects the whole request.
- Refuses request bodies over 1 MiB.
- Logs method, path and status. It never logs bodies or the token.
- `GET /v1/status` returns counts and dates, never health values.

Known gaps:

- **No TLS in the receiver.** Over plain HTTP the token and the values are readable by anyone on the same network. Use it only inside an encrypted tunnel (for example a WireGuard-based VPN between the phone and the computer), or put an HTTPS proxy in front and keep the receiver on `127.0.0.1`.
- One shared token, no rotation, no rate limiting.
- The SQLite file is not encrypted by the receiver.
- The receiver does not know which types you selected. Any client with the token can write any catalog metric.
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
4. Run the app on your phone. Open "Choose data types" if you want more than the default four, then tap "Allow reading in Apple Health".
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
- `ios/HarborCore/`: Swift package. Target `HarborCore` has the catalog, aggregation, payload, queue and the sync run, without HealthKit. Target `HarborHealthKit` has the HealthKit queries; its tests check every catalog entry (identifier, unit, kind of statistic) against the HealthKit of the Mac that runs them.
- `ios/HealthHarbor/`: the SwiftUI app, the Keychain and the network call.
- `metrics.json`: the catalog. The source is `ios/HarborCore/Sources/HarborCore/Resources/metrics.json`; `receiver/health_harbor_receiver/metrics.json` is a copy, and tests on both sides fail when the two differ.

To add a type: add one line to the app's `metrics.json` (HealthKit identifier, unit, statistic, range), copy the file to the receiver folder, run both test suites, and restart the receiver before the app sends the new metric.

All test values in this repository are synthetic. Never commit real health data or a real token.

## License

Apache-2.0, see [LICENSE](LICENSE).
