import Testing
@testable import HarborCore

@Suite struct HostPolicyTests {
    @Test(arguments: [
        "localhost", "127.0.0.1", "127.255.0.9", "10.0.0.5", "172.16.0.1", "172.31.255.255", "192.168.1.20",
        "100.64.0.1", "100.127.255.254", "169.254.10.10", "::1", "[::1]", "fe80::1", "fe80::1%en0", "febf::1",
        "fc00::1", "fd12:3456::1", "my-mac.local", "My-Mac.LOCAL", "my-mac.local.", "my-mac", "MY-MAC", "my-mac.",
        "::ffff:192.168.1.5",
    ])
    func accepted(host: String) {
        #expect(HostPolicy.allowsPlainHTTP(host: host), "\(host)")
    }

    @Test(arguments: [
        "", ".", "8.8.8.8", "93.184.216.34", "100.63.255.255", "100.128.0.1", "172.15.0.1", "172.32.0.1", "11.0.0.1",
        "192.169.0.1", "169.255.0.1", "2001:4860:4860::8888", "fec0::1", "fe00::1", "::", "::2", "::ffff:8.8.8.8",
        "example.com", "my-mac.example", "localhost.example.com", "mac.local.evil.com", "1.2.3", "999.1.1.1", "1",
        "0x7f", "a..local", "10.0.0.1.5",
    ])
    func refused(host: String) {
        #expect(!HostPolicy.allowsPlainHTTP(host: host), "\(host)")
    }
}
