import { useRef } from 'react';
import { Download } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { PdfOptions } from '@/lib/api';

type Props = {
  disabled: boolean;
  busy: boolean;
  onExport: (options: PdfOptions) => void;
};

export function PdfExportButton({ disabled, busy, onExport }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  return (
    <>
      <Button type="button" size="sm" disabled={disabled} onClick={() => dialog.current?.showModal()}>
        <Download className="size-3.5" />{busy ? '导出中…' : 'PDF'}
      </Button>
      <dialog ref={dialog} aria-label="PDF 导出设置" className="m-auto w-[min(92vw,400px)] rounded-2xl bg-white p-6 text-slate-900 shadow-xl backdrop:bg-slate-950/40 dark:bg-slate-900 dark:text-white">
        <form className="grid gap-4 text-sm [&_select]:rounded-lg [&_select]:border [&_select]:bg-white [&_select]:p-2 dark:[&_select]:bg-slate-800"
          onSubmit={(event) => {
            event.preventDefault();
            const data = new FormData(event.currentTarget);
            dialog.current?.close();
            onExport({
              pdfFont: data.get('font') === 'wenkai' ? 'wenkai' : 'sans',
              pdfSize: Number(data.get('size')) || undefined,
              pdfMargin: Number(data.get('margin')),
            });
          }}>
          <header>
            <h2 className="text-lg font-semibold">PDF 导出设置</h2>
            <p className="mt-1 text-xs text-slate-500">A4 纸张 · 嵌入中文字体 · 正文可复制</p>
          </header>
          <label className="grid gap-1.5">字体
            <select name="font">
              <option value="sans">黑体（Droid Sans）</option>
              <option value="wenkai">霞鹜文楷</option>
            </select>
          </label>
          <label className="grid gap-1.5">正文字号
            <select name="size" defaultValue="">
              <option value="10">10 pt</option>
              <option value="">10.5 pt（默认）</option>
              <option value="11">11 pt</option>
              <option value="12">12 pt</option>
            </select>
          </label>
          <label className="grid gap-1.5">页边距
            <select name="margin" defaultValue="18">
              <option value="12">紧凑 · 12 mm</option>
              <option value="18">标准 · 18 mm</option>
              <option value="24">宽松 · 24 mm</option>
            </select>
          </label>
          <div className="mt-2 flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => dialog.current?.close()}>取消</Button>
            <Button type="submit" disabled={disabled}>下载 PDF</Button>
          </div>
        </form>
      </dialog>
    </>
  );
}
