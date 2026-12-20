# Architecture

Health Harbor has two parts: an iPhone app and a receiver on your own computer. Nothing else takes part. The diagrams on this page show where data lives, how a phone is paired and what happens on every upload.

## Components

```mermaid
flowchart LR
  subgraph phone ["iPhone"]
    direction TB
    HK["Apple Health<br/>HealthKit, read only"]
    AGG["Daily aggregation<br/>last 7 days"]
    Q["Queue file<br/>days waiting to be sent"]
    SE["Secure Enclave<br/>P-256 private key"]
    SIGN["Request signing"]
    HK --> AGG --> Q --> SIGN
    SE -. signs .-> SIGN
  end

  subgraph link ["Your own network"]
    TUN["HTTPS proxy or VPN"]
  end

  subgraph computer ["Your computer"]
    direction TB
    SRV["Receiver<br/>HTTP server"]
    AUTH["Signature check<br/>paired public key, used nonces"]
    VAL["Payload validation<br/>metrics catalog"]
    DB[("SQLite<br/>daily_health")]
    SRV --> AUTH --> VAL --> DB
  end

  SIGN -- "POST /v1/days" --> TUN --> SRV

  classDef store fill:#0f766e,stroke:#0f766e,color:#ffffff
  classDef key fill:#1e3a5f,stroke:#1e3a5f,color:#ffffff
  class Q,DB store
  class SE key
```

| Part | Where the code is | What it holds |
|---|---|---|
| App | `ios/HealthHarbor/` | Screens, the Secure Enclave key, the network calls |
| Core package | `ios/HarborCore/` | Catalog, aggregation, payload, queue, signing, the sync run |
| Receiver | `receiver/health_harbor_receiver/` | HTTP server, signature check, validation, SQLite storage |
| Catalog | `metrics.json` on both sides | The list of supported types, their units and ranges |

## Where data lives

```mermaid
flowchart TB
  subgraph phone ["On the iPhone"]
    P1["Apple Health store<br/>owned by iOS"]
    P2["Queue file<br/>at most 60 days, not in backups"]
    P3["Private key<br/>inside the Secure Enclave"]
    P4["Settings<br/>receiver address, selected types"]
  end
  subgraph computer ["On your computer"]
    C1[("health.db<br/>date, metric, source, value")]
    C2[("health-harbor-auth.db<br/>public key, receiver id, used nonces")]
  end
  subgraph nowhere ["Nowhere else"]
    N1["No developer server"]
    N2["No account"]
    N3["No analytics"]
  end
  P1 --> P2
  P2 -- "daily totals only" --> C1
  P3 -- "public half, at pairing" --> C2

  classDef none fill:transparent,stroke-dasharray: 4 4
  class N1,N2,N3 none
```

Only daily totals leave the phone. Raw samples, timestamps of single events and device names stay in Apple Health.

## Pairing

Pairing happens once. The code is typed by hand and is never sent over the network. Each side proves that it knows the code.

```mermaid
sequenceDiagram
  autonumber
  actor You
  participant R as Receiver
  participant A as App
  participant SE as Secure Enclave

  You->>R: run the pair command
  R-->>You: one-time code, valid 5 minutes
  You->>A: type receiver address and code
  A->>You: Face ID or passcode
  A->>SE: create P-256 key
  SE-->>A: public key
  A->>R: POST /v1/pair with public key and proof (HMAC with the code)
  R->>R: check proof, store public key
  R-->>A: receiver id, key id, confirm (HMAC with the code)
  A->>A: check confirm, store receiver id
```

- A key swapped in transit fails the proof check at the receiver.
- An answer from a fake receiver fails the confirm check on the phone.
- The code is discarded after one use, after 5 wrong attempts or after 5 minutes.

## One upload

```mermaid
sequenceDiagram
  autonumber
  participant HK as Apple Health
  participant A as App
  participant SE as Secure Enclave
  participant R as Receiver
  participant DB as SQLite

  A->>HK: read selected types, last 7 days
  HK-->>A: samples
  A->>A: build daily totals, write to queue
  A->>SE: sign method, path, body hash, time, nonce, key id, receiver id
  SE-->>A: ECDSA signature
  A->>R: POST /v1/days with four signature headers
  R->>R: key paired? time within 5 minutes? nonce new? signature valid?
  alt all checks pass
    R->>R: validate payload against the catalog
    R->>DB: replace values for these days
    R-->>A: 200, days stored
    A->>A: remove these days from the queue
  else a check fails
    R-->>A: 401 or 403
    A->>A: keep the days in the queue
  end
```

Sending the same day again replaces the stored values, so a repeated upload is harmless.

## Trust boundaries

```mermaid
flowchart LR
  subgraph b1 ["Trusted: your phone"]
    APP["App and Secure Enclave key"]
  end
  subgraph b2 ["Not trusted: the network"]
    NET["Anyone on the path"]
  end
  subgraph b3 ["Trusted: your computer"]
    REC["Receiver and SQLite file"]
  end
  APP -- "signed, not encrypted by the app" --> NET --> REC

  classDef warn fill:#7c2d12,stroke:#7c2d12,color:#ffffff
  class NET warn
```

| What the signature gives | What it does not give |
|---|---|
| Nobody else can store values in your receiver | It does not hide the values: use HTTPS or a VPN |
| A recorded upload cannot be sent again or changed | The receiver does not prove itself after pairing |
| A copied phone backup cannot sign | It does not protect the SQLite file from someone with your user account |

The full list, with the known gaps, is in [Security](security.md). Header and payload formats are in [Receiver API](api.md).
