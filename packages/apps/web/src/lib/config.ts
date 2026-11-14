import { parseMcpConnection, type McpConnection } from './mcp-connection';

/** Where questions are answered: the answerer's AgentCore Runtime, streamed (/answerer/*). */
type Answering = {
  answererRuntimeArn?: string;
  evaluatorRuntimeArn?: string;
  /** Questions are streamed from the answerer only when this is on; else the API polled. */
  answerStream?: boolean;
  agentChat?: boolean;
  answerTranslation?: boolean;
  fileUploads?: boolean;
  realtime?: boolean;
  mcp?: McpConnection;
};

/** Runtime configuration served at /config.json: the local dev file, or written by the deployment. */
export type RuntimeConfig =
  | ({ auth: 'dev' } & Answering)
  | ({
      auth: 'cognito';
      region: string;
      userPoolId: string;
      clientId: string;
      cognitoDomain: string;
      /** The steward's AgentCore Runtime, reached through CloudFront at /steward/*. */
      stewardRuntimeArn?: string;
    } & Answering);

/** The answerer's fields as given, and only when given as they are meant: a string, true. */
function answering(config: Record<string, unknown>): Answering {
  const found: Answering = {};
  const arn = config.answererRuntimeArn;
  if (typeof arn === 'string' && arn) found.answererRuntimeArn = arn;
  if (typeof config.evaluatorRuntimeArn === 'string' && config.evaluatorRuntimeArn)
    found.evaluatorRuntimeArn = config.evaluatorRuntimeArn;
  if (config.answerStream === true) found.answerStream = true;
  if (typeof config.agentChat === 'boolean') found.agentChat = config.agentChat;
  if (config.answerTranslation === true) found.answerTranslation = true;
  if (typeof config.fileUploads === 'boolean') found.fileUploads = config.fileUploads;
  if (typeof config.realtime === 'boolean') found.realtime = config.realtime;
  const mcp = parseMcpConnection(config.mcp);
  if (mcp) found.mcp = mcp;
  return found;
}

export async function loadConfig(): Promise<RuntimeConfig> {
  const response = await fetch('/config.json', { cache: 'no-store' });
  if (!response.ok) throw new Error(`config.json: ${response.status}`);
  const config = (await response.json()) as Record<string, unknown>;
  if (config.auth === 'dev') return { auth: 'dev', ...answering(config) };
  const fields = ['region', 'userPoolId', 'clientId', 'cognitoDomain'] as const;
  if (
    config.auth !== 'cognito' ||
    fields.some((f) => typeof config[f] !== 'string' || !config[f])
  ) {
    throw new Error('config.json must declare auth "dev" or complete Cognito settings');
  }
  const settings = { ...config };
  delete settings.answererRuntimeArn;
  delete settings.answerStream;
  delete settings.agentChat;
  delete settings.answerTranslation;
  delete settings.evaluatorRuntimeArn;
  delete settings.realtime;
  delete settings.mcp;
  return { ...(settings as RuntimeConfig), ...answering(config) };
}

let translateAnswers = false;
export function setAnswerTranslation(enabled: boolean | undefined) {
  translateAnswers = enabled === true;
}
export function answerTranslationEnabled() {
  return translateAnswers;
}
