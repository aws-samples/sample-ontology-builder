import { useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { FoundDatabase, ManagedConnection, Picked } from '../../../lib/connections';
import { keys } from '../../../lib/query-keys';
import { AccountChoice, type Account } from './AccountChoice';
import { Checklist } from './Checklist';
import { DatabaseChoice } from './DatabaseChoice';
import { Provisioning } from './Provisioning';
import './managed-connection.css';

type Stage =
  | { at: 'database' }
  | { at: 'account'; db: FoundDatabase; account?: Account }
  | { at: 'review'; db: FoundDatabase; account: Account }
  | { at: 'progress'; id: string; name: string; db?: FoundDatabase; account?: Account };

const STEPS = ['database', 'account', 'review', 'progress'] as const;

function picked(db: FoundDatabase, account: Account): Picked {
  return {
    kind: db.kind,
    identifier: db.identifier,
    database: account.database,
    secret_arn: account.secretArn,
    // By its name: the password is sent only to start, apart (Checklist).
    new_secret: account.newSecret && { username: account.newSecret.username },
    consents: [],
  };
}

/**
 * Knoria makes the JDBC connection (way B): pick a DB it found in the account, the DB
 * account to read with, agree to what the checklist would change, connect, then pick the
 * schemas once it is made. The hand-made catalog path is one click away (`onManual`).
 */
export function ManagedConnect({
  projectId,
  onBack,
  onManual,
  onSaved,
}: {
  projectId: string;
  /** Back to the ways of connecting. */
  onBack: () => void;
  onManual: () => void;
  onSaved: (sourceId: string) => void;
}) {
  const { t } = useTranslation('connections');
  const queryClient = useQueryClient();
  const [stage, setStage] = useState<Stage>({ at: 'database' });

  function back() {
    switch (stage.at) {
      case 'database':
        return onBack();
      case 'account':
        return setStage({ at: 'database' });
      case 'review':
        return setStage({ at: 'account', db: stage.db, account: stage.account });
      case 'progress':
        return setStage({ at: 'database' });
    }
  }

  function resume(connection: ManagedConnection) {
    const db = queryClient
      .getQueryData<{ databases: FoundDatabase[] }>(keys.connectionDiscovery(projectId))
      ?.databases.find(
        (found) =>
          found.kind === connection.db.kind && found.identifier === connection.db.identifier,
      );
    setStage({ at: 'progress', id: connection.id, name: connection.db.identifier, db });
  }

  return (
    <div className="connect-db managed-connect">
      <div className="managed-top">
        <button type="button" className="connect-back" onClick={back}>
          <ArrowLeft size={14} aria-hidden="true" />
          {t('back')}
        </button>
        <ol className="managed-progress" aria-hidden="true">
          {STEPS.map((step) => (
            <li
              key={step}
              className={
                step === stage.at
                  ? 'is-current'
                  : STEPS.indexOf(step) < STEPS.indexOf(stage.at)
                    ? 'is-past'
                    : undefined
              }
            />
          ))}
        </ol>
      </div>

      {stage.at === 'database' && (
        <DatabaseChoice
          projectId={projectId}
          onPick={(db) => setStage({ at: 'account', db })}
          onResume={resume}
          onManual={onManual}
        />
      )}
      {stage.at === 'account' && (
        <AccountChoice
          db={stage.db}
          initial={stage.account}
          onNext={(account) => setStage({ at: 'review', db: stage.db, account })}
        />
      )}
      {stage.at === 'review' && (
        <Checklist
          projectId={projectId}
          db={stage.db}
          picked={picked(stage.db, stage.account)}
          password={stage.account.newSecret?.password ?? ''}
          onStarted={(connection) =>
            setStage({
              at: 'progress',
              id: connection.id,
              name: stage.db.identifier,
              db: stage.db,
              account: stage.account,
            })
          }
        />
      )}
      {stage.at === 'progress' && (
        <Provisioning
          key={stage.id}
          projectId={projectId}
          connectionId={stage.id}
          defaultName={stage.name}
          onRetry={() =>
            setStage(
              stage.db && stage.account
                ? { at: 'review', db: stage.db, account: stage.account }
                : stage.db
                  ? { at: 'account', db: stage.db }
                  : { at: 'database' },
            )
          }
          onRemoved={() => setStage({ at: 'database' })}
          onSaved={onSaved}
        />
      )}
    </div>
  );
}
