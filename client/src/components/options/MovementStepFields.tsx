import { useTranslation } from 'react-i18next';
import { SearchableSelect } from '@/components/ui/SearchableSelect';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { getInterfaceLangKey } from '@/i18n';
import { lookupInterfaceI18n } from '@/stores/app/interfaceI18n';
import { useAppStore } from '@/stores/appStore';
import {
  alignmentLevels, isAlignment, isChair, isDoor, isRoomAction, isTurn, isWalking,
  movementCells, movementSeconds, toolNames, type Direction, type MovementStep,
} from '@/tasks';

function RoomTarget({ direction, value, disabled, change }: {
  direction: Direction;
  value: string; disabled: boolean; change: (name: string) => void;
}) {
  const { t } = useTranslation();
  const target = useAppStore(state => state.projectInterface?.option?.NpcChat_Target);
  const translations = useAppStore(state => state.interfaceTranslations);
  const langKey = getInterfaceLangKey(useAppStore(state => state.language));
  const options = [{ value: 'any', label: t('movementSteps.anyNeighbor') }];
  if (target && 'cases' in target) {
    for (const item of target.cases) {
      const node = item.pipeline_override?.MaaPetit_NpcChat as {custom_action_param?: {target_mode?: unknown}} | undefined;
      const name = node?.custom_action_param?.target_mode;
      if (typeof name === 'string' && name !== 'custom') {
        options.push({ value: name, label: lookupInterfaceI18n(item.label, langKey, translations) || name });
      }
    }
  }
  if (!options.some(o => o.value === value)) options.push({value, label: value});
  return <SearchableSelect className="w-full min-w-0" ariaLabel={t(`movementSteps.${direction}`)}
    value={value} disabled={disabled} options={options} onChange={change} />;
}

interface Props {
  step: MovementStep;
  index: number;
  disabled: boolean;
  invalid: boolean;
  onChange: (step: MovementStep) => void;
}

export function MovementStepFields({ step, index, disabled, invalid, onChange }: Props) {
  const { t } = useTranslation();
  const [direction, value] = step;
  const change = (next: string) => onChange([direction, next]);

  if (direction === 'switch_tool') {
    return <SelectDropdown className="w-full min-w-0" disabled={disabled} value={value}
      ariaLabel={`${t('movementSteps.tool')} ${index + 1}`} onChange={change}
      options={toolNames.map(name => ({ value: name, label: t(`movementSteps.tool_${name}`) }))} />;
  }
  if (isRoomAction(direction)) {
    return <RoomTarget direction={direction} value={value} disabled={disabled} change={change} />;
  }
  if (isAlignment(direction)) {
    const prefix = direction === 'align_player' ? t('movementSteps.angleStep') + ' ' : '±';
    return <SelectDropdown className="w-full min-w-0" disabled={disabled}
      ariaLabel={`${t('movementSteps.precision')} ${index + 1}`} value={value} onChange={change}
      options={alignmentLevels.map(level => ({
        value: level.value,
        label: `${t(`movementSteps.${level.label}`)} ${prefix}${level[direction]}°`,
      }))} />;
  }
  if (direction === 'fish_forward' || isDoor(direction) || isChair(direction)) {
    const label = direction === 'fish_forward' ? 'untilEmpty' : isDoor(direction) ? 'doorWait' : 'chairDelay';
    return <span className="text-xs text-text-secondary">{t(`movementSteps.${label}`)}</span>;
  }

  const seconds = movementSeconds(step);
  const canMove = isWalking(direction);
  const cells = movementCells(step);
  const control = 'h-9 min-w-0 rounded-lg border border-border bg-bg-secondary px-2 text-text-primary';
  const angle = isTurn(direction);
  return <>
    {canMove && <label className="flex min-w-0 flex-1 items-center gap-1 text-xs text-text-secondary">
      <input className={`${control} w-full tabular-nums text-center aria-invalid:border-error`}
        aria-label={`${t('movementSteps.cells')} ${index + 1}`}
        inputMode="numeric" disabled={disabled} placeholder="—" maxLength={3}
        aria-invalid={cells !== '' && invalid} value={cells}
        onChange={event => {
          const raw = event.target.value;
          if (/^\d*$/.test(raw)) change(raw ? 'cells:' + raw : '');
        }} />
      {t('movementSteps.cells')}
    </label>}
    <label className="flex min-w-0 flex-1 items-center gap-1 text-xs text-text-secondary">
      <input className={`${control} w-full tabular-nums text-center aria-invalid:border-error`}
        aria-label={angle ? t('movementSteps.angle') : t('movementSteps.seconds')}
        inputMode="decimal" aria-invalid={invalid} disabled={disabled || direction === 'off'}
        readOnly={!!cells} value={seconds}
        style={cells ? { color: 'var(--color-text-secondary)', opacity: 0.65, cursor: 'not-allowed', backgroundColor: 'rgba(128,128,128,0.15)' } : undefined}
        onChange={event => {
          if (!cells && !event.target.value.startsWith('cells:')) change(event.target.value);
        }} />
      {angle ? '°' : t('movementSteps.seconds')}
    </label>
  </>;
}
