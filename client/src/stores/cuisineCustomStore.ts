/**
 * 料理工作台「自定义槽位材料」全局状态。
 *
 * 设计要点：
 * - 只在这里读一次文件（应用启动后由常驻的 CookingWorkbenchModal 触发预热），
 *   料理卡片从 store 同步取数据，不再每次打开模态都异步读盘；
 * - 写盘统一走 cuisineCustomService 的防抖调度器，组件层不碰文件 API；
 * - 初次读盘完成前不写盘（service 的门控），加载期间用户若已改过，
 *   按被改动的菜品合并，内存优先，避免磁盘数据把新选择冲掉或反之。
 */

import { create } from 'zustand';
import {
  applySlotSelection,
  createEmptyCuisineCustom,
  loadCuisineCustom,
  markCuisineCustomSaveReady,
  mergeCuisineCustom,
  scheduleSaveCuisineCustom,
  type CuisineCustomData,
} from '@/services/cuisineCustomService';
import { loggers } from '@/utils/logger';

const log = loggers.app;

interface CuisineCustomState {
  data: CuisineCustomData;
  /** 初次读盘是否完成（service 用同一状态作为写盘门控） */
  loaded: boolean;
  /** 预热一次；重复调用复用同一个 Promise（StrictMode 双调用安全） */
  initialize: () => Promise<void>;
  /** 指定槽位材料（null=不指定）；唯一写入口，持久化由 service 内部完成 */
  selectMaterial: (recipeId: string, slotIndex: number, materialId: number | null) => void;
}

// 加载完成前用户已改动的菜品：合并时以内存为准（缺失表示改回了「不指定」）
const editedRecipeIds = new Set<string>();
let initPromise: Promise<void> | null = null;

export const useCuisineCustomStore = create<CuisineCustomState>()((set, get) => ({
  data: createEmptyCuisineCustom(),
  loaded: false,

  initialize: () => {
    if (initPromise) return initPromise;
    initPromise = loadCuisineCustom()
      .then((diskData) => {
        const localData = get().data;
        const merged =
          editedRecipeIds.size > 0
            ? mergeCuisineCustom(diskData, localData, editedRecipeIds)
            : diskData;
        set({ data: merged, loaded: true });
        markCuisineCustomSaveReady();
        // 加载期间的改动此前未写盘，这里补一次
        if (editedRecipeIds.size > 0) scheduleSaveCuisineCustom(merged);
      })
      .catch((err) => {
        log.warn('初始化料理自定义配置失败:', err);
        // 读失败也开写盘门控，否则用户之后的修改永远无法保存
        set({ loaded: true });
        markCuisineCustomSaveReady();
        if (editedRecipeIds.size > 0) scheduleSaveCuisineCustom(get().data);
      });
    return initPromise;
  },

  selectMaterial: (recipeId, slotIndex, materialId) => {
    const prev = get().data;
    const next = applySlotSelection(prev, recipeId, slotIndex, materialId);
    if (next === prev) return;
    editedRecipeIds.add(recipeId);
    set({ data: next });
    // 初次读盘未完成时不写盘：由 initialize 合并后统一落盘
    if (get().loaded) scheduleSaveCuisineCustom(next);
  },
}));
