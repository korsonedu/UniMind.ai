import type { RefObject } from 'react';
import { X } from '@phosphor-icons/react';
import { t } from '@/i18n';

export function SearchClear({ value, onClear, input }: {
  value: string; onClear: () => void; input: RefObject<HTMLInputElement | null>;
}) {
  return <button type="button" className="um-search-clear" disabled={!value} aria-hidden={!value || undefined}
    data-visible={!!value} aria-label={t('清除搜索')} onClick={() => { onClear(); input.current?.focus(); }}>
    <X size={14} aria-hidden="true" />
  </button>;
}
