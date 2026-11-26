import Foundation
import XCTest
@testable import NBProtocol

final class NBFinancialsTests: XCTestCase {
    func testAdmissionCapsDiscountAndAdvanceWithoutNegativeDue() throws {
        let figures = NBFinancials.admission(amount: 10_000, discount: 1_000, advance: 9_500)
        XCTAssertEqual(figures.final, 9_000)
        XCTAssertEqual(figures.paid, 9_000)
        XCTAssertEqual(figures.due, 0)

        let partial = NBFinancials.admission(amount: 10_000, discount: 1_000, advance: 2_500)
        XCTAssertEqual(partial.final, 9_000)
        XCTAssertEqual(partial.paid, 2_500)
        XCTAssertEqual(partial.due, 6_500)
    }

    func testInvoiceComputesFinalPaidDueAndCreditConsistently() throws {
        let figures = NBFinancials.invoice(amount: 1_000, additional: 100, discount: 50, advance: 200)
        XCTAssertEqual(figures.final, 1_050)
        XCTAssertEqual(figures.paid, 200)
        XCTAssertEqual(figures.due, 850)
        XCTAssertEqual(figures.credit, 0)

        let paid = NBFinancials.invoice(amount: 1_000, additional: 0, discount: 0, advance: 1_500)
        XCTAssertEqual(paid.paid, 1_000)
        XCTAssertEqual(paid.due, 0)

        let largerPaid = NBFinancials.invoice(amount: 1_000, additional: 100, discount: 50,
                                              advance: 200, paid: 800)
        XCTAssertEqual(largerPaid.paid, 800)
        XCTAssertEqual(largerPaid.due, 250)

        let halfUp = NBFinancials.invoice(amount: 10, additional: 0, discount: 0, advance: 0.005)
        XCTAssertEqual(halfUp.final, 10)
        XCTAssertEqual(halfUp.paid, Decimal(string: "0.01"))
        XCTAssertEqual(halfUp.due, Decimal(string: "9.99"))
    }

    func testProjectedPaymentSeparatesAppliedAmountFromCredit() throws {
        let figures = NBFinancials.projectedPayment(balance: 500, amount: 750)
        XCTAssertEqual(figures.applied, 500)
        XCTAssertEqual(figures.due, 0)
        XCTAssertEqual(figures.credit, 250)
    }

    func testNepaliAndEnglishDecimalInputs() throws {
        XCTAssertEqual(NBFinancials.decimal("Rs. 12,345.50"), Decimal(string: "12345.50")!)
        XCTAssertEqual(NBFinancials.decimal("रु 2,000"), 2_000)
    }
}
