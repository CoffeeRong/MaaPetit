import { create } from 'zustand';
import {
  resolveDisplayPolicy,
  shouldShowAnnouncement,
  type AnnouncementOptions,
  type AnnouncementResult,
} from '@/types/announcement';
import {
  CURRENT_CONSENT_POLICY_VERSION,
  getOfflineLegalDocuments,
  renderLegalMarkdownToHtml,
  resolveLegalDocLink,
  type LegalDocId,
} from '@/assets/legalDocs';
import i18n from '@/i18n';
import { useAppStore } from '@/stores/appStore';

export interface QueuedAnnouncement {
  key: string;
  options: AnnouncementOptions;
  resolve: (result: AnnouncementResult) => void;
}

interface AnnouncementStoreState {
  queue: QueuedAnnouncement[];
  enqueue: (options: AnnouncementOptions) => Promise<AnnouncementResult>;
  resolveCurrent: (result: AnnouncementResult) => void;
  clearAll: () => void;
}

let announcementSeq = 0;

export const useAnnouncementStore = create<AnnouncementStoreState>((set, get) => ({
  queue: [],
  enqueue: (options) =>
    new Promise<AnnouncementResult>((resolve) => {
      const appState = useAppStore.getState();
      const effectiveAppVersion = options.appVersion ?? appState.projectInterface?.version ?? '';
      const enriched: AnnouncementOptions = {
        ...options,
        appVersion: effectiveAppVersion,
      };
      if (!shouldShowAnnouncement(enriched, appState.acknowledgedAnnouncements)) {
        resolve({ shown: false, confirmed: true, skipped: false });
        return;
      }
      // Deduplicate already queued announcements with the same id + version.
      const existing = get().queue.find(
        (item) =>
          item.options.id === enriched.id &&
          String(item.options.version ?? 1) === String(enriched.version ?? 1),
      );
      if (existing) {
        resolve({ shown: false, confirmed: false, skipped: true });
        return;
      }
      announcementSeq += 1;
      set((state) => ({
        queue: [
          ...state.queue,
          {
            key: `${enriched.id}:${announcementSeq}`,
            options: enriched,
            resolve,
          },
        ],
      }));
    }),
  resolveCurrent: (result) => {
    const [current, ...rest] = get().queue;
    if (!current) return;
    set({ queue: rest });
    const policy = resolveDisplayPolicy(current.options);
    if (result.confirmed && policy !== 'always') {
      useAppStore.getState().acknowledgeAnnouncement(current.options.id, {
        version: current.options.version ?? 1,
        appVersion: current.options.appVersion,
        acknowledgedAt: new Date().toISOString(),
      });
    }
    if (result.confirmed) {
      current.options.onConfirm?.(result);
    } else {
      current.options.onDismiss?.();
    }
    current.resolve(result);
  },
  clearAll: () => {
    const pending = get().queue;
    set({ queue: [] });
    for (const item of pending) {
      item.options.onDismiss?.();
      item.resolve({ shown: true, confirmed: false, skipped: true });
    }
  },
}));

/**
 * Unified imperative entry point for showing a local announcement / notice / risk modal.
 */
export function showAnnouncement(options: AnnouncementOptions): Promise<AnnouncementResult> {
  return useAnnouncementStore.getState().enqueue(options);
}

/**
 * Open the offline built-in legal & privacy policy viewer via the shared announcement module.
 */
export function showLegalPoliciesModal(
  language?: string,
  initialTab: LegalDocId = 'user-agreement',
): Promise<AnnouncementResult> {
  const effectiveLang = language ?? useAppStore.getState().language;
  const docs = getOfflineLegalDocuments(effectiveLang);
  const labelMap: Record<LegalDocId, string> = {
    'user-agreement': i18n.t('firstRun.consentTabAgreement'),
    'risk-disclaimer': i18n.t('firstRun.consentTabRisk'),
    'privacy-policy': i18n.t('firstRun.consentTabPrivacy'),
  };
  return showAnnouncement({
    id: 'legal-policies-viewer',
    version: CURRENT_CONSENT_POLICY_VERSION,
    type: 'info',
    title: i18n.t('settings.viewLegalPolicies'),
    subtitle: i18n.t('settings.viewLegalPoliciesHint', {
      version: CURRENT_CONSENT_POLICY_VERSION,
    }),
    tabs: docs.map((doc) => ({
      id: doc.id,
      label: labelMap[doc.id],
      html: renderLegalMarkdownToHtml(doc.markdown, effectiveLang),
    })),
    initialTabId: initialTab,
    displayPolicy: 'always',
    allowSkip: true,
    requireConfirmation: false,
    width: 720,
    confirmLabel: i18n.t('announcement.close'),
    onInternalLinkClick: (href, setActiveTab) => {
      const target = resolveLegalDocLink(href);
      if (target) {
        setActiveTab(target);
        return true;
      }
      return false;
    },
  });
}
