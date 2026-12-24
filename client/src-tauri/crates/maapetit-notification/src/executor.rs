//! The batch owns deadlines, task cancellation and ordered receipts. Each
//! transport receives only its own fields and the shared submission permit.
use super::submission::{before_deadline, Deadline, DeliveryProgress, Failure, Progress};
use super::{
    bark::Bark,
    qq::{send_qq_bot, Qq, QQ_SERVICE},
    serverchan_max::{send_server_chan_max, ServerChanMax},
    telegram::Telegram,
    webhook::{send_webhook, Webhook},
    weixin, ChannelDeliveryResult, DeliveryCode, NotificationConfig, QQ_SEND_DEADLINE_SECS,
};
use maapetit_config::NotificationGuard;
use std::{future::Future, sync::Arc, time::Duration};

impl From<NotificationConfig> for Webhook {
    fn from(c: NotificationConfig) -> Self {
        Self {
            id: c.id,
            url: c.url.unwrap_or_default(),
            headers: c.headers.unwrap_or_default(),
            body: c.body.unwrap_or_default(),
        }
    }
}

impl From<NotificationConfig> for Qq {
    fn from(c: NotificationConfig) -> Self {
        Self {
            app_id: c.app_id.unwrap_or_default(),
            app_secret: c.app_secret.unwrap_or_default(),
            user_openid: c.user_openid.unwrap_or_default(),
            markdown: (c.format.as_deref() == Some("markdown"))
                .then(|| c.qq_markdown.unwrap_or_default()),
        }
    }
}

impl From<NotificationConfig> for ServerChanMax {
    fn from(c: NotificationConfig) -> Self {
        Self {
            send_key: c.send_key.unwrap_or_default(),
        }
    }
}

enum Target {
    Webhook(Webhook),
    Qq(Qq),
    Desktop(super::desktop::Permit),
    ServerChanMax(ServerChanMax),
    Telegram(Telegram),
    Bark(Bark),
    Weixin(String, Option<weixin::Permit>),
}

impl Target {
    fn prepare(config: NotificationConfig) -> Result<Self, Failure> {
        if [
            config.url.as_deref(),
            config.headers.as_deref(),
            config.body.as_deref(),
            config.app_secret.as_deref(),
            config.send_key.as_deref(),
            Some(config.bot_token.as_str()),
            Some(config.chat_id.as_str()),
            Some(config.message_thread_id.as_str()),
            Some(config.device_key.as_str()),
            Some(config.group.as_str()),
            Some(config.level.as_str()),
        ]
        .into_iter()
        .flatten()
        .any(maapetit_config::has_sealed_prefix)
        {
            return Err((
                DeliveryCode::InvalidConfig,
                "通知渠道包含尚未解密的锁定密文，无法在当前账户发送".into(),
            ));
        }
        match config.kind.as_str() {
            "customWebhook" => Ok(Self::Webhook(config.into())),
            "qqBot" => Ok(Self::Qq(config.into())),
            "systemNotification" => config
                .desktop
                .map(Self::Desktop)
                .ok_or((DeliveryCode::InvalidConfig, "Missing desktop permit".into())),
            "telegram" => config.telegram().map(Self::Telegram),
            "bark" => config.bark().map(Self::Bark),
            "serverChanMax" => Ok(Self::ServerChanMax(config.into())),
            "clawbotLive" => Ok(Self::Weixin(config.id, config.weixin)),
            _ => Err((DeliveryCode::InvalidConfig, "不支持的通知渠道类型".into())),
        }
    }

    async fn send(
        self,
        message: &Message,
        deadline: Deadline,
        progress: &Progress,
    ) -> Result<(), Failure> {
        let Message {
            title,
            content,
            manual,
        } = message;
        match self {
            Self::Webhook(hook) => send_webhook(&hook, title, content, deadline, progress).await,
            Self::Qq(qq) => {
                let end =
                    deadline.min(Deadline::now() + Duration::from_secs(QQ_SEND_DEADLINE_SECS));
                send_qq_bot(&qq, title, content, end, progress, *manual, QQ_SERVICE).await
            }
            Self::Desktop(permit) => {
                super::desktop::send(permit, title, content, *manual, deadline, progress).await
            }
            Self::Telegram(bot) => bot.send(title, content, deadline, progress).await,
            Self::Bark(bark) => bark.send(title, content, deadline, progress).await,
            Self::ServerChanMax(scm) => {
                send_server_chan_max(&scm, title, content, deadline, progress).await
            }
            Self::Weixin(id, permit) => {
                weixin::deliver(&id, permit, title, content, *manual, deadline, progress).await
            }
        }
    }
}

struct Message {
    title: String,
    content: String,
    manual: bool,
}

const MAX_CONCURRENT_CHANNELS: usize = 8;

pub(super) async fn deliver_batch(
    configs: impl IntoIterator<Item = (NotificationConfig, Option<NotificationGuard>)>,
    title: String,
    content: String,
    manual: bool,
    deadline: Deadline,
) -> Vec<ChannelDeliveryResult> {
    let payload_too_large = title.len() > super::MAX_NOTIFICATION_TITLE_BYTES
        || content.len() > super::MAX_NOTIFICATION_CONTENT_BYTES;
    let message = Arc::new(Message {
        title,
        content,
        manual,
    });
    let jobs = configs
        .into_iter()
        .enumerate()
        .map(|(index, (config, guard))| {
            let message = Arc::clone(&message);
            let id = config.id.clone();
            let kind = config.kind.clone();
            // Direct IPC batches carry caller-supplied text and no host grant.
            let target = if index >= super::MAX_CHANNELS_PER_BATCH {
                Err((
                    DeliveryCode::InvalidConfig,
                    "通知渠道数量超出单批上限".into(),
                ))
            } else if payload_too_large {
                Err((
                    DeliveryCode::InvalidConfig,
                    "通知标题或正文超出长度上限".into(),
                ))
            } else if matches!(kind.as_str(), "telegram" | "bark") && !manual && guard.is_none() {
                Err(super::submission::interrupted())
            } else {
                Target::prepare(config)
            };
            Job {
                id,
                kind,
                guard,
                send: move |progress: Progress| async move {
                    target?.send(&message, deadline, &progress).await
                },
            }
        });
    execute(jobs, deadline).await
}

pub(super) struct Job<F> {
    pub(super) id: String,
    pub(super) kind: String,
    pub(super) guard: Option<NotificationGuard>,
    pub(super) send: F,
}

pub(super) async fn execute<F, Fut>(
    jobs: impl IntoIterator<Item = Job<F>>,
    deadline: Deadline,
) -> Vec<ChannelDeliveryResult>
where
    F: FnOnce(Progress) -> Fut + Send + 'static,
    Fut: Future<Output = Result<(), Failure>> + Send + 'static,
{
    let started = Deadline::now();
    let semaphore = Arc::new(tokio::sync::Semaphore::new(MAX_CONCURRENT_CHANNELS));
    let mut tasks = tokio::task::JoinSet::new();
    let entries: Vec<_> = jobs
        .into_iter()
        .map(
            |Job {
                 id,
                 kind,
                 guard,
                 send,
             }| {
                let progress = DeliveryProgress::shared(guard);
                let task = progress.clone();
                let limit = Arc::clone(&semaphore);
                tasks.spawn(async move {
                    let outcome = if Deadline::now() >= deadline {
                        Err((DeliveryCode::Deadline, "通知发送总超时".into()))
                    } else {
                        match before_deadline(deadline, limit.acquire_owned()).await {
                            Ok(Ok(_permit)) => {
                                if Deadline::now() >= deadline {
                                    Err((DeliveryCode::Deadline, "通知发送总超时".into()))
                                } else {
                                    send(task.clone()).await
                                }
                            }
                            Ok(Err(_)) => Err(super::submission::interrupted()),
                            Err(err) => Err(err),
                        }
                    };
                    task.lock().unwrap().finish(outcome);
                });
                (id, kind, progress)
            },
        )
        .collect();
    let timed_out = before_deadline(deadline, async {
        while tasks.join_next().await.is_some() {}
    })
    .await
    .is_err();
    if timed_out {
        tasks.shutdown().await;
    }
    entries
        .into_iter()
        .enumerate()
        .map(|(index, (id, kind, progress))| {
            let progress = progress.lock().unwrap_or_else(|error| error.into_inner());
            let result = progress.snapshot(&id, &kind, timed_out);
            log::debug!(
                "notification_transport channel_index={} elapsed_ms={} evidence={}",
                index,
                started.elapsed().as_millis(),
                result.evidence().2.diagnostic()
            );
            result
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{submission::submit, DeliveryPhase, DeliveryStatus};

    #[tokio::test(start_paused = true)]
    async fn new_transport_can_stall_without_erasing_another_receipt() {
        let deadline = Deadline::now() + Duration::from_secs(60);
        let jobs = ["stalled", "accepted"].map(|id| Job {
            id: id.into(),
            kind: "fixture".into(),
            guard: None,
            send: move |progress: Progress| async move {
                progress
                    .lock()
                    .unwrap()
                    .prepare(1, 1, DeliveryPhase::Connect);
                submit(
                    &progress,
                    deadline,
                    || true,
                    || async {
                        if id == "stalled" {
                            std::future::pending::<()>().await;
                        }
                    },
                )
                .await?;
                progress.lock().unwrap().accept();
                Ok(())
            },
        });
        let results = execute(jobs, deadline).await;
        assert_eq!(results.len(), 2);
        assert_eq!(results[0].legacy.id, "stalled");
        assert_eq!(results[0].status, DeliveryStatus::Unknown);
        assert_eq!(results[1].legacy.id, "accepted");
        assert_eq!(results[1].status, DeliveryStatus::Accepted);
        assert_eq!(results[1].accepted_segments, 1);
    }
}
