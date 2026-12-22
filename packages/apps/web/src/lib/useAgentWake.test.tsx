import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as agentcore from './agentcore';
import { setAgentChat } from './agentChat';
import { useAgentWake } from './useAgentWake';

const ARN = 'arn:aws:bedrock-agentcore:ap-northeast-2:1:runtime/answerer';
const MINUTE = 60_000;
let project = 0;
/** Each test opens a project of its own: a wake is remembered for the page. */
const opened = () => `wake-${++project}`;
const settle = () => act(() => vi.advanceTimersByTimeAsync(0));

beforeEach(() => {
  vi.useFakeTimers();
  setAgentChat(ARN, true);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  setAgentChat(undefined, false);
});

test('opening the chat wakes the runtime in the session its questions use', async () => {
  const invoke = vi.spyOn(agentcore, 'invokeRuntime').mockResolvedValue();
  const id = opened();
  renderHook(() => useAgentWake(id, true, false));
  await settle();
  expect(invoke).toHaveBeenCalledOnce();
  const [url, session, body] = invoke.mock.calls[0];
  expect(url).toBe(agentcore.invocationsOf('answerer', ARN));
  expect(session).toBe(agentcore.runtimeSession('answerer', id));
  expect(body).toEqual({ action: 'wake', project_id: id });
});

test('coming back and beginning to write wake it again only after a while', async () => {
  const invoke = vi.spyOn(agentcore, 'invokeRuntime').mockResolvedValue();
  const id = opened();
  const view = renderHook(({ writing }) => useAgentWake(id, true, writing), {
    initialProps: { writing: false },
  });
  await settle();
  window.dispatchEvent(new Event('focus'));
  view.rerender({ writing: true });
  expect(invoke).toHaveBeenCalledTimes(1);
  vi.setSystemTime(Date.now() + 6 * MINUTE);
  view.rerender({ writing: false });
  expect(invoke).toHaveBeenCalledTimes(2);
  vi.setSystemTime(Date.now() + 6 * MINUTE);
  document.dispatchEvent(new Event('visibilitychange'));
  expect(invoke).toHaveBeenCalledTimes(3);
  view.unmount();
  vi.setSystemTime(Date.now() + 6 * MINUTE);
  window.dispatchEvent(new Event('focus'));
  expect(invoke).toHaveBeenCalledTimes(3);
});

test('a hidden page, a chat without the agent and a local runtime wake nothing', async () => {
  const invoke = vi.spyOn(agentcore, 'invokeRuntime').mockResolvedValue();
  const shown = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  renderHook(() => useAgentWake(opened(), true, false));
  shown.mockReturnValue('visible');
  renderHook(() => useAgentWake(opened(), false, true));
  setAgentChat(undefined, true);
  renderHook(() => useAgentWake(opened(), true, false));
  await settle();
  expect(invoke).not.toHaveBeenCalled();
});

test('one that failed is said to nobody and may be asked again', async () => {
  const invoke = vi.spyOn(agentcore, 'invokeRuntime').mockRejectedValue(new Error('unreachable'));
  const id = opened();
  renderHook(() => useAgentWake(id, true, false));
  await settle();
  window.dispatchEvent(new Event('focus'));
  await settle();
  expect(invoke).toHaveBeenCalledTimes(2);
});
