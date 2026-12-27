import { toast } from 'sonner';
import type { Itinerary } from '@/island/islandRoute';
import { useAppStore } from '@/stores/appStore';
import { EXPLORATION_INSTANCE_ID } from '@/types/exploration';
import { normalizeAgentConfigs, type SelectedTask } from '@/types/interface';
import {
  connectPreferredController,
  requiresUnlockedWorkstation,
  resolvePreferredController,
} from '@/utils/controller';
import { computeResourcePaths } from '@/utils/resourcePath';
import { generateTaskPipelineOverride } from '@/utils/pipelineOverride';
import { loggers } from '@/utils/logger';
import { buildPiEnvVars } from '@/utils/piEnv';
import { getInterfaceLangKey } from '@/i18n';
import { isTauri } from '@/utils/paths';
import {
  startGlobalCallbackListener,
  waitForCtrlResult,
  waitForResResult,
  waitForTaskResult,
} from '@/components/connection/callbackCache';
import { maaService } from './maaService';
import { dailyWindowReserved, reserveDailyWindow } from './explorationService';
import { stopInstanceTasks, type RunCleanup } from './taskStopService';

export const MINIMAP_NAV_INSTANCE_ID = 'maapetit-minimap-nav';
const INSTANCE_ID = MINIMAP_NAV_INSTANCE_ID;

type AllStatesSnapshot = Awaited<ReturnType<typeof maaService.getAllStates>>;

let pending: Promise<void> | null = null;
let cancellation: AbortController | null = null;

function hasRunningStoreInstance(): boolean {
  return useAppStore
    .getState()
    .instances.some((inst) => inst.id !== EXPLORATION_INSTANCE_ID && inst.isRunning);
}

function hasOtherRunningBackendInstance(backend: AllStatesSnapshot): boolean {
  return Boolean(
    backend
    && Object.entries(backend.instances).some(
      ([id, inst]) => id !== EXPLORATION_INSTANCE_ID && inst.isRunning,
    ),
  );
}

function isAnotherTaskStarting(): boolean {
  return (
    typeof document !== 'undefined'
    && document.documentElement?.dataset?.maapetitStarting === 'yes'
  );
}

export function minimapNavBusy(): boolean {
  return pending !== null;
}

export function stopMinimapNavigation(): void {
  if (!pending) return;
  cancellation?.abort();
}

export type NavLaunch = {
  route: Itinerary;
  session: string;
  legacy: boolean;
  locateOnly?: boolean;
  publish: () => Promise<void>;
  accepted: () => void;
  finished: (outcome: 'succeeded' | 'failed' | 'busy' | 'stopped', reason?: string) => void;
};

/** The desktop reserves the controller before publishing any route or target. */
export function startMinimapNavigation(launch?: NavLaunch): Promise<void> {
  if (pending) {
    launch?.finished('busy');
    return pending;
  }
  const abort = new AbortController();
  cancellation = abort;
  pending = runMinimapNav(abort.signal, launch).finally(() => {
    pending = null;
    cancellation = null;
  });
  return pending;
}

async function runMinimapNav(signal: AbortSignal, launch?: NavLaunch): Promise<void> {
  let outcome: 'succeeded' | 'failed' | 'busy' | 'stopped' = 'busy';
  let reason: string | undefined;
  let release: (() => void) | undefined;
  let created = false;
  let runId: string | undefined;
  let cleanup: RunCleanup = 'preparationFailed';
  const check = () => {
    if (signal.aborted) throw new Error('定点寻路已停止');
  };
  try {
    if (!isTauri()) return;
    if (dailyWindowReserved() || hasRunningStoreInstance()) {
      return;
    }
    const initialBackend = await maaService.getAllStates();
    check();
    if (
      dailyWindowReserved()
      || hasRunningStoreInstance()
      || hasOtherRunningBackendInstance(initialBackend)
    ) {
      return;
    }
    const state = useAppStore.getState();
    const pi = state.projectInterface;
    const activeInstance = state.instances.find((item) => item.id === state.activeInstanceId);
    const preferredName = state.activeInstanceId
      ? state.selectedController[state.activeInstanceId]
      : undefined;
    const controller = resolvePreferredController(
      pi?.controller ?? [],
      preferredName || activeInstance?.controllerName,
    );
    const resource = pi?.resource[0];
    if (!pi || !controller || !resource) throw new Error('请先等待项目资源加载完成。');
    if (requiresUnlockedWorkstation(controller.type) && await maaService.isWorkstationLocked()) {
      throw new Error('请解锁桌面后再使用小地图定点寻路。');
    }
    check();
    if (dailyWindowReserved() || hasRunningStoreInstance()) {
      return;
    }
    release = await reserveDailyWindow();
    check();
    const backendAfterReserve = await maaService.getAllStates();
    check();
    if (
      isAnotherTaskStarting()
      || hasRunningStoreInstance()
      || hasOtherRunningBackendInstance(backendAfterReserve)
    ) {
      return;
    }
    if (!useAppStore.getState().maaInitialized) await maaService.init();
    await startGlobalCallbackListener();
    check();
    await maaService.createInstance(INSTANCE_ID);
    created = true;
    const latestAfterCreate = useAppStore.getState();
    const latestActiveInstance = latestAfterCreate.instances.find(
      (item) => item.id === latestAfterCreate.activeInstanceId,
    );
    const connection = await connectPreferredController(
      controller,
      latestActiveInstance?.savedDevice ?? activeInstance?.savedDevice,
      {
        mode: latestAfterCreate.hdrCaptureMode,
        brightness: latestAfterCreate.hdrBrightness,
      },
    );
    if (!connection) throw new Error('未找到运行中的游戏窗口，请先启动《星布谷地》。');
    check();
    runId = await maaService.beginManual(INSTANCE_ID);
    check();
    const ctrlId = await maaService.connectController(INSTANCE_ID, connection.config, runId);
    useAppStore
      .getState()
      .registerCtrlIdName(INSTANCE_ID, ctrlId, connection.deviceName, connection.targetType);
    if (await waitForCtrlResult(ctrlId, 30000, signal) !== 'succeeded') throw new Error('连接游戏窗口失败。');
    check();
    const resources = await maaService.loadResource(
      INSTANCE_ID,
      computeResourcePaths(resource, controller, useAppStore.getState().basePath),
      runId,
    );
    const loaded = await Promise.all(resources.map((value) => waitForResResult(value, 60000, signal)));
    if (!resources.length || loaded.some((res) => res !== 'succeeded')) {
      throw new Error('定点寻路资源加载失败。');
    }
    check();
    const latest = useAppStore.getState();
    const v2 = launch && !launch.legacy;
    const entry = v2 ? 'MaaPetit_IslandRoute' : 'MaaPetit_MinimapGoto';
    const label = launch?.locateOnly ? '岛屿地图 · 定位玩家' : v2 ? '岛屿地图 · V2 导航' : '小地图定点寻路测试';
    const task: SelectedTask = {
      id: INSTANCE_ID,
      taskName: v2 ? 'island_route' : 'minimap_goto',
      enabled: true,
      expanded: false,
      optionValues: {},
    };
    const envs = buildPiEnvVars({
      projectInterface: pi,
      controllerName: controller.name,
      resourceName: resource.name,
      language: latest.language,
      maaVersion: latest.maaVersion,
      translations: latest.interfaceTranslations[getInterfaceLangKey(latest.language)],
    });
    latest.registerEntryTaskName(entry, label);
    // The map has its own session-bound entry. Do not inherit developer-only
    // destination, mode or north-reset options from the standalone test task.
    const definition = v2 ? { ...pi, task: [...pi.task, { name: task.taskName, label, entry }] } : pi;
    const baseOverrides = generateTaskPipelineOverride(
      task,
      definition,
      controller.name,
      resource.name,
      latest.globalOptionValues,
    );
    let pipeline = baseOverrides;
    if (launch) {
      const route = launch.route;
      const params = v2 ? { route_session: launch.session } : {
        island_id: route.island_id, target_x: route.goals[0].x, target_y: route.goals[0].y,
        map_revision: route.map_revision, overrides_revision: route.overrides_revision, standby_sec: 0,
      };
      const nodes = JSON.parse(baseOverrides);
      pipeline = JSON.stringify([...(Array.isArray(nodes) ? nodes : [nodes]), { [entry]: { custom_action_param: params } }]);
      await launch.publish();
      check();
    }
    const ids = await maaService.startTasks(
      INSTANCE_ID,
      [
        {
          entry,
          task_name: task.taskName,
          selected_task_id: INSTANCE_ID,
          pipeline_override: pipeline,
        },
      ],
      normalizeAgentConfigs(pi.agent),
      latest.basePath,
      latest.tcpCompatMode,
      envs,
      { name: controller.name, type: controller.type },
      undefined,
      runId,
    );
    cleanup = 'stop';
    ids.forEach((value) => useAppStore.getState().registerTaskIdName(value, label));
    if (ids.length !== 1) throw new Error('定点寻路任务提交失败。');
    check();
    launch?.accepted();
    const result = await waitForTaskResult(ids[0], { signal });
    check();
    outcome = result === 'succeeded' ? 'succeeded' : 'failed';
    cleanup = 'collect';
  } catch (error) {
    outcome = 'failed';
    reason = String(error instanceof Error ? error.message : error);
    if (!signal.aborted) {
      loggers.maa.warn('地图导航启动或执行失败', reason);
      if (!launch) toast.error(reason);
    }
  } finally {
    try {
      if (runId && !await stopInstanceTasks(INSTANCE_ID, runId,
        cleanup === 'preparationFailed' && signal.aborted ? 'preparationCancelled' : cleanup)) throw new Error("小地图导航尚未停止");
      if (created) await maaService.destroyInstance(INSTANCE_ID);
      if (signal.aborted) {
        outcome = 'stopped';
        reason = undefined;
      }
    } catch (err) {
      outcome = 'failed';
      reason = String(err);
      if (!launch) toast.error(reason);
    } finally {
      release?.();
      launch?.finished(outcome, reason);
    }
  }
}
