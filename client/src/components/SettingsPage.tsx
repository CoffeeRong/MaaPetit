import { SettingsSearch } from './settings/navigation/SettingsSearch';
import { FloatingScroll } from '@/components/ui/FloatingScroll';
import { PageFrame, PageHeader } from '@/components/ui/PageFrame';
import { settingsPages, resolveSettingsTarget } from './settings/navigation';
import { Fragment, type UIEvent, useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowLeft } from 'lucide-react';
import clsx from 'clsx';
import { useIsMobile } from '@/hooks/useIsMobile';
import { useOptionalShell } from '@/components/shell/ShellContext';

import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import type { FailureFeedback } from '@/utils/taskFailureFeedback';
import type { CustomAccent } from '@/themes';
import { isTauri } from '@/utils/paths';
import { playInterfaceEntry } from '@/utils/interfaceMotion';
import { SelectionIndicator } from '@/components/ui/SelectionIndicator';
import { ConfirmDialog } from './ConfirmDialog';
import {
  AppearanceSection,
  OverlaySection,
  GameEngineSection,
  RuntimeHotkeysSection,
  RemoteAccessSection,
  DataPrivacySection,
  GeneralSection,
  NotificationSection,
  UpdateSection,
  DebugSection,
  FeedbackSection,
  AboutSection,
  CustomAccentModal,
} from './settings';

function trackPaneScroll({ currentTarget }: UIEvent<HTMLElement>) {
  currentTarget.toggleAttribute('data-scrolled', currentTarget.scrollTop > 0);
}

interface SettingsPageProps {
  onClose?: () => void;
}

export function SettingsPage({ onClose }: SettingsPageProps) {
  const { t } = useTranslation();
  const isDesktopShell = Boolean(useOptionalShell());
  const tauriRuntime = isTauri();
  const {
    setCurrentPage,
    projectInterface,
    customAccents,
    addCustomAccent,
    updateCustomAccent,
    removeCustomAccent,
    confirmBeforeDelete,
    language,
    interfaceMotionEnabled,
    settingsTargetSection,
    setSettingsTargetSection,
  } = useAppStore(
    useShallow((state) => ({
      setCurrentPage: state.setCurrentPage,
      projectInterface: state.projectInterface,
      customAccents: state.customAccents,
      addCustomAccent: state.addCustomAccent,
      updateCustomAccent: state.updateCustomAccent,
      removeCustomAccent: state.removeCustomAccent,
      confirmBeforeDelete: state.confirmBeforeDelete,
      language: state.language,
      interfaceMotionEnabled: state.interfaceMotionEnabled,
      settingsTargetSection: state.settingsTargetSection,
      setSettingsTargetSection: state.setSettingsTargetSection,
    })),
  );

  // 自定义强调色编辑状态
  const [isAccentModalOpen, setIsAccentModalOpen] = useState(false);
  const [editingAccent, setEditingAccent] = useState<CustomAccent | null>(null);
  const [pendingDeleteAccentId, setPendingDeleteAccentId] = useState<string | null>(null);
  const [undoDeletedAccent, setUndoDeletedAccent] = useState<CustomAccent | null>(null);
  const undoTimerRef = useRef<number | null>(null);

  // 打开创建模态框
  const openCreateAccentModal = useCallback(() => {
    setEditingAccent(null);
    setIsAccentModalOpen(true);
  }, []);

  // 打开编辑模态框
  const openEditAccentModal = useCallback((accent: CustomAccent) => {
    setEditingAccent(accent);
    setIsAccentModalOpen(true);
  }, []);

  // 关闭模态框
  const handleCloseAccentModal = useCallback(() => {
    setIsAccentModalOpen(false);
    setEditingAccent(null);
  }, []);

  // 保存强调色
  const handleSaveAccent = useCallback(
    (accent: CustomAccent) => {
      if (editingAccent) {
        updateCustomAccent(editingAccent.id, accent);
      } else {
        addCustomAccent(accent);
      }
    },
    [editingAccent, addCustomAccent, updateCustomAccent],
  );

  // 执行删除
  const performDeleteCustomAccent = useCallback(
    (id: string) => {
      const accent = customAccents.find((a) => a.id === id);
      if (!accent) return;

      if (undoTimerRef.current) {
        window.clearTimeout(undoTimerRef.current);
        undoTimerRef.current = null;
      }

      removeCustomAccent(id);
      setUndoDeletedAccent(accent);
      undoTimerRef.current = window.setTimeout(() => {
        setUndoDeletedAccent(null);
        undoTimerRef.current = null;
      }, 5000);
    },
    [customAccents, removeCustomAccent],
  );

  // 处理删除（可能需要确认）
  const handleDeleteAccent = useCallback(
    (id: string) => {
      if (confirmBeforeDelete) {
        setPendingDeleteAccentId(id);
      } else {
        performDeleteCustomAccent(id);
      }
    },
    [confirmBeforeDelete, performDeleteCustomAccent],
  );

  // 撤销删除
  const handleUndoDeleteAccent = useCallback(() => {
    if (!undoDeletedAccent) return;
    if (undoTimerRef.current) {
      window.clearTimeout(undoTimerRef.current);
      undoTimerRef.current = null;
    }
    addCustomAccent(undoDeletedAccent);
    setUndoDeletedAccent(null);
  }, [undoDeletedAccent, addCustomAccent]);

  useEffect(() => {
    return () => {
      if (undoTimerRef.current) window.clearTimeout(undoTimerRef.current);
    };
  }, []);

  const updates = Boolean(projectInterface?.mirrorchyan_rid || projectInterface?.github);
  const tocItems = useMemo(() => settingsPages(tauriRuntime, updates), [tauriRuntime, updates]);
  const settingsNavLayoutKey = `${language}|${tocItems
    .map((item) => `${item.id}:${t(item.labelKey)}`)
    .join('|')}`;

  // 当前选中的单分组（左侧点击直接切换右侧渲染分组）
  const [failure, setFailure] = useState<FailureFeedback>();
  const [activeSection, setActiveSection] = useState('appearance');
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const settingsNavRef = useRef<HTMLElement>(null);
  const isMobile = useIsMobile();

  const effectiveSection = useMemo(() => {
    if (tocItems.some((item) => item.id === activeSection)) return activeSection;
    return tocItems[0]?.id ?? 'appearance';
  }, [tocItems, activeSection]);
  const previousSectionRef = useRef(effectiveSection);

  useEffect(() => {
    if (previousSectionRef.current === effectiveSection) return;
    previousSectionRef.current = effectiveSection;
    const animation = playInterfaceEntry(scrollContainerRef.current, interfaceMotionEnabled);
    return () => animation?.cancel();
  }, [effectiveSection, interfaceMotionEnabled]);

  const [destination, setDestination] = useState<ReturnType<typeof resolveSettingsTarget>>();
  useEffect(() => {
    if (!destination?.anchor || destination.section !== effectiveSection) return;
    const { anchor } = destination;
    let card: HTMLElement | null = null;
    let timer: number | undefined;
    const clear = () => card?.classList.remove('ring-2', 'ring-accent');
    const frame = requestAnimationFrame(() => {
      card = document.getElementById(anchor);
      if (!card || !scrollContainerRef.current?.contains(card)) return;
      if (card instanceof HTMLDetailsElement) card.open = true;
      card.scrollIntoView({
        behavior: interfaceMotionEnabled ? 'smooth' : 'instant',
        block: 'center',
      });
      card.classList.add('ring-2', 'ring-accent');
      timer = window.setTimeout(clear, 1500);
    });
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      clear();
    };
  }, [destination, effectiveSection, interfaceMotionEnabled]);
  const selectSection = useCallback((sectionId: string) => {
    if (sectionId !== 'feedback') setFailure(undefined);
    setDestination(undefined);
    setActiveSection(sectionId);
    scrollContainerRef.current?.scrollTo({ top: 0 });
  }, []);

  // 由外部（如更新气泡里的加速下载入口）指定的目标分区，进入设置页后直接切换过去
  useEffect(() => {
    if (!settingsTargetSection) return;
    const target = resolveSettingsTarget(
      typeof settingsTargetSection === 'string' ? settingsTargetSection : 'feedback',
    );
    if (!projectInterface && target.section === 'update') return;
    if (tocItems.some((item) => item.id === target.section)) {
      setFailure(
        typeof settingsTargetSection === 'string' ? undefined : settingsTargetSection.failure,
      );
      setActiveSection(target.section);
      setDestination(target);
      scrollContainerRef.current?.scrollTo({ top: 0 });
    }
    setSettingsTargetSection(null);
  }, [projectInterface, settingsTargetSection, setSettingsTargetSection, tocItems]);

  const mobileToolbar = isMobile && (
    <nav
      aria-label={t('settings.title')}
      className="mp-pane-nav shrink-0 px-3"
    >
      <div className="mp-tabs">
        {tocItems.map((item) => {
          const isActive = effectiveSection === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => selectSection(item.id)}
              className={clsx('mp-tab', isActive && 'active')}
            >
              <span>{t(item.labelKey)}</span>
            </button>
          );
        })}
      </div>
    </nav>
  );

  return (
    <PageFrame split className="mp-motion-scope">
      <PageHeader>
        <div className="mp-page-header-left">
          {!isDesktopShell && (
            <button
              onClick={onClose ?? (() => setCurrentPage('main'))}
              className="p-2 rounded-lg hover:bg-bg-hover transition-colors"
            >
              <ArrowLeft className="w-5 h-5 text-text-secondary" />
            </button>
          )}
          <h1 className="mp-page-title">{t('settings.title')}</h1>
        </div>
        <div className="mp-page-header-right">
          <SettingsSearch desktop={tauriRuntime} updates={updates} onSelect={setSettingsTargetSection} />
          <span className="hidden md:inline text-xs text-text-muted whitespace-nowrap">
            {effectiveSection === 'about'
              ? null
              : effectiveSection === 'feedback'
                ? t('feedback.temporary')
                : isMobile
                  ? t('redesign.mobile.autoSaveShort', '自动保存')
                  : t('settings.autoSaveHint', '所有修改自动保存')}
          </span>
        </div>
      </PageHeader>
      {mobileToolbar}

      {/* 主体区域：左侧纯文本目录 + 右侧单分组全宽内容 */}
      <div className={clsx('mp-page-panes flex-1 min-h-0 flex overflow-hidden relative', !isMobile && 'mp-panes-under-header')}>
        {/* 桌面端：左侧固定目录索引 */}
        {!isMobile && (
          <FloatingScroll
            as="nav"
            frameClassName="w-[184px] shrink-0"
            ref={settingsNavRef}
            onScroll={trackPaneScroll}
            aria-label={t('settings.title')}
            className="mp-pane-scroll relative flex flex-col gap-0.5 p-3"
          >
            <SelectionIndicator
              containerRef={settingsNavRef}
              activeKey={effectiveSection}
              variant="nav"
              layoutKey={settingsNavLayoutKey}
              traverseOrdered
            />
            {tocItems.map((item, index) => {
              const isActive = effectiveSection === item.id;
              return (
                <Fragment key={item.id}>
                  {tocItems[index - 1]?.group !== item.group && (
                    <div
                      className={clsx(
                        'px-3 pb-1 text-caption font-semibold text-text-muted',
                        index ? 'pt-3' : 'pt-1',
                        item.group === 'support' && 'mt-auto',
                      )}
                    >
                      {t('settings.navGroups.' + item.group)}
                    </div>
                  )}
                  <button
                    data-mp-tooltip={t(item.labelKey)}
                    type="button"
                    onClick={() => selectSection(item.id)}
                    data-selection-key={item.id}
                    className={clsx(
                      'relative z-[1] w-full h-8 shrink-0 flex items-center px-3 rounded-md text-reading transition-colors text-left',
                      isActive
                        ? 'text-accent font-semibold'
                        : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                    )}
                  >
                    <span className="truncate">{t(item.labelKey)}</span>
                  </button>
                </Fragment>
              );
            })}
          </FloatingScroll>
        )}

        {/* 右侧单分组全宽内容 */}
        <FloatingScroll className="mp-pane-scroll" ref={scrollContainerRef} onScroll={trackPaneScroll}>
          <div className="w-full min-h-full flex flex-col px-3 py-4 md:px-6 md:py-5">
            {effectiveSection === 'appearance' && (
              <AppearanceSection
                onOpenCreateAccentModal={openCreateAccentModal}
                onOpenEditAccentModal={openEditAccentModal}
                onDeleteAccent={handleDeleteAccent}
              />
            )}

            {effectiveSection === 'startup' && <GeneralSection />}
            {effectiveSection === 'notification' && <NotificationSection />}
            {effectiveSection === 'overlays' && <OverlaySection />}
            {effectiveSection === 'game-engine' && <GameEngineSection />}
            {effectiveSection === 'runtime-hotkeys' && <RuntimeHotkeysSection />}
            {effectiveSection === 'remote' && <RemoteAccessSection />}
            {effectiveSection === 'data-privacy' && <DataPrivacySection />}
            {effectiveSection === 'update' && <UpdateSection />}

            {effectiveSection === 'debug' && <DebugSection />}

            {effectiveSection === 'feedback' && <FeedbackSection failure={failure} />}

            {effectiveSection === 'about' && <AboutSection />}
          </div>
        </FloatingScroll>
      </div>

      {/* 自定义强调色编辑模态框 */}
      <CustomAccentModal
        isOpen={isAccentModalOpen}
        editingAccent={editingAccent}
        onClose={handleCloseAccentModal}
        onSave={handleSaveAccent}
      />

      {/* 删除自定义强调色确认框 */}
      <ConfirmDialog
        open={pendingDeleteAccentId !== null}
        title={t('settings.deleteCustomAccent')}
        message={t('settings.deleteCustomAccentConfirm')}
        cancelText={t('common.cancel')}
        confirmText={t('common.confirm')}
        destructive
        onCancel={() => setPendingDeleteAccentId(null)}
        onConfirm={() => {
          if (pendingDeleteAccentId) performDeleteCustomAccent(pendingDeleteAccentId);
          setPendingDeleteAccentId(null);
        }}
      />

      {/* Undo 删除提示 */}
      {undoDeletedAccent && (
        <div className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50">
          <div className="mxu-overlay-surface flex items-center gap-3 px-4 py-3 rounded-xl border border-border bg-bg-secondary shadow-2xl">
            <span className="text-sm text-text-secondary">
              {t('settings.customAccentDeleted', { name: undoDeletedAccent.name })}
            </span>
            <button
              type="button"
              onClick={handleUndoDeleteAccent}
              className="px-3 py-1.5 rounded-lg text-sm font-medium bg-bg-tertiary hover:bg-bg-hover text-text-secondary transition-colors"
            >
              {t('common.undo')}
            </button>
          </div>
        </div>
      )}
    </PageFrame>
  );
}
