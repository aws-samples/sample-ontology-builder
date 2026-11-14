/** Public connection metadata only. Access tokens and client secrets never belong here. */
export type McpConnection = {
  url: string;
  clientId: string;
  issuer: string;
  scope: string;
  callbackUrls: string[];
  projectIds?: string[] | null;
  subject?: string;
  /** Optional local launcher; contains no credentials. */
  quickLoginCommand?: string[];
};

export function parseMcpConnection(value: unknown): McpConnection | undefined {
  if (!value || typeof value !== 'object') return;
  const data = value as Record<string, unknown>;
  if (
    !['url', 'clientId', 'issuer', 'scope'].every(
      (key) => typeof data[key] === 'string' && (data[key] as string).trim(),
    )
  )
    return;
  try {
    const url = new URL(data.url as string);
    const issuer = new URL(data.issuer as string);
    if (
      [url, issuer].some(
        (item) =>
          item.protocol !== 'https:' || item.username || item.password || item.search || item.hash,
      )
    )
      return;
  } catch {
    return;
  }
  return {
    url: data.url as string,
    clientId: data.clientId as string,
    issuer: data.issuer as string,
    scope: data.scope as string,
    callbackUrls: Array.isArray(data.callbackUrls)
      ? data.callbackUrls.filter((item): item is string => typeof item === 'string')
      : [],
    ...(Array.isArray(data.quickLoginCommand) &&
    data.quickLoginCommand.length &&
    data.quickLoginCommand.every((item) => typeof item === 'string' && item.trim())
      ? { quickLoginCommand: data.quickLoginCommand as string[] }
      : {}),
  };
}

let connection: McpConnection | undefined;
export function setMcpConnection(value: McpConnection | undefined) {
  connection = value;
}
export function mcpConnection() {
  return connection;
}

export function mcpCallbackPort(config: McpConnection): number | undefined {
  for (const callback of config.callbackUrls) {
    try {
      const url = new URL(callback);
      if (
        url.protocol === 'http:' &&
        url.hostname === 'localhost' &&
        url.pathname === '/callback' &&
        !url.username &&
        !url.password &&
        !url.search &&
        !url.hash &&
        url.port
      ) {
        return Number(url.port);
      }
    } catch {
      /* Ignore an unusable callback. */
    }
  }
}

/** Quote dynamic values for a terminal command; never interpolate shell substitutions. */
function shellArgument(value: string) {
  return /^[a-zA-Z0-9_./:@%+=,-]+$/.test(value)
    ? value
    : "'" + value.replaceAll("'", "'\"'\"'") + "'";
}

export function claudeMcpCommand(config: McpConnection) {
  const port = mcpCallbackPort(config);
  return [
    'claude mcp add --transport http --scope user',
    `--client-id ${shellArgument(config.clientId)}`,
    ...(port ? [`--callback-port ${port}`] : []),
    `knoria ${shellArgument(config.url)}`,
    '&& claude mcp login knoria',
  ].join(' ');
}

export function codexMcpLoginCommand(config: McpConnection) {
  return `codex mcp login knoria --scopes ${shellArgument(config.scope)}`;
}

export function codexMcpCommand(config: McpConnection) {
  return [
    'codex mcp add knoria',
    `--url ${shellArgument(config.url)}`,
    `--oauth-client-id ${shellArgument(config.clientId)}`,
    `&& ${codexMcpLoginCommand(config)}`,
  ].join(' ');
}

/** The helper authenticates first and copies JSON containing the MCP access token. */
export function quickMcpLoginCommand(config: McpConnection) {
  const port = mcpCallbackPort(config);
  return [
    ...(config.quickLoginCommand ?? ['knoria-mcp-connect']).map(shellArgument),
    '--copy-quick-config',
    `--url ${shellArgument(config.url)}`,
    `--client-id ${shellArgument(config.clientId)}`,
    `--issuer ${shellArgument(config.issuer)}`,
    `--scope ${shellArgument(config.scope)}`,
    ...(port ? [`--port ${port}`] : []),
  ].join(' ');
}
