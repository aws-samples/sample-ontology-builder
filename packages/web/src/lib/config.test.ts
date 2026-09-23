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
