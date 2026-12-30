import { QueryClient } from '@tanstack/react-query';
import { expect, test } from 'vitest';
import { keys } from './query-keys';

test('what a knowledge version decides is invalidated together, and nothing else is', async () => {
  const client = new QueryClient();
  const decided = [
    keys.knowledge.active('p1'),
    keys.knowledge.at('p1', 3),
    keys.knowledge.versions('p1'),
    keys.knowledge.versionChanges('p1', 3),
    keys.knowledge.recent('p1'),
    keys.knowledge.changes('p1'),
    keys.knowledge.impact('p1', [], [], 0),
    keys.knowledge.chats('p1'),
    keys.knowledge.chat('p1', 'k1'),
  ];
  const apart = [
    keys.projects,
    keys.projectDetail('p1'),
    keys.sources('p1'),
    keys.documents('p1'),
    keys.conversations('p1'),
    keys.knowledge.active('p2'),
  ];
  for (const key of [...decided, ...apart]) client.setQueryData(key, 1);
  await client.invalidateQueries({ queryKey: keys.knowledge.all('p1') });
  const stale = (key: readonly unknown[]) => client.getQueryState(key)?.isInvalidated;
  expect(decided.map(stale)).toEqual(decided.map(() => true));
  expect(apart.map(stale)).toEqual(apart.map(() => false));
});

test("a project's reads sit under it, apart from the list of projects", async () => {
  const client = new QueryClient();
  const under = [
    keys.projectDetail('p1'),
    keys.sources('p1'),
    keys.catalog('p1', 's1', 'at'),
    keys.analyses('p1', 's1'),
    keys.latestAnalysis('p1', 's1'),
    keys.document('p1', 'd1'),
    keys.documentPart('p1', 'd1', 'page', 2),
    keys.conversation('p1', 'c1'),
    keys.question('p1', 'c1', 'q1'),
    keys.fullResult('p1', 'q1'),
    keys.fallthroughs('p1', 'merged'),
    keys.knowledge.active('p1'),
    keys.decisions('p1'),
    keys.decisions('p1', 'all', 0, '', 'open', ''),
    keys.decisions('p1', 'group-members', 'group', 'open', ''),
    keys.decisionStates('p1', 3),
    keys.review.settings('p1'),
    keys.review.cases('p1', '', false, false),
    keys.review.case('p1', 'case', ''),
    keys.review.history('p1', 'case', ''),
    keys.review.suggestions('p1', 'candidate'),
    keys.review.sources('p1', 'candidate', 1, ''),
    keys.review.dependency('p1', 'dependency', ''),
    keys.review.impact('p1', 'decision'),
    keys.review.tools('p1', ''),
    keys.review.automation('p1'),
    keys.documentPart('p1', 'd1', 'proposal-evidence', 3),
    keys.documentPart('p1', 'd1', 'proposal-evidence-segment', 3, 0),
  ];
  for (const key of [...under, keys.projects]) client.setQueryData(key, 1);
  await client.invalidateQueries({ queryKey: keys.project('p1') });
  expect(under.every((key) => client.getQueryState(key)?.isInvalidated)).toBe(true);
  expect(client.getQueryState(keys.projects)?.isInvalidated).toBe(false);
  await client.resetQueries({ queryKey: keys.project('p1') });
  expect(under.every((key) => client.getQueryData(key) === undefined)).toBe(true);
  expect(client.getQueryData(keys.projects)).toBe(1);
});

test('analysis invalidation reaches latest and history without sharing their cached records', async () => {
  const client = new QueryClient();
  const history = keys.analyses('p1', 's1');
  const latest = keys.latestAnalysis('p1', 's1');
  const other = keys.latestAnalysis('p1', 's2');
  client.setQueryData(history, { analyses: [{ id: 'new' }, { id: 'old' }] });
  client.setQueryData(latest, { analyses: [{ id: 'new' }] });
  client.setQueryData(other, { analyses: [] });
  expect(client.getQueryData(history)).toEqual({ analyses: [{ id: 'new' }, { id: 'old' }] });
  expect(client.getQueryData(latest)).toEqual({ analyses: [{ id: 'new' }] });
  await client.invalidateQueries({ queryKey: history });
  expect(client.getQueryState(history)?.isInvalidated).toBe(true);
  expect(client.getQueryState(latest)?.isInvalidated).toBe(true);
  expect(client.getQueryState(other)?.isInvalidated).toBe(false);
});
