import AVFoundation
import PDFKit
import SwiftUI
import UIKit

struct ScannerView: View {
    @EnvironmentObject private var preferences: Preferences
    @EnvironmentObject private var model: AppModel
    @ObservedObject var repository: ERPRepository
    @State private var permission: AVAuthorizationStatus = .notDetermined
    @State private var receipt: IdentifiedURL?
    @State private var admission: IdentifiedURL?
    @State private var scanned = false
    @State private var message = ""

    private var language: AppLanguage { preferences.language }

    var body: some View {
        VStack(spacing: 18) {
            Text(L10n.string("scanner.instruction", language: language))
                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
            ZStack {
                if permission == .authorized {
                    QRScannerRepresentable(didScan: handle)
                        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
                } else {
                    NativeEmptyState(L10n.string("scanner.permission", language: language), systemImage: "camera")
                }
                RoundedRectangle(cornerRadius: 24, style: .continuous)
                    .stroke(NativeTheme.accent, lineWidth: 3)
                    .padding(24)
            }
            .frame(maxWidth: .infinity, maxHeight: 420)
            if message.isEmpty {
                Button(scanned ? L10n.string("common.retry", language: language) : L10n.string("scanner.enable_camera", language: language)) {
                    resetScanner()
                    requestPermission()
                }
            } else {
                Label(message, systemImage: "xmark.circle.fill").foregroundStyle(NativeTheme.accent)
                Button(L10n.string("common.retry", language: language)) { resetScanner() }
            }
            Spacer()
        }
        .padding()
        .navigationTitle(L10n.string("scanner.title", language: language))
        .onAppear { requestPermission() }
        .onDisappear { resetScanner() }
        .sheet(item: $receipt, onDismiss: resetScanner) { item in ReceiptDetailView(url: item.url, repository: repository) }
        .sheet(item: $admission, onDismiss: resetScanner) { item in AdmissionLinkView(url: item.url) }
    }

    private func resetScanner() {
        scanned = false
        message = ""
    }

    private func requestPermission() {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: permission = .authorized
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { granted in
                Task { @MainActor in permission = granted ? .authorized : .denied }
            }
        default: permission = AVCaptureDevice.authorizationStatus(for: .video)
        }
    }

    private func handle(_ value: String) {
        guard !scanned, let origin = model.sessions?.session?.origin else { return }
        let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
        if let url = AdmissionLinkValidator(allowedERPOrigin: origin, confirmedLANOrigins: confirmed).validate(value) {
            scanned = true
            admission = IdentifiedURL(url: url)
            return
        }
        guard let url = ReceiptLinkValidator(allowedERPOrigin: origin, confirmedLANOrigins: confirmed).validate(value) else {
            scanned = true
            message = L10n.string("scanner.invalid", language: language)
            return
        }
        scanned = true
        receipt = IdentifiedURL(url: url)
    }
}

private struct QRScannerRepresentable: UIViewRepresentable {
    let didScan: (String) -> Void

    func makeUIView(context: Context) -> ScannerPreview {
        let view = ScannerPreview()
        view.coordinator.didScan = didScan
        view.start()
        return view
    }

    func updateUIView(_ uiView: ScannerPreview, context: Context) {
        uiView.coordinator.didScan = didScan
    }

    static func dismantleUIView(_ uiView: ScannerPreview, coordinator: Coordinator) {
        uiView.stop()
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    final class Coordinator: NSObject, AVCaptureMetadataOutputObjectsDelegate {
        var didScan: ((String) -> Void)?
        func metadataOutput(_ output: AVCaptureMetadataOutput, producedOutputMetadata metadata: [AVMetadataObject], from connection: AVCaptureConnection) {
            guard let object = metadata.first as? AVMetadataMachineReadableCodeObject,
                  object.type == .qr, let value = object.stringValue else { return }
            didScan?(value)
        }
    }

    final class ScannerPreview: UIView {
        let coordinator = Coordinator()
        private let session = AVCaptureSession()
        private let sessionQueue = DispatchQueue(label: "com.namastebuddha.ios.camera")

        override init(frame: CGRect) {
            super.init(frame: frame)
            backgroundColor = .black
        }
        required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

        func start() {
            sessionQueue.async {
                guard self.session.inputs.isEmpty else {
                    self.session.startRunning()
                    return
                }
                do {
                    guard let device = AVCaptureDevice.default(for: .video),
                          let input = try AVCaptureDeviceInput(device: device), self.session.canAddInput(input) else { return }
                    self.session.addInput(input)
                    let output = AVCaptureMetadataOutput()
                    guard self.session.canAddOutput(output) else { return }
                    self.session.addOutput(output)
                    output.setMetadataObjectsDelegate(self.coordinator, queue: .main)
                    output.metadataObjectTypes = [.qr]
                    self.session.startRunning()
                } catch { return }
            }
        }

        func stop() { sessionQueue.async { self.session.stopRunning() } }

        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        override func layoutSubviews() {
            super.layoutSubviews()
            (layer as? AVCaptureVideoPreviewLayer)?.session = session
            (layer as? AVCaptureVideoPreviewLayer)?.videoGravity = .resizeAspectFill
        }
    }
}

struct AdmissionLinkView: View {
    @EnvironmentObject private var preferences: Preferences
    let url: URL

    private var language: AppLanguage { preferences.language }

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "doc.text.viewfinder")
                .font(.system(size: 44))
                .foregroundStyle(NativeTheme.accent)
            Text(L10n.string("scanner.instruction", language: language))
                .font(.callout)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            Button {
                UIApplication.shared.open(url)
            } label: {
                Label(L10n.string("scanner.open_safari", language: language), systemImage: "safari")
            }
            .buttonStyle(.borderedProminent)
            ShareLink(item: url) {
                Label(L10n.string("scanner.share", language: language), systemImage: "square.and.arrow.up")
            }
            .buttonStyle(.bordered)
        }
        .padding()
        .navigationTitle(L10n.string("nav.students", language: language))
        .navigationBarTitleDisplayMode(.inline)
    }
}

struct ReceiptDetailView: View {
    @EnvironmentObject private var preferences: Preferences
    let url: URL
    @ObservedObject var repository: ERPRepository
    @State private var data: Data?
    @State private var loading = true
    @State private var message = ""

    private var language: AppLanguage { preferences.language }

    var body: some View {
        VStack(spacing: 12) {
            if loading {
                ProgressView(L10n.string("common.loading", language: language))
            } else if let data, let document = PDFDocument(data: data) {
                PDFKitView(document: document)
            } else {
                NativeEmptyState(L10n.string("error.offline", language: language), systemImage: "doc.text")
            }
            FormMessage(message: message)
            HStack {
                ShareLink(item: url) {
                    Label(L10n.string("scanner.share", language: language), systemImage: "square.and.arrow.up")
                }
                Button {
                    UIApplication.shared.open(url)
                } label: {
                    Label(L10n.string("scanner.open_safari", language: language), systemImage: "safari")
                }
            }
            .buttonStyle(.bordered)
        }
        .padding()
        .navigationTitle(L10n.string("payments.receipt", language: language))
        .navigationBarTitleDisplayMode(.inline)
        .task {
            data = await repository.receiptPDF(url: url)
            loading = false
            if data == nil { message = L10n.string("error.offline", language: language) }
        }
    }
}

struct InvoiceDocument: Identifiable {
    let id = UUID()
    let url: URL
}

struct InvoicePDFView: View {
    @EnvironmentObject private var preferences: Preferences
    let document: InvoiceDocument
    @ObservedObject var repository: ERPRepository
    @State private var data: Data?
    @State private var loading = true
    @State private var message = ""

    private var language: AppLanguage { preferences.language }

    var body: some View {
        VStack(spacing: 12) {
            if loading {
                ProgressView(L10n.string("common.loading", language: language))
            } else if let data, let pdf = PDFDocument(data: data) {
                PDFKitView(document: pdf)
            } else {
                NativeEmptyState(L10n.string("error.offline", language: language), systemImage: "doc.richtext")
            }
            FormMessage(message: message)
            ShareLink(item: document.url) {
                Label(L10n.string("scanner.share", language: language), systemImage: "square.and.arrow.up")
            }
            .buttonStyle(.bordered)
        }
        .padding()
        .navigationTitle(L10n.string("billing.title", language: language))
        .navigationBarTitleDisplayMode(.inline)
        .task {
            data = await repository.invoicePDF(url: document.url)
            loading = false
            if data == nil { message = L10n.string("error.offline", language: language) }
        }
    }
}

private struct PDFKitView: UIViewRepresentable {
    let document: PDFDocument

    func makeUIView(context: Context) -> PDFView {
        let view = PDFView()
        view.autoScales = true
        view.displayMode = .singlePageContinuous
        view.displayDirection = .vertical
        return view
    }

    func updateUIView(_ uiView: PDFView, context: Context) { uiView.document = document }
}
