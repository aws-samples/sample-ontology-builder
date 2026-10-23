import { afterEach, vi } from 'vitest';
import { loadConfig } from './config';

const serve = (body: unknown, status = 200) =>
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );

afterEach(() => vi.unstubAllGlobals());

const cognito = {
  auth: 'cognito',
  region: 'ap-northeast-2',
  userPoolId: 'pool',
  clientId: 'client',
  cognitoDomain: 'https://knoria.auth.ap-northeast-2.amazoncognito.com',
};

test('dev config', async () => {
  serve({ auth: 'dev' });
  expect(await loadConfig()).toEqual({ auth: 'dev' });
});

test('complete cognito config', async () => {
  serve(cognito);
  expect(await loadConfig()).toEqual(cognito);
});

test('the answerer is named, and streamed from only when answerStream is true', async () => {
  const arn = 'arn:aws:bedrock-agentcore:ap-northeast-2:123456789012:runtime/knoria_answerer-x';
  serve({ ...cognito, answererRuntimeArn: arn, answerStream: true });
  expect(await loadConfig()).toEqual({ ...cognito, answererRuntimeArn: arn, answerStream: true });
  // Anything but true is off: a deployment that names the answerer still polls the API.
  serve({ ...cognito, answererRuntimeArn: arn, answerStream: 'true' });
  expect(await loadConfig()).toEqual({ ...cognito, answererRuntimeArn: arn });
  serve({ auth: 'dev', answererRuntimeArn: arn, answerStream: true });
  expect(await loadConfig()).toEqual({ auth: 'dev', answererRuntimeArn: arn, answerStream: true });
  serve({ auth: 'dev', answererRuntimeArn: '', answerStream: true });
  expect(await loadConfig()).toEqual({ auth: 'dev', answerStream: true });
});

test.each([
  ['no auth mode', { ...cognito, auth: undefined }],
  ['missing client', { ...cognito, clientId: '' }],
  ['unknown mode', { auth: 'none' }],
])('rejects %s', async (_, body) => {
  serve(body);
  await expect(loadConfig()).rejects.toThrow();
});

test('rejects a missing config file', async () => {
  serve({}, 404);
  await expect(loadConfig()).rejects.toThrow('404');
});

test('saved answer translation is enabled only by an explicit boolean', async () => {
  serve({ auth: 'dev', answerTranslation: true });
  expect(await loadConfig()).toEqual({ auth: 'dev', answerTranslation: true });
  serve({ ...cognito, answerTranslation: 'true' });
  expect(await loadConfig()).toEqual(cognito);
});
