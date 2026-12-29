import { readFileSync } from 'node:fs';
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

test('the bundled development defaults need no account or machine settings', async () => {
  const defaults = JSON.parse(readFileSync('public/config.json', 'utf8'));
  expect(Object.keys(defaults).sort()).toEqual(['answerTranslation', 'auth', 'realtime']);
  serve(defaults);
  expect(await loadConfig()).toEqual({ auth: 'dev', realtime: true, answerTranslation: true });
});

test('dev config', async () => {
  serve({ auth: 'dev' });
  expect(await loadConfig()).toEqual({ auth: 'dev' });
});

test.each(['dev', 'cognito'])('public MCP metadata is available in %s mode', async (auth) => {
  const mcp = {
    url: 'https://knoria.example/api/mcp',
    clientId: 'public-client',
    issuer: 'https://issuer.example/pool',
    scope: 'knoria/access',
    callbackUrls: ['http://localhost:8765/callback'],
  };
  serve({
    ...(auth === 'cognito' ? cognito : { auth }),
    mcp: { ...mcp, clientSecret: 'must-not-copy' },
  });
  expect((await loadConfig()).mcp).toEqual(mcp);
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
