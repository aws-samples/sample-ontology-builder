import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { waitUntil } from '../../test-wait';
import { EvaluationLaunch, launchDefaults } from './EvaluationLaunch';

function Launch() {
  const [settings, setSettings] = useState(launchDefaults);
  return (
    <EvaluationLaunch
      projectId="p"
      snapshot={{ version: 3 } as KnowledgeSnapshot}
      chosen={[{ id: 'case-1', revision: 1 }]}
      changes={[]}
      applies={[]}
      models={[]}
      settings={settings}
      onSettings={setSettings}
      onStarted={() => {}}
    />
  );
}

afterEach(() => vi.unstubAllGlobals());

test('a prompt set id from the prompt screen is evaluated with; an id of another form is not sent', async () => {
  const fetch = vi.fn(async () => Response.json({ id: 'run-1' }));
  vi.stubGlobal('fetch', fetch);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Launch />
    </QueryClientProvider>,
  );
  const field = screen.getByRole('textbox', { name: '프롬프트 판본' });
  await userEvent.type(field, 'abc');
  expect(screen.getByText('판본 id는 64자리 16진수입니다.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '선택한 질문 평가' })).toBeDisabled();

  await userEvent.clear(field);
  await userEvent.type(field, 'c'.repeat(64));
  await userEvent.click(screen.getByRole('button', { name: '선택한 질문 평가' }));
  await waitUntil(() => expect(fetch).toHaveBeenCalled());
  const [, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
  expect(JSON.parse(String(init.body)).prompt_set).toBe('c'.repeat(64));
});
