import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Download, Upload } from 'lucide-react';
import { toast } from 'sonner';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { importTextFile, exportTextFile } from '@/services/textFiles';
import { parseStepFile, type MovementStep } from '@/tasks';

export function MovementStepFiles({ steps, disabled, invalid, save }: {
  steps: MovementStep[];
  disabled: boolean;
  invalid: boolean;
  save: (next: MovementStep[]) => void;
}) {
  const { t } = useTranslation();
  const [pending, setPending] = useState<MovementStep[] | null>(null);
  const [busy, setBusy] = useState(false);

  async function transfer(read: boolean) {
    setBusy(true);
    try {
      if (read) {
        const text = await importTextFile('json');
        if (text === null) return;
        const parsed = parseStepFile(text);
        if (!parsed) toast.error(t('movementSteps.badFile'));
        else setPending(parsed);
      } else {
        await exportTextFile('MaaPetit-steps', JSON.stringify(steps, null, 2), 'json');
      }
    } catch {
      toast.error(t(read ? 'movementSteps.badFile' : 'preset.exportFileFailed'));
    } finally {
      setBusy(false);
    }
  }

  function apply(append: boolean) {
    if (!pending || disabled) return;
    save(append ? [...steps, ...pending] : pending);
    setPending(null);
  }

  const style = 'inline-flex min-h-9 items-center gap-1 rounded-lg px-2 text-sm text-text-secondary hover:bg-bg-hover disabled:opacity-40';
  return <>
    <button type="button" className={style} disabled={disabled || busy} onClick={() => void transfer(true)}>
      <Upload size={15} />{t('movementSteps.importSteps')}
    </button>
    <button type="button" className={style} disabled={busy || invalid || !steps.length} onClick={() => void transfer(false)}>
      <Download size={15} />{t('movementSteps.exportSteps')}
    </button>
    <ConfirmDialog open={!!pending} title={t('movementSteps.importSteps')}
      message={t('movementSteps.importCount', { count: pending?.length ?? 0 })}
      confirmText={t('movementSteps.append')} confirmDisabled={disabled}
      secondaryConfirmText={steps.length ? t('movementSteps.replace') : undefined}
      secondaryConfirmDisabled={disabled} secondaryDestructive
      cancelText={t('common.cancel')} onCancel={() => setPending(null)}
      onConfirm={() => apply(true)} onSecondaryConfirm={() => apply(false)} />
  </>;
}
