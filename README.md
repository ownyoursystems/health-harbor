<p align="center">
  <img src="docs/assets/icon.png" width="112" alt="Health Harbor icon">
</p>

# Health Harbor

Local-first Apple Health collector. Your daily totals, on your own computer.

An iPhone app reads the Apple Health types you select, turns them into daily totals on the phone, and sends them to a receiver that you run on your own computer. The receiver stores them encrypted in a SQLite file. The app can also export the totals to a CSV, Markdown or PDF file, with no receiver at all. There is no cloud service, no account, no analytics and no third-party service in between. Uploads are signed by a key that never leaves the phone.

**Documentation: <https://ownyoursystems.github.io/health-harbor/>**

<p align="center">
  <img src="docs/assets/01-main.jpg" width="230" alt="Main screen">
  <img src="docs/assets/02-types.jpg" width="230" alt="Choosing data types">
  <img src="docs/assets/04-settings.jpg" width="230" alt="Pairing with a receiver">
</p>

## Status

Early and not audited. The tests pass. Version 2 of the protocol (TLS in the receiver, sealed uploads, two signatures) has run on one real iPhone against a receiver on a home network: pairing by QR code and by typed code, sending, and export to a file. Not yet run on a real iPhone: sends in the background, and the refusal of a receiver with a different key. Nobody independent has reviewed the code. Do not rely on it for anything important.

Version 0.1 passed App Review on 2026-12-21. It is in the App Store as "Health Harbor Sync": [apps.apple.com/app/id6849843018](https://apps.apple.com/app/id6849843018). Version 2.0, described here, is not in the App Store yet. Version 0.1 does not work with the version 2 receiver.

## Quick start

Receiver, Python 3.12 or newer:

```
cd receiver
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m health_harbor_receiver serve --db ~/health-harbor/health.db
```

Pair the phone, in a second terminal:

```
.venv/bin/python -m health_harbor_receiver pair --db ~/health-harbor/health.db
```

It prints a one-time code and a QR code. In the app open Settings and tap "Scan QR code", or type `https://<this computer>:8787` and the code by hand. The receiver speaks TLS 1.3 with its own key, which the phone remembers at pairing. No proxy, VPN or certificate authority is needed; the options for those are in [Setup](docs/setup.md). The app needs iOS 26.

## Documentation

| Page | What is in it |
|---|---|
| [Setup](docs/setup.md) | Receiver, pairing and the iOS app, step by step |
| [Architecture](docs/architecture.md) | Components, data locations, pairing and upload diagrams |
| [Data types](docs/data-types.md) | Every supported type, its unit and what is not supported |
| [Security](docs/security.md) | What leaves the phone, the device key, known gaps |
| [Security policy](SECURITY.md) | How to report a vulnerability |
| [Apple limits](docs/limits.md) | What iOS and HealthKit do not allow |
| [Receiver API](docs/api.md) | Endpoints, sealed and signed requests, signed answers, pairing |
| [Development](docs/development.md) | Tests, layout and how to add a type |
| [Privacy policy](docs/PRIVACY.md) | What the app reads and where it goes |

Support page: <https://tanya.engineer/health-harbor/>.

Health Harbor is not a medical device. It gives no medical advice, diagnosis or treatment.

## License

Apache-2.0, see [LICENSE](LICENSE).
