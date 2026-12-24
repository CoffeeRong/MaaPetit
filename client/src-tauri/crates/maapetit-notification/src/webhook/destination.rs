//! All Webhooks use the checked addresses, including locally approved ones.
use super::{DeliveryCode, Failure};
use std::net::{IpAddr, SocketAddr};

pub(super) async fn connection(
    url: &reqwest::Url,
    private_access: bool,
) -> Result<reqwest::ClientBuilder, Failure> {
    // URL parsing has normalized numeric hosts. Parse IP literals directly
    // to avoid unnecessary blocking DNS threads while still pinning the checked addresses.
    let host = url.host_str().ok_or_else(invalid_destination)?;
    let name = host.trim_matches(['[', ']']);
    let addresses = if let Ok(ip) = name.parse::<IpAddr>() {
        vec![SocketAddr::new(ip, 0)]
    } else {
        tokio::net::lookup_host((name, 0))
            .await
            .map_err(|_| invalid_destination())?
            .collect::<Vec<_>>()
    };
    check_addresses(&addresses, private_access)?;
    Ok(direct_connection(host, &addresses))
}

fn invalid_destination() -> Failure {
    (
        DeliveryCode::InvalidUrl,
        "Webhook 地址无法解析或不在允许范围内".into(),
    )
}

fn check_addresses(addresses: &[SocketAddr], private_access: bool) -> Result<(), Failure> {
    if addresses.is_empty() {
        return Err(invalid_destination());
    }
    let mut needs_consent = false;
    for address in addresses {
        let ip = address.ip().to_canonical();
        if public_ip(ip) {
            continue;
        }
        let local = match ip {
            IpAddr::V4(v4) => v4.is_loopback() || v4.is_private(),
            // The EC2 metadata endpoint is itself a ULA.
            IpAddr::V6(v6) => {
                v6.is_loopback()
                    || (v6.is_unique_local()
                        && v6.segments() != [0xfd00, 0xec2, 0, 0, 0, 0, 0, 0x254])
            }
        };
        if !local {
            return Err(invalid_destination());
        }
        needs_consent = true;
    }
    if needs_consent && !private_access {
        return Err((
            DeliveryCode::PrivateWebhookDenied,
            "此 Webhook 需要本机内网授权".into(),
        ));
    }
    Ok(())
}

pub(super) fn direct_connection(host: &str, addresses: &[SocketAddr]) -> reqwest::ClientBuilder {
    // Keep the URL for Host and TLS. Neither the connector nor a system proxy
    // may perform a second lookup after the address check.
    reqwest::Client::builder()
        .no_proxy()
        .resolve_to_addrs(host, addresses)
}

// Conservative subset of global unicast. Exclude special-purpose networks
// (IANA IPv4/IPv6 registries), transition prefixes and Azure's platform VIP.
fn public_ip(ip: IpAddr) -> bool {
    match ip {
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
    use crate::{submission::delivery_client, NotificationOperation};

    #[test]
    fn reject_empty_or_mixed_dns_answers() {
        let public = [
            "1.1.1.1:0".parse().unwrap(),
            "[2606:4700:4700::1111]:0".parse().unwrap(),
        ];
        assert!(check_addresses(&public, false).is_ok());
        assert!(check_addresses(&[], true).is_err());
        let local = "127.0.0.1:0".parse().unwrap();
        let blocked = "169.254.169.254:0".parse().unwrap();
        for answers in [[local, blocked], [blocked, local]] {
            assert!(matches!(
                check_addresses(&answers, false),
                Err((DeliveryCode::InvalidUrl, _))
            ));
        }
        for address in [
            "0.0.0.0",
            "100.64.0.1",
            "168.63.129.16",
            "192.0.2.1",
            "198.18.0.1",
            "224.0.0.1",
            "255.255.255.255",
            "::",
            "::ffff:127.0.0.1",
            "64:ff9b::1",
            "2001:db8::1",
            "2002::1",
            "3fff::1",
            "fd00::1",
            "fe80::1",
            "ff02::1",
        ] {
            let private = SocketAddr::new(address.parse().unwrap(), 0);
            assert!(
                check_addresses(&[public[0], private], false).is_err(),
                "{address}"
            );
        }
    }

    #[tokio::test]
    async fn private_and_metadata_urls_are_rejected_at_client_construction() {
        for host in [
            "10.1.2.3",
            "172.16.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "[fd00:ec2::254]",
            "[fd00::1]",
        ] {
            let url = reqwest::Url::parse(&format!("https://{host}/")).unwrap();
            assert!(connection(&url, false).await.is_err());
            assert_eq!(
                connection(&url, true).await.is_ok(),
                !matches!(host, "169.254.169.254" | "[fd00:ec2::254]")
            );
        }
    }

    #[tokio::test]
    async fn pinned_connection_keeps_host_and_never_follows_redirects() {
        use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
        use tokio::net::TcpListener;

        // Inject the fixture only at the connector boundary. A fresh DNS
        // lookup cannot reach this listener via the reserved .invalid name.
        let host = "webhook.invalid";
        let origin = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = origin.local_addr().unwrap();
        let sink = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let client = delivery_client(
            direct_connection(host, &[SocketAddr::new(addr.ip(), 0)]),
            NotificationOperation::CustomWebhook,
        )
        .unwrap();
        for status in [204, 307, 308] {
            let reply = async {
                let (mut socket, _) = origin.accept().await.unwrap();
                let mut lines = BufReader::new(&mut socket).lines();
                let mut authority = None;
                while let Some(line) = lines.next_line().await.unwrap() {
                    if line.is_empty() {
                        break;
                    }
                    if let Some(value) = line.to_ascii_lowercase().strip_prefix("host: ") {
                        authority = Some(value.to_owned());
                    }
                }
                assert_eq!(authority.unwrap(), format!("{host}:{}", addr.port()));
                let response = format!(
                    "HTTP/1.1 {status} Fixture\r\nLocation: http://{}/next\r\nConnection: close\r\nContent-Length: 0\r\n\r\n",
                    sink.local_addr().unwrap()
                );
                socket.write_all(response.as_bytes()).await.unwrap();
            };
            let post = async {
                let response = client
                    .post(format!("http://{host}:{}/", addr.port()))
                    .send()
                    .await
                    .unwrap();
                assert_eq!(response.status().as_u16(), status);
            };
            tokio::select! {
                _ = sink.accept() => panic!("redirect reached a second destination"),
                _ = async { tokio::join!(post, reply); } => {}
            }
        }
    }
}
