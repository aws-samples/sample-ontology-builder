import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './app/App';
import i18n, { ready } from './i18n';
import { AuthBoundary, clearKeptTokens } from './app/auth';
import { loadConfig, setAnswerTranslation } from './lib/config';
import { setAnswerer } from './lib/answerStream';
import { setAgentChat } from './lib/agentChat';
import { setStewardRuntime } from './lib/knowledgeChat';
import { setEvaluatorRuntime } from './lib/evaluation-imports';
import { setFileUploads } from './lib/sources';
import { setRealtimeEnabled } from './lib/realtime';
import { setMcpConnection } from './lib/mcp-connection';
import { completeMcpLogin, MCP_CALLBACK_PATH } from './lib/mcp-browser-login';
import './styles/tokens.css';
import './styles/base.css';
import './styles/glass.css';
import { markRefraction } from './components/Glass';
import { startTheme } from './lib/theme';

startTheme();
markRefraction();
clearKeptTokens();
const root = createRoot(document.getElementById('root')!);

Promise.all([loadConfig(), ready]).then(
  ([config]) => {
    if (window.location.pathname === MCP_CALLBACK_PATH) {
      root.render(
        <p className="auth-status" role="status">
          {i18n.t('project:mcp.quick.finishingLogin')}
        </p>,
      );
      if (config.mcp) {
        void completeMcpLogin(config.mcp).catch(() => {
          root.render(
            <p className="auth-status" role="alert">
              {i18n.t('project:mcp.quick.loginFailed')}
            </p>,
          );
        });
      } else {
        window.history.replaceState({}, '', MCP_CALLBACK_PATH);
        root.render(
          <p className="auth-status" role="alert">
            {i18n.t('project:mcp.quick.webSetup')}
          </p>,
        );
      }
      return;
    }
    setMcpConnection(config.mcp);
    setAnswerTranslation(config.answerTranslation);
    setFileUploads(config.fileUploads ?? config.auth === 'dev');
    setRealtimeEnabled(config.realtime === true);
    setStewardRuntime(config.auth === 'cognito' ? config.stewardRuntimeArn : undefined);
    setAnswerer(config.answererRuntimeArn, config.answerStream);
    setAgentChat(config.answererRuntimeArn, config.agentChat);
    setEvaluatorRuntime(config.evaluatorRuntimeArn);
    root.render(
      <StrictMode>
        <AuthBoundary config={config}>
          <App />
        </AuthBoundary>
      </StrictMode>,
    );
  },
  (error: Error) =>
    root.render(
      <p className="auth-status">{i18n.t('configFailed', { message: error.message })}</p>,
    ),
);
