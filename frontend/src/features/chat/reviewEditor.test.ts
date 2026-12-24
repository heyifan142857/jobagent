import { describe, expect, it } from 'vitest';

import { reviewEditorReducer, withLocalKeys, type ReviewEditorState } from './reviewEditor';
import type { ResumeReviewItem } from '@/lib/types';

function item(id: string, section: string): ResumeReviewItem {
  return {
    id,
    section,
    originalSentence: '原文',
    suggestedSentence: '建议',
    reason: '原因',
    riskLevel: 'low',
    status: 'pending_review',
    evidence: [],
  } as unknown as ResumeReviewItem;
}

function initialState(): ReviewEditorState {
  return {
    decisions: {},
    supplementTexts: {},
    showSupplementInput: null,
    items: withLocalKeys([item('a', 'project'), item('b', 'skill')]),
  };
}

describe('reviewEditorReducer', () => {
  it('handles accept, reject and undo transitions', () => {
    const key = initialState().items[0]._localKey;
    let s = reviewEditorReducer(initialState(), { type: 'supplementStart', localKey: key });
    expect(s.showSupplementInput).toBe(key);
    expect(s.decisions[key]).toBe('supplement');

    s = reviewEditorReducer(s, { type: 'accept', localKey: key });
    expect(s.decisions[key]).toBe('accept');
    expect(s.showSupplementInput).toBeNull();

    s = reviewEditorReducer(s, { type: 'undoDecision', localKey: key });
    expect(s.decisions[key]).toBeUndefined();
  });

  it('clears decision and supplement input when supplement is applied', () => {
    const key = initialState().items[0]._localKey;
    let s = reviewEditorReducer(initialState(), { type: 'supplementStart', localKey: key });
    s = reviewEditorReducer(s, { type: 'supplementChange', localKey: key, text: '补充上下文' });
    s = reviewEditorReducer(s, {
      type: 'supplementApplied',
      localKey: key,
      newItem: { ...item('a2', 'project'), suggestedSentence: '新建议' },
    });

    expect(s.decisions[key]).toBeUndefined();
    expect(s.supplementTexts[key]).toBeUndefined();
    expect(s.showSupplementInput).toBeNull();
    expect(s.items[0].suggestedSentence).toBe('新建议');
    expect(s.items[0]._localKey).toBe(key);
  });

  it('updates item list and carries decisions across rounds', () => {
    const first = initialState().items[0]._localKey;
    let s = reviewEditorReducer(initialState(), { type: 'accept', localKey: first });
    const nextItems = withLocalKeys([item('b', 'skill')]);
    s = reviewEditorReducer(s, { type: 'roundUpdated', items: nextItems, decisions: {} });
    expect(s.items).toHaveLength(1);
    expect(s.decisions).toEqual({});
  });
});
