<p align="center">
  <img src="docs/assets/icon.png" width="112" alt="Health Harbor icon">
</p>

# Health Harbor

Local-first Apple Health collector. Your daily totals, on your own computer.

An iPhone app reads the Apple Health types you select, turns them into daily totals on the phone, and sends them to a receiver that you run on your own computer. The receiver stores them in a SQLite file. There is no cloud service, no account, no analytics and no third-party service in between. Uploads are signed by a key that never leaves the phone.

**Documentation: <https://tanya-ok.github.io/health-harbor/>**

<p align="center">
  <img src="docs/assets/01-main.jpg" width="230" alt="Main screen">
  <img src="docs/assets/02-types.jpg" width="230" alt="Choosing data types">
  <img src="docs/assets/04-settings.jpg" width="230" alt="Pairing with a receiver">
</p>

## Status

Early and not audited. The tests pass and the app runs end to end on a real iPhone with a paired receiver. Nobody independent has reviewed the code. Do not rely on it for anything important.

The app is not in the App Store yet. Version 0.1 is in TestFlight testing and was submitted for App Review on 2026-12-20. The store name will be "Health Harbor Sync".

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

The receiver speaks plain HTTP. Put an HTTPS proxy or a VPN between the phone and the receiver. The app, the network options and every step are in [Setup](docs/setup.md).

## Documentation

| Page | What is in it |
|---|---|
| [Setup](docs/setup.md) | Receiver, pairing and the iOS app, step by step |
| [Architecture](docs/architecture.md) | Components, data locations, pairing and upload diagrams |
| [Data types](docs/data-types.md) | Every supported type, its unit and what is not supported |
| [Security](docs/security.md) | What leaves the phone, the device key, known gaps |
| [Apple limits](docs/limits.md) | What iOS and HealthKit do not allow |
| [Receiver API](docs/api.md) | Endpoints, signature format and pairing |
| [Development](docs/development.md) | Tests, layout and how to add a type |
| [Privacy policy](docs/PRIVACY.md) | What the app reads and where it goes |

Support page: <https://tanya.engineer/health-harbor/>.

Health Harbor is not a medical device. It gives no medical advice, diagnosis or treatment.

## License

Apache-2.0, see [LICENSE](LICENSE).
