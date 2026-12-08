import { invoke } from '@tauri-apps/api/core';
import type { ExternalNotificationConfig } from '@/types/config';
import { loggers } from '@/utils/logger';

const log = loggers.app;

interface ChannelResult {
  id: string;
  type: string;
  success: boolean;
  error?: string | null;
}

/**
 * 向已配置的外部通知渠道分发一条消息（运行结果通知、定时启动失败通知共用）。
 * 只负责发送与失败日志；是否启用、投递条件（sendWhenComplete / sendWhenError）
 * 由调用方按场景判断。发送失败不抛错，不影响调用方主流程。
 */
export async function dispatchExternalNotification(
  configs: ExternalNotificationConfig[],
  title: string,
  content: string,
): Promise<void> {
  if (configs.length === 0) return;
  try {
    const channelResults = await invoke<ChannelResult[]>('send_external_notifications', {
      configs,
      title,
      content,
    });
    for (const channelResult of channelResults) {
      if (!channelResult.success) {
        log.warn(`外部通知发送失败 (${channelResult.type}):`, channelResult.error ?? '');
      }
    }
  } catch (error) {
    log.warn('外部通知发送失败:', error);
  }
}
