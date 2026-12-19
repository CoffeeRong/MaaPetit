import { useTranslation } from 'react-i18next';
import { isTauri } from '@/utils/paths';
import { WebServerSection } from '../WebServerSection';
import { AiAssistantSection } from '../AiAssistantSection';
import { BotControlCard } from './BotControlCard';
export function RemoteAccessSection() {
  const { t } = useTranslation();
  return (
    <section className="space-y-4" id="section-remote">
      <h2 className="text-base font-bold text-text-primary">{t('settings.nav.remote')}</h2>
      <WebServerSection compact />
      <BotControlCard />
      {isTauri() && <AiAssistantSection embedded />}
    </section>
  );
}
