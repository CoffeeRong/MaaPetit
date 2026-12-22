import { useAnnouncementStore } from '@/stores/announcementStore';
import { AnnouncementModal } from './AnnouncementModal';

/**
 * Global host rendering queued local announcements triggered via `showAnnouncement(...)`.
 */
export function AnnouncementHost() {
  const current = useAnnouncementStore((state) => state.queue[0]);
  const resolveCurrent = useAnnouncementStore((state) => state.resolveCurrent);

  if (!current) return null;

  const { onConfirm: _onConfirm, onDismiss: _onDismiss, ...modalProps } = current.options;

  return (
    <AnnouncementModal
      key={current.key}
      {...modalProps}
      open
      onConfirm={(result) => resolveCurrent(result)}
      onDismiss={() => resolveCurrent({ shown: true, confirmed: false, skipped: true })}
    />
  );
}
