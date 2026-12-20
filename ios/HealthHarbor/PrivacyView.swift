import SwiftUI

/// The disclosure text, shown on first run and again under Settings.
struct PrivacyContent: View {
    private static let sections: [(title: String, lines: [String])] = [
        ("What is read", [
            "Only the Apple Health types you select, as daily totals for the last 7 days. Nothing is read before you allow it in Apple Health.",
            "The app asks for read access only. It never writes to Apple Health.",
        ]),
        ("Where it goes", [
            "Only to the receiver address you enter, a program that runs on your own computer.",
            "The developer receives nothing. There is no developer server, no account and no analytics.",
            "Nothing is used for advertising, and nothing is shared with third parties.",
        ]),
        ("What stays on this phone", [
            "Days that could not be delivered wait in a queue file on this phone, at most 60 days. It can be read after the first unlock of the phone, is kept out of device backups and is deleted once the days are delivered.",
            "The receiver address and your agreement are kept in the app settings, which are part of a device backup.",
            "The signing key is created in the Secure Enclave and cannot be exported.",
        ]),
        ("How to delete it", [
            "Settings, Forget pairing and delete key: removes the device key, the receiver link and the days waiting on the phone. Do this before you delete the app.",
            "Deleting the app removes the queue file and the app settings.",
            "Switch a type off in Choose data types to stop reading it and to remove it from the waiting days. Withdraw Apple Health access in the iOS Settings app, under Health, Data Access and Devices.",
            "Values already delivered are on your computer. Delete them there.",
        ]),
        ("Not medical", [
            "Health Harbor is not a medical device. It gives no medical advice, diagnosis or treatment.",
        ]),
    ]

    var body: some View {
        ForEach(Self.sections, id: \.title) { section in
            Section(section.title) {
                ForEach(section.lines, id: \.self) { Text($0) }
            }
        }
    }
}

/// Shown before anything else on first run. No Health request and no transfer happens until the user agrees.
struct ConsentView: View {
    let agree: () async -> Void

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("Before you start, here is what Health Harbor does with your health data.")
                }
                PrivacyContent()
                if let url = SettingsStore.privacyPolicyURL {
                    Section { Link("Privacy policy", destination: url) }
                }
            }
            .navigationTitle("Your data")
            .safeAreaInset(edge: .bottom) {
                Button {
                    Task { await agree() }
                } label: {
                    Text("I agree").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .padding()
                .background(.bar)
            }
        }
    }
}

/// The same text, reachable later from Settings.
struct PrivacyView: View {
    var body: some View {
        List {
            PrivacyContent()
            if let url = SettingsStore.privacyPolicyURL {
                Section { Link("Privacy policy", destination: url) }
            }
        }
        .navigationTitle("Privacy")
        .navigationBarTitleDisplayMode(.inline)
    }
}
