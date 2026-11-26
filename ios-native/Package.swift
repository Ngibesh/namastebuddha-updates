// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "NamasteBuddhaNativeProtocols",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [.library(name: "NBProtocol", targets: ["NBProtocol"])],
    targets: [
        .target(name: "NBProtocol", path: "Shared"),
        .testTarget(name: "NBProtocolTests", dependencies: ["NBProtocol"], path: "Tests/NBProtocolTests")
    ]
)
