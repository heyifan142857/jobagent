import type { ResumeReviewItem } from '@/lib/types';

export type ReviewDecision = 'accept' | 'reject' | 'supplement';
export type LocalReviewItem = ResumeReviewItem & { _localKey: string };

export type ReviewEditorState = {
  decisions: Record<string, ReviewDecision>;
  supplementTexts: Record<string, string>;
  showSupplementInput: string | null;
  items: LocalReviewItem[];
};

export type ReviewEditorAction =
  | { type: 'accept' | 'reject' | 'supplementStart'; localKey: string }
  | { type: 'supplementCancel' | 'undoDecision'; localKey: string }
  | { type: 'supplementChange'; localKey: string; text: string }
  | { type: 'supplementApplied'; localKey: string; newItem: ResumeReviewItem }
  | { type: 'itemsSynced'; items: LocalReviewItem[] }
  | { type: 'roundUpdated'; items: LocalReviewItem[]; decisions: Record<string, ReviewDecision> };

export function withLocalKeys(items: ResumeReviewItem[]): LocalReviewItem[] {
  return items.map((item, idx) => ({
    ...item,
    _localKey: item.id ? `${idx}-${item.id}` : `${item.section}-${idx}`,
  }));
}

export function reviewEditorReducer(state: ReviewEditorState, action: ReviewEditorAction): ReviewEditorState {
  switch (action.type) {
    case 'accept':
      return { ...state, decisions: { ...state.decisions, [action.localKey]: 'accept' }, showSupplementInput: null };
    case 'reject':
      return { ...state, decisions: { ...state.decisions, [action.localKey]: 'reject' }, showSupplementInput: null };
    case 'supplementStart':
      return {
        ...state,
        decisions: { ...state.decisions, [action.localKey]: 'supplement' },
        showSupplementInput: action.localKey,
      };
    case 'supplementCancel':
    case 'undoDecision': {
      const decisions = { ...state.decisions };
      delete decisions[action.localKey];
      return { ...state, decisions, showSupplementInput: null };
    }
    case 'supplementChange':
      return { ...state, supplementTexts: { ...state.supplementTexts, [action.localKey]: action.text } };
    case 'supplementApplied': {
      const decisions = { ...state.decisions };
      delete decisions[action.localKey];
      const supplementTexts = { ...state.supplementTexts };
      delete supplementTexts[action.localKey];
      return {
        ...state,
        items: state.items.map((ri) =>
          ri._localKey === action.localKey ? { ...ri, ...action.newItem, _localKey: ri._localKey } : ri,
        ),
        decisions,
        supplementTexts,
        showSupplementInput: null,
      };
    }
    case 'itemsSynced':
      return { ...state, items: action.items };
    case 'roundUpdated':
      return { ...state, items: action.items, decisions: action.decisions };
  }
}
