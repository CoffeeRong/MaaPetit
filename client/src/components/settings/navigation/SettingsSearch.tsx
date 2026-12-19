import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { SearchInput } from '@/components/ui/SearchInput';
import { searchSettings } from './index';

interface Props {
  desktop: boolean;
  updates: boolean;
  onSelect: (target: string) => void;
}

export function SettingsSearch({ desktop, updates, onSelect }: Props) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const results = searchSettings(desktop, updates, query, t);
  const clear = () => setQuery('');
  function choose(target: string) {
    clear();
    onSelect(target);
  }

  return (
    <div
      className="relative w-[38vw] max-w-64"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) clear();
      }}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && query && !event.nativeEvent.isComposing) {
          event.stopPropagation();
          clear();
        }
      }}
    >
      <SearchInput
        value={query}
        placeholder={t('settings.searchPlaceholder')}
        onChange={setQuery}
        clear={{ label: t('settings.clearSearch'), onClick: clear }}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing || !results.length) return;
          if (event.key === 'Enter') choose(results[0].target);
        }}
      />
      {query.trim() && (
        <div className="absolute right-0 top-full mt-1 max-h-[55vh] w-[min(18rem,80vw)] overflow-y-auto rounded-panel border border-border-strong bg-bg-elevated p-1 shadow-[var(--mp-shadow-popover)]">
          {!results.length && (
            <p role="status" className="p-2 text-sm text-text-secondary">{t('settings.searchEmpty')}</p>
          )}
          {results.map(({ key, label, section, target }) => (
            <button
              key={key}
              type="button"
              className="block w-full rounded-md px-3 py-2 text-left text-sm text-text-primary hover:bg-bg-hover focus-visible:bg-bg-hover"
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(target)}
            >
              {label}
              {section !== label && <span className="block text-xs text-text-muted">{section}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
