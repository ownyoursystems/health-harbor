# Development

```
cd receiver && .venv/bin/python -m unittest discover -s tests -t .
cd ios/HarborCore && swift test
cd ios && xcodegen generate && xcodebuild -project HealthHarbor.xcodeproj -scheme HealthHarbor \
  -sdk iphonesimulator -destination 'platform=iOS Simulator,name=<a simulator you have>' \
  CODE_SIGNING_ALLOWED=NO build
```

The first two commands also run on every pull request and on pushes to `main` (`.github/workflows/tests.yml`): the receiver suite on Linux and macOS with Python 3.12 and 3.14, the Swift package on macOS 26.

Layout:

- `receiver/health_harbor_receiver/`: `validation.py` (payload rules), `storage.py` (SQLite), `identity.py` (the receiver's own keys, TLS context), `auth.py` (paired device, signature checks, opening, pairing), `server.py` (TLS and HTTP), `__main__.py` (command line).
- `ios/HarborCore/`: Swift package. Target `HarborCore` has the catalog, aggregation, payload, queue, sealing and signing, the sync run and the connection to the receiver (pinned TLS, redirects refused, tested against a loopback server), without HealthKit. Target `HarborHealthKit` has the HealthKit queries; its tests check every catalog entry (identifier, unit, kind of statistic) against the HealthKit of the Mac that runs them.
- `ios/HealthHarbor/`: the SwiftUI app, the device keys and the receiver address and pairing screens. The export screen and the PDF writer are here too; the CSV and Markdown writers are in `HarborCore/Export` and have unit tests.
- `metrics.json`: the catalog. The source is `ios/HarborCore/Sources/HarborCore/Resources/metrics.json`; `receiver/health_harbor_receiver/metrics.json` is a copy, and tests on both sides fail when the two differ.

To add a type: add one line to the app's `metrics.json` (HealthKit identifier, unit, statistic, range), copy the file to the receiver folder, run both test suites, and restart the receiver before the app sends the new metric.

All test values in this repository are synthetic. The keys in the tests and in the vector file come from fixed public byte strings and protect nothing. Never commit real health data or a real key.

## Test vectors

`receiver/tests/vectors/protocol-v2.json` is checked by both test suites; `ios/HarborCore/Tests/HarborCoreTests/Vectors/protocol-v2.json` is an identical copy. Each side contributes what only it can make, so the file is made in three steps after a change to the protocol:

```
cd receiver && .venv/bin/python -m tests.make_vectors receiver
cd ios/HarborCore && HARBOR_WRITE_VECTORS=<full path of the copy in Tests/HarborCoreTests/Vectors> swift test
cd receiver && .venv/bin/python -m tests.make_vectors answer
```

`pairing-qr-v1.json` in the same two folders holds pairing links and the QR codes the receiver draws for them, as rows of modules. The receiver tests check that the encoder still gives these codes; the Swift tests render them to images, read them back with the QR reader of the system and parse the links. After a change to the link format or the encoder:

```
cd receiver && .venv/bin/python -m tests.make_vectors qr
```

The QR encoder (`receiver/health_harbor_receiver/qr.py`) is written for this project so that the receiver keeps `cryptography` as its only dependency. It covers byte mode, error correction level M and versions 1 to 13, which is all a pairing link needs.

The Swift package needs macOS 26 to build and test, because the post-quantum parts of CryptoKit start there.
