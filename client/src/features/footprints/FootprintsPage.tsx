import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { BookOpen, CircleCheck, EyeOff, ScanLine } from 'lucide-react';
import type { PageProps } from '@/components/shell/pages';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { HandbookLayoutToggle, HandbookModal, HandbookEmpty, HandbookSearch, HandbookTabLabel, HandbookViewButton, type HandbookLayout } from '@/components/ui/HandbookUI';
import { ProgressSummary } from '@/components/ui/StatusBadge';
import { SortControl } from '@/components/ui/SortControl';
import { ScanControls } from '@/components/items/ScanControls';
import { HandbookFilters, type Field } from '@/components/items/HandbookFilters';
import { HandbookProgress } from '@/components/items/HandbookProgress';
import { footprints, stageCount } from '@/catalog/footprints';
import { useRecordNotice } from '@/records/account/store';
import { emptySelection, replaceRow } from '@/records/handbookFilters';
import { browseFootprints, catalogOrders, changeFootprintFilters, footprintView, roads, totalReward, type CatalogOrder } from '@/records/footprintBrowse';
import { journalOf, orders, type Row } from '@/records/footprints';
import { useFootprints } from '@/records/footprints/store';
import { resumeFootprintScan, startFootprintScan, stopFootprintScan, useFootprintScan } from '@/flows/footprintScan';
import { timeText } from '@/utils/uiText';
import { FootprintCard, GroupIcon, Reward } from './FootprintCard';

type Layout = HandbookLayout | 'groups';

function Details({ row, close }: { row: Row; close: () => void }) {
  const { t } = useTranslation();
  const { item, card, status } = row;
  return <DialogFrame open onClose={close} closeLabel={t('common.close')} title={item.title} width={510}
    description={[item.road, item.group, item.metric].join(' · ')}>
    <div className="space-y-3 text-body text-text-primary">
      <div className="flex flex-wrap items-center gap-2">
        <b>{t('footprints.status.' + status)}</b>
        {card && <span>{t('footprints.cleared', { count: card.cleared })}</span>}
        {card?.current != null && <span>{t('footprints.value', { count: card.current })}</span>}
        {card?.stamp && <span>{card.stamp}</span>}
      </div>
      <table className="w-full text-left tabular-nums">
        <thead className="text-caption text-text-secondary"><tr>
          <th>{t('footprints.level')}</th><th>{t('footprints.target')}</th><th>{t('footprints.prize')}</th>
        </tr></thead>
        <tbody>{item.tiers.map(level => <tr key={level.tier} className={`border-t border-border ${card?.stage === level.tier ? 'bg-[var(--mp-accent-soft)]' : ''}`}>
          <td className="px-1 py-2">{level.tier} {level.tier <= (card?.cleared ?? 0) && <CircleCheck size={14} className="inline text-success" />}</td>
          <td>{level.target}</td><td><Reward points={level.footprints} luca={level.luca} /></td>
        </tr>)}</tbody>
        <tfoot className="border-t border-border font-semibold">
          <tr>
            <th scope="row" colSpan={2} className="px-1 py-2">{t('footprints.sum')}</th>
            <td><Reward {...totalReward(row)} /></td>
          </tr>
        </tfoot>
      </table>
      {card && <p className="text-caption text-text-secondary">{t('footprints.readAt', { time: timeText(card.at) })}</p>}
      {status === 'ready' && <p>{t('footprints.claimHint')}</p>}
      {(status === 'old' || status === 'review') && <p className="text-warning">{t('footprints.historical')}</p>}
    </div>
  </DialogFrame>;
}

function Scan() {
  return <ScanControls name="footprint-scan" texts="footprints.scan" icon={ScanLine}
    progress={useFootprintScan()} onStart={startFootprintScan} onResume={resumeFootprintScan} onStop={stopFootprintScan} />;
}

function Progress({ list }: { list: ReturnType<typeof journalOf> }) {
  const { t } = useTranslation();
  const scan = useFootprints(s => s.record?.scan);
  return <HandbookProgress label={t('footprints.progress')} marked={list.totals ? list.stamped : null}
    current={list.totals?.[0] ?? null} total={list.totals?.[1] ?? stageCount}>
    {() => <>
      <div className="grid gap-x-5 gap-y-2 sm:grid-cols-2">
        {list.groups.map(g => <div key={g.number} className="flex items-center gap-2 text-body text-text-primary">
          <span className="grid size-8 place-items-center rounded-lg bg-bg-tertiary text-accent"><GroupIcon group={g.number} /></span>
          <span>{g.name}</span>
          <span className="ml-auto"><ProgressSummary current={g.counts?.[0] ?? null} total={g.counts?.[1] ?? 0} /></span>
        </div>)}
      </div>
      <div className="space-y-1 text-caption text-text-secondary">
        <p>{t('footprints.catalog', { items: footprints.length, stages: stageCount })}
          {scan?.whole && <> · {t('footprints.status.hidden')} {list.count('hidden')}</>}</p>
        <p>{t('footprints.hiddenTip')}</p>
        <p>{t('footprints.lastFull', { time: timeText(scan?.last_full) })}</p>
      </div>
    </>}
  </HandbookProgress>;
}

function Browser({ list, select }: {
  list: ReturnType<typeof journalOf>; select: (key: string) => void;
}) {
  const { t } = useTranslation();
  const book = useFootprints(s => s.record);
  const scan = book?.scan;
  const [selection, setSelection] = useState(emptySelection);
  const [query, setQuery] = useState('');
  const [reveal, setReveal] = useState(false);
  const [layout, setLayout] = useState<Layout>('grid');
  const [sort, setSort] = useState<CatalogOrder>('default');
  const order = book?.sort ?? 'ratio';
  const result = useMemo(() => browseFootprints(list.rows, selection, query, reveal), [list, selection, query, reveal]);
  const { items, rewards } = footprintView(result, order, sort);
  const total = items.length + result.folded;
  const fields: Field[] = [
    { key: 'secret', title: t('footprints.secret'), flag: 'category' },
    { key: 'status', title: t('footprints.states'), quickTags: true, single: true,
      order: result.statuses, label: value => t('footprints.status.' + value) },
    // 按完整目录固定入口，切换路线只隐藏没有匹配项的分组。
    { key: 'group', title: t('footprints.group'), order: list.groups.map(g => g.name), hideEmpty: true },
    { key: 'steps', title: t('footprints.steps'), order: ['1','3','5'], label: count => t('footprints.nStages', { count: Number(count) }) },
    { key: 'points', title: t(result.progress ? 'footprints.nextPoints' : 'footprints.stagePoints'),
      order: result.points ?? ['100','200','300','400','500','800','1000'], hideEmpty: true },
    { key: 'luca', title: t(result.progress ? 'footprints.nextLuca' : 'footprints.stageLuca'),
      order: result.luca ?? ['1','2','3','4','5','8'], hideEmpty: true },
  ];
  const cards = (rows: Row[]) => <div className={layout === 'list' ? '@container flex flex-col gap-2' :
    'grid grid-cols-[repeat(auto-fill,minmax(min(100%,270px),1fr))] gap-3'}>
    {rows.map(row => <FootprintCard row={row} key={row.item.key} select={() => select(row.item.key)}
      layout={layout === 'list' ? 'list' : 'grid'} color={roads.indexOf(row.item.road)} />)}
  </div>;

  return <div className="flex flex-1 flex-col gap-3" data-footprint-browser="catalog">
    <div className="mp-surface space-y-2.5 px-3.5 py-3">
      <HandbookFilters value={selection} result={result} fields={fields} query={query} showGifts={false}
        category={{ key: 'category', title: t('footprints.road'), order: roads,
          allLabel: t('footprints.allRoads'), hideEmpty: false }}
        onChange={(value, key) => setSelection(changeFootprintFilters(value, key))}
        onRestore={({ value, query }) => { setSelection(value); setQuery(query); }}
        toggleProps={{ 'data-footprint-filters-toggle': true }}
        search={<HandbookSearch value={query} onChange={setQuery} placeholder={t('footprints.search')} />}
        tools={<>
          {result.progress ? <SortControl ariaLabel={t('handbook.sortBy')} value={order}
            options={orders.map(value => ({ value, label: t('footprints.order.' + value) }))}
            onChange={value => void useFootprints.getState().change({ sort: value })} />
            : <SortControl ariaLabel={t('handbook.sortBy')} value={sort} onChange={setSort}
              options={catalogOrders.map(value => ({ value, label: t(value === 'default' ? 'handbook.sortDefault' : 'footprints.total.' + value) }))} />}
          <div className="ml-auto flex items-center gap-2">
            {result.canReveal && <button type="button" className="mp-btn mp-btn-sm" aria-pressed={reveal}
              data-footprint-reveal onClick={() => setReveal(!reveal)}>{t(reveal ? 'footprints.hide' : 'footprints.reveal')}</button>}
            <HandbookLayoutToggle value={layout === 'groups' ? null : layout} onChange={setLayout}>
              <HandbookViewButton active={layout === 'groups'} label={t('footprints.groupView')}
                onClick={() => setLayout('groups')}><BookOpen size={14} /></HandbookViewButton>
            </HandbookLayoutToggle>
          </div>
        </>} />
    </div>
    <div className="-mb-1 -mt-1 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-0.5 text-caption text-text-secondary tabular-nums">
      <span>
        {total < footprints.length && <>{t('footprints.found', { count: total })} · </>}
        {rewards && items.length ? t('footprints.nextSum', rewards)
          : t('footprints.catalog', { items: footprints.length, stages: stageCount })}
        {result.folded > 0 && <> · {t('footprints.folded', { count: result.folded })}</>}
      </span>
      {scan ? <span>{t('footprints.readAt', { time: timeText(scan.at) })}</span> : <span>{t('footprints.first')}</span>}
    </div>
    {scan && !scan.whole && <div role="status" className="space-y-1 text-caption text-warning">
      <p>{t('footprints.partial', { count: scan.unclear.length })} · {t('footprints.lastFull', { time: timeText(scan.last_full) })}</p>
      <div className="flex flex-wrap gap-x-3">{list.groups.map(g => <span key={g.number}
        className={g.counts ? 'text-text-secondary' : undefined}>{g.name} {g.counts?.join('/') ?? '—'}</span>)}</div>
    </div>}
    {!items.length ? (
      result.folded ? <HandbookEmpty icon={EyeOff}>{t('footprints.folded', { count: result.folded })}</HandbookEmpty>
        : <HandbookEmpty />
    ) : layout === 'groups' ? <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,235px),1fr))] gap-2">
      {list.groups.map(g => {
        const count = items.filter(row => row.item.group_no === g.number).length;
        return count > 0 && <button className="mp-surface flex items-center gap-3 p-3 text-left hover:border-accent" key={g.number}
          type="button" data-footprint-group={g.number} onClick={() => {
            setSelection(replaceRow(selection, 'group', [g.name])); setLayout('grid');
          }}>
          <span className="grid size-9 place-items-center rounded-lg bg-bg-tertiary text-accent"><GroupIcon group={g.number} size={21} /></span>
          <span><strong className="block text-body">{g.name}</strong>
            <span className="text-caption text-text-secondary">{g.road} · {t('footprints.found', { count })}</span></span>
          {g.counts && <span className="ml-auto text-caption tabular-nums">{g.counts.join('/')}</span>}
        </button>;
      })}
    </div> : cards(items)}
  </div>;
}

export default function FootprintsPage({ open, onClose }: PageProps) {
  const { t } = useTranslation();
  const book = useFootprints(s => s.record);
  const notice = useRecordNotice(useFootprints);
  const [detail, setDetail] = useState('');
  useEffect(() => {
    if (open) void useFootprints.getState().load();
    else setDetail('');
  }, [open]);
  useEffect(() => setDetail(''), [book?.accountKey]);
  const list = useMemo(() => journalOf(book), [book]);
  const chosen = list.rows.find(r => r.item.key === detail);
  const title = t('footprints.title');
  const catalog = t('footprints.catalogTab');
  return <HandbookModal open={open} onClose={onClose} variant="page" title={title} notices={[notice]}
    navigation={<span className="mp-segmented" aria-current="page">
      <span className="mp-segmented-item active !cursor-default"><HandbookTabLabel label={catalog} /></span>
    </span>}
    context={<Progress list={list} />} actions={<Scan />}>
    <Browser list={list} select={setDetail} />
    {chosen && <Details row={chosen} close={() => setDetail('')} />}
  </HandbookModal>;
}
