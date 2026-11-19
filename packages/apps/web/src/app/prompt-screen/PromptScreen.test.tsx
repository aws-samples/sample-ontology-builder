import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { PromptState } from '../../lib/prompt-screen';
import { waitUntil } from '../../test-wait';
import { PromptShortcut } from '../PromptShortcut';

const DEPLOYED = 'a'.repeat(64);
const SAVED = 'b'.repeat(64);
const TEXTS = {
  'question/agent/system': 'Answer in {language}.',
  'query/review/system': 'Check the answer.',
};

type Call = { method: string; path: string; body?: unknown };

/** The API as the screen sees it; `answer` overrides a call's response. */
function serve(
  state: Partial<PromptState> = {},
  answer: (call: Call) => Response | undefined = () => undefined,
) {
  const calls: Call[] = [];
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const call: Call = {
        method: init?.method ?? 'GET',
        path: url.replace(/^\/api/, ''),
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      };
      calls.push(call);
      const given = answer(call);
      if (given) return given;
      if (call.path === '/prompts')
        return json({
          live: DEPLOYED,
          deployed: DEPLOYED,
          revision: 0,
          applied: null,
          history: [],
          ...state,
        });
      if (call.path.startsWith('/prompts/sets/')) {
        const id = call.path.split('/').at(-1);
        return json({
          id,
          texts:
            id === SAVED ? { ...TEXTS, 'query/review/system': 'Check the answer twice.' } : TEXTS,
          edited: id === SAVED ? ['query/review/system'] : [],
        });
      }
      if (call.path === '/prompts/sets') return json({ id: SAVED }, 201);
      if (call.path === '/prompts/apply') {
        const { set_id } = call.body as { set_id: string };
        return json({ live: set_id, deployed: DEPLOYED, revision: 2, applied: null, history: [] });
      }
      return json({ detail: 'not found' }, 404);
    }),
  );
  return calls;
}

function openScreen(meta = false) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <PromptShortcut />
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, {
    key: 'S',
    code: 'KeyS',
    shiftKey: true,
    ctrlKey: !meta,
    metaKey: meta,
  });
}

async function editReview(text: string) {
  await userEvent.click(await screen.findByRole('button', { name: /review\/system/ }));
  const box = screen.getByRole('textbox', { name: 'query/review/system' });
  await userEvent.clear(box);
  await userEvent.type(box, text);
}

afterEach(() => vi.unstubAllGlobals());

test('nothing shows the screen until its shortcut, Ctrl or Cmd with Shift+S', async () => {
  serve();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PromptShortcut />
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, { key: 's', code: 'KeyS', ctrlKey: true });
  expect(screen.queryByRole('dialog')).toBeNull();
  fireEvent.keyDown(window, { key: 'S', code: 'KeyS', metaKey: true, shiftKey: true });
  const dialog = await screen.findByRole('dialog', { name: '프롬프트' });
  // Grouped by part, the repository's set running, and the next deploy said.
  // One card per prompt, named by what it is.
  expect(
    await within(dialog).findByRole('button', { name: /답변 에이전트 지침/ }),
  ).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: /query\/review\/system/ })).toBeInTheDocument();
  expect(
    within(dialog).getByText('다음 코드 배포 때 레포의 프롬프트로 자동으로 돌아갑니다.'),
  ).toBeInTheDocument();
  expect(within(dialog).queryByRole('button', { name: '레포 판으로 되돌리기' })).toBeNull();
});

test('an edit is saved as a new set over the one shown, then applied with the revision seen', async () => {
  const calls = serve();
  openScreen();
  await editReview('Check the answer twice.');
  expect(screen.getByText('저장하지 않은 변경 1개')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '적용' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: '저장' }));

  expect(calls.find((c) => c.method === 'POST' && c.path === '/prompts/sets')?.body).toEqual({
    base: DEPLOYED,
    changes: { 'query/review/system': 'Check the answer twice.' },
  });
  expect(
    await screen.findByText(`새 판본 ${SAVED.slice(0, 12)}을(를) 저장했습니다.`),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: '판본 id 복사' })).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: '적용' }));
  await userEvent.click(screen.getByRole('button', { name: '적용 확인' }));
  expect(await screen.findByText(/적용했습니다/)).toBeInTheDocument();
  expect(calls.find((c) => c.path === '/prompts/apply')?.body).toEqual({
    set_id: SAVED,
    revision: 0,
  });
});

test('a refused save says, per prompt, what its text must keep', async () => {
  serve({}, (call) =>
    call.method === 'POST' && call.path === '/prompts/sets'
      ? new Response(
          JSON.stringify({
            detail: {
              message: '고칠 수 없는 프롬프트가 있습니다.',
              prompts: { 'question/agent/system': 'placeholders' },
            },
          }),
          { status: 422 },
        )
      : undefined,
  );
  openScreen();
  await userEvent.click(await screen.findByRole('button', { name: /agent\/system/ }));
  const box = screen.getByRole('textbox', { name: 'question/agent/system' });
  await userEvent.clear(box);
  await userEvent.type(box, 'Answer.');
  await userEvent.click(screen.getByRole('button', { name: '저장' }));

  const said = '원래 텍스트의 자리표시자를 그대로 두어야 합니다: {language}';
  const message = await screen.findByText('고칠 수 없는 프롬프트가 있습니다.');
  // In the list of refusals by the save button, and in the refused prompt's editor.
  expect(message.closest('[role="alert"]')).toHaveTextContent(`question/agent/system: ${said}`);
  expect(screen.getByText(said)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /답변 에이전트 지침.*고쳐야 함/ })).toBeInTheDocument();
  // The edit is kept to be fixed.
  expect(screen.getByRole('textbox', { name: 'question/agent/system' })).toHaveValue('Answer.');
});

test('an application refused for one made since says so and reads the state again', async () => {
  const calls = serve({}, (call) =>
    call.path === '/prompts/apply'
      ? new Response(
          JSON.stringify({
            detail: '다른 사람이 먼저 프롬프트를 적용했습니다. 새로 불러온 뒤 다시 적용하세요.',
          }),
          { status: 409 },
        )
      : undefined,
  );
  openScreen();
  await editReview('Check the answer twice.');
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await screen.findByText(/저장했습니다/);
  await userEvent.click(screen.getByRole('button', { name: '적용' }));
  await userEvent.click(screen.getByRole('button', { name: '적용 확인' }));

  expect(
    await screen.findByText(
      '다른 사람이 먼저 프롬프트를 적용했습니다. 새로 불러온 뒤 다시 적용하세요.',
    ),
  ).toBeInTheDocument();
  const reads = calls.filter((c) => c.path === '/prompts').length;
  await userEvent.click(screen.getByRole('button', { name: '새로 불러오기' }));
  await waitUntil(() => expect(calls.filter((c) => c.path === '/prompts').length).toBe(reads + 1));
  expect(screen.queryByText(/다른 사람이 먼저/)).toBeNull();
});

test('a set applied from the screen can be taken back to the repository’s', async () => {
  const calls = serve({
    live: SAVED,
    revision: 1,
    applied: { set_id: SAVED, by: 'alice', at: '2026-11-19T01:00:00Z', previous: DEPLOYED },
    history: [{ set_id: SAVED, by: 'alice', at: '2026-11-19T01:00:00Z', previous: DEPLOYED }],
  });
  openScreen();
  expect(await screen.findByText('화면에서 적용한 판')).toBeInTheDocument();
  expect(screen.getByText(/alice/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('tab', { name: '적용 기록' }));
  expect(screen.getByRole('button', { name: '열기' })).toBeEnabled();
  await userEvent.click(screen.getByRole('button', { name: '레포 판으로 되돌리기' }));
  expect(
    screen.getByText('레포의 프롬프트를 모든 함수에 다시 적용합니다. 30초 안에 반영됩니다.'),
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '적용 확인' }));
  await screen.findByText(/적용했습니다/);
  expect(calls.find((c) => c.path === '/prompts/apply')?.body).toEqual({
    set_id: DEPLOYED,
    revision: 1,
  });
});
