import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { undoToast } from '@/components/ui/undoToast';
import type { Marked } from '@/records/marks';
import { notifyToast } from '@/utils/notifyToast';

export interface HandbookBatchMarkButtonProps {
  ids: readonly string[];
  /** 还不知道标了哪些时不能点 */
  owned: Marked;
  /** 保存失败返回 false。需要恢复原状态的返回撤销方法，其余成功返回 true。 */
  onApply: (ids: readonly string[], checked: boolean) => Promise<boolean | (() => Promise<boolean>)>;
  clearMessage?: (count: number) => string;
  className?: string;
  showWhenEmpty?: boolean;
  /** ids 还没跟上屏幕上的筛选条件（搜索结果还在更新）时不能点 */
  pending?: boolean;
}

export function HandbookBatchMarkButton({
  ids,
  owned,
  onApply,
  clearMessage,
  className,
  showWhenEmpty = false,
  pending = false,
}: HandbookBatchMarkButtonProps) {
  const { t } = useTranslation();
  const [pendingClearIds, setPendingClearIds] = useState<string[] | null>(null);
  const onApplyRef = useRef(onApply);
  const ownedRef = useRef(owned);
  const dismissRef = useRef(() => {});
  const here = useRef(true);

  onApplyRef.current = onApply;
  ownedRef.current = owned;

  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
      dismissRef.current();
    };
  }, []);

  const uniqueIds = useMemo(() => Array.from(new Set(ids)), [ids]);
  const allOwned = uniqueIds.length > 0 && owned !== null && uniqueIds.every((id) => owned.has(id));

  /** 改掉这些，存下了才提示，提示里能撤销；上一次的提示收起来 */
  const apply = async (changed: readonly string[], checked: boolean) => {
    const count = changed.length;
    // 撤销用的也是现在这个：过一会儿页面上可能已经是另一个账号的标记
    const applyNow = onApplyRef.current;
    dismissRef.current();
    const saved = await applyNow(changed, checked);
    if (!saved || !here.current) return;
    const undo = typeof saved === 'function' ? saved : () => applyNow(changed, !checked);
    dismissRef.current = undoToast(t(checked ? 'handbook.batchMarkedToast' : 'handbook.batchClearedToast', { count }), async () => {
      if (await undo()) notifyToast('info', t('handbook.batchUndoneToast', { count }));
    }, t);
  };

  const handleClick = () => {
    if (uniqueIds.length === 0 || !owned) return;

    if (!allOwned) {
      void apply(uniqueIds.filter((id) => !owned.has(id)), true);
      return;
    }

    setPendingClearIds(uniqueIds);
  };

  const handleConfirmClear = () => {
    const targetIds = (pendingClearIds ?? []).filter((id) => ownedRef.current?.has(id));
    setPendingClearIds(null);
    if (targetIds.length > 0) void apply(targetIds, false);
  };

  const shouldRenderButton = showWhenEmpty || uniqueIds.length > 0;

  return (
    <>
      {shouldRenderButton && (
        <button
          type="button"
          data-testid="handbook-batch-mark-btn"
          data-batch-action={allOwned ? 'clear' : 'mark'}
          disabled={pending || owned === null || uniqueIds.length === 0}
          data-mp-tooltip={
            uniqueIds.length > 0
              ? t(allOwned ? 'handbook.unmarkAllTip' : 'handbook.markAllTip', {
                  count: uniqueIds.length,
                })
              : undefined
          }
          className={clsx(
            'mp-btn mp-btn-sm',
            allOwned && 'border-error/40 text-error hover:bg-error/10',
            className,
          )}
          onClick={handleClick}
        >
          {t(allOwned ? 'handbook.unmarkAll' : 'handbook.markAll', { count: uniqueIds.length })}
        </button>
      )}
      <ConfirmDialog
        open={pendingClearIds !== null}
        title={t('handbook.batchClearConfirmTitle')}
        message={clearMessage?.(pendingClearIds?.length ?? 0) ?? t('handbook.batchClearConfirmMessage', {
          count: pendingClearIds?.length ?? 0,
        })}
        confirmText={t('handbook.batchClearConfirmAction', {
          count: pendingClearIds?.length ?? 0,
        })}
        cancelText={t('common.cancel')}
        destructive
        confirmOnEnter={false}
        onConfirm={handleConfirmClear}
        onCancel={() => setPendingClearIds(null)}
      />
    </>
  );
}
