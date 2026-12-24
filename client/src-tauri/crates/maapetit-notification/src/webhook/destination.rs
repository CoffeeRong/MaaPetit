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
    use maapetit_config::webhook_safety::{check_webhook_addresses, WebhookAddressError};
    check_webhook_addresses(addresses, private_access).map_err(|err| match err {
        WebhookAddressError::Invalid => invalid_destination(),
        WebhookAddressError::PrivateDenied => (
            DeliveryCode::PrivateWebhookDenied,
            "此 Webhook 需要本机内网授权".into(),
        ),
    })
}

fn direct_connection(host: &str, addresses: &[SocketAddr]) -> reqwest::ClientBuilder {
    // Keep the URL for Host and TLS. Neither the connector nor a system proxy
    // may perform a second lookup after the address check.
    reqwest::Client::builder()
        .no_proxy()
        .resolve_to_addrs(host, addresses)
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
