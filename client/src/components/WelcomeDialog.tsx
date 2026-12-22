import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useAppStore } from '@/stores/appStore';
import {
  markdownToHtml,
  markdownToHtmlWithLocalImages,
  resolveContent,
  resolveI18nText,
} from '@/services/contentResolver';
import { getInterfaceLangKey } from '@/i18n';
import { loggers } from '@/utils';
import { AnnouncementModal } from '@/components/announcement';

type WelcomeContentState =
  | { status: 'loading'; html: ''; hash: '' }
  | { status: 'empty'; html: ''; hash: '' }
  | { status: 'ready'; html: string; hash: string };

interface WelcomeDialogViewProps {
  html: string;
  isLoading?: boolean;
  onClose: () => void;
  title: string;
  footerHint?: string;
}

interface ManualWelcomeDialogProps {
  onClose: () => void;
}

/** 计算字符串的简单 hash，用于判断 welcome 内容是否变化。 */
function simpleHash(str: string): string {
  let hash = 0;
  for (let i = 0; i < str.length; i++) {
    const char = str.charCodeAt(i);
    hash = (hash << 5) - hash + char;
    hash = hash & hash;
  }
  return hash.toString(36);
}

/**
 * 解析当前语言下的 welcome 内容。
 * URL、ETag 缓存、本地文件和 Markdown 渲染统一从这里进入，展示策略不参与解析。
 */
function useWelcomeContent() {
  const projectInterface = useAppStore((state) => state.projectInterface);
  const interfaceTranslations = useAppStore((state) => state.interfaceTranslations);
  const basePath = useAppStore((state) => state.basePath);
  const language = useAppStore((state) => state.language);

  const welcome = projectInterface?.welcome;
  const langKey = getInterfaceLangKey(language);
  const translations = interfaceTranslations[langKey];
  const title =
    resolveI18nText(projectInterface?.label, translations) || projectInterface?.name || 'Welcome';

  const [content, setContent] = useState<WelcomeContentState>(() =>
    welcome ? { status: 'loading', html: '', hash: '' } : { status: 'empty', html: '', hash: '' },
  );

  useEffect(() => {
    let cancelled = false;

    if (!welcome) {
      setContent({ status: 'empty', html: '', hash: '' });
      return;
    }

    setContent({ status: 'loading', html: '', hash: '' });

    const loadWelcome = async () => {
      const resolvedContent = await resolveContent(welcome, { translations, basePath });
      if (cancelled) return;

      if (!resolvedContent) {
        setContent({ status: 'empty', html: '', hash: '' });
        return;
      }

      let html: string;
      try {
        html = await markdownToHtmlWithLocalImages(resolvedContent, basePath);
      } catch (err) {
        if (cancelled) return;
        loggers.ui.warn('Welcome markdown 转 HTML 失败，降级为纯 markdown 渲染:', err);
        html = markdownToHtml(resolvedContent);
      }

      if (cancelled) return;
      setContent({ status: 'ready', html, hash: simpleHash(resolvedContent) });
    };

    void loadWelcome();

    return () => {
      cancelled = true;
    };
  }, [welcome, langKey, basePath, translations]);

  return {
    ...content,
    hasWelcome: Boolean(welcome),
    title,
  };
}

/** 只负责展示 welcome，复用通用本地公告弹窗组件，不包含自动展示或持久化策略。 */
function WelcomeDialogView({
  html,
  isLoading = false,
  onClose,
  title,
  footerHint,
}: WelcomeDialogViewProps) {
  const { t } = useTranslation();

  return (
    <AnnouncementModal
      id="welcome-dialog"
      type="info"
      showTypeBadge={false}
      title={title}
      html={html}
      isLoading={isLoading}
      width={580}
      allowSkip
      requireConfirmation={false}
      confirmLabel={t('welcome.dismiss')}
      footerHint={footerHint}
      onConfirm={onClose}
      onDismiss={onClose}
    />
  );
}

/** 启动时使用：内容变化才展示，关闭后记录已展示的内容 hash。 */
export function AutoWelcomeDialog() {
  const content = useWelcomeContent();
  const welcomeShownHash = useAppStore((state) => state.welcomeShownHash);
  const setWelcomeShownHash = useAppStore((state) => state.setWelcomeShownHash);

  const handleClose = useCallback(() => {
    if (content.status === 'ready') setWelcomeShownHash(content.hash);
  }, [content, setWelcomeShownHash]);

  if (!content.hasWelcome) return null;

  if (content.status === 'loading') {
    // 让 OnboardingOverlay 感知 welcome 的展示决策尚未完成，避免教程抢先弹出。
    return <div className="fixed inset-0 z-50 pointer-events-none" aria-hidden />;
  }

  if (content.status !== 'ready' || welcomeShownHash === content.hash) return null;

  return <WelcomeDialogView html={content.html} title={content.title} onClose={handleClose} />;
}

/** 用户主动查看时使用：始终展示当前解析结果，不读取或修改已展示 hash。 */
export function ManualWelcomeDialog({ onClose }: ManualWelcomeDialogProps) {
  const { t } = useTranslation();
  const content = useWelcomeContent();

  useEffect(() => {
    if (content.hasWelcome && content.status === 'empty') onClose();
  }, [content.hasWelcome, content.status, onClose]);

  if (!content.hasWelcome || content.status === 'empty') return null;

  return (
    <WelcomeDialogView
      html={content.html}
      isLoading={content.status === 'loading'}
      title={content.title}
      footerHint={t('welcome.fromSettingsHint', '来自设置 · 关于「查看欢迎信息」')}
      onClose={onClose}
    />
  );
}
