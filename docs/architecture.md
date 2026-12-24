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
    SE["Secure Enclave<br/>P-256 and ML-DSA-65 keys"]
    SIGN["Seal for the receiver,<br/>sign twice"]
    HK --> AGG --> Q --> SIGN
    SE -. signs .-> SIGN
  end

  subgraph link ["Your own network"]
    TUN["TLS 1.3 to the pinned<br/>key of the receiver"]
  end

  subgraph computer ["Your computer"]
    direction TB
    SRV["Receiver<br/>TLS and HTTP server"]
    AUTH["Two signature checks, open<br/>paired public keys, used nonces"]
    VAL["Payload validation<br/>metrics catalog"]
    DB[("SQLite<br/>daily_health")]
    SRV --> AUTH --> VAL --> DB
  end

  SIGN -- "POST /v2/days" --> TUN --> SRV

  classDef store fill:#0f766e,stroke:#0f766e,color:#ffffff
  classDef key fill:#1e3a5f,stroke:#1e3a5f,color:#ffffff
  class Q,DB store
  class SE key
```

| Part | Where the code is | What it holds |
|---|---|---|
| App | `ios/HealthHarbor/` | Screens, the device keys, the receiver address and the calls to it |
| Core package | `ios/HarborCore/` | Catalog, aggregation, payload, queue, signing, the sync run, the HTTP call with redirects refused |
| Receiver | `receiver/health_harbor_receiver/` | TLS and HTTP server, its own keys, signature checks, opening, validation, SQLite storage |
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
  R-->>You: the same as a QR code, with the address and the TLS key hash
  You->>A: scan the QR code, or type receiver address and code
  A->>You: Face ID or passcode
  A->>SE: create P-256 and ML-DSA-65 keys
  SE-->>A: public keys
  A->>R: TLS 1.3, note the key the receiver shows
  A->>R: POST /v2/pair with both public keys, that TLS key hash and proof (HMAC from the code)
  R->>R: check proof, check the TLS key hash is its own, keep the phone as pending
  R-->>A: receiver id, sealing key, answer keys, confirm (HMAC from the code)
  A->>A: check confirm, store the receiver's keys and the TLS key hash
  A->>R: POST /v2/pair/finish, sealed and signed with both keys
  R->>R: both signatures valid: the phone is now the paired device
  R-->>A: signed answer
```

- A key swapped in transit, on either side, fails the proof or the confirm check.
- Something that answers in the receiver's place shows another TLS key, and the receiver refuses the pairing.
- The phone is paired only after the last step, so a request that was only copied pairs nothing.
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
  A->>A: seal the days for the receiver (HPKE)
  A->>SE: sign method, path, hash of the sealed content, time, nonce, key ids, receiver id
  SE-->>A: ECDSA signature and ML-DSA signature
  A->>R: TLS 1.3 to the pinned key, POST /v2/days
  R->>R: device paired? both signatures valid? time within 5 minutes? nonce new?
  alt all checks pass
    R->>R: open, validate payload against the catalog
    R->>DB: replace values for these days
    R-->>A: 200, days stored, signed twice
    A->>A: both answer signatures valid: remove these days from the queue
  else the content is refused
    R-->>A: 400, signed twice
    A->>A: send the days one by one, drop the refused ones
  else another check fails, or the answer is not signed
    R-->>A: 401, 409 or nothing usable
    A->>A: keep the days in the queue
  end
```

Sending the same day again replaces the stored values, so a repeated upload is harmless.

## Trust boundaries

```mermaid
flowchart LR
  subgraph b1 ["Trusted: your phone"]
    APP["App and device keys"]
  end
  subgraph b2 ["Not trusted: the network"]
    NET["Anyone on the path"]
  end
  subgraph b3 ["Trusted: your computer"]
    REC["Receiver and SQLite file"]
  end
  APP -- "TLS to a pinned key, sealed, signed twice" --> NET --> REC

  classDef warn fill:#7c2d12,stroke:#7c2d12,color:#ffffff
  class NET warn
```

| What the protocol gives | What it does not give |
|---|---|
| Nobody else can store values in your receiver | It does not hide sizes, times and the address |
| A recorded upload cannot be read, sent again or changed | Recorded uploads can be opened later by someone who gets the receiver's secret |
| The phone sends only to the receiver it paired with, and believes only its signed answers | The receiver's keys do not change without pairing again |
| A copied phone backup cannot sign | It does not protect the SQLite file from someone with your user account |

The full list, with the known gaps, is in [Security](security.md). Envelope and payload formats are in [Receiver API](api.md).
