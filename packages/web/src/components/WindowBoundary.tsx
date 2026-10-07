import { AlertTriangle, X } from 'lucide-react';
import { Component, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import './ui.css';

function WindowFailed({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="load-error" role="alert">
      <AlertTriangle size={18} aria-hidden="true" />
      <div className="load-error-text">
        <strong>{t('crashed.windowTitle')}</strong>
        <span>{t('crashed.windowBody')}</span>
      </div>
      <button type="button" className="load-error-retry" onClick={onClose}>
        <X size={13} aria-hidden="true" />
        {t('close')}
      </button>
    </div>
  );
}

/**
 * A window whose view threw while drawing says so inside the window, with the way out,
 * and the page under it stays. Left to the route's boundary the whole page goes, and
 * reloading does not help: the window is in the address, so it opens again.
 * Keyed by the view it holds, so another view draws afresh.
 */
export class WindowBoundary extends Component<
  { onClose: () => void; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? <WindowFailed onClose={this.props.onClose} /> : this.props.children;
  }
}
