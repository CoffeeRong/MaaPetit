import type { ComponentPropsWithRef } from 'react';
import clsx from 'clsx';
import { Search, X } from 'lucide-react';

type SearchInputProps = Omit<ComponentPropsWithRef<'input'>, 'type' | 'size' | 'value' | 'onChange'> & {
  type?: 'text' | 'search';
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
  compact?: boolean;
  clear?: { label: string; onClick: () => void };
};

export function SearchInput({
  className, value, placeholder, onChange, clear, compact = true, type = 'search', ...props
}: SearchInputProps) {
  return (
    <div className={clsx('relative h-fit min-w-0', className)}>
      <input
        type={type}
        value={value}
        placeholder={placeholder}
        aria-label={placeholder}
        {...props}
        onChange={event => onChange(event.currentTarget.value)}
        className={clsx(
          'mp-input mp-search-field block w-full placeholder:text-text-secondary placeholder:opacity-100',
          compact && 'mp-control-sm',
          clear && value && 'mp-input-with-action',
        )}
      />
      <Search aria-hidden="true" size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-muted" />
      {clear && value && (
        <button
          type="button"
          aria-label={clear.label}
          disabled={props.disabled}
          onClick={event => {
            event.currentTarget.parentElement?.querySelector('input')?.focus();
            clear.onClick();
          }}
          className="absolute right-1 top-1/2 -translate-y-1/2 grid size-6 place-items-center rounded-sm text-text-secondary hover:bg-bg-hover hover:text-text-primary"
        >
          <X size={14} />
        </button>
      )}
    </div>
  );
}
