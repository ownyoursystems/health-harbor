---
title: Health Harbor
---

<div class="hh-hero" markdown>
![Health Harbor icon](assets/icon.png)
<div markdown>
# Health Harbor

Local-first Apple Health collector. Your daily totals, on your own computer.
</div>
</div>

An iPhone app reads the Apple Health types you select, turns them into daily totals on the phone, and sends them to a receiver that you run on your own computer. The receiver stores them in a SQLite file.

There is no cloud service, no account, no analytics and no third-party service in between. Uploads are signed by a key that never leaves the phone. There is no shared password or token.

[Set up the receiver and the app](setup.md){ .md-button .md-button--primary }
[Source on GitHub](https://github.com/ownyoursystems/health-harbor){ .md-button }

!!! warning "Early and not audited"
    The tests pass and the app runs end to end on a real iPhone with a paired receiver. Nobody independent has reviewed the code. Do not rely on it for anything important.

<div class="hh-shots" markdown>
![Main screen](assets/01-main.jpg)
![Choosing data types](assets/02-types.jpg)
![Demo mode with sample data](assets/03-demo.jpg)
![Pairing with a receiver](assets/04-settings.jpg)
![Privacy screen](assets/05-privacy.jpg)
![Consent screen](assets/06-consent.jpg)
</div>

## How it works

```mermaid
flowchart LR
  subgraph phone [iPhone]
    A[Apple Health, read only] --> B[Daily totals, last 7 days]
    B --> C[Queue file]
  end
  subgraph computer [Your computer]
    D[Receiver: verify signature, validate] --> E[(SQLite file)]
  end
  C -- signed request over your own network --> D
```

- The phone starts every connection. The receiver never contacts the phone.
- Each run sends the last 7 days as whole days. Sending the same day again replaces the stored values, so repeats are harmless.
- If the receiver cannot be reached, the days stay in a queue on the phone and go out with the next run.

## What you get

<div class="grid cards" markdown>

- **You choose the data**

    82 Apple Health types in a list. Four are on by default, sensitive ones are off. See [Data types](data-types.md).

- **A receiver you run yourself**

    A small Python program with one dependency. It writes one SQLite table that any tool can read. See [Setup](setup.md).

- **Signed uploads, no token**

    Each request is signed with a key made inside the Secure Enclave of the phone. See [Security](security.md).

- **Demo mode**

    "Try with sample data" shows a full run without Apple Health access, a receiver or a network.

</div>

## Where to go next

| Page | What is in it |
|---|---|
| [Setup](setup.md) | Receiver, pairing and the iOS app, step by step |
| [Architecture](architecture.md) | Components, data locations, pairing and upload diagrams |
| [Data types](data-types.md) | Every supported type, its unit and what is not supported |
| [Security](security.md) | What leaves the phone, the device key, known gaps |
| [Apple limits](limits.md) | What iOS and HealthKit do not allow |
| [Receiver API](api.md) | Endpoints, signature format and pairing |
| [Development](development.md) | Tests, layout and how to add a type |
| [Privacy policy](PRIVACY.md) | What the app reads and where it goes |

## App Store

The app is not in the App Store yet. Version 0.1 is in TestFlight testing and was submitted for App Review on 2026-12-20. The store name will be "Health Harbor Sync".

Health Harbor is not a medical device. It gives no medical advice, diagnosis or treatment.

Licensed under Apache-2.0.
