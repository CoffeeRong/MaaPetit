import { useOldMarksNotice } from '@/components/items/oldMarksNotice';
import { useTabEntry } from '@/components/ui/useTabEntry';
import { useEffect, useRef, useState } from 'react';
import { Sprout, X } from 'lucide-react';
import clsx from 'clsx';
import { CROP_CATALOG } from '@/catalog/cropPlanting';
import type { FlowerColorId, FlowerFamilyId } from '@/catalog/flowerHybrid';
import { PageFrame, PageHeader, PageHeaderTabs } from '@/components/ui/PageFrame';
import { useModalFocusTrap } from '@/components/ui/Modal';
import { WorkbenchModalShell } from '@/components/ui/WorkbenchModalShell';
import { PageNotices } from '@/components/ui/PageNotices';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { AlbumControls } from '@/components/items/AlbumControls';
import { CropHandbookDetail } from './CropHandbookDetail';
import { HandbookBack, HandbookProgressPill, WorkbenchNavigationBack } from '@/components/ui/HandbookUI';
import { CropCatalog, useCatalogFilters } from './CropCatalog';
import { RadiantPanel, useRadiantInputs } from './RadiantPanel';
import { FertilizerPanel, useFertilizerInputs } from './FertilizerPanel';
import { MarketPanel, useMarketInputs } from './MarketPanel';
import { useCropLabels } from './useCropLabels';
import { useCropProgress } from './useCropProgress';

const CROP_BY_SEED = new Map(CROP_CATALOG.map(crop => [crop.seedId, crop]));

export type CropWorkbenchTab = 'handbook' | 'radiant' | 'fertilizer' | 'market';

export interface CropWorkbenchModalProps {
  open: boolean;
  onClose: () => void;
  navigationBack?: () => void;
  variant?: 'modal' | 'page';
  initialTab?: CropWorkbenchTab;
  initialCropSeedId?: number | null;
  jumpSeq?: number;
  onOpenAssist?: () => void;
  onJumpToRecipe?: (id: string) => void;
  onJumpToFlower?: (family: FlowerFamilyId, color: FlowerColorId) => void;
}

export function CropWorkbenchModal({
  open,
  onClose,
  navigationBack,
  variant = 'modal',
  initialTab = 'radiant',
  initialCropSeedId,
  jumpSeq,
  onJumpToFlower,
  onJumpToRecipe,
  onOpenAssist,
}: CropWorkbenchModalProps) {
  const { t, cropName } = useCropLabels();
  const oldMarks = useOldMarksNotice();
  const isPage = variant === 'page';
  const dialog = useRef<HTMLDivElement>(null);
  const [detailSeed, setDetailSeed] = useState(initialCropSeedId ?? null);
  const detailCrop = detailSeed == null ? undefined : CROP_BY_SEED.get(detailSeed);
  useModalFocusTrap({
    active: open && !isPage,
    containerRef: dialog,
    onEscape: detailCrop ? () => setDetailSeed(null) : navigationBack ?? onClose,
  });
  const [tab, setTab] = useState<CropWorkbenchTab>(detailCrop ? 'handbook' : initialTab);
  const body = useTabEntry(isPage ? tab : undefined);
  // 切换页签或跳到其他工作台时只保留输入，面板及其浮层随视图卸载。
  const filters = useCatalogFilters();
  const radiant = useRadiantInputs();
  const fertilizer = useFertilizerInputs();
  const market = useMarketInputs();
  const cropProgress = useCropProgress(open);
  const {
    ownedFruits, totalFruitsCount, plantingLevel, pityCount, notice, toggleOwnedFruit, setLevel, setPity,
  } = cropProgress;

  const lastJump = useRef(0);
  const initializedModal = useRef(false);
  useEffect(() => {
    if (!open) return;
    if (isPage && jumpSeq !== undefined) {
      if (jumpSeq === 0 || lastJump.current === jumpSeq) return;
      lastJump.current = jumpSeq;
    } else if (!isPage) {
      if (initializedModal.current) return;
      initializedModal.current = true;
    }
    setDetailSeed(initialCropSeedId ?? null);
    setTab(initialCropSeedId && CROP_BY_SEED.has(initialCropSeedId) ? 'handbook' : initialTab);
  }, [open, isPage, jumpSeq, initialTab, initialCropSeedId]);

  useEffect(() => {
    if (!isPage && body.current) body.current.scrollTop = 0;
  }, [isPage, tab, detailSeed]);

  if (!open) return null;

  function selectTab(next: CropWorkbenchTab) {
    setDetailSeed(null);
    setTab(next);
  }

  const tabs = [
    { id: 'handbook', content: t('cropWorkbench.tabCodex') },
    { id: 'radiant', content: t('cropWorkbench.tabRadiant') },
    { id: 'fertilizer', content: t('cropWorkbench.tabFertilizer') },
    { id: 'market', content: t('cropWorkbench.tabMarket') },
  ] as const;
  const navigation = (
    <PageHeaderTabs
      overflowLabel={t('common.more')}
      ariaLabel={t('cropWorkbench.title')}
      activeId={tab}
      items={tabs.map(item => ({ ...item, ariaLabel: item.content }))}
      layoutKey={tabs.map(item => item.content).join('|')}
      onSelect={selectTab}
    />
  );
  const progress = <HandbookProgressPill label={t('handbook.fruitIndexPill')} current={ownedFruits && ownedFruits.size} total={totalFruitsCount} />;
  const detail = detailCrop && (
    <CropHandbookDetail
      key={detailCrop.seedId}
      crop={detailCrop}
      owned={ownedFruits}
      onToggle={toggleOwnedFruit}
      onRecipe={onJumpToRecipe}
      onRadiant={() => {
        radiant.onSelect(detailCrop, 0);
        selectTab('radiant');
      }}
    />
  );
  const active = !isPage && detailCrop ? null : tab;
  const workbenchContent = (
    <>
      {isPage ? (
        <PageHeader
          title={t('redesign.nav.crop')}
          navigation={navigation}
          context={progress}
          actions={<AlbumControls />}
        />
      ) : (
        <header className="shrink-0 border-b border-border bg-bg-secondary px-4 sm:px-6 pt-3 pb-2 space-y-2">
          <div className="flex items-center gap-2">
            {navigationBack && <WorkbenchNavigationBack onBack={navigationBack} />}
            <Sprout className="h-5 w-5 shrink-0 text-accent" />
            <h2 className="min-w-0 flex-1 truncate text-base font-bold text-text-primary">
              {t('cropWorkbench.title')}
            </h2>
            <div className="hidden sm:flex">{progress}</div>
            <button type="button" onClick={onClose} aria-label={t('cropWorkbench.closeAria')}
              className="rounded-lg p-2 text-text-secondary hover:bg-bg-hover hover:text-text-primary">
              <X className="h-5 w-5" />
            </button>
          </div>
          {navigation}
        </header>
      )}
      <PageNotices notices={[notice, oldMarks]} className={isPage ? undefined : 'px-6 text-sm'} />
      <div ref={body} className={clsx(
        isPage ? 'grow shrink-0' : 'flex-1 min-h-0 overflow-y-auto',
        'min-w-0 px-[var(--mp-page-gutter,24px)] py-4',
      )}>
        {!isPage && detail && <div>
          <HandbookBack onBack={() => setDetailSeed(null)} />
          {detail}
        </div>}
        {active === 'handbook' && (
          <CropCatalog filters={filters} progress={cropProgress} onDetail={setDetailSeed} />
        )}
        {active === 'radiant' && (
          <RadiantPanel
            inputs={radiant}
            ownedFruits={ownedFruits}
            pityCount={pityCount}
            onPityChange={setPity}
            onDetail={setDetailSeed}
            onJumpToFlower={onJumpToFlower}
          />
        )}
        {active === 'fertilizer' && (
          <FertilizerPanel
            inputs={fertilizer}
            plantingLevel={plantingLevel}
            onLevelChange={setLevel}
            onClose={onClose}
            onOpenAssist={onOpenAssist}
          />
        )}
        {active === 'market' && <MarketPanel inputs={market} />}
      </div>
      {isPage && detailCrop && (
        <DialogFrame open onClose={() => setDetailSeed(null)} title={cropName(detailCrop)} width={760}
          closeLabel={t('common.close')}>
          {detail}
        </DialogFrame>
      )}
    </>
  );

  return isPage ? (
    <PageFrame scrollKey={tab}>{workbenchContent}</PageFrame>
  ) : (
    <WorkbenchModalShell title={t('cropWorkbench.title')} onClose={onClose} dialogRef={dialog}>
      {workbenchContent}
    </WorkbenchModalShell>
  );
}
