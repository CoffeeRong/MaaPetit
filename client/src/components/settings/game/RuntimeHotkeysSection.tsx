import { useTranslation } from 'react-i18next';
import { TaskSettingsSection } from './TaskSettingsSection';
import { HotkeySection } from './HotkeySection';
export function RuntimeHotkeysSection() {
  const { t } = useTranslation();
  return (
    <section id="section-runtime-hotkeys" className="space-y-4">
      <h2 className="text-base font-bold text-text-primary">{t('settings.nav.runtimeHotkeys')}</h2>
      <TaskSettingsSection sectionNames={['task_behavior']} />
      <HotkeySection embedded />
      <TaskSettingsSection sectionNames={['game_keys', 'pickup_assist']} />
    </section>
  );
}
