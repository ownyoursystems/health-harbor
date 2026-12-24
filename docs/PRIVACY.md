# Privacy policy for Health Harbor

Effective date: 2026-12-24

Contact: https://tanya.engineer/health-harbor/

## Summary

- Health Harbor sends your Apple Health daily totals only to a receiver program that you run on your own computer, or writes them to a file that you export yourself.
- The developer receives nothing. There is no developer server, no account and no analytics.
- Nothing is used for advertising, tracking or profiling, and nothing is shared with third parties.

## What the app reads

- Only the Apple Health types you select in the app. Four types are on by default: steps, resting heart rate, HRV and sleep. Types marked "Sensitive" are off by default.
- The app asks Apple Health for read access only. It never writes to Apple Health.
- It reads the last 7 days and turns them into daily totals on the phone. Single samples and their timestamps are not sent.
- When you export to a file, it reads the period you choose, at most one year, in the same way.
- Nothing is read until you tap "I agree" on the first-run screen and then allow access in the Apple Health sheet.

## What the app sends and where

- The daily totals of the selected types, with their dates, as sealed and signed requests to the receiver address you enter in Settings.
- The address is yours: a computer or server under your control. The app contacts no other address. The only network code is the upload and the pairing.
- The address is typed by you or read from the pairing QR code that your receiver shows.
- When you pair, the phone sends the public halves of its two device keys, the name "iPhone" and a proof that it knows the pairing code. The code itself is not sent.
- Each upload is sealed for a key of your receiver and signed with two keys of the phone. The P-256 key is created in the Secure Enclave and cannot be exported. The ML-DSA-65 key is kept there too when the phone supports it, and otherwise in the Keychain of this phone.
- The connection is always TLS 1.3. The app has no plain http mode. By default it accepts only the key your receiver showed at pairing; in the mode for a public certificate it checks the certificate the usual way. The app does not follow redirects.

## Camera

- The app uses the camera only when you tap "Scan QR code" in Settings, to read the pairing QR code of your receiver. iOS asks for your permission the first time.
- The picture is processed on the phone by the system's scanner. The app receives only the text of the QR code. No photo or video is stored, and none is sent anywhere.
- You can refuse or withdraw camera access at any time; pairing by typing the address and the code works without it.

## Export to a file

- "Export to a file" writes daily totals of the types and the period you choose to a CSV, Markdown or PDF file and opens the system share sheet. You decide where the file goes. The app itself sends it nowhere and makes no network call for it.
- Sensitive types are left out of an export until you switch each one on.
- While the share sheet is open, the file is in a temporary folder with complete iOS file protection, kept out of device backups. It is removed when the share sheet closes. If the app is closed while the share sheet is still open, the file stays in that folder until the next start of the app, which removes it.
- Once the file leaves the app, the app no longer protects it. A file saved to iCloud Drive, sent by mail or opened in another app follows the rules of that place.

## What the developer collects

Nothing. Health data, the receiver address and the device key never reach the developer. The app has no analytics, no crash reporting service, no advertising identifier and no third-party code that talks to a network.

## What is stored on the phone

| Item | Content | Notes |
|---|---|---|
| Queue file | Daily totals that were not delivered yet, at most 60 days | Protected by iOS file protection, readable after the first unlock of the phone (needed for background sending), kept out of device backups, deleted when the days are delivered |
| Export file | Daily totals of the exported period, from the tap on "Export" until the share sheet closes | Complete iOS file protection, kept out of device backups, removed when the share sheet closes or, if the app was closed first, at the next start of the app |
| App settings | Receiver address, selected types, time of the last send, the fact that you agreed | No health values and no secrets. Part of a device backup |
| Keychain | References to the device keys in the Secure Enclave; the ML-DSA-65 key itself on a phone whose enclave cannot hold one; the receiver's id, public keys and connection mode | This device only, not synced to iCloud Keychain |
| Secure Enclave | The private P-256 device key, and the ML-DSA-65 key when the phone supports it | Cannot be read or exported |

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
