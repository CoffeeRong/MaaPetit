import i18n from '@/i18n';
import { maskUid } from '@/utils/uid';

/**
 * What an account is called where the player is told of one: in a question, a message or the log. The middle of its UID is masked, for he may send a picture of
 * that to somebody. The sidebar uses the same masked label.
 */
export function accountName(account: string, style: 'full' | 'compact' = 'full'): string {
  if (!account.startsWith('CN:')) return i18n.t('cookingWorkbench.accountDefault');
  const uid = maskUid(account.slice(3));
  return style === 'compact' ? uid : i18n.t('cookingWorkbench.accountUid', { uid });
}
