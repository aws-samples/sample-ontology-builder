import { expect, test } from 'vitest';
import i18n from '../../i18n';
import type { ProgressStep } from '../../lib/agentProgress';
import { questionActivity, stepActivity } from './path-activity';

const sample: ProgressStep = {
  sequence: 1,
  step: 'running_query',
  words: {},
  text: 'private',
  started_at: '2026-01-01T00:00:00Z',
  finished_at: null,
  elapsed_ms: 2500,
};

const operations = [
  ['ontop', 'ontop_write', 'interpreting_question'],
  ['ontop', 'ontop_translate', 'interpreting_question'],
  ['ontop', 'ontop_run', 'running_query'],
  ['direct', 'direct_write', 'interpreting_question'],
  ['direct', 'direct_explore', 'running_query'],
  ['direct', 'direct_check', 'verifying_result'],
  ['direct', 'direct_run', 'running_query'],
];

test('legacy question snapshots and the turn agree on every localized operation', async () => {
  for (const language of ['en', 'ja', 'ko']) {
    await i18n.changeLanguage(language);
    const t = i18n.getFixedT(language, 'agent');
    const names = new Set<string>();
    for (const [stage, action, step] of operations) {
      const looking = action === 'direct_explore';
      const raw = stage === 'direct' ? action + (looking ? ':2:1' : ':2') : action;
      const result = questionActivity(t, stage, raw);
      const told = stepActivity(t, {
        ...sample,
        step,
        words: { activity: action, reads: 2, running: 1 },
        text: 'private',
      });
      expect(told).toEqual(result);
      expect(told?.name).toBeTruthy();
      expect(told?.description).not.toContain('private');
      if (stage === 'direct') expect(told?.detail).toContain('2');
      else expect(told?.detail).toBeUndefined();
      if (looking) expect(told?.detail).toContain('1');
      names.add(told!.name);
    }
    expect(names.size).toBe(operations.length);
  }
});

test('unknown, mismatched and malformed operations cannot provide display text', () => {
  const t = i18n.getFixedT('ko', 'agent');
  for (const step of [
    'direct_explore',
    'direct_run:secret',
    'direct_explore:0:0',
    'direct_write:3:1',
    'direct_run:-5',
    'direct_run:100',
    'direct_write:1:2:3',
    'constructor',
    'ontop_write',
  ]) {
    expect(questionActivity(t, 'direct', step)).toBeUndefined();
  }
  for (const activity of ['__proto__', 'direct_write', 'private']) {
    expect(stepActivity(t, { ...sample, words: { activity } })).toBeUndefined();
  }
  const value = stepActivity(t, {
    ...sample,
    words: { activity: 'direct_run', reads: 'private' },
  });
  expect(value?.detail).toBeUndefined();
});
