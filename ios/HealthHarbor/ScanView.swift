import AVFoundation
import SwiftUI
import VisionKit

/// Reads the pairing QR code of the receiver. The camera is asked for only when this screen opens, the
/// picture is looked at on the phone only, and nothing of it is kept or sent.
struct ScanView: View {
    enum Camera { case asking, allowed, refused, missing }

    @Environment(\.dismiss) private var dismiss
    let onText: (String) -> Void
    @State private var camera = Camera.asking
    #if targetEnvironment(simulator)
    @State private var pasted = ""
    #endif

    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                switch camera {
                case .asking:
                    ProgressView()
                case .allowed:
                    QRScanner(onText: onText)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                    Text("Point the camera at the QR code that the pair command shows on the receiver computer.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                case .refused:
                    ContentUnavailableView(
                        "Camera access is off",
                        systemImage: "camera",
                        description: Text("Allow the camera for Health Harbor in the Settings app, or type the address and the code instead."))
                case .missing:
                    ContentUnavailableView(
                        "This device cannot scan",
                        systemImage: "qrcode.viewfinder",
                        description: Text("Type the address and the code instead."))
                }
                #if targetEnvironment(simulator)
                // The simulator has no camera: the text of a code can be given here to test what follows a scan.
                TextField("Text of a pairing code (simulator only)", text: $pasted, axis: .vertical)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .textFieldStyle(.roundedBorder)
                Button("Use this text") { onText(pasted) }
                    .disabled(pasted.isEmpty)
                #endif
            }
            .padding()
            .navigationTitle("Scan QR code")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
            .task { camera = await Self.askForCamera() }
        }
    }

    @MainActor private static func askForCamera() async -> Camera {
        guard DataScannerViewController.isSupported else { return .missing }
        return await AVCaptureDevice.requestAccess(for: .video) ? .allowed : .refused
    }
}

/// The system's live scanner, limited to QR codes. Reports the first code it reads, once.
private struct QRScanner: UIViewControllerRepresentable {
    let onText: (String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onText: onText) }

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let scanner = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])], qualityLevel: .balanced,
                                                recognizesMultipleItems: false, isHighlightingEnabled: true)
        scanner.delegate = context.coordinator
        try? scanner.startScanning()
        return scanner
    }

    func updateUIViewController(_ scanner: DataScannerViewController, context: Context) {}

    static func dismantleUIViewController(_ scanner: DataScannerViewController, coordinator: Coordinator) {
        scanner.stopScanning()
    }

    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        private let onText: (String) -> Void
        private var isDone = false

        init(onText: @escaping (String) -> Void) { self.onText = onText }

        func dataScanner(_ scanner: DataScannerViewController, didAdd addedItems: [RecognizedItem], allItems: [RecognizedItem]) {
            guard !isDone else { return }
            for case .barcode(let barcode) in addedItems {
                guard let text = barcode.payloadStringValue else { continue }
                isDone = true
                scanner.stopScanning()
                onText(text)
                return
            }
        }
    }
}
