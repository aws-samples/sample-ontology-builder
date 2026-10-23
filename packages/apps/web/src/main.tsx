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
import './styles/tokens.css';
import './styles/base.css';
import './styles/glass.css';
import { markRefraction } from './components/Glass';

markRefraction();
clearKeptTokens();
const root = createRoot(document.getElementById('root')!);

Promise.all([loadConfig(), ready]).then(
  ([config]) => {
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
