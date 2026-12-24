# Receiver API

Version 2. The receiver speaks TLS 1.3 itself, with its own key, and nothing else: there is no plain HTTP mode for phones. Every request except the first pairing step is sealed for the receiver and signed by two keys of the phone, and the answers that matter are signed by two keys of the receiver.

Paths: `POST /v2/pair`, `POST /v2/pair/finish`, `POST /v2/days`, `POST /v2/status`. Everything under `/v1/` answers `426` with the code `upgrade_required`.

## Upload

`POST /v2/days`. The content, before sealing:

```json
{
  "schema": 1,
  "source": "apple_health",
  "days": [
    {"date": "2026-03-09", "metrics": {"steps": 8124, "sleep_total_min": 431, "hrv_sdnn_ms": 41.9}}
  ]
}
```

The answer content: `{"ok": true, "stored": 3, "days": ["2026-03-09"]}` with `200`, or `{"error": ..., "code": ...}` with `400` for a payload that failed a check. Both are signed (see "Signed answers"). A metric that is present replaces the stored value for that date and source. A metric that is absent leaves the stored value untouched.

`POST /v2/status`, sealed and signed over an empty content, returns row count, day count, first and last date, and the time of the last accepted request. It replaces `GET /v1/status`.

Every error is JSON: `{"error": "<text>", "code": "<short name>"}`.

A caller that has not passed both signature checks always gets the same `401` with the code `unauthorized`, whatever the reason: no key paired, a body that is not an envelope, unknown key id, one wrong signature or two. The reason is written to the receiver log. Only a request signed by the paired keys gets a specific answer: `401` `stale` when its time is more than 5 minutes from the receiver clock, `401` `replay` when it was already received, `409` `receiver_key_changed` when it was sealed for a key the receiver no longer has, `400` `bad_request` when the sealed content cannot be opened. These four are not signed, and neither is any other answer except `200` on the sealed paths and `400` for refused content.

Answers that any path can give:

| Status | `code` | Meaning |
|---|---|---|
| `400` | `invalid_payload` | `POST /v2/days` only. The payload failed a check; the text says which. Nothing from the request is stored. This answer is signed. |
| `400` | `metric_not_allowed` | `POST /v2/days` only. The payload has a catalog metric that this receiver is set up not to accept. Nothing from the request is stored. This answer is signed. |
| `400` | `invalid_request` | `Content-Length` is not one plain number, or the pairing request is not the expected JSON. |
| `400`, `501`, `505` | `bad_request` | The request line or headers could not be read, or the method is not `GET` or `POST`. Also a correctly signed request whose content cannot be opened, or a pairing field that is not base64url. |
| `404` | `not_found` | No such path. |
| `408` | `timeout` | The request did not arrive in full in time. The connection is closed. |
| `411` | `length_required` | `Content-Length` is missing. |
| `413` | `too_large` | `Content-Length` is larger than about 1.4 MiB (the sealed form of 1 MiB of content), or 8 KiB for `/v2/pair`. Decided before the body is read. |
| `426` | `upgrade_required` | Any path under `/v1/`, and any plain HTTP request to the TLS port. The text says to update the app and pair again. |
| `429` | `rate_limited` | Too many requests, or too many refused signatures or pairing attempts, from this address. `Retry-After` gives the seconds to wait. The request was not processed and does not count against the limit. |
| `431` | `too_large`, `bad_request` | Headers and body together are larger than one request may be, or there are more than 100 header lines. |
| `503` | `busy` | Too many open connections: sent at once, with `Retry-After: 1`, before the request is read, and a client that is still sending may see a reset connection instead. Also when a database file stayed locked by another process for more than 10 seconds. |

To the app each of these is a failed send, like any answer outside `2xx`, with two exceptions. A signed `400` for one day means the receiver will never take that day: the app sends the days of that batch one by one and removes the refused ones from its queue. A `200` counts only when its two signatures verify; without them the days stay in the queue.

The app does not show the receiver's text. It shows its own fixed text for each code it knows and a general one for any other. It reads at most 64 KiB of an answer.

`500` with the code `storage_error` means a stored record failed its integrity check. The receiver log names the day.

## Request envelope

The body of `/v2/days`, `/v2/status` and `/v2/pair/finish` is one JSON object. Binary fields are base64url without padding.

| Field | Value |
|---|---|
| `v` | `2` |
| `key_id` | first 32 hex characters of the SHA-256 of the phone's P-256 public key followed by its ML-DSA-65 public key |
| `ts` | Unix time in seconds, a JSON integer |
| `nonce` | 16 random bytes |
| `hpke_key_id` | first 32 hex characters of the SHA-256 of the receiver's sealing key |
| `enc` | HPKE encapsulated key, 1120 bytes |
| `ct` | HPKE ciphertext of the content, with its 16-byte tag |
| `sig_p256` | ECDSA P-256 with SHA-256, as `r` and `s` (64 bytes) |
| `sig_mldsa` | ML-DSA-65 (FIPS 204) with the context `health-harbor-v2`, 3309 bytes |

Sealing is HPKE (RFC 9180) in base mode, single shot: KEM X-Wing (ML-KEM-768 with X25519), HKDF-SHA256, AES-256-GCM. The `info` is five lines joined by a line feed: `health-harbor-v2`, receiver id, key id, sealing key id, path. Content sealed for one path, phone or receiver does not open for another.

Both signatures cover the same text, nine lines joined by a line feed, with no line feed at the end:

```
health-harbor-v2
POST
/v2/days
<SHA-256 of enc followed by ct, hex>
<ts>
<nonce>
<key id>
<receiver id>
<sealing key id>
```

The receiver accepts a request only when both signatures verify. The P-256 public key is the uncompressed point (65 bytes); the ML-DSA-65 public key is 1952 bytes. The receiver id is a random value the receiver creates once and returns at pairing.

## Signed answers

`200` on the three sealed paths, and `400` for a payload that failed a check, have this body:

```json
{"answer": "<the answer content, JSON as text>", "sig_p256": "<base64url>", "sig_mldsa": "<base64url>"}
```

The signed text is seven lines joined by a line feed: `health-harbor-answer-v2`, the status, receiver id, key id, the nonce of the request, the SHA-256 of the request's `enc` followed by `ct` (hex), the SHA-256 of `answer` (hex). The ML-DSA-65 context is `health-harbor-answer-v2`. The phone removes days from its queue only after both signatures verify against the keys it stored at pairing. The answer is signed, not sealed: inside TLS it is readable by a proxy that terminates TLS, and it holds counts and dates, never health values.

## Pairing

Two steps. The pairing code is never sent.

### Pairing link

The `pair` command also draws a QR code. Its text saves typing and changes nothing in the two steps below:

```
health-harbor://pair?v=1&u=<address>&c=<code>&t=<pinned|ca>&k=<TLS key hash>
```

| Part | Value |
|---|---|
| `v` | `1`. Another value is refused with a hint to update the app. |
| `u` | The receiver address: `https`, a host of letters, digits, dots and hyphens or an IP literal, an optional port and an optional plain path. No user name, query, fragment or percent escape. |
| `c` | The one-time code: 20 characters, upper case, no separators. |
| `t` | `pinned` or `ca`, as `transport` below. |
| `k` | With `pinned`: the SHA-256 of the receiver's public TLS key point, 64 lower case hex digits. With `ca`: empty. |

Each part appears exactly once, in any order; nothing else is allowed, and the whole text is at most 512 bytes of printable ASCII. The app refuses anything else as a whole. With `pinned`, the app opens the connection for step one only if the receiver shows the key `k`; a different key closes the connection before the request is sent. The QR code is byte mode, error correction level M.

### The two requests

Step one, `POST /v2/pair`, not signed:

```json
{"schema": 2, "public_key": "<base64url>", "mldsa_public_key": "<base64url>", "name": "iPhone",
 "nonce": "<base64url, 16 bytes>", "transport": "pinned", "tls_key_hash": "<hex>", "proof": "<hex>"}
```

- `transport` is `pinned` when the phone reaches the receiver directly, or `ca` when it comes through a proxy with a certificate of a public authority. With `pinned`, `tls_key_hash` is the SHA-256 of the 65-byte public key point in the certificate the phone saw; with `ca` it is empty.
- Two keys are derived from the code (upper case, no separators) with HKDF-SHA256, no salt, 32 bytes: one with the info `health-harbor-pair-v2 device`, one with `health-harbor-pair-v2 receiver`.
- `proof` is HMAC-SHA256 with the device key over a hash of: the version, `device`, both public keys, the name, the nonce, the transport and the TLS key hash. Each field enters the hash with its length in front, so no two different requests give the same input.
- The answer: `{"ok": true, "receiver_id", "key_id", "tls_key_hash", "hpke_public_key", "hpke_key_id", "sign_public_key", "sign_mldsa_public_key", "confirm"}`. `confirm` is HMAC-SHA256 with the receiver key over a hash of the same kind that covers the proof and every field of the answer. The phone keeps the receiver's keys only when `confirm` is correct, and in `pinned` mode only when `tls_key_hash` is the key it saw on the connection.

Step one pairs nobody. It stores the phone as pending, the code stays open, and a phone that was paired before keeps working. The same phone may repeat it.

Step two, `POST /v2/pair/finish`: a sealed, signed request with an empty content, made with the keys from step one. It proves that the phone holds both private keys and received the receiver's keys. Only now does the phone become the paired device, any earlier device is removed and the code is spent. The answer is signed.

| Status | `code` | Meaning |
|---|---|---|
| `403` | `pairing_refused` | The request does not prove the open code. The same answer whether no code is open, the code expired or the proof is wrong. |
| `403` | `wrong_tls_key` | `pinned`, and the key the phone saw is not the receiver's: something between them answered in its place. Nothing is stored. |
| `409` | `already_paired` | A correct proof while another device is paired and `--replace` was not used. |
| `409` | `pairing_claimed` | A correct proof from a second phone while the first is pending on this code. |

## Test vectors

`receiver/tests/vectors/protocol-v2.json` and its copy in `ios/HarborCore/Tests/HarborCoreTests/Vectors/` hold one pairing, one sealed and signed request made by the app code, and one answer signed by the receiver code, all from fixed public byte strings. The receiver tests open the app's request and the app tests verify the receiver's answer. [Development](development.md) says how to make the file again.

## Reading stored values: the export command

Other programs read the stored values through this command, not through the SQLite file, where metric names and values are encrypted.

```
python3 -m health_harbor_receiver export --db <path> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--key-file <path>]
```

- `--from` and `--to` are both included in the range and both optional.
- Standard output holds CSV and nothing else: the header `date,metric,source,value`, then one line per stored value, sorted by date, then metric, then source. Lines end with a line feed. Values are numbers with a dot as decimal mark, always a fractional part and never an exponent (`8124.0`, `41.9`).
- An empty result is the header line alone.
- On any failure standard output stays empty. Messages go to standard error.
- Nothing is read from standard input. On macOS the keychain may show a system dialog if it is locked.
- The command opens the database read-only. It works the same on an encrypted database and on a plain one from an older version.

| Exit code | Meaning |
|---|---|
| `0` | Success, with data or with the header alone. |
| `1` | Another failure, for example the file stayed locked. |
| `2` | Wrong options, for example a date that is not `YYYY-MM-DD`. |
| `3` | There is no database at the path, or the file is not a Health Harbor database. |
| `4` | The key is missing, or it is not the key of this database. |
| `5` | The place that holds the key could not be used: the keychain is locked or declined, the key file is readable by others or sits in the database folder, or no key source is set up on this system. |
| `6` | A stored record failed its integrity check: it was changed, damaged or moved to another day. |

`encrypt` and `serve` use the same codes.
