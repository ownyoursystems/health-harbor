# Apple limits

- **No reads while the phone is locked.** The Health store is encrypted when the device locks. A run that starts while the phone is locked cannot read anything. Days already in the queue can still be sent.
- **Background delivery is best effort.** The app asks for a background refresh about once an hour. iOS decides if and when it runs, and may never run it if the app was force-quit or background refresh is off. The reliable trigger is opening the app.
- **A refused permission looks like no data.** HealthKit does not tell an app that reading was denied. The app therefore shows "No access, or no data in 7 days" for a type that returned nothing. Check Health > Sharing > Apps if you expected data.
- **The permission sheet is shown once per type.** When you select more types, the sheet lists only the new ones. An answer already given is changed in the Health app.
- **Some types need hardware.** Many types stay empty without a watch or another device that records them.
- **Limited history.** Recent iOS versions let you share only the past 30 days. A sync reads 7 days, so this does not affect it. An export of a longer period does: older days come out empty, and HealthKit does not tell the app that reading was limited.
- **Export needs an unlocked phone and time.** The file is built from Apple Health at the moment you tap Export, so the phone must stay unlocked until the share sheet opens. Many types over a full year take a while; the screen shows progress and the run can be cancelled. The longest period is one year.
- HealthKit needs a paid Apple developer team to run on a real device.
