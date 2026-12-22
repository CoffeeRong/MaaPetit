import { useTranslation } from 'react-i18next';
import { AlertCircle, Check, Info, Loader2, RefreshCw } from 'lucide-react';
import clsx from 'clsx';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { GAME_ICONS } from '@/assets/gameIcons';
import type { PresetItem } from '@/types/interface';
import type { Win32Window } from '@/types/maa';

function resolvePresetBundledIcon(preset: PresetItem): string {
  const name = preset.name.toLowerCase();
  const icon = preset.icon?.toLowerCase();
  if (name.includes('daily') || icon === 'gift') return GAME_ICONS.gift;
  if (name === 'coastalfishing') return GAME_ICONS.shell;
  if (name.includes('bazaar') || name.includes('bridge')) return GAME_ICONS.starsea;
  if (name.includes('fish') || icon === 'fish' || icon === 'compass') return GAME_ICONS.fish;
  if (name.includes('cook')) return GAME_ICONS.dish;
  if (name.includes('crop') || name.includes('market')) return GAME_ICONS.wheat;
  if (name.includes('flower')) return GAME_ICONS.flower;
  return GAME_ICONS.plan;
}

interface StarterPresetsStepProps {
  presets: readonly PresetItem[];
  selectedPresets: Record<string, boolean>;
  selectedCount: number;
  langKey: string;
  resolveI18nText: (value: string | undefined, lang: string) => string;
  onTogglePreset: (presetName: string, checked: boolean) => void;
}

export function StarterPresetsStep({
  presets,
  selectedPresets,
  selectedCount,
  langKey,
  resolveI18nText,
  onTogglePreset,
}: StarterPresetsStepProps) {
  const { t } = useTranslation();

  return (
    <>
      <div>
        <h1
          id="first-run-title"
          className="text-title leading-tight font-semibold text-text-primary"
        >
          {t('firstRun.selectPresetsTitle', '选择要创建的初始自动流')}
        </h1>
        <p className="text-body text-text-secondary mt-1">
          {t(
            'firstRun.selectPresetsPrompt',
            '勾选想使用的预设方案，每个勾选项会创建一个独立自动流；之后可随时在顶部「+」增删或新建空白自动流。',
          )}
        </p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {presets.map((preset) => {
          const checked = Boolean(selectedPresets[preset.name]);
          const title = resolveI18nText(preset.label, langKey) || preset.name;
          // 预设自带的说明（interface.json 里写的）以前在引导页被丢掉了，
          // 新用户只看得到名字，不知道「自动做菜」到底干什么（#271）。
          const description = resolveI18nText(preset.description, langKey);
          const iconSrc = resolvePresetBundledIcon(preset);
          return (
            <label
              key={preset.name}
              data-mp-tooltip={description || title}
              className={clsx(
                'flex items-center gap-3 rounded-md border px-3.5 py-3 cursor-pointer transition-colors',
                checked
                  ? 'border-[var(--color-accent)] bg-accent/[0.08]'
                  : 'border-border bg-bg-elevated hover:bg-bg-hover',
              )}
            >
              <input
                type="checkbox"
                checked={checked}
                onChange={(e) => onTogglePreset(preset.name, e.target.checked)}
                className="h-4 w-4 rounded shrink-0 cursor-pointer"
              />
              <span
                className={clsx(
                  'mp-medallion shrink-0',
                  checked && 'ring-1 ring-accent/30',
                )}
              >
                <img
                  src={iconSrc}
                  alt=""
                  aria-hidden="true"
                  className="w-[18px] h-[18px] object-contain"
                />
              </span>
              <span className="flex-1 min-w-0">
                <span
                  className={clsx(
                    'block text-sm text-text-primary truncate',
                    checked ? 'font-semibold' : 'font-medium',
                  )}
                >
                  {title}
                </span>
                {description && (
                  <span className="mt-0.5 text-caption leading-snug text-text-muted line-clamp-2">
                    {description}
                  </span>
                )}
              </span>
            </label>
          );
        })}
      </div>

      {selectedCount === 0 && (
        <p className="text-xs text-text-muted">
          {t(
            'firstRun.selectPresetsBlankHint',
            '未勾选任何预设，完成后将为你创建 1 个空白自动流。',
          )}
        </p>
      )}
    </>
  );
}

interface StarterPresetsFooterProps {
  onBack: () => void;
  onChooseLater: () => void;
  onNext: () => void;
}

export function StarterPresetsFooter({
  onBack,
  onChooseLater,
  onNext,
}: StarterPresetsFooterProps) {
  const { t } = useTranslation();

  return (
    <div className="flex items-center justify-between gap-2">
      <button type="button" onClick={onBack} className="mp-btn mp-btn-ghost">
        {t('firstRun.prev')}
      </button>
      <div className="flex items-center gap-2">
        <button type="button" onClick={onChooseLater} className="mp-btn mp-btn-ghost">
          {t('firstRun.chooseLater', '稍后再选')}
        </button>
        <button type="button" onClick={onNext} className="mp-btn mp-btn-primary px-[22px]">
          {t('firstRun.next')}
        </button>
      </div>
    </div>
  );
}

interface ConnectWindowStepProps {
  linuxConnectStep: boolean;
  linuxControllers: readonly { name: string }[];
  detectedWindows: Win32Window[];
  selectedHandle: number | null;
  scanning: boolean;
  connecting: boolean;
  connectError: string | null;
  hdrCaptureMode: 'off' | 'auto' | 'force';
  onSelectHandle: (handle: number | null) => void;
  onScanWindows: () => void;
}

export function ConnectWindowStep({
  linuxConnectStep,
  linuxControllers,
  detectedWindows,
  selectedHandle,
  scanning,
  connecting,
  connectError,
  hdrCaptureMode,
  onSelectHandle,
  onScanWindows,
}: ConnectWindowStepProps) {
  const { t } = useTranslation();

  if (linuxConnectStep) {
    return (
      <>
        <div>
          <h1
            id="first-run-title"
            className="text-title leading-tight font-semibold text-text-primary"
          >
            {t('firstRun.connectTitleLinux', '连接《星布谷地》（Linux）')}
          </h1>
          <p className="text-body text-text-secondary mt-1">
            {t(
              'firstRun.connectSubtitleLinux',
              'Linux 通过 Gamescope 或桌面门户（Portal）接管画面与输入，不走窗口枚举。',
            )}
          </p>
        </div>

        <div className="rounded-lg border border-border bg-bg-secondary px-4 py-3 text-body leading-[19px] text-text-secondary space-y-1.5">
          <p className="text-reading font-semibold text-text-primary">
            {t('firstRun.linuxHowToTitle', '进入主界面后按这个顺序连接')}
          </p>
          <p>1. {t('firstRun.linuxStep1', '点击底部状态栏左侧的「未连接」，展开连接面板。')}</p>
          <p>
            2.{' '}
            {t(
              'firstRun.linuxStep2',
              '在「控制器」里选择 Gamescope（Flatpak / Steam 启动）或 Portal（桌面门户截图）。',
            )}
          </p>
          <p>
            3.{' '}
            {t(
              'firstRun.linuxStep3',
              'Portal 模式首次连接会弹出屏幕捕获授权，需要允许后才能看到游戏画面。',
            )}
          </p>
        </div>

        <div className="rounded-lg border border-border bg-bg-secondary px-4 py-0.5 divide-y divide-border">
          <div className="min-h-[46px] py-2 flex items-center gap-3">
            <Info className="w-4 h-4 text-text-muted shrink-0" />
            <div className="flex-1 min-w-0">
              <div className="text-reading font-medium text-text-primary">
                {t('firstRun.linuxControllerTitle', '可用的 Linux 控制器')}
              </div>
              <div className="text-xs text-text-muted mt-0.5 break-words">
                {linuxControllers.map((c) => c.name).join(' · ')}
              </div>
            </div>
            <span className="text-xs text-text-muted shrink-0">
              {t('firstRun.linuxControllerCount', {
                count: linuxControllers.length,
                defaultValue: '{{count}} 个',
              })}
            </span>
          </div>

          <div className="min-h-[46px] py-2 flex items-center gap-3">
            <Info className="w-4 h-4 text-text-muted shrink-0" />
            <div className="flex-1 min-w-0">
              <div className="text-reading font-medium text-text-primary">
                {t('firstRun.linuxScreenCastTitle', '截图与输入权限')}
              </div>
              <div className="text-xs text-text-muted mt-0.5">
                {t(
                  'firstRun.linuxScreenCastDesc',
                  'Wayland 下需要 xdg-desktop-portal 授权；Portal + UInput 模式还要求当前用户可读写 /dev/uinput。',
                )}
              </div>
            </div>
          </div>
        </div>
      </>
    );
  }

  const hdrStatusLabel =
    hdrCaptureMode === 'off'
      ? t('firstRun.hdrOff', '已关闭')
      : hdrCaptureMode === 'force'
        ? t('firstRun.hdrForce', '强制补偿')
        : t('firstRun.hdrAuto', '自动补偿');
  const hdrDescription =
    hdrCaptureMode === 'off'
      ? t('firstRun.hdrOffDesc', '当前未启用 HDR 亮度补偿；若系统开启了 HDR，可在「设置 › 游戏画面与引擎」调整')
      : hdrCaptureMode === 'force'
        ? t('firstRun.hdrForceDesc', '已强制开启 HDR 亮度补偿，若画面过亮可在「设置 › 游戏画面与引擎」调整')
        : t('firstRun.hdrAutoDesc', '已启用自动亮度补偿，若识别异常可在「设置 › 游戏画面与引擎」调整');
  const hdrIsWarn = hdrCaptureMode !== 'off';

  return (
    <>
      <div>
        <h1
          id="first-run-title"
          className="text-title leading-tight font-semibold text-text-primary"
        >
          {t('firstRun.connectTitle', '连接《星布谷地》窗口')}
        </h1>
        <p className="text-body text-text-secondary mt-1">
          {t('firstRun.connectSubtitle', '选择运行中的游戏窗口，进入主界面前核对权限与画面配置。')}
        </p>
      </div>

      <div className="flex items-center gap-2">
        <SelectDropdown
          align="start"
          ariaLabel={t('controller.selectWindow')}
          value={selectedHandle !== null ? String(selectedHandle) : ''}
          placeholder={t(
            'firstRun.noWindowDetected',
            '未检测到运行中的游戏窗口（进入主界面后可随时连接）',
          )}
          disabled={connecting || detectedWindows.length === 0}
          className="flex-1 min-w-0"
          triggerClassName="!h-9 text-reading"
          minMenuWidth={280}
          options={detectedWindows.map((win) => ({
            value: String(win.handle),
            label: win.window_name
              ? `${win.window_name}（${win.class_name}）`
              : win.class_name,
            description: win.window_name ? win.class_name : undefined,
            leading: (
              <span
                aria-hidden="true"
                className="inline-block w-2 h-2 rounded-full bg-success"
              />
            ),
          }))}
          onChange={(val) => {
            const parsed = Number(val);
            onSelectHandle(val && Number.isFinite(parsed) ? parsed : null);
          }}
        />
        <button
          type="button"
          onClick={onScanWindows}
          disabled={scanning || connecting}
          data-mp-tooltip={t('firstRun.rescanWindows', '重新扫描窗口')}
          aria-label={t('firstRun.rescanWindows', '重新扫描窗口')}
          className="mp-btn mp-btn-square shrink-0"
        >
          <RefreshCw className={clsx('w-4 h-4', scanning && 'animate-spin')} />
        </button>
      </div>

      {connectError && (
        <div className="flex items-start gap-2 rounded-panel border border-error/30 bg-error/10 px-3 py-2 text-xs text-error">
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
          <span className="leading-5">{connectError}</span>
        </div>
      )}

      <div className="rounded-lg border border-border bg-bg-secondary px-4 py-0.5 divide-y divide-border">
        <div className="min-h-[46px] py-2 flex items-center gap-3">
          <Info className="w-4 h-4 text-text-muted shrink-0" />
          <div className="flex-1 min-w-0">
            <div className="text-reading font-medium text-text-primary">
              {t('firstRun.adminCheckTitle', '管理员权限')}
            </div>
            <div className="text-xs text-text-muted mt-0.5">
              {t('firstRun.prepareItem3')}
            </div>
          </div>
          <span className="text-xs text-text-muted shrink-0">
            {t('firstRun.notDetected', '未检测')}
          </span>
        </div>

        <div className="min-h-[46px] py-2 flex items-center gap-3">
          <Info className="w-4 h-4 text-text-muted shrink-0" />
          <div className="flex-1 min-w-0">
            <div className="text-reading font-medium text-text-primary">
              {t('firstRun.aspectCheckTitle', '窗口画面比例')}
            </div>
            <div className="text-xs text-text-muted mt-0.5">
              {t('firstRun.prepareItem1')}
            </div>
          </div>
          <span className="text-xs text-text-muted tabular-nums shrink-0">
            {t('firstRun.notDetected', '未检测')}
          </span>
        </div>

        <div className="min-h-[46px] py-2 flex items-center gap-3">
          {hdrIsWarn ? (
            <span className="w-2 h-2 rounded-full bg-warning shrink-0 mx-1" />
          ) : (
            <Check className="w-4 h-4 text-success shrink-0" />
          )}
          <div className="flex-1 min-w-0">
            <div className="text-reading font-medium text-text-primary">
              {t('firstRun.hdrCheckTitle', '系统 HDR 兼容')}
            </div>
            <div className="text-xs text-text-muted mt-0.5">{hdrDescription}</div>
          </div>
          <span
            className={clsx(
              'text-xs shrink-0',
              hdrIsWarn ? 'text-warning font-medium' : 'text-text-muted',
            )}
          >
            {hdrStatusLabel}
          </span>
        </div>
      </div>
    </>
  );
}

interface ConnectWindowFooterProps {
  linuxConnectStep: boolean;
  connecting: boolean;
  connectError: string | null;
  onBack: () => void;
  onConnectLater: () => void;
  onConnectAndStart: () => void;
}

export function ConnectWindowFooter({
  linuxConnectStep,
  connecting,
  connectError,
  onBack,
  onConnectLater,
  onConnectAndStart,
}: ConnectWindowFooterProps) {
  const { t } = useTranslation();

  return (
    <div className="flex items-center justify-between gap-2">
      <button
        type="button"
        disabled={connecting}
        onClick={onBack}
        className="mp-btn mp-btn-ghost"
      >
        {t('firstRun.prev')}
      </button>
      <div className="flex items-center gap-2">
        {linuxConnectStep ? (
          // Linux 无法在这一步完成连接，只有一个诚实的出口：进主界面自己连。
          <button
            type="button"
            onClick={onConnectLater}
            className="mp-btn mp-btn-primary px-[22px]"
          >
            <span>{t('firstRun.goToMainLinux', '进入主界面，稍后连接')}</span>
          </button>
        ) : (
          <>
            <button
              type="button"
              disabled={connecting}
              onClick={onConnectLater}
              className="mp-btn mp-btn-ghost"
            >
              {t('firstRun.connectLater', '稍后连接')}
            </button>
            <button
              type="button"
              disabled={connecting}
              onClick={onConnectAndStart}
              className="mp-btn mp-btn-primary px-[22px]"
            >
              {connecting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>
                {connecting
                  ? t('controller.connecting')
                  : connectError
                    ? t('vcredist.retry', '重试')
                    : t('firstRun.start')}
              </span>
            </button>
          </>
        )}
      </div>
    </div>
  );
}
