import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, CircleAlert, LoaderCircle, RotateCw } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../../components/Button';
import {
  changeKey,
  connectionsApi,
  refusalCode,
  type Change,
  type FoundDatabase,
  type ManagedConnection,
  type Picked,
} from '../../../lib/connections';
import { keys } from '../../../lib/query-keys';
import { sayChange, sayCheck, sayCost } from './wording';

const REFUSED = ['no_secret', 'no_database', 'db_not_found', 'password_unreadable'] as const;

/**
 * What connecting the DB needs, as Knoria checked it: each row holds, or says the change
 * that makes it hold. Nothing is changed in the account without the person's agreement,
 * and "connect" waits until every change is agreed to; the agreed changes are sent as the
 * plan said them.
 */
export function Checklist({
  projectId,
  db,
  picked,
  password,
  onStarted,
}: {
  projectId: string;
  db: FoundDatabase;
  /** What the person chose, without consents. */
  picked: Picked;
  /** A new DB user's password: sent only to start, in the field CloudFront encrypts. */
  password: string;
  onStarted: (connection: ManagedConnection) => void;
}) {
  const { t } = useTranslation('connections');
  const queryClient = useQueryClient();
  const [agreed, setAgreed] = useState<ReadonlySet<string>>(new Set());
  const [changed, setChanged] = useState(false);
  const plan = useQuery({
    // Never the password: a key is kept and shown by tools; what identifies the plan.
    queryKey: [
      ...keys.connections(projectId),
      'plan',
      picked.kind,
      picked.identifier,
      picked.database,
      picked.secret_arn,
      picked.new_secret?.username ?? null,
    ],
    // The plan needs to know a new user is made, never its password (sent only to start).
    queryFn: () => connectionsApi.plan(projectId, picked),
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
  const changes = plan.data?.changes ?? [];
  const missing = changes.filter((change) => !agreed.has(changeKey(change)));
  const blocked = plan.data?.checks.some((check) => !check.ok && !check.change) ?? true;
  const start = useMutation({
    mutationFn: (consents: Change[]) =>
      connectionsApi.start(projectId, { ...picked, consents }, password),
    onSuccess: async (connection) => {
      await queryClient.invalidateQueries({ queryKey: keys.connections(projectId) });
      onStarted(connection);
    },
    onError: (error) => {
      // The account changed since the checklist was made: made again, read again.
      if (refusalCode(error) === 'consent_needed') {
        setChanged(true);
        void plan.refetch();
      }
    },
  });

  function toggle(change: Change) {
    const key = changeKey(change);
    setAgreed((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  const refused = refusalCode(start.error);
  const startError =
    start.isError && refused !== 'consent_needed'
      ? refused && (REFUSED as readonly string[]).includes(refused)
        ? t(`refused.${refused as (typeof REFUSED)[number]}`)
        : start.error.message
      : undefined;

  return (
    <div className="managed-step">
      <div className="managed-heading">
        <h3>{t('review.title')}</h3>
        <p className="connect-intro">{t('review.intro')}</p>
      </div>

      {plan.isPending ? (
        <p className="managed-status" role="status">
          <LoaderCircle className="spin" size={14} aria-hidden="true" />
          {t('review.checking')}
        </p>
      ) : plan.isError ? (
        <div className="managed-status">
          <p className="form-error" role="alert">
            {t('review.failed')} {plan.error.message}
          </p>
          <Button variant="secondary" onClick={() => void plan.refetch()}>
            <RotateCw size={14} aria-hidden="true" />
            {t('review.retry')}
          </Button>
        </div>
      ) : (
        <>
          {changed && (
            <p className="managed-notice" role="status">
              {t('review.changed')}
            </p>
          )}
          <ul className="managed-checks">
            {plan.data.checks.map((check) => {
              const change = check.change;
              const key = change ? changeKey(change) : check.code;
              const cost = change && sayCost(t, change);
              return (
                <li
                  key={`${check.code}:${key}`}
                  className={`managed-check ${check.ok ? 'is-ok' : 'is-needed'}`}
                >
                  {check.ok ? (
                    <CheckCircle2 size={16} aria-label={t('review.ok')} />
                  ) : (
                    <CircleAlert size={16} aria-label={t('review.needed')} />
                  )}
                  <div className="managed-check-body">
                    <p>{sayCheck(t, check)}</p>
                    {change && (
                      <>
                        <code className="managed-change">{sayChange(t, change)}</code>
                        {change.kind === 'secret_read' &&
                          typeof change.detail.kms_key_id === 'string' && (
                            <span className="field-hint">
                              {t('review.change.secretKey', { key: change.detail.kms_key_id })}
                            </span>
                          )}
                        {cost && <span className="field-hint">{cost}</span>}
                        <label className="managed-consent">
                          <input
                            type="checkbox"
                            checked={agreed.has(key)}
                            onChange={() => toggle(change)}
                          />
                          {t(`review.agree.${change.kind}`)}
                        </label>
                      </>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>

          <details className="connect-query-settings managed-details">
            <summary>{t('details')}</summary>
            <ul className="managed-facts">
              <li>
                {t('review.network', {
                  vpc: plan.data.database.network.vpc,
                  subnet: plan.data.subnet,
                  zone: plan.data.availability_zone,
                })}
              </li>
              <li>{t('review.host', { host: db.host, port: db.port })}</li>
              {db.security_groups.length > 0 && (
                <li>{t('review.groups', { groups: db.security_groups.join(', ') })}</li>
              )}
            </ul>
          </details>

          <div className="managed-consent-summary">
            <span className="field-hint" role="status">
              {changes.length === 0
                ? t('review.noChanges')
                : missing.length === 0
                  ? t('review.allAgreed')
                  : t('review.remaining', { count: missing.length })}
            </span>
            {missing.length > 1 && (
              <Button
                variant="ghost"
                onClick={() => setAgreed(new Set(changes.map((change) => changeKey(change))))}
              >
                {t('review.agreeAll')}
              </Button>
            )}
          </div>
          <p className="field-hint">{t('review.time')}</p>
          {startError && (
            <p className="form-error" role="alert">
              {startError}
            </p>
          )}
          <div className="connect-actions">
            <Button
              disabled={missing.length > 0 || blocked || start.isPending}
              onClick={() =>
                start.mutate(changes.filter((change) => agreed.has(changeKey(change))))
              }
            >
              {start.isPending ? t('review.starting') : t('review.connect')}
            </Button>
          </div>
        </>
      )}
    </div>
  );
}
