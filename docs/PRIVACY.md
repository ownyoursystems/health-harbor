# Privacy policy for Health Harbor

Effective date: [to be filled in by the owner]

Contact: [to be filled in by the owner]

## Summary

- Health Harbor sends your Apple Health daily totals only to a receiver program that you run on your own computer.
- The developer receives nothing. There is no developer server, no account and no analytics.
- Nothing is used for advertising, tracking or profiling, and nothing is shared with third parties.

## What the app reads

- Only the Apple Health types you select in the app. Four types are on by default: steps, resting heart rate, HRV and sleep. Types marked "Sensitive" are off by default.
- The app asks Apple Health for read access only. It never writes to Apple Health.
- It reads the last 7 days and turns them into daily totals on the phone. Single samples and their timestamps are not sent.
- Nothing is read until you tap "I agree" on the first-run screen and then allow access in the Apple Health sheet.

## What the app sends and where

- The daily totals of the selected types, with their dates, as signed requests to the receiver address you enter in Settings.
- The address is yours: a computer or server under your control. The app contacts no other address. The only network code is the upload and the one-time pairing.
- When you pair, the phone sends the public half of its device key, the name "iPhone" and a proof that it knows the pairing code. The code itself is not sent.
- Each upload is signed with a key created in the Secure Enclave of the phone. The key cannot be exported.
- If the address starts with https, the connection is encrypted with TLS. If it starts with http, the connection is not encrypted. The app accepts http only for local and private addresses, shows a warning, and it should then only be used inside a VPN or another encrypted tunnel. The app does not follow redirects.

## What the developer collects

Nothing. Health data, the receiver address and the device key never reach the developer. The app has no analytics, no crash reporting service, no advertising identifier and no third-party code that talks to a network.

## What is stored on the phone

| Item | Content | Notes |
|---|---|---|
| Queue file | Daily totals that were not delivered yet, at most 60 days | Protected by iOS file protection, readable after the first unlock of the phone (needed for background sending), kept out of device backups, deleted when the days are delivered |
| App settings | Receiver address, receiver id, selected types, time of the last send, the fact that you agreed | No health values and no secrets. Part of a device backup |
| Keychain | A reference to the device key | This device only, not synced to iCloud Keychain |
| Secure Enclave | The private device key | Cannot be read or exported |

## What is stored on your computer

The receiver you run keeps the daily totals in a SQLite file and the public device key in a second file. These files are under your control. Protect them and their backups as you would any health record.

## How to delete your data

- On the phone: Settings, "Forget pairing and delete key". This removes the device key, the receiver link and the days waiting on the phone. Do it before you delete the app.
- Delete the app. This removes the queue file and the app settings.
- Switch a data type off in "Choose data types" to stop reading it. Its values are also removed from the days waiting on the phone.
- Withdraw access in the iOS Settings app, under Health, Data Access and Devices.
- On your computer: delete the rows or the database file of the receiver. The developer cannot do this for you because the developer has no copy.

## Demo mode

"Try with sample data" uses built-in sample values. It does not read Apple Health, does not use the receiver address and does not use the network. Its data stays in memory and is dropped when you leave the demo.

## Medical disclaimer

Health Harbor is not a medical device. It gives no medical advice, diagnosis or treatment.

## Children

The app is not directed at children.

## Changes

If this policy changes, the new text is published at the same address with a new effective date.
