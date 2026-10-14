import { afterEach, expect, test, vi } from 'vitest';
import { analysisStarted, asRead, documentProgress, type DocumentRecord } from './documents';

afterEach(() => vi.useRealTimers());

const doc = (over: Partial<DocumentRecord> = {}) =>
  ({
    id: 'd1',
    status: 'analyzed',
    stage: 'done',
    analysis_version: 1,
    segments: 2,
    extracted: 2,
    error: '',
    ...over,
  }) as DocumentRecord;

test('a read from before an analysis just started is shown as running, until it settles', () => {
  analysisStarted(doc());
  // Trailing the start: still "analyzed" as before.
  expect(asRead(doc()).status).toBe('processing');
  expect(documentProgress(asRead(doc()))).toBe('원문 나누기');
  // Running, then done with the new analysis: as it is, and the start forgotten.
  expect(asRead(doc({ status: 'processing', stage: 'extract', extracted: 1 }))).toMatchObject({
    stage: 'extract',
  });
  expect(asRead(doc({ analysis_version: 2 })).status).toBe('analyzed');
  expect(asRead(doc()).status).toBe('analyzed');
});

test('a start that failed is shown failed, and one that never comes is let go', () => {
  analysisStarted(doc({ id: 'd2' }));
  expect(asRead(doc({ id: 'd2', status: 'failed', error: 'x' })).status).toBe('failed');
  vi.useFakeTimers();
  analysisStarted(doc({ id: 'd3' }));
  vi.advanceTimersByTime(91_000);
  expect(asRead(doc({ id: 'd3' })).status).toBe('analyzed');
});

test('a stage the screen does not know is said as working, never as nothing', () => {
  expect(documentProgress(doc({ status: 'processing', stage: 'read_pages' as never }))).toBe(
    '분석 중',
  );
});

test('once a read has shown it running, every read after is taken as it is', () => {
  analysisStarted(doc({ id: 'd4' }));
  expect(asRead(doc({ id: 'd4', status: 'processing', stage: 'extract' })).status).toBe(
    'processing',
  );
  // Done at the same analysis (one that did not bump it): done, at once.
  expect(asRead(doc({ id: 'd4' })).status).toBe('analyzed');
});

test('a re-analysis that kept the analysis before, with an error, is shown so at once', () => {
  const kept = 'two batches failed: the analysis before is kept';
  analysisStarted(doc({ id: 'd5' }));
  expect(asRead(doc({ id: 'd5', status: 'processing' })).status).toBe('processing');
  expect(asRead(doc({ id: 'd5', error: kept }))).toMatchObject({ status: 'analyzed', error: kept });
  // Even when no read showed it running: the error can only be new.
  analysisStarted(doc({ id: 'd6' }));
  expect(asRead(doc({ id: 'd6', error: kept }))).toMatchObject({ status: 'analyzed', error: kept });
});

test('a document waiting its turn says its place in line, or that it waits', () => {
  const waiting = doc({ status: 'processing', stage: 'prepare', queue_ticket: 7 });
  expect(documentProgress({ ...waiting, queue_position: 3 })).toBe('대기 3번째');
  expect(documentProgress(waiting)).toBe('분석 대기');
  // Its turn begun, its stage is said again.
  expect(documentProgress({ ...waiting, queue_ticket: null })).toBe('원문 나누기');
});
