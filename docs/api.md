# Receiver API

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

## Signature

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

## Pairing

`POST /v1/pair`, not signed:

```json
{"schema": 1, "public_key": "<base64url>", "name": "iPhone", "proof": "<hex>"}
```

`proof` is HMAC-SHA256 with the pairing code (upper case, no separators) as key over `health-harbor-pair-v1\ndevice\n<public_key>`. The answer is `{"ok": true, "receiver_id": ..., "key_id": ..., "confirm": ...}`, where `confirm` is the same HMAC over `health-harbor-pair-v1\nreceiver\n<receiver_id>\n<key_id>`. The phone stores the receiver id only when `confirm` is correct.
