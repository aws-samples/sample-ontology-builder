import { afterEach, expect, test, vi } from 'vitest';
import i18n from '../i18n';
import { questionsApi } from './questions';
import { registrationApi, type RegistrationSession } from './evaluation-imports';
import { talk } from './knowledgeChat';
import * as agentcore from './agentcore';

afterEach(async () => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  await i18n.changeLanguage('ko');
});

test('normal questions and clarifications capture the current UI language', async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValue(new Response(JSON.stringify({ id: 'q' }), { status: 200 }));
  vi.stubGlobal('fetch', fetcher);
  await i18n.changeLanguage('en');
  await questionsApi.ask('p', '한국어 질문');
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toMatchObject({
    question: '한국어 질문',
    response_language: 'en',
  });
  fetcher.mockResolvedValue(new Response(JSON.stringify({ id: 'q2' }), { status: 200 }));
  await i18n.changeLanguage('ja');
  await questionsApi.reply('p', 'q', { option: 0, remember: false });
  expect(JSON.parse(fetcher.mock.calls[1][1].body).response_language).toBe('ja');
});

test('the knowledge conversation follows a language change within an existing chat', async () => {
  const invoke = vi.spyOn(agentcore, 'invokeRuntime').mockResolvedValue();
  await i18n.changeLanguage('en');
  await talk({ projectId: 'p', chatId: 'chat', message: '설명을 부탁해' }, vi.fn());
  expect(invoke.mock.calls[0][2]).toMatchObject({ chat_id: 'chat', response_language: 'en' });
  await i18n.changeLanguage('ja');
  await talk({ projectId: 'p', chatId: 'chat', message: '이어서 알려줘' }, vi.fn());
  expect(invoke.mock.calls[1][2]).toMatchObject({ chat_id: 'chat', response_language: 'ja' });
});

test('registration sends the current screen language for both conversation and file intake', async () => {
  const invoke = vi.spyOn(agentcore, 'invokeRuntime').mockResolvedValue();
  const session = { id: 'private-draft', revision: 1 } as RegistrationSession;
  await i18n.changeLanguage('en');
  await registrationApi.talk('p', session, 'Prepare revenue questions', vi.fn(), '');
  expect(invoke.mock.calls[0][2]).toMatchObject({ response_language: 'en', files_only: false });
  await i18n.changeLanguage('ja');
  await registrationApi.talk('p', session, 'Extract the sheet', vi.fn(), '', true);
  expect(invoke.mock.calls[1][2]).toMatchObject({ response_language: 'ja', files_only: true });
});
