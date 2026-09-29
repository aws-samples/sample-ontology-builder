import { Compass, RotateCcw, TriangleAlert } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { isRouteErrorResponse, Link, useRouteError } from 'react-router';
import '../components/ui.css';

/** An address the app has no page for, or a page it may not show. */
export function NotFound() {
  const { t } = useTranslation();
  return (
    <section className="route-state" aria-labelledby="route-state-title">
      <Compass size={28} aria-hidden="true" />
      <h1 id="route-state-title">{t('notFound.title')}</h1>
      <p>{t('notFound.body')}</p>
      <Link className="button button-primary" to="/">
        {t('notFound.home')}
      </Link>
    </section>
  );
}

/**
 * What a page that threw while drawing shows, in place of the router's developer screen:
 * the shell stays, and the way on is to reload or go back to the projects.
 */
export function RouteError() {
  const { t } = useTranslation();
  const error = useRouteError();
  if (isRouteErrorResponse(error) && error.status === 404) return <NotFound />;
  return (
    <section className="route-state" role="alert" aria-labelledby="route-state-title">
      <TriangleAlert size={28} aria-hidden="true" />
      <h1 id="route-state-title">{t('crashed.title')}</h1>
      <p>{t('crashed.body')}</p>
      <div className="route-state-actions">
        <button
          type="button"
          className="button button-primary"
          onClick={() => window.location.reload()}
        >
          <RotateCcw size={14} aria-hidden="true" />
          {t('crashed.reload')}
        </button>
        <Link className="button button-secondary" to="/">
          {t('notFound.home')}
        </Link>
      </div>
    </section>
  );
}
