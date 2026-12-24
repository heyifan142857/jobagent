const STORAGE_KEY = 'jobagent:interview:openingHistory';

export function readInterviewOpeningHistory(): string[] {
  try {
    const raw = typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(STORAGE_KEY) : null;
    if (!raw) {
      return [];
    }
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed.filter((x): x is string => typeof x === 'string' && Boolean(x.trim()));
  } catch {
    return [];
  }
}

/** 记录本场及近期模拟面试出现过的「开场第一问」，再次开始时传给 avoidFirstQuestions。 */
export function appendInterviewOpeningQuestion(question: string): void {
  const q = question.trim();
  if (!q || typeof sessionStorage === 'undefined') {
    return;
  }
  const cur = readInterviewOpeningHistory();
  if (cur.some((x) => x === q)) {
    return;
  }
  const next = [...cur, q].slice(-15);
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore
  }
}
