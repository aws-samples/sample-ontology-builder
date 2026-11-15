import { expect, test } from 'vitest';
import { claudeMcpCommand, codexMcpCommand, parseMcpConnection } from './mcp-connection';
const config = {
  url: 'https://knoria.example/api/mcp',
  clientId: 'knoria-quick',
  issuer: 'https://knoria.example',
  scope: 'mcp:access',
  callbackUrls: ['https://knoria.example/mcp/callback'],
};
test('native clients discover their authorization server without a shared Cognito client ID', () => {
  expect(claudeMcpCommand(config)).toBe(
    'claude mcp add --transport http --scope user project-knowledge https://knoria.example/api/mcp && claude mcp login project-knowledge',
  );
  expect(codexMcpCommand(config)).toBe(
    'codex mcp add knoria --url https://knoria.example/api/mcp && codex mcp login knoria --scopes mcp:access',
  );
  expect(codexMcpCommand(config)).not.toContain('config.toml');
  expect(claudeMcpCommand(config)).not.toContain('--client-id');
});
test('terminal values are shell quoted', () => {
  expect(claudeMcpCommand({ ...config, url: 'https://example/$(echo unsafe)' })).toContain(
    "'https://example/$(echo unsafe)'",
  );
});
test('only public complete metadata reaches the UI', () => {
  expect(parseMcpConnection({ ...config, token: 'private', clientSecret: 'private' })).toEqual(
    config,
  );
  expect(
    parseMcpConnection({ ...config, url: 'https://user:secret@knoria.example/api/mcp' }),
  ).toBeUndefined();
  expect(
    parseMcpConnection({ ...config, url: 'https://knoria.example/api/mcp?token=secret' }),
  ).toBeUndefined();
  expect(parseMcpConnection({ ...config, clientId: '' })).toBeUndefined();
});
