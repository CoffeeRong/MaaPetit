import { useState } from 'react';
import { Bookmark, Download, FolderOpen, Star, Trash2, Upload } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { IslandSummary } from '@/island/minimapTypes';
import type { RouteEditor } from './useRouteEditor';
import { exportRoute, favoritesKey, importRoute, MAX_FAVORITES, readDraft, saveDraft, type SavedRoute } from './routeDraft';

function readBook(key: string) {
  try {
    const list = JSON.parse(localStorage.getItem(key) ?? '[]');
    if (Array.isArray(list) && list.every((route) => route && typeof route.name === 'string')) {
      return list as SavedRoute[];
    }
  } catch { /* Keep the stored copy intact if it cannot be decoded. */ }
  return null;
}

export default function RouteBook({ island, editor }: { island: IslandSummary; editor: RouteEditor }) {
  const { t } = useTranslation();
  const key = favoritesKey(island.island_id);
  const [name, setName] = useState('');
  const [book, setBook] = useState(() => readBook(key));
  const [message, setMessage] = useState('');
  const [removing, setRemoving] = useState<string>();
  const currentName = name.trim() || t('islandMap.route') + ' ' + ((book?.length ?? 0) + 1);
  const existing = book?.some((route) => route.name === currentName);
  const enabled = editor.draft.goals.length > 0;
  const write = (routes: SavedRoute[]) => {
    try {
      if (routes.length > MAX_FAVORITES) throw new Error('TooManyFavorites');
      localStorage.setItem(key, JSON.stringify(routes));
      setBook(routes);
      setRemoving(undefined);
      setMessage(t('islandMap.copied'));
    } catch (err) { report(err); }
  };
  function report(err: unknown) {
    const code = err instanceof SyntaxError ? 'InvalidRoute' : err instanceof Error ? err.message : String(err);
    setMessage(t('islandMap.' + code, code));
  }
  function load(saved: SavedRoute) {
    try {
      const parsed = readDraft(island, saved);
      editor.edit(parsed.draft);
      setName(parsed.name);
      setMessage(t(parsed.revision === island.map_revision ? 'islandMap.loaded' : 'islandMap.nextMap'));
    } catch (err) { report(err); }
  }
  return (
    <section>
      <h2 className="mb-2"><Bookmark />{t('islandMap.book')}</h2>
      <input className="mb-2 w-full min-w-0" aria-label={t('islandMap.routeName')} value={name}
        maxLength={64} onChange={(e) => setName(e.target.value)} placeholder={t('islandMap.routeName')} />
      <div className="flex flex-wrap gap-1">
        <button disabled={!book || !enabled} onClick={() => book && write([
          saveDraft(island, currentName, editor.draft), ...book.filter((item) => item.name !== currentName),
        ])}><Star />{t(existing ? 'islandMap.replaceFav' : 'islandMap.favorite')}</button>
        <button onClick={() => void importRoute(island).then((route) => { if (route) load(route); }).catch(report)}>
          <Upload />{t('islandMap.import')}</button>
        <button disabled={!enabled} onClick={() => void exportRoute(saveDraft(island, currentName, editor.draft)).catch(report)}>
          <Download />{t('islandMap.export')}</button>
      </div>
      <div className="mt-2 text-xs text-text-secondary" role="status">
        {book ? message || (!book.length && t('islandMap.noSaved')) : t('islandMap.invalidBook')}
      </div>
      {book?.map((saved) => <div className="mt-1 flex gap-1" key={saved.name}>
        <button className="min-w-0 flex-1" title={t('islandMap.load')} onClick={() => load(saved)}>
          <FolderOpen /><span className="flex-1 truncate text-left">{saved.name}</span>
          {saved.revision !== island.map_revision && <span className="text-xs">{t('islandMap.oldMap')}</span>}
        </button>
        <button title={t('islandMap.remove')} onClick={() => {
          if (removing === saved.name) write(book.filter((entry) => entry !== saved));
          else setRemoving(saved.name);
        }}>{removing === saved.name ? t('islandMap.areYouSure') : <Trash2 />}</button>
      </div>)}
    </section>
  );
}
