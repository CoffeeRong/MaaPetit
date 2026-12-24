//! Shared Webhook URL and resolved-address safety checks.
//!
//! Used by both notification channel webhooks (`maapetit-notification`) and
//! queue Webhook actions (`maapetit-maa`) so every outbound Webhook enforces
//! identical SSRF, metadata-endpoint, and private-network boundaries.
use std::net::{IpAddr, SocketAddr};

/// Result of checking a set of resolved IP addresses for an outbound Webhook.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WebhookAddressError {
    /// Empty address set, non-routable / special-purpose range, or cloud metadata endpoint.
    Invalid,
    /// Address is a loopback / RFC1918 / ULA private target and lacks local host consent.
    PrivateDenied,
}

/// Basic syntactic validation before URL parsing.
pub fn validate_http_url_syntax(input: &str) -> Result<&str, &'static str> {
    let url = input.trim();
    if !(url.starts_with("https://") || url.starts_with("http://"))
        || url.bytes().any(|byte| byte.is_ascii_control())
    {
        return Err("地址需要以 http:// 或 https:// 开头并包含有效主机");
    }
    Ok(url)
}

/// Check every resolved socket address for an outbound Webhook target.
///
/// Mixed public + private answers are treated as requiring private approval;
/// any non-approvable special-purpose or cloud-metadata address fails closed
/// even when `private_access` is true.
pub fn check_webhook_addresses(
    addresses: &[SocketAddr],
    private_access: bool,
) -> Result<(), WebhookAddressError> {
    if addresses.is_empty() {
        return Err(WebhookAddressError::Invalid);
    }
    let mut needs_consent = false;
    for address in addresses {
        let ip = address.ip().to_canonical();
        if public_ip(ip) {
            continue;
        }
        if !is_approvable_private_ip(ip) {
            return Err(WebhookAddressError::Invalid);
        }
        needs_consent = true;
    }
    if needs_consent && !private_access {
        return Err(WebhookAddressError::PrivateDenied);
    }
    Ok(())
}

/// Private addresses that may be reached only with explicit local host consent.
/// Cloud metadata endpoints (including AWS EC2 IPv6 `fd00:ec2::254`) are never approvable.
pub fn is_approvable_private_ip(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(v4) => v4.is_loopback() || v4.is_private(),
        IpAddr::V6(v6) => {
            v6.is_loopback()
                || (v6.is_unique_local()
                    && v6.segments() != [0xfd00, 0xec2, 0, 0, 0, 0, 0, 0x254])
        }
    }
}

/// Conservative subset of global unicast. Excludes special-purpose networks
/// (IANA IPv4/IPv6 registries), transition prefixes, CGNAT, link-local, and Azure VIP.
pub fn public_ip(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(v4) => {
            !v4.is_private()
                && !v4.is_loopback()
                && !v4.is_link_local()
                && !v4.is_documentation()
                && !matches!(
                    v4.octets(),
                    [0 | 224..=255, ..]
                        | [100, 64..=127, ..]
                        | [168, 63, 129, 16]
                        | [192, 0, 0, _]
                        | [192, 88, 99, _]
                        | [198, 18 | 19, ..]
                )
        }
        IpAddr::V6(v6) => {
            let [first, second, ..] = v6.segments();
            matches!(first, 0x2000..=0x3fff)
                && !matches!(
                    (first, second),
                    (0x2001, 0..=0x1ff | 0xdb8) | (0x2002, _) | (0x3fff, 0..=0xfff)
                )
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn addr(ip: &str) -> SocketAddr {
        SocketAddr::new(ip.parse::<IpAddr>().unwrap(), 80)
    }

    #[test]
    fn public_and_private_classification_blocks_metadata_even_with_consent() {
        assert_eq!(check_webhook_addresses(&[addr("1.1.1.1")], false), Ok(()));
        assert_eq!(
            check_webhook_addresses(&[addr("127.0.0.1")], false),
            Err(WebhookAddressError::PrivateDenied)
        );
        assert_eq!(check_webhook_addresses(&[addr("127.0.0.1")], true), Ok(()));
        assert_eq!(
            check_webhook_addresses(&[addr("192.168.1.10")], false),
            Err(WebhookAddressError::PrivateDenied)
        );
        // Mixed public + private requires private consent.
        assert_eq!(
            check_webhook_addresses(&[addr("1.1.1.1"), addr("10.0.0.1")], false),
            Err(WebhookAddressError::PrivateDenied)
        );
        // Cloud metadata endpoints are always rejected, even with consent.
        for forbidden in ["169.254.169.254", "fd00:ec2::254", "168.63.129.16", "0.0.0.0"] {
            assert_eq!(
                check_webhook_addresses(&[addr(forbidden)], true),
                Err(WebhookAddressError::Invalid),
                "{forbidden}"
            );
        }
        assert_eq!(
            check_webhook_addresses(&[], true),
            Err(WebhookAddressError::Invalid)
        );
    }

    #[test]
    fn http_url_syntax_rejects_non_http_and_control_chars() {
        assert!(validate_http_url_syntax("https://example.com/hook").is_ok());
        assert!(validate_http_url_syntax("http://example.com/hook").is_ok());
        for bad in [
            "",
            "file:///etc/passwd",
            "ftp://example.com",
            "https://example.com/\r\nX-Injected: 1",
        ] {
            assert!(validate_http_url_syntax(bad).is_err(), "{bad}");
        }
    }
}
