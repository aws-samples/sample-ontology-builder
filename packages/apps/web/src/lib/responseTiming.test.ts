import { afterEach, describe, expect, test, vi } from 'vitest';
import { setAccessTokenSource, setUnauthorizedHandler } from './api';
import {
  beginResponseTiming,
  recordResponseDisplay,
  reportResponseTiming,
  responseBackgrounded,
} from './responseTiming';

afterEach(() => {
  setAccessTokenSource(() => undefined);
  setUnauthorizedHandler(() => {});
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('browser display timing', () => {
  test('a server-ready event alone is not a visible result; repeated status is not new feedback', () => {
    beginResponseTiming('timing-one', 'submit', 100);
    expect(recordResponseDisplay('timing-one', '', false, false, 500)).toMatchObject({
      first_feedback_ms: null,
      first_result_ms: null,
    });
    expect(recordResponseDisplay('timing-one', 'step:search', false, false, 800)).toMatchObject({
      first_feedback_ms: 700,
      first_result_ms: null,
    });
    recordResponseDisplay('timing-one', 'step:search', false, false, 1800);
    expect(recordResponseDisplay('timing-one', 'result:1', true, false, 2800)).toMatchObject({
      first_result_ms: 2700,
      max_silence_ms: 2000,
    });
    expect(recordResponseDisplay('timing-one', 'answer', true, true, 3800)).toMatchObject({
      total_ms: 3700,
      max_silence_ms: 2000,
    });
  });

  test('reconnect keeps its original clock and emitted detail contains no question identifier or text', () => {
    const measure = vi.spyOn(performance, 'measure');
    beginResponseTiming('private-question-id', 'submit', 100);
    beginResponseTiming('private-question-id', 'resume', 2000);
    responseBackgrounded('private-question-id');
    expect(
      recordResponseDisplay('private-question-id', 'private text', true, true, 2100),
    ).toMatchObject({
      origin: 'submit',
      first_result_ms: 2000,
      backgrounded: true,
    });
    const output = JSON.stringify(measure.mock.calls.at(-1));
    expect(output).not.toContain('private');
    expect(output).toContain('first_result_ms');
    measure.mockRestore();
  });

  test('only one bounded numeric completion report is sent, not text or intermediate observations', () => {
    const fetch = vi.fn().mockResolvedValue({ status: 204 });
    vi.stubGlobal('fetch', fetch);
    setAccessTokenSource(() => 'test-token');
    beginResponseTiming('private-turn', 'submit', 100);
    recordResponseDisplay('private-turn', 'private text', false, false, 500);
    reportResponseTiming('private-turn', 'private-project', 'private-turn');
    expect(fetch).not.toHaveBeenCalled();
    recordResponseDisplay('private-turn', 'result:private', true, true, 2000);
    reportResponseTiming('private-turn', 'private-project', 'private-turn');
    reportResponseTiming('private-turn', 'private-project', 'private-turn');
    expect(fetch).toHaveBeenCalledTimes(1);
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe('/api/projects/private-project/chat/turns/private-turn/display-timing');
    expect(init.headers.authorization).toBe('Bearer test-token');
    expect(init.credentials).toBe('omit');
    expect(init.keepalive).toBe(true);
    expect(JSON.parse(init.body)).toEqual({
      origin: 'submit',
      first_feedback_ms: 400,
      first_result_ms: 1900,
      max_silence_ms: 1500,
      total_ms: 1900,
      backgrounded: false,
    });
    expect(init.body).not.toContain('private');
  });

  test('telemetry authorization errors never navigate away from the answer', async () => {
    const navigate = vi.fn();
    setUnauthorizedHandler(navigate);
    setAccessTokenSource(() => 'expired');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 401 }));
    beginResponseTiming('expired-timing', 'resume', 0);
    recordResponseDisplay('expired-timing', 'answer', false, true, 100);
    reportResponseTiming('expired-timing', 'project', 'turn');
    await Promise.resolve();
    expect(navigate).not.toHaveBeenCalled();
  });

  test('telemetry network failure is swallowed without retry', async () => {
    const fetch = vi.fn().mockRejectedValue(new Error('offline'));
    vi.stubGlobal('fetch', fetch);
    setAccessTokenSource(() => 'test-token');
    beginResponseTiming('failed-timing', 'submit', 0);
    recordResponseDisplay('failed-timing', 'answer', false, true, 100);
    reportResponseTiming('failed-timing', 'project', 'turn');
    await Promise.resolve();
    reportResponseTiming('failed-timing', 'project', 'turn');
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  test('unsigned and overlong observations are not transmitted', () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    beginResponseTiming('unsigned-timing', 'submit', 0);
    recordResponseDisplay('unsigned-timing', 'answer', false, true, 100);
    reportResponseTiming('unsigned-timing', 'project', 'turn');
    setAccessTokenSource(() => 'test-token');
    beginResponseTiming('long-timing', 'submit', 0);
    recordResponseDisplay('long-timing', 'answer', false, true, 3_600_001);
    reportResponseTiming('long-timing', 'project', 'turn');
    expect(fetch).not.toHaveBeenCalled();
  });
});
