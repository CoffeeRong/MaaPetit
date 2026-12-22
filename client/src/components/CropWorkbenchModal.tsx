import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Sprout, X } from 'lucide-react';
import clsx from 'clsx';
import { CROP_CATALOG } from '@/utils/cropPlanting';
import type { FlowerColorId, FlowerFamilyId } from '@/utils/flowerHybrid';
import { PageFrame, PageHeader, PageHeaderTabs } from './ui/PageFrame';
import { useModalFocusTrap } from './ui/Modal';
import { WorkbenchModalShell } from './ui/WorkbenchModalShell';
import { DialogFrame } from './ui/DialogFrame';
import { AlbumControls } from './handbook/AlbumControls';
import { CropHandbookDetail } from './handbook/CropHandbookDetail';
import { HandbookBack, HandbookProgressPill, WorkbenchNavigationBack } from './handbook/HandbookUI';
import { CropCatalog, useCatalogFilters } from './cropWorkbench/CropCatalog';
import { RadiantPanel, useRadiantInputs } from './cropWorkbench/RadiantPanel';
import { FertilizerPanel, useFertilizerInputs } from './cropWorkbench/FertilizerPanel';
import { MarketPanel, useMarketInputs } from './cropWorkbench/MarketPanel';
import { useCropLabels } from './cropWorkbench/useCropLabels';
import { useCropProgress } from './cropWorkbench/useCropProgress';

const CROP_BY_SEED = new Map(CROP_CATALOG.map(crop => [crop.seedId, crop]));

export type CropWorkbenchTab = 'handbook' | 'radiant' | 'fertilizer' | 'market';

export interface CropWorkbenchModalProps {
  open: boolean;
  onClose: () => void;
  navigationBack?: () => void;
  variant?: 'modal' | 'page';
  backBanner?: ReactNode;
  initialTab?: CropWorkbenchTab;
  initialCropSeedId?: number | null;
  jumpSeq?: number;
  onJumpToRecipe?: (id: string) => void;
  onJumpToFlower?: (family: FlowerFamilyId, color: FlowerColorId) => void;
}

export function CropWorkbenchModal({
  open,
  onClose,
  navigationBack,
  variant = 'modal',
  backBanner,
  initialTab = 'radiant',
  initialCropSeedId,
  jumpSeq,
  onJumpToFlower,
  onJumpToRecipe,
}: CropWorkbenchModalProps) {
  const { t, cropName } = useCropLabels();
  const isPage = variant === 'page';
  const dialog = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const [detailSeed, setDetailSeed] = useState(initialCropSeedId ?? null);
  const detailCrop = detailSeed == null ? undefined : CROP_BY_SEED.get(detailSeed);
  useModalFocusTrap({
    active: open && !isPage,
    containerRef: dialog,
    onEscape: detailCrop ? () => setDetailSeed(null) : navigationBack ?? onClose,
  });
  const [tab, setTab] = useState<CropWorkbenchTab>(detailCrop ? 'handbook' : initialTab);
  // 切换页签或跳到其他工作台时只保留输入，面板及其浮层随视图卸载。
  const filters = useCatalogFilters();
  const radiant = useRadiantInputs();
  const fertilizer = useFertilizerInputs();
  const market = useMarketInputs();
  const cropProgress = useCropProgress(open);
  const {
    ownedFruits, totalFruitsCount, plantingLevel, pityCount, saveFailed, toggleOwnedFruit, setLevel, setPity,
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
  const progress = (
    <HandbookProgressPill label={t('handbook.fruitIndexPill')} current={ownedFruits.size} total={totalFruitsCount} />
  );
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
          backBanner={backBanner}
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
      {saveFailed && (
        <p role="alert" className="shrink-0 border-b border-warning/30 bg-warning/10 px-6 py-2 text-sm text-text-primary">
          {t('common.workbenchSaveFailed')}
        </p>
      )}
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
          <FertilizerPanel inputs={fertilizer} plantingLevel={plantingLevel} onLevelChange={setLevel} />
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
