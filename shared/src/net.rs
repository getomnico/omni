use axum::{
    extract::Request,
    http::StatusCode,
    middleware::Next,
    response::{IntoResponse, Response},
};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

/// On every request that Omni sends to an address a person entered. Omni's own services refuse
/// requests with it, so such an address can't be used to reach them.
pub const OUTBOUND_HEADER: &str = "omni-outbound";

/// Refuses requests that Omni sent to an address a person entered.
pub async fn refuse_outbound(request: Request, next: Next) -> Response {
    if request.headers().contains_key(OUTBOUND_HEADER) {
        return StatusCode::FORBIDDEN.into_response();
    }
    next.run(request).await
}

/// Whether the operator set `ALLOW_PRIVATE_ADDRESSES` to `false`, because Omni's admins mustn't
/// reach the server's private network.
pub fn private_addresses_refused() -> bool {
    std::env::var("ALLOW_PRIVATE_ADDRESSES").is_ok_and(|value| is_off(&value))
}

fn is_off(value: &str) -> bool {
    ["false", "0", "no", "off"].contains(&value.trim().to_ascii_lowercase().as_str())
}

/// Azure's host service, which every Azure virtual machine can reach.
const AZURE_HOST_SERVICE: Ipv4Addr = Ipv4Addr::new(168, 63, 129, 16);

/// Whether an address is on the public internet. Loopback, private, link-local (which includes
/// cloud metadata services) and reserved ranges aren't.
pub fn is_public_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(ip) => is_public_ipv4(ip),
        IpAddr::V6(ip) => {
            let segments = ip.segments();
            if let Some(mapped) = ip.to_ipv4_mapped() {
                return is_public_ipv4(mapped);
            }
            // NAT64 addresses carry an IPv4 address in the last 32 bits.
            if segments[..6] == [0x64, 0xff9b, 0, 0, 0, 0] {
                let [.., a, b, c, d] = ip.octets();
                return is_public_ipv4(Ipv4Addr::new(a, b, c, d));
            }
            // The internet only uses 2000::/3. Inside it, leave out protocol assignments
            // (2001::/23, which has Teredo), documentation ranges and 6to4.
            (segments[0] & 0xe000) == 0x2000
                && !(segments[0] == 0x2001 && (segments[1] < 0x0200 || segments[1] == 0x0db8))
                && !(segments[0] == 0x3fff && segments[1] < 0x1000)
                && segments[0] != 0x2002
        }
    }
}

/// Cloud metadata services that sit inside a private range: AWS, Google Cloud and Alibaba Cloud.
const METADATA_V6: [Ipv6Addr; 2] = [
    Ipv6Addr::new(0xfd00, 0xec2, 0, 0, 0, 0, 0, 0x254),
    Ipv6Addr::new(0xfd20, 0xce, 0, 0, 0, 0, 0, 0x254),
];
const METADATA_V4: Ipv4Addr = Ipv4Addr::new(100, 100, 100, 200);

/// Whether an address can belong to another machine on a private network. Loopback, link-local
/// and cloud metadata addresses can't.
pub fn is_private_network_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(ip) => is_private_network_ipv4(ip),
        IpAddr::V6(ip) => {
            if let Some(mapped) = ip.to_ipv4_mapped() {
                return is_private_network_ipv4(mapped);
            }
            (ip.segments()[0] & 0xfe00) == 0xfc00 && !METADATA_V6.contains(&ip)
        }
    }
}

fn is_private_network_ipv4(ip: Ipv4Addr) -> bool {
    let octets = ip.octets();
    (ip.is_private() || (octets[0] == 100 && (64..=127).contains(&octets[1]))) && ip != METADATA_V4
}

fn is_public_ipv4(ip: Ipv4Addr) -> bool {
    let octets = ip.octets();
    !(ip.is_private()
        || ip.is_loopback()
        || ip.is_link_local()
        || ip.is_documentation()
        || ip == AZURE_HOST_SERVICE
        || octets[0] == 0
        || octets[0] >= 224
        || (octets[0] == 100 && (64..=127).contains(&octets[1]))
        || (octets[0] == 192 && octets[1] == 0 && octets[2] == 0)
        || (octets[0] == 192 && octets[1] == 88 && octets[2] == 99)
        || (octets[0] == 198 && (18..=19).contains(&octets[1])))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_internal_and_reserved_addresses() {
        for ip in [
            "0.0.0.0",
            "10.0.0.1",
            "100.64.0.1",
            "127.0.0.1",
            "168.63.129.16",
            "169.254.169.254",
            "172.16.0.1",
            "192.0.0.8",
            "192.88.99.1",
            "192.168.1.1",
            "198.18.0.1",
            "203.0.113.10",
            "224.0.0.1",
            "255.255.255.255",
            "::",
            "::1",
            "fc00::1",
            "fe80::1",
            "ff02::1",
            "2001:db8::1",
            "2002:c000:0201::1",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "64:ff9b::a00:1",
            "64:ff9b:1::a00:1",
            "::7f00:1",
            "fec0::1",
            "2001::1",
            "3fff::1",
        ] {
            assert!(!is_public_ip(ip.parse().unwrap()), "{ip} is not public");
        }
    }

    #[test]
    fn private_networks_leave_out_loopback_and_metadata() {
        for ip in [
            "10.0.0.1",
            "172.17.0.1",
            "192.168.1.5",
            "100.64.0.1",
            "fd12:3456::1",
            "::ffff:10.0.0.1",
        ] {
            assert!(is_private_network_ip(ip.parse().unwrap()), "{ip}");
        }
        for ip in [
            "127.0.0.1",
            "0.0.0.0",
            "169.254.169.254",
            "168.63.129.16",
            "100.100.100.200",
            "224.0.0.1",
            "8.8.8.8",
            "::1",
            "fe80::1",
            "fd00:ec2::254",
            "fd20:ce::254",
            "::ffff:127.0.0.1",
        ] {
            assert!(!is_private_network_ip(ip.parse().unwrap()), "{ip}");
        }
    }

    #[test]
    fn operator_values_that_refuse_private_addresses() {
        assert!(
            ["false", " False ", "0", "no", "off"]
                .into_iter()
                .all(is_off)
        );
        assert!(!["", "true", "1"].into_iter().any(is_off));
    }

    #[test]
    fn accepts_public_addresses() {
        for ip in [
            "8.8.8.8",
            "172.32.0.1",
            "2001:4860:4860::8888",
            "64:ff9b::808:808",
        ] {
            assert!(is_public_ip(ip.parse().unwrap()), "{ip} is public");
        }
    }
}
