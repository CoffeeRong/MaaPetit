import { carriesCredentials, localManagement } from '@/utils/credentialTransport';
import { refreshBackendStates } from '@/services/taskRuntimeSync';
import { useEffect } from 'react';
import { useAppStore, flushPendingConfig, flushSaveConfig, hasPendingConfigSave } from '@/stores/appStore';
import type { ConfigEvent } from '@/types/configEvent';
import { needsConfigRefresh, refreshConfiguration, configChange } from '@/services';
import * as wsService from '@/services/wsService';
import { loggers } from '@/utils/logger';
import { getApiBase } from '@/utils/backendApi';
import { subscribeBackendEvent } from '@/utils/backendEvent';
import { toast } from 'sonner';
import { flushPersistedRuntimeLogs } from '@/utils/runtimeLogPersistence';
import { isTauri, focusWindow } from '@/utils/windowUtils';
import type { AppBindings } from './useAppBindings';

const log = loggers.app;

export function useBackendSync(bindings: AppBindings) {
  const { t } = bindings;
  // beforeunload：刷新或关闭前刷盘，仅保存防抖窗口内尚未落盘的日志与脏配置
  useEffect(() => {
    const handleBeforeUnload = () => {
      flushPersistedRuntimeLogs();
      if (isTauri()) {
        // Tauri 环境：仅在存在防抖窗口内尚未落盘的修改时取消防抖并立即保存
        if (hasPendingConfigSave()) {
          flushSaveConfig();
        }
      } else {
        // 浏览器环境：仅在存在未落盘防抖修改时才用 sendBeacon / keepalive 刷盘，
        // 避免单纯刷新或关闭网页用旧内存快照覆盖桌面端配置并触发全局广播
        const config = flushPendingConfig();
        if (!config || (carriesCredentials(config) && !localManagement())) return;
        const payload = JSON.stringify(configChange(config));
        const url = `${getApiBase()}/config`;
        const blob = new Blob([payload], { type: 'application/json' });
        const sent = navigator.sendBeacon?.(url, blob) ?? false;
        if (!sent) {
          void fetch(url, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: payload,
            keepalive: true,
          }).catch(() => {
            // 页面即将关闭，此处无法可靠恢复，静默忽略即可
          });
        }
      }
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, []);

  // 监听 config-changed 事件（其他客户端修改配置后重新拉取）
  // Tauri 桌面端通过 Tauri 事件接收，浏览器 WebUI 通过 WebSocket 接收
  useEffect(() => {
    let request = 0;
    const handleConfigChanged = async (event?: ConfigEvent) => {
      if (!needsConfigRefresh(event)) return;
      const generation = ++request;
      if (hasPendingConfigSave()) {
        log.debug('本端存在防抖窗口内尚未落盘的修改，跳过在途旧配置快照');
        return;
      }
      log.info('收到 config-changed（来自其他客户端），重新拉取配置...');
      try {
        const applied = await refreshConfiguration((config, status) => {
          if (generation !== request || hasPendingConfigSave()) return false;
          useAppStore.getState().setLockedSecretStatus(status);
          useAppStore.getState().importConfig(config, { preserveLocalState: true });
          return true;
        });
        if (!applied) return;
        // importConfig 后立即从后端刷新真实运行时状态
        await refreshBackendStates(true);
      } catch (err) {
        log.warn('重新拉取配置失败:', err);
      }
    };

    const conflict = () => {
      toast.warning(t('transfer.conflict'));
      void handleConfigChanged();
    };
    window.addEventListener('config-conflict', conflict);
    const unsubscribe = subscribeBackendEvent<ConfigEvent>(
      'config-changed-external',
      (event) => void handleConfigChanged(event),
      () => wsService.onConfigChanged(handleConfigChanged),
      (err) => log.warn('注册 config-changed 监听失败:', err),
    );
    return () => {
      ++request;
      window.removeEventListener('config-conflict', conflict);
      unsubscribe();
    };
  }, [refreshBackendStates, t]);

  // 监听 state-changed 事件（后端状态变更后通知刷新，包含任务进度更新）
  // Tauri 桌面端通过 Tauri 事件接收，浏览器 WebUI 通过 WebSocket 接收
  // 后端是单一真相来源，所有 kind 统一触发 getAllStates + restoreBackendStates
  useEffect(() => {
    let debounceTimer: ReturnType<typeof setTimeout> | null = null;
    // 追踪防抖窗口内是否收到过任务相关事件（需要同步 isRunning 的事件）
    let pendingTaskKind = false;

    const isTaskKind = (kind: string) =>
      kind === 'run-finished' ||
      kind === 'task-started' ||
      kind === 'preparing' ||
      kind === 'stopping' ||
      kind === 'task-progress' ||
      kind === 'tasks-completed' ||
      kind === 'destroyed';

    const handleStateChanged = (instanceId: string, kind: string) => {
      if (isTaskKind(kind)) pendingTaskKind = true;
      if (kind === 'tasks-completed') {
        useAppStore.getState().clearAllTaskRunOnce(instanceId);
        if (useAppStore.getState().instances.some((item) => item.id === instanceId)) {
          void focusWindow();
        }
      }
      if (debounceTimer) clearTimeout(debounceTimer);
      const shouldSyncRunning = pendingTaskKind;
      debounceTimer = setTimeout(async () => {
        pendingTaskKind = false;
        try {
          // 任务相关事件需要同步 isRunning（跨端同步 + 任务自然完成）
          // 其他事件（connected/resource-loading）跳过，避免竞态覆盖
          // 前端已设置的 isRunning（start 流程中前端先于后端设置状态）
          const applied = await refreshBackendStates(shouldSyncRunning);
          if (applied) {
            log.debug('收到 state-changed，已刷新运行时状态, kind:', kind);
          }
        } catch (err) {
          log.warn('state-changed 后刷新状态失败:', err);
        }
      }, 300);
    };

    const unsubscribe = subscribeBackendEvent<{ instance_id: string; kind: string }>(
      'state-changed',
      (payload) => handleStateChanged(payload.instance_id, payload.kind),
      () => wsService.onStateChanged(handleStateChanged),
      (err) => log.warn('注册 state-changed 监听失败:', err),
    );

    return () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      unsubscribe();
    };
  }, []);
}
