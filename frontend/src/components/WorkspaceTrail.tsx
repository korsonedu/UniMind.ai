import { useState, type CSSProperties } from 'react';
import { t, useLocale } from '@/i18n';
import { CaretRight, Folder } from '@phosphor-icons/react';
import { Link } from 'react-router-dom';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';

export interface TrailCrumb {
  label: string;
  to?: string;
  onClick?: () => void;
}

export function WorkspaceTrail({ title, crumbs }: {
  title: string;
  crumbs: TrailCrumb[];
}) {
  useLocale();
  const [treeOpen, setTreeOpen] = useState(false);
  const visibleCrumbs = crumbs.filter(crumb => crumb.label);
  const hasCollapsed = visibleCrumbs.length > 2;
  const collapsedCrumbs = hasCollapsed ? visibleCrumbs.slice(1, -1) : [];

  const renderCrumb = (crumb: TrailCrumb, key: string | number) => (
    <span className="um-workspace-crumb" key={key}>
      {crumb.to ? (
        <Link to={crumb.to} className="max-w-[160px] sm:max-w-[220px] truncate" title={crumb.label}>
          {crumb.label}
        </Link>
      ) : crumb.onClick ? (
        <button
          type="button"
          onClick={crumb.onClick}
          className="max-w-[160px] sm:max-w-[220px] truncate"
          title={crumb.label}
        >
          {crumb.label}
        </button>
      ) : (
        <span className="max-w-[160px] sm:max-w-[220px] truncate" title={crumb.label}>
          {crumb.label}
        </span>
      )}
      <CaretRight size={12} className="shrink-0" aria-hidden="true" />
    </span>
  );

  return (
    <div className="um-workspace-trail">
      <nav aria-label={t('当前位置')}>
        {hasCollapsed ? (
          <>
            {renderCrumb(visibleCrumbs[0], 'first')}
            <span className="um-workspace-crumb">
              <Popover open={treeOpen} onOpenChange={setTreeOpen}>
                <PopoverTrigger asChild>
                  <button
                    type="button"
                    aria-label={t('展开上级路径')}
                    title={t('展开上级路径')}
                    className="inline-flex items-center justify-center rounded px-1.5 py-0.5 text-xs font-medium tracking-wider leading-none text-muted-foreground hover:bg-secondary hover:text-foreground hover:!no-underline transition-colors"
                  >
                    ···
                  </button>
                </PopoverTrigger>
                <PopoverContent
                  align="start"
                  sideOffset={6}
                  className="w-64 max-w-[calc(100vw-24px)] p-1.5"
                >
                  <div role="list" className="flex flex-col gap-0.5">
                    {collapsedCrumbs.map((crumb, idx) => {
                      const itemStyle: CSSProperties = {
                        paddingLeft: `${idx * 14 + 6}px`,
                        animationDelay: `${idx * 45}ms`,
                      };
                      const itemClass =
                        'um-trail-tree-item flex w-full items-center gap-1.5 rounded-md py-1.5 pr-2 text-left text-xs text-foreground/90 transition-colors hover:bg-secondary hover:text-foreground';
                      const inner = (
                        <>
                          <svg
                            width="12"
                            height="14"
                            viewBox="0 0 12 14"
                            fill="none"
                            aria-hidden="true"
                            className="shrink-0 text-muted-foreground/60"
                          >
                            <path
                              d="M2 0V9H11"
                              stroke="currentColor"
                              strokeWidth="1.35"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                          </svg>
                          <Folder size={14} weight="duotone" className="shrink-0 text-muted-foreground" aria-hidden="true" />
                          <span className="truncate">{crumb.label}</span>
                        </>
                      );
                      if (crumb.to) {
                        return (
                          <div role="listitem" key={`${crumb.label}-${idx}`}>
                            <Link
                              to={crumb.to}
                              className={itemClass}
                              style={itemStyle}
                              onClick={() => setTreeOpen(false)}
                            >
                              {inner}
                            </Link>
                          </div>
                        );
                      }
                      if (crumb.onClick) {
                        return (
                          <div role="listitem" key={`${crumb.label}-${idx}`}>
                            <button
                              type="button"
                              className={itemClass}
                              style={itemStyle}
                              onClick={() => {
                                setTreeOpen(false);
                                crumb.onClick?.();
                              }}
                            >
                              {inner}
                            </button>
                          </div>
                        );
                      }
                      return (
                        <div role="listitem" key={`${crumb.label}-${idx}`}>
                          <span className={`${itemClass} cursor-default hover:bg-transparent`} style={itemStyle}>
                            {inner}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </PopoverContent>
              </Popover>
              <CaretRight size={12} className="shrink-0" aria-hidden="true" />
            </span>
            {renderCrumb(visibleCrumbs[visibleCrumbs.length - 1], 'last')}
          </>
        ) : (
          visibleCrumbs.map((crumb, index) => renderCrumb(crumb, index))
        )}
        <strong aria-current="page" title={title}>{title}</strong>
      </nav>
    </div>
  );
}
