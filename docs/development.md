# Development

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
