/** Public connection metadata only. Access tokens and client secrets never belong here. */
export type McpConnection = {
  url: string;
  clientId: string;
  issuer: string;
  scope: string;
  callbackUrls: string[];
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
  };
}

let connection: McpConnection | undefined;
export function setMcpConnection(value: McpConnection | undefined) {
  connection = value;
}
export function mcpConnection() {
  return connection;
}

/** Quote dynamic values for a terminal command; never interpolate shell substitutions. */
function shellArgument(value: string) {
  return /^[a-zA-Z0-9_./:@%+=,-]+$/.test(value)
    ? value
    : "'" + value.replaceAll("'", "'\"'\"'") + "'";
}

export function claudeMcpCommand(config: McpConnection) {
  // Claude embeds this alias in its DCR app name; reserved brands are rejected.
  return [
    'claude mcp add --transport http --scope user',
    `project-knowledge ${shellArgument(config.url)}`,
    '&& claude mcp login project-knowledge',
  ].join(' ');
}

export function codexMcpLoginCommand(config: McpConnection) {
  return `codex mcp login knoria --scopes ${shellArgument(config.scope)}`;
}

export function codexMcpCommand(config: McpConnection) {
  return [
    'codex mcp add knoria',
    `--url ${shellArgument(config.url)}`,
    `&& ${codexMcpLoginCommand(config)}`,
  ].join(' ');
}
