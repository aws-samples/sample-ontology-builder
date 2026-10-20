import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import type { RegistrationDraft, RegistrationSession } from '../../lib/evaluation-imports';
import { waitUntil } from '../../test-wait';
import { RegistrationDraftDetail } from './RegistrationDraftDetail';
import { newCheck } from './reference-form';

afterEach(() => vi.unstubAllGlobals());

test('an incomplete draft can be saved again using its returned revision on any page', async () => {
  let draft: RegistrationDraft = {
    id: 'draft-on-page-2',
    revision: 1,
    reference: {
      title: '결제 수',
      question: '결제는 몇 건인가요?',
      checks: [newCheck('status')],
      suite: 'default',
      knowledge_refs: [],
      tables: [],
      replies: [],
      origin_question: '',
      reference_source: 'business',
      purpose: 'regression',
      category: '',
      subcategory: '',
      difficulty: 'unspecified',
      observed_outcome: 'unknown',
      observed_sql: '',
      origin_document: '',
      source_location: '',
      notes: '',
      archived: false,
      accepts_clarification: [],
    },
    source_file: '',
    source_location: '',
    source_quote: '',
    questions: [],
    reviewed: false,
    sql_confirmed: false,
    registered_case_id: '',
    issues: ['기대 결과를 확인해 주세요.'],
    ready: false,
  };
  let session: RegistrationSession = {
    id: 'session',
    revision: 5,
    status: 'idle',
    created_at: '2026-10-09T00:00:00Z',
    files: [],
    drafts: [draft],
    messages: [],
    total: 26,
    ready: 0,
    registered: 0,
    error: '',
    next: null,
    selectable: {},
    task_id: '',
    warnings: [],
  };
  const versions: number[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      versions.push(body.draft_revision);
      if (body.draft_revision !== draft.revision || body.revision !== session.revision)
        return Response.json({ detail: '초안이 바뀌었습니다.' }, { status: 409 });
      const ready = body.reference.checks.some((c: { kind: string }) => c.kind === 'number');
      draft = {
        ...draft,
        revision: draft.revision + 1,
        reference: body.reference,
        issues: ready ? [] : ['기대 결과를 확인해 주세요.'],
        ready,
      };
      session = { ...session, revision: session.revision + 1, drafts: [draft] };
      return Response.json({ revision: session.revision, draft });
    }),
  );
  function Detail() {
    const [current, setCurrent] = useState(session);
    return (
      <RegistrationDraftDetail
        projectId="p"
        session={current}
        draft={current.drafts[0]}
        busy={false}
        selected={false}
        onBack={() => {}}
        onPick={() => {}}
        onDiscuss={() => {}}
        onSaved={async () => setCurrent(session)}
        onEditingChange={() => {}}
      />
    );
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Detail />
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '기준 다듬기' }));
  await userEvent.click(screen.getByRole('button', { name: '검토 내용 저장' }));
  await waitUntil(() => expect(versions).toEqual([1]));
  await waitUntil(() =>
    expect(screen.getByRole('button', { name: '검토 내용 저장' })).toBeEnabled(),
  );
  expect(screen.getByLabelText('질문')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /^숫자 결과/ }));
  await userEvent.type(screen.getByLabelText('기대하는 값'), '12');
  await userEvent.click(screen.getByRole('button', { name: '검토 내용 저장' }));
  await waitUntil(() => expect(versions).toEqual([1, 2]));
  expect(await screen.findByRole('button', { name: '선택하고 목록으로' })).toBeEnabled();
  expect(screen.queryByText('초안이 바뀌었습니다.')).toBeNull();
  expect(draft.revision).toBe(3);
});
