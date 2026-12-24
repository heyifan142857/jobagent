import { Label } from './ui/label';
import { Textarea } from './ui/textarea';

export function ResumeNotes({
  value,
  onChange,
  onRemove,
}: {
  value: string;
  onChange: (text: string) => void;
  onRemove?: () => void;
}) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <Label htmlFor="resume-notes">简历内容或补充说明</Label>
        {onRemove && (
          <button type="button" className="text-sm text-slate-600 hover:underline" onClick={onRemove}>
            移除简历
          </button>
        )}
      </div>
      <Textarea
        id="resume-notes"
        rows={6}
        placeholder="可直接粘贴简历，或补充文件中未提到的技能、项目经历和成果。"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}
