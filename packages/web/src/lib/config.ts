/** Runtime configuration served at /config.json: the local dev file, or written by the deployment. */
export type RuntimeConfig =
  | { auth: 'dev' }
  | {
      auth: 'cognito';
      region: string;
      userPoolId: string;
      clientId: string;
      cognitoDomain: string;
      /** The steward's AgentCore Runtime, reached through CloudFront at /steward/*. */
      stewardRuntimeArn?: string;
    };

export async function loadConfig(): Promise<RuntimeConfig> {
  const response = await fetch('/config.json', { cache: 'no-store' });
  if (!response.ok) throw new Error(`config.json: ${response.status}`);
  const config = (await response.json()) as Record<string, unknown>;
  if (config.auth === 'dev') return { auth: 'dev' };
  const fields = ['region', 'userPoolId', 'clientId', 'cognitoDomain'] as const;
  if (
    config.auth !== 'cognito' ||
    fields.some((f) => typeof config[f] !== 'string' || !config[f])
  ) {
    throw new Error('config.json must declare auth "dev" or complete Cognito settings');
  }
  return config as RuntimeConfig;
}
