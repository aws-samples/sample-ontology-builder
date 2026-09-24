import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './app/App';
import { AuthBoundary } from './app/auth';
import { loadConfig } from './lib/config';
import 'pretendard/dist/web/variable/pretendardvariable-dynamic-subset.css';
import '@fontsource-variable/outfit';
import './styles/tokens.css';
import './styles/glass.css';
import './styles/base.css';

const root = createRoot(document.getElementById('root')!);

loadConfig().then(
  (config) =>
    root.render(
      <StrictMode>
        <AuthBoundary config={config}>
          <App />
        </AuthBoundary>
      </StrictMode>,
    ),
  (error: Error) =>
    root.render(<p className="auth-status">설정을 불러오지 못했습니다: {error.message}</p>),
);
