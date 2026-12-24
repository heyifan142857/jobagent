import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { ResumeAsset } from '@/lib/types';
import { cn } from '@/lib/utils';
import { resumeAssetTitle } from '@/features/resume/utils';
import { Archive, CheckCircle2, RefreshCcw, Trash2 } from 'lucide-react';

type ResumeAssetHistorySectionProps = {
  applyResumeAsset: (asset: ResumeAsset) => void;
  assetActionId: number | null;
  assetsLoading: boolean;
  handleArchiveAsset: (assetId: number) => Promise<void>;
  handleClearAllAssets: () => Promise<void>;
  handleSetDefaultAsset: (assetId: number) => Promise<void>;
  refreshResumeAssets: () => Promise<void>;
  resumeAssets: ResumeAsset[];
  selectedResumeAssetId: number | null;
  clearAllAssetsLoading?: boolean;
};

export function ResumeAssetHistorySection({
  applyResumeAsset,
  assetActionId,
  assetsLoading,
  handleArchiveAsset,
  handleClearAllAssets,
  handleSetDefaultAsset,
  refreshResumeAssets,
  resumeAssets,
  selectedResumeAssetId,
  clearAllAssetsLoading = false,
}: ResumeAssetHistorySectionProps) {
  return (
    <section className="rounded-xl border border-slate-200 bg-slate-50/80 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm font-semibold text-slate-950">历史简历</p>
          <p className="mt-1 text-xs text-slate-500">可载入已上传或已生成的简历版本。</p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="gap-1.5 text-rose-600 hover:border-rose-200 hover:bg-rose-50 dark:text-rose-300 dark:hover:bg-rose-500/10"
            onClick={() => void handleClearAllAssets()}
            disabled={!resumeAssets.length || assetsLoading || clearAllAssetsLoading}
            title="清空简历库中的全部简历"
          >
            <Trash2 className="size-3.5" />
            {clearAllAssetsLoading ? '清空中…' : '清空全部简历'}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void refreshResumeAssets()}
            disabled={assetsLoading || clearAllAssetsLoading}
          >
            <RefreshCcw className="size-4" />
            {assetsLoading ? '刷新中' : '刷新'}
          </Button>
        </div>
      </div>
      <div className="mt-4 grid max-h-80 gap-2 overflow-y-auto pr-1">
        {resumeAssets.length ? (
          resumeAssets.map((asset) => (
            <div
              key={asset.id}
              className={cn(
                'grid gap-3 rounded-2xl border bg-white p-3 md:grid-cols-[1fr_auto]',
                selectedResumeAssetId === asset.id ? 'border-amber-300 bg-amber-50/60' : 'border-slate-200',
              )}
            >
              <button type="button" className="min-w-0 text-left" onClick={() => applyResumeAsset(asset)}>
                <div className="flex flex-wrap items-center gap-2">
                  <p className="truncate text-sm font-medium text-slate-900">{resumeAssetTitle(asset)}</p>
                  {asset.isDefault ? <Badge variant="success">默认</Badge> : null}
                  <Badge variant="secondary">{asset.sourceType === 'GENERATED_OPTIMIZED' ? '优化版' : '上传'}</Badge>
                </div>
                <p className="mt-1 line-clamp-1 text-xs text-slate-500">
                  {asset.targetRole ||
                    asset.targetJobId ||
                    (asset.createdAt ? `创建于 ${asset.createdAt.slice(0, 10)}` : '历史版本')}
                </p>
              </button>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => void handleSetDefaultAsset(asset.id)}
                  disabled={assetActionId === asset.id || asset.isDefault}
                  title="设为默认简历"
                >
                  <CheckCircle2 className="size-4" />
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => void handleArchiveAsset(asset.id)}
                  disabled={assetActionId === asset.id}
                  title="归档简历"
                >
                  <Archive className="size-4" />
                </Button>
              </div>
            </div>
          ))
        ) : (
          <p className="rounded-2xl border border-dashed border-slate-200 bg-white px-3 py-4 text-sm text-slate-400">
            {assetsLoading ? '正在加载历史简历…' : '暂无历史简历'}
          </p>
        )}
      </div>
    </section>
  );
}
