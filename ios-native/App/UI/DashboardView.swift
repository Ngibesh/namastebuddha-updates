import Charts
import SwiftUI

private struct DashboardMetric: Identifiable {
    let key: String
    let value: String
    let symbol: String
    let color: Color
}

private struct RevenuePoint: Identifiable {
    let id = UUID()
    let label: String
    let revenue: Double
    let expenses: Double
}

struct DashboardView: View {
    @EnvironmentObject private var preferences: Preferences
    @Environment(\.colorScheme) private var colorScheme
    @ObservedObject var repository: ERPRepository
    var privacyEnabled: Bool = false

    private var language: AppLanguage { preferences.language }
    private var data: JSONValue? { repository.object(.dashboard) }
    private var fromCache: Bool { repository.sections[ERPSection.dashboard.rawValue]?.fromOfflineCache == true }
    private var metrics: [DashboardMetric] {
        [
            DashboardMetric(key: "dashboard.today_revenue", value: money("today_revenue"), symbol: "indianrupeisign.circle", color: NativeTheme.success),
            DashboardMetric(key: "dashboard.today_expenses", value: money("today_expenses"), symbol: "cart", color: NativeTheme.warning),
            DashboardMetric(key: "dashboard.month_revenue", value: money("month_revenue"), symbol: "chart.bar.fill", color: NativeTheme.navy),
            DashboardMetric(key: "dashboard.outstanding", value: money("outstanding_fees"), symbol: "hourglass", color: NativeTheme.accent),
            DashboardMetric(key: "dashboard.active_students", value: count("active_students"), symbol: "person.3.fill", color: NativeTheme.navy),
            DashboardMetric(key: "dashboard.attendance", value: count("today_attendance"), symbol: "checkmark.circle.fill", color: NativeTheme.success),
            DashboardMetric(key: "dashboard.invoices", value: count("invoices_month"), symbol: "doc.text.fill", color: NativeTheme.accent)
        ]
    }
    private var series: [RevenuePoint] {
        data?["revenue_series"]?.arrayValue?.compactMap { item in
            RevenuePoint(label: item["label"]?.stringValue ?? "", revenue: item["revenue"]?.doubleValue ?? 0,
                         expenses: item["expenses"]?.doubleValue ?? 0)
        } ?? []
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                if fromCache { OfflineBanner(visible: true) }
                if repository.loading.contains(ERPSection.dashboard.rawValue) {
                    ProgressView().frame(maxWidth: .infinity)
                }
                if privacyEnabled {
                    NativeCard {
                        VStack(spacing: 14) {
                            Image(systemName: "eye.slash.fill").font(.largeTitle).foregroundStyle(NativeTheme.accent)
                            LocalizedText("dashboard.privacy").font(.callout).multilineTextAlignment(.center)
                        }
                        .frame(maxWidth: .infinity)
                    }
                } else {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 14)], spacing: 14) {
                        ForEach(metrics) { metric in
                            NativeCard {
                                VStack(alignment: .leading, spacing: 10) {
                                    HStack {
                                        Image(systemName: metric.symbol).foregroundStyle(metric.color)
                                        Spacer()
                                    }
                                    Text(metric.value)
                                        .font(.title2.bold())
                                        .lineLimit(1)
                                        .minimumScaleFactor(0.7)
                                    LocalizedText(metric.key).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                    NativeCard {
                        VStack(alignment: .leading, spacing: 16) {
                            LocalizedText("dashboard.revenue_trend").font(.headline)
                            Chart(series) { point in
                                BarMark(x: .value("Month", point.label), y: .value("Revenue", point.revenue))
                                    .foregroundStyle(LinearGradient(colors: [NativeTheme.accent, NativeTheme.gold], startPoint: .bottom, endPoint: .top))
                                    .cornerRadius(5)
                            }
                            .frame(height: 220)
                            .chartYAxis { AxisMarks(position: .leading) { AxisValue().font(.caption2) } }
                            .chartXAxis { AxisMarks { AxisValueLabel().font(.caption2) } }
                        }
                    }
                }
                if data == nil {
                    NativeEmptyState(L10n.string("common.no_records", language: language), systemImage: "square.grid.2x2")
                }
            }
            .padding(16)
        }
        .background(NativeTheme.background(colorScheme).ignoresSafeArea())
        .navigationTitle(L10n.string("nav.dashboard", language: language))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .navigationBarTrailing) {
                Button { Task { await repository.load(.dashboard, force: true) } } label: { Image(systemName: "arrow.clockwise") }
            }
        }
        .task { await repository.load(.dashboard) }
    }

    private func money(_ key: String) -> String {
        MoneyFormatter.string(NBFinancials.decimal(data?[key]), language: language)
    }

    private func count(_ key: String) -> String {
        String(data?[key]?.intValue ?? 0)
    }
}
