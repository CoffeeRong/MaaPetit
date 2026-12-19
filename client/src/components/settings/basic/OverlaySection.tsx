import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Eye, EyeOff } from 'lucide-react';
import clsx from 'clsx';
import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import { isWindowsOS } from '@/utils/paths';
import { SwitchButton } from '@/components/FormControls';
import { DesktopOnlyWrapper } from '@/components/ui/DesktopOnlyWrapper';
import { HelpTip } from '@/components/ui/HelpTip';
import { SelectDropdown } from '@/components/ui/SelectDropdown';

export function OverlaySection() {
  const { t } = useTranslation();
  const {
    fishingOverlay,
    fishingOverlayPreview,
    setFishingOverlay,
    setFishingOverlayPreview,
    bumpFishingOverlayPreviewReset,
    resetFishingOverlayPosition,
    minimapSettings,
    updateMinimapSettings,
    backendOS,
  } = useAppStore(
    useShallow((state) => ({
      fishingOverlay: state.fishingOverlay,
      fishingOverlayPreview: state.fishingOverlayPreview,
      setFishingOverlay: state.setFishingOverlay,
      setFishingOverlayPreview: state.setFishingOverlayPreview,
      bumpFishingOverlayPreviewReset: state.bumpFishingOverlayPreviewReset,
      resetFishingOverlayPosition: state.resetFishingOverlayPosition,
      minimapSettings: state.minimapSettings,
      updateMinimapSettings: state.updateMinimapSettings,
      backendOS: state.backendOS,
    })),
  );
  // 离开设置页时自动结束临时桌面预览，避免遗忘导致悬浮窗常驻在桌面
  useEffect(() => {
    return () => {
      setFishingOverlayPreview(false);
    };
  }, [setFishingOverlayPreview]);

  return (
    <section id="section-overlays" className="space-y-4">
      <h2 className="text-base font-bold text-text-primary">{t('settings.nav.overlays')}</h2>
      <div className="mp-card">
        <DesktopOnlyWrapper embedded>
          {/* 钓鱼数据悬浮窗（#183 Windows 桌面端专属，与调试悬浮窗保持一致平台边界） */}
          {isWindowsOS(backendOS) && (
            <>
              <div className="mp-set-row">
                <div className="mp-set-row-left">
                  <div className="mp-set-row-label">
                    <span>{t('settings.fishingOverlay')}</span>
                    <HelpTip alwaysVisible content={t('settings.fishingOverlayHint')} />
                  </div>
                </div>
                <div className="mp-set-row-right">
                  <SwitchButton
                    value={fishingOverlay.enabled}
                    onChange={(v) => setFishingOverlay({ enabled: v })}
                  />
                </div>
              </div>

              {fishingOverlay.enabled && (
                <div className="px-4 py-4 border-t border-border bg-bg-canvas space-y-4">
                  {/* 0. 悬浮窗 UI 样式切换下拉框（保留原版，切换灵动岛） */}
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-1.5 text-xs">
                        <span className="font-semibold text-text-primary">
                          {t('settings.fishingOverlayUiMode')}
                        </span>
                        <HelpTip alwaysVisible content={t('settings.fishingOverlayUiModeHint')} />
                      </div>
                    </div>
                    <SelectDropdown
                      ariaLabel={t('settings.fishingOverlayUiMode')}
                      value={fishingOverlay.uiMode}
                      onChange={(val) => {
                        const nextMode = val === 'dynamic-island' ? 'dynamic-island' : 'classic';
                        const patch: Partial<typeof fishingOverlay> = { uiMode: nextMode };
                        if (
                          nextMode === 'dynamic-island' &&
                          fishingOverlay.position === 'top-right'
                        ) {
                          patch.position = 'top-center';
                          patch.customX = undefined;
                          patch.customY = undefined;
                        }
                        setFishingOverlay(patch);
                        if (fishingOverlayPreview) {
                          bumpFishingOverlayPreviewReset();
                        }
                      }}
                      className="w-[216px]"
                      triggerClassName="!h-8 text-[12.5px]"
                      minMenuWidth={216}
                      options={[
                        { value: 'classic', label: t('settings.fishingOverlayUiClassic') },
                        { value: 'dynamic-island', label: t('settings.fishingOverlayUiIsland') },
                      ]}
                    />
                  </div>

                  {/* 灵动岛专属外观与交互设置 */}
                  {fishingOverlay.uiMode === 'dynamic-island' && (
                    <div className="rounded-xl border border-border bg-bg-elevated/70 p-3.5 space-y-3.5">
                      {/* 灵动岛主题 */}
                      <div className="space-y-2">
                        <span className="text-xs font-semibold text-text-primary block">
                          {t('settings.fishingIslandTheme')}
                        </span>
                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                          {(
                            [
                              { value: 'dark', label: t('settings.fishingIslandThemeDark') },
                              { value: 'light', label: t('settings.fishingIslandThemeLight') },
                              { value: 'aurora', label: t('settings.fishingIslandThemeAurora') },
                              { value: 'system', label: t('settings.fishingIslandThemeSystem') },
                            ] as const
                          ).map((opt) => {
                            const active = fishingOverlay.islandTheme === opt.value;
                            return (
                              <button
                                key={opt.value}
                                type="button"
                                onClick={() => setFishingOverlay({ islandTheme: opt.value })}
                                className={clsx(
                                  'px-2.5 py-1.5 text-xs font-medium rounded-[8px] border transition-colors text-center',
                                  active
                                    ? 'bg-[var(--mp-selected-bg)] border-accent text-accent font-semibold'
                                    : 'bg-bg-elevated border-border text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                                )}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      {/* 收缩 / 唤醒方式 */}
                      <div className="pt-3 border-t border-border space-y-2">
                        <span className="text-xs font-semibold text-text-primary block">
                          {t('settings.fishingIslandCollapseMode')}
                        </span>
                        <div className="grid grid-cols-1 gap-1.5">
                          {(
                            [
                              {
                                value: 'auto-dot',
                                label: t('settings.fishingIslandCollapseAutoDot'),
                              },
                              {
                                value: 'hover-only',
                                label: t('settings.fishingIslandCollapseHoverOnly'),
                              },
                              {
                                value: 'never',
                                label: t('settings.fishingIslandCollapseNever'),
                              },
                            ] as const
                          ).map((opt) => {
                            const active = fishingOverlay.islandCollapseMode === opt.value;
                            return (
                              <button
                                key={opt.value}
                                type="button"
                                onClick={() => setFishingOverlay({ islandCollapseMode: opt.value })}
                                className={clsx(
                                  'px-2.5 py-1.5 text-xs font-medium rounded-[8px] border transition-colors text-left',
                                  active
                                    ? 'bg-[var(--mp-selected-bg)] border-accent text-accent font-semibold'
                                    : 'bg-bg-elevated border-border text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                                )}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>

                        {fishingOverlay.islandCollapseMode === 'auto-dot' && (
                          <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5">
                            <span className="text-[11px] text-text-secondary">
                              {t('settings.fishingIslandAutoCollapseSec')}
                            </span>
                            <div className="flex items-center gap-1.5">
                              {([5, 10, 15, 30, 60] as const).map((sec) => {
                                const active = fishingOverlay.islandAutoCollapseSec === sec;
                                return (
                                  <button
                                    key={sec}
                                    type="button"
                                    onClick={() =>
                                      setFishingOverlay({ islandAutoCollapseSec: sec })
                                    }
                                    className={clsx(
                                      'px-2 py-1 text-[11px] font-medium rounded-[7px] border tabular-nums transition-colors',
                                      active
                                        ? 'bg-[var(--mp-selected-bg)] border-accent text-accent font-semibold'
                                        : 'bg-bg-elevated border-border text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                                    )}
                                  >
                                    {sec}s
                                  </button>
                                );
                              })}
                            </div>
                          </div>
                        )}
                      </div>

                      {/* 自动化自动展开 & 稀有鱼灵动微通知 */}
                      <div className="pt-3 border-t border-border space-y-2.5">
                        <div className="flex items-center justify-between gap-3 text-xs">
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold text-text-primary">
                              {t('settings.fishingIslandAutoExpand')}
                            </span>
                            <HelpTip
                              alwaysVisible
                              content={t('settings.fishingIslandAutoExpandHint')}
                            />
                          </div>
                          <SwitchButton
                            ariaLabel={t('settings.fishingIslandAutoExpand')}
                            value={fishingOverlay.islandAutoExpandOnFishing}
                            onChange={(v) => setFishingOverlay({ islandAutoExpandOnFishing: v })}
                          />
                        </div>

                        <div className="flex items-center justify-between gap-3 text-xs">
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold text-text-primary">
                              {t('settings.fishingIslandRareToast')}
                            </span>
                            <HelpTip
                              alwaysVisible
                              content={t('settings.fishingIslandRareToastHint')}
                            />
                          </div>
                          <SwitchButton
                            ariaLabel={t('settings.fishingIslandRareToast')}
                            value={fishingOverlay.islandRareCatchToast}
                            onChange={(v) => setFishingOverlay({ islandRareCatchToast: v })}
                          />
                        </div>
                      </div>
                    </div>
                  )}

                  <div className="flex items-center justify-between gap-3 text-xs">
                    <div className="flex items-center gap-1.5">
                      <span className="font-semibold text-text-primary">
                        {t('settings.overlayAntiCapture')}
                      </span>
                      <HelpTip alwaysVisible content={t('settings.overlayAntiCaptureHint')} />
                    </div>
                    <SwitchButton
                      ariaLabel={t('settings.overlayAntiCapture')}
                      value={fishingOverlay.antiCapture}
                      onChange={(v) => setFishingOverlay({ antiCapture: v })}
                    />
                  </div>

                  {/* 1. 显示时机 */}
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <span className="text-xs font-semibold text-text-primary">
                        {t('settings.fishingOverlayShowMode')}
                      </span>
                      <div className="mp-segmented">
                        {(
                          [
                            {
                              value: 'fishing',
                              label: t('settings.fishingOverlayShowWhenFishing'),
                            },
                            { value: 'always', label: t('settings.fishingOverlayShowAlways') },
                          ] as const
                        ).map((opt) => (
                          <button
                            key={opt.value}
                            type="button"
                            onClick={() => setFishingOverlay({ showMode: opt.value })}
                            className={clsx(
                              'mp-segmented-item',
                              fishingOverlay.showMode === opt.value && 'is-active',
                            )}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-[11px] leading-relaxed text-text-secondary">
                        {fishingOverlay.placementMode === 'desktop'
                          ? t('settings.fishingOverlayDesktopOnlyHint')
                          : t('settings.fishingOverlayGameOnlyHint')}
                      </p>
                      <button
                        type="button"
                        onClick={() => setFishingOverlayPreview(!fishingOverlayPreview)}
                        className={clsx(
                          'mp-btn mp-btn-sm shrink-0',
                          fishingOverlayPreview
                            ? 'border-accent bg-[var(--mp-selected-bg)] text-accent'
                            : 'mp-btn-ghost',
                        )}
                      >
                        {fishingOverlayPreview ? (
                          <EyeOff className="w-3.5 h-3.5" />
                        ) : (
                          <Eye className="w-3.5 h-3.5" />
                        )}
                        <span>
                          {fishingOverlayPreview
                            ? t('settings.fishingOverlayStopPreview')
                            : t('settings.fishingOverlayStartPreview')}
                        </span>
                      </button>
                    </div>
                  </div>

                  {/* 2. 放置区域（跟随游戏画面 / 电脑桌面自定义）与位置预设 */}
                  <div className="pt-3 border-t border-border space-y-3">
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex items-center gap-1.5 text-xs">
                          <span className="font-semibold text-text-primary">
                            {t('settings.fishingOverlayPlacementMode')}
                          </span>
                          <HelpTip
                            alwaysVisible
                            content={t('settings.fishingOverlayPlacementModeHint')}
                          />
                        </div>
                        <div
                          className="mp-segmented"
                          role="group"
                          aria-label={t('settings.fishingOverlayPlacementMode')}
                        >
                          {(
                            [
                              {
                                value: 'game',
                                label: t('settings.fishingOverlayPlacementGame'),
                              },
                              {
                                value: 'desktop',
                                label: t('settings.fishingOverlayPlacementDesktop'),
                              },
                            ] as const
                          ).map((opt) => (
                            <button
                              key={opt.value}
                              type="button"
                              aria-pressed={fishingOverlay.placementMode === opt.value}
                              onClick={() => {
                                if (fishingOverlay.placementMode === opt.value) return;
                                const defaultPos =
                                  fishingOverlay.uiMode === 'dynamic-island'
                                    ? 'top-center'
                                    : 'top-right';
                                if (opt.value === 'desktop') {
                                  const hasDesktopCustom =
                                    fishingOverlay.desktopCustomX !== undefined &&
                                    fishingOverlay.desktopCustomY !== undefined;
                                  setFishingOverlay({
                                    placementMode: 'desktop',
                                    position: hasDesktopCustom
                                      ? 'custom'
                                      : fishingOverlay.position === 'custom'
                                        ? defaultPos
                                        : fishingOverlay.position,
                                  });
                                } else {
                                  const hasGameCustom =
                                    fishingOverlay.customX !== undefined &&
                                    fishingOverlay.customY !== undefined;
                                  setFishingOverlay({
                                    placementMode: 'game',
                                    position: hasGameCustom
                                      ? 'custom'
                                      : fishingOverlay.position === 'custom'
                                        ? defaultPos
                                        : fishingOverlay.position,
                                  });
                                }
                                if (fishingOverlayPreview) {
                                  bumpFishingOverlayPreviewReset();
                                }
                              }}
                              className={clsx(
                                'mp-segmented-item',
                                fishingOverlay.placementMode === opt.value && 'is-active',
                              )}
                            >
                              {opt.label}
                            </button>
                          ))}
                        </div>
                      </div>
                      {fishingOverlay.placementMode === 'desktop' && (
                        <p className="text-[11px] leading-relaxed text-text-secondary">
                          {t('settings.fishingOverlayDesktopDragTip')}
                        </p>
                      )}
                    </div>

                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-text-primary">
                          {fishingOverlay.placementMode === 'desktop'
                            ? t('settings.fishingOverlayDesktopPosition')
                            : t('settings.fishingOverlayPosition')}
                        </span>
                        {fishingOverlay.position === 'custom' && (
                          <button
                            type="button"
                            onClick={() => resetFishingOverlayPosition()}
                            className="mp-btn mp-btn-sm mp-btn-ghost"
                          >
                            {t('settings.fishingOverlayResetPos')}
                          </button>
                        )}
                      </div>
                      <div className="grid grid-cols-3 gap-2">
                        {(
                          [
                            { value: 'top-left', label: t('settings.fishingOverlayPosTopLeft') },
                            {
                              value: 'top-center',
                              label: t('settings.fishingOverlayPosTopCenter'),
                            },
                            { value: 'top-right', label: t('settings.fishingOverlayPosTopRight') },
                            {
                              value: 'bottom-left',
                              label: t('settings.fishingOverlayPosBottomLeft'),
                            },
                            {
                              value: 'bottom-center',
                              label: t('settings.fishingOverlayPosBottomCenter'),
                            },
                            {
                              value: 'bottom-right',
                              label: t('settings.fishingOverlayPosBottomRight'),
                            },
                          ] as const
                        ).map((opt) => {
                          const active = fishingOverlay.position === opt.value;
                          return (
                            <button
                              key={opt.value}
                              type="button"
                              onClick={() => {
                                setFishingOverlay({
                                  position: opt.value,
                                  ...(fishingOverlay.placementMode === 'desktop'
                                    ? { desktopCustomX: undefined, desktopCustomY: undefined }
                                    : { customX: undefined, customY: undefined }),
                                });
                                if (fishingOverlayPreview) {
                                  bumpFishingOverlayPreviewReset();
                                }
                              }}
                              className={clsx(
                                'px-2.5 py-1.5 text-xs font-medium rounded-[8px] border transition-colors text-center',
                                active
                                  ? 'bg-[var(--mp-selected-bg)] border-accent text-accent font-semibold'
                                  : 'bg-bg-elevated border-border text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                              )}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>
                      {fishingOverlay.position === 'custom' && (
                        <p className="text-xs text-accent">
                          {fishingOverlay.placementMode === 'desktop'
                            ? t('settings.fishingOverlayPosDesktopCustom', {
                                x: fishingOverlay.desktopCustomX ?? 0,
                                y: fishingOverlay.desktopCustomY ?? 0,
                              })
                            : t('settings.fishingOverlayPosCustom', {
                                x: fishingOverlay.customX ?? 0,
                                y: fishingOverlay.customY ?? 0,
                              })}
                        </p>
                      )}
                    </div>
                  </div>

                  {/* 3 & 4. 默认展开形态（仅原版） & 鼠标穿透交互 */}
                  <div
                    className={clsx(
                      'grid grid-cols-1 gap-3 pt-3 border-t border-border',
                      fishingOverlay.uiMode === 'classic' && 'sm:grid-cols-2',
                    )}
                  >
                    {fishingOverlay.uiMode === 'classic' && (
                      <div className="space-y-2">
                        <span className="text-xs font-semibold text-text-primary block">
                          {t('settings.fishingOverlayDefaultState')}
                        </span>
                        <div className="grid grid-cols-2 gap-2">
                          {(
                            [
                              { value: false, label: t('settings.fishingOverlayExpanded') },
                              { value: true, label: t('settings.fishingOverlayCollapsed') },
                            ] as const
                          ).map((opt) => {
                            const active = fishingOverlay.collapsed === opt.value;
                            return (
                              <button
                                key={String(opt.value)}
                                type="button"
                                onClick={() => setFishingOverlay({ collapsed: opt.value })}
                                className={clsx(
                                  'px-2.5 py-1.5 text-xs font-medium rounded-[8px] border transition-colors text-center',
                                  active
                                    ? 'bg-[var(--mp-selected-bg)] border-accent text-accent font-semibold'
                                    : 'bg-bg-elevated border-border text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                                )}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    <div className="space-y-2">
                      <span className="text-xs font-semibold text-text-primary block">
                        {t('settings.fishingOverlayClickThrough')}
                      </span>
                      <div className="grid grid-cols-1 gap-1.5">
                        {(
                          [
                            { value: false, label: t('settings.fishingOverlaySmartHeader') },
                            { value: true, label: t('settings.fishingOverlayLockThrough') },
                          ] as const
                        ).map((opt) => {
                          const active = fishingOverlay.clickThroughLocked === opt.value;
                          return (
                            <button
                              key={String(opt.value)}
                              type="button"
                              onClick={() => setFishingOverlay({ clickThroughLocked: opt.value })}
                              className={clsx(
                                'px-2.5 py-1.5 text-xs font-medium rounded-[8px] border transition-colors text-left',
                                active
                                  ? 'bg-[var(--mp-selected-bg)] border-accent text-accent font-semibold'
                                  : 'bg-bg-elevated border-border text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                              )}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  </div>

                  {/* 5. 背景不透明度 */}
                  <div className="pt-3 border-t border-border flex flex-wrap items-center justify-between gap-3">
                    <label
                      htmlFor="fishing-overlay-opacity-slider"
                      className="inline-flex items-center gap-1 text-xs font-semibold text-text-primary"
                    >
                      <span>
                        {fishingOverlay.uiMode === 'dynamic-island'
                          ? t('settings.fishingIslandOpacity')
                          : t('settings.fishingOverlayOpacity')}
                      </span>
                      <HelpTip alwaysVisible content={t('settings.fishingOverlayOpacityHint')} />
                    </label>
                    <div className="flex items-center gap-2">
                      <input
                        id="fishing-overlay-opacity-slider"
                        type="range"
                        min={45}
                        max={95}
                        step={1}
                        value={fishingOverlay.opacity}
                        onChange={(e) => setFishingOverlay({ opacity: Number(e.target.value) })}
                        className="w-[150px] accent-accent cursor-pointer"
                      />
                      <span className="w-10 text-right text-xs font-mono font-semibold text-text-secondary tabular-nums">
                        {fishingOverlay.opacity}%
                      </span>
                      <button
                        type="button"
                        disabled={fishingOverlay.opacity === 84}
                        onClick={() => setFishingOverlay({ opacity: 84 })}
                        className="mp-btn mp-btn-sm mp-btn-ghost disabled:opacity-40"
                      >
                        {t('common.reset')}
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </>
          )}

          {/* 寻路实时悬浮小地图自动弹出 */}
          <div className="mp-set-row">
            <div className="mp-set-row-left">
              <div className="mp-set-row-label">
                <span>{t('minimap.autoShowLabel')}</span>
                <HelpTip alwaysVisible content={t('minimap.autoShowHint')} />
              </div>
            </div>
            <div className="mp-set-row-right">
              <SwitchButton
                value={Boolean(minimapSettings.autoShow)}
                onChange={(v) => updateMinimapSettings({ autoShow: v })}
              />
            </div>
          </div>
        </DesktopOnlyWrapper>
      </div>
    </section>
  );
}
