import { ChevronLeft, ChevronRight } from 'lucide-react';

import { Button } from './ui/button';

/** 每页展示岗位条数（总数量由接口 limit 决定，多页在此切换） */
export const MATCH_LIST_PAGE_SIZE = 5;

export function sliceMatchPage<T>(items: T[], page: number, pageSize: number = MATCH_LIST_PAGE_SIZE): T[] {
  const start = (page - 1) * pageSize;
  return items.slice(start, start + pageSize);
}

export function matchListPageCount(totalItems: number, pageSize: number = MATCH_LIST_PAGE_SIZE): number {
  return Math.max(1, Math.ceil(Math.max(0, totalItems) / pageSize));
}

type Props = {
  page: number;
  totalItems: number;
  pageSize?: number;
  onPageChange: (nextPage: number) => void;
  className?: string;
};

export function MatchListPageBar({ page, totalItems, pageSize = MATCH_LIST_PAGE_SIZE, onPageChange, className }: Props) {
  const pageCount = matchListPageCount(totalItems, pageSize);
  if (totalItems <= pageSize) {
    return (
      <p className={`text-xs text-slate-500 ${className ?? ''}`}>
        共 {totalItems} 条岗位{totalItems > 0 ? '（当前页已展示全部）' : ''}
      </p>
    );
  }

  const start = (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, totalItems);

  return (
    <div className={`flex flex-wrap items-center justify-between gap-3 ${className ?? ''}`}>
      <p className="text-xs text-slate-500">
        第 {start}–{end} 条，共 {totalItems} 条 · 第 {page}/{pageCount} 页
      </p>
      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-8 gap-1 px-2 text-xs"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
        >
          <ChevronLeft className="size-3.5" />
          上一页
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-8 gap-1 px-2 text-xs"
          disabled={page >= pageCount}
          onClick={() => onPageChange(page + 1)}
        >
          下一页
          <ChevronRight className="size-3.5" />
        </Button>
      </div>
    </div>
  );
}
