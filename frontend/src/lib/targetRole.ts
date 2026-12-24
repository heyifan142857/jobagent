/**
 * 清洗目标岗位字符串：补全不匹配的半角/全角圆括号，避免检索与展示出现「前端工程师(React」类截断。
 */
export function normalizeTargetRole(raw: string | undefined | null): string {
  const s = String(raw ?? '').trim();
  if (!s) {
    return s;
  }
  const forCount = s.replace(/（/g, '(').replace(/）/g, ')');
  const opens = (forCount.match(/\(/g) ?? []).length;
  const closes = (forCount.match(/\)/g) ?? []).length;
  if (opens > closes) {
    return `${s}${')'.repeat(opens - closes)}`;
  }
  return s;
}
