import Foundation
import XCTest
@testable import NBProtocol

final class NBOriginPolicyTests: XCTestCase {
    private let token = "abcdefghijklmnopqrstuvwxyz123456"

    func testHTTPSAllowedAndHTTPPublicRejected() throws {
        let policy = OriginPolicy()
        XCTAssertEqual(policy.evaluate("https://erp.example.com/", source: .bundled), .allowed)
        XCTAssertEqual(policy.evaluate("http://erp.example.com", source: .lanDiscovery), .rejected)
        XCTAssertEqual(policy.evaluate("https://user:secret@erp.example.com", source: .bundled), .rejected)
        XCTAssertEqual(policy.evaluate("https://erp.example.com/path", source: .bundled), .rejected)
        XCTAssertEqual(policy.evaluate("https://erp.example.com?token=x", source: .bundled), .rejected)
        XCTAssertEqual(policy.evaluate("https://sharepoint.com/site", source: .bundled), .rejected)
    }

    func testPrivateHTTPRequiresExplicitLANConfirmation() throws {
        let policy = OriginPolicy()
        XCTAssertEqual(policy.evaluate("http://192.168.1.20:8788", source: .lanDiscovery), .requiresLANConfirmation)
        XCTAssertEqual(policy.evaluate("http://192.168.1.20:8788", source: .deepLink), .rejected)
        let confirmed = OriginPolicy(confirmedLANOrigins: ["http://192.168.1.20:8788"])
        XCTAssertEqual(confirmed.evaluate("http://192.168.1.20:8788", source: .previouslyConfirmed), .allowed)
        XCTAssertEqual(confirmed.evaluate("http://8.8.8.8", source: .previouslyConfirmed), .rejected)
    }

    func testReceiptValidatorRejectsOtherOriginsAndNonReceiptLinks() throws {
        let origin = "https://erp.example.com"
        let validator = ReceiptLinkValidator(allowedERPOrigin: origin)
        XCTAssertNotNil(validator.validate("\(origin)/receipts/\(token)"))
        XCTAssertNotNil(validator.validate("\(origin)/receipts/\(token)/view.pdf"))
        XCTAssertNil(validator.validate("https://evil.example/receipts/\(token)"))
        XCTAssertNil(validator.validate("\(origin)/admissions/\(token)"))
        XCTAssertNil(validator.validate("\(origin)/receipts/short"))
        XCTAssertNil(validator.validate("\(origin)/receipts/\(token)?redirect=https://evil.example"))
        XCTAssertNil(validator.validate("\(origin)/receipts/\(token)/admin"))
    }

    func testAdmissionValidatorAcceptsOnlySameOriginDigitalAdmissionLinks() throws {
        let origin = "https://erp.example.com"
        let validator = AdmissionLinkValidator(allowedERPOrigin: origin)
        XCTAssertNotNil(validator.validate("\(origin)/admissions/\(token)"))
        XCTAssertNotNil(validator.validate("\(origin)/receipts/\(token)/admission"))
        XCTAssertNil(validator.validate("https://evil.example/admissions/\(token)"))
        XCTAssertNil(validator.validate("\(origin)/receipts/\(token)"))
        XCTAssertNil(validator.validate("\(origin)/admissions/short"))
        XCTAssertNil(validator.validate("\(origin)/admissions/\(token)/admin"))
        XCTAssertNil(validator.validate("\(origin)/admissions/\(token)?redirect=https://evil.example"))
    }

    func testInvoiceValidatorAcceptsOnlySignedSameOriginInvoiceLinks() throws {
        let origin = "https://erp.example.com"
        let link = "\(origin)/invoices/\(token)"
        XCTAssertNotNil(InvoiceLinkValidator(allowedERPOrigin: origin).validate(link))
        XCTAssertNil(InvoiceLinkValidator(allowedERPOrigin: origin).validate("https://evil.example/invoices/\(token)"))
        XCTAssertNil(InvoiceLinkValidator(allowedERPOrigin: origin).validate("\(origin)/invoices/short"))
        XCTAssertNil(InvoiceLinkValidator(allowedERPOrigin: origin).validate("\(origin)/receipts/\(token)"))
        XCTAssertNil(InvoiceLinkValidator(allowedERPOrigin: origin).validate("\(link)?download=true"))
        XCTAssertNil(InvoiceLinkValidator(allowedERPOrigin: origin).validate("\(origin)/invoices/\(token)/view.pdf"))
    }

    func testReceiptDeepLinkValidatesEmbeddedAbsoluteURL() throws {
        let origin = "https://erp.example.com"
        let link = "\(origin)/receipts/\(token)"
        let encoded = link.addingPercentEncoding(withAllowedCharacters: .urlQueryValueAllowed) ?? ""
        XCTAssertNotNil(ReceiptLinkValidator(allowedERPOrigin: origin)
            .validateDeepLink(URL(string: "namastebuddha://receipt?url=\(encoded)")!))
        XCTAssertNil(ReceiptLinkValidator(allowedERPOrigin: origin)
            .validateDeepLink(URL(string: "namastebuddha://receipt?url=https://evil.example/receipts/\(token)")!))
    }
}
