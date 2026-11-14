import { expect, test } from 'vitest';
import {
  claudeMcpCommand,
  codexMcpCommand,
  mcpCallbackPort,
  parseMcpConnection,
  quickMcpLoginCommand,
} from './mcp-connection';

const config = {
  url: 'https://knoria.example/api/mcp',
  clientId: 'public-client',
  issuer: 'https://cognito-idp.example/pool',
  scope: 'knoria/access',
  callbackUrls: ['http://localhost:8765/callback'],
};

test('Quick login command uses the registered client and can use a local installation', () => {
  const command = quickMcpLoginCommand({
    ...config,
    quickLoginCommand: ['/path with spaces/python', '-m', 'knoria_mcp.connect'],
  });
  expect(command).toContain("'/path with spaces/python' -m knoria_mcp.connect --copy-quick-config");
  expect(command).toContain('--client-id public-client');
  expect(command).toContain('--issuer https://cognito-idp.example/pool');
  expect(command).toContain('--port 8765');
  expect(command).not.toContain('Bearer');
});

test('Claude quick connection adds the public OAuth server and then starts sign-in', () => {
  expect(claudeMcpCommand(config)).toBe(
    'claude mcp add --transport http --scope user --client-id public-client --callback-port 8765 knoria https://knoria.example/api/mcp && claude mcp login knoria',
  );
  expect(claudeMcpCommand(config)).not.toContain('--client-secret');
  expect(claudeMcpCommand({ ...config, callbackUrls: [] })).not.toContain('--callback-port');
  expect(
    mcpCallbackPort({ ...config, callbackUrls: ['http://localhost:8765/callback?other=1'] }),
  ).toBeUndefined();
});

test('dynamic command arguments are quoted when they contain shell syntax', () => {
  const command = claudeMcpCommand({ ...config, clientId: "client'$(echo unsafe)" });
  expect(command).toContain("--client-id 'client'\"'\"'$(echo unsafe)' ");
});

test('Codex quick connection saves the server through the CLI and starts scoped sign-in', () => {
  const command = codexMcpCommand(config);
  expect(command).toBe(
    'codex mcp add knoria --url https://knoria.example/api/mcp --oauth-client-id public-client && codex mcp login knoria --scopes knoria/access',
  );
  expect(command).not.toContain('config.toml');
  expect(command).not.toContain('client-secret');
  expect(codexMcpCommand({ ...config, clientId: "client'$(echo unsafe)" })).toContain(
    "--oauth-client-id 'client'\"'\"'$(echo unsafe)'",
  );
});

test('only public, complete HTTPS connection metadata reaches the copy UI', () => {
  expect(
    parseMcpConnection({ ...config, token: 'private-token', clientSecret: 'private-secret' }),
  ).toEqual(config);
  expect(parseMcpConnection({ ...config, url: 'http://localhost:4402/api/mcp' })).toBeUndefined();
  expect(
    parseMcpConnection({ ...config, url: 'https://user:secret@knoria.example/api/mcp' }),
  ).toBeUndefined();
  expect(
    parseMcpConnection({ ...config, url: 'https://knoria.example/api/mcp?token=private' }),
  ).toBeUndefined();
  expect(parseMcpConnection({ ...config, clientId: '' })).toBeUndefined();
});
