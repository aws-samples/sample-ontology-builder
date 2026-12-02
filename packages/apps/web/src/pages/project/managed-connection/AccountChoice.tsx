import { KeyRound, UserPlus } from 'lucide-react';
import { useId, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../../components/Button';
import { CopyButton } from '../../../components/CopyButton';
import { readOnlyUserSql, type FoundDatabase } from '../../../lib/connections';

/** The DB account the connector reads with: a secret found for the DB, or a new DB user
 * whose name and password Knoria keeps as a secret of its own. */
export type Account = {
  database: string;
  secretArn: string;
  newSecret: { username: string; password: string } | null;
};

const NEW = 'new';

export function AccountChoice({
  db,
  initial,
  onNext,
}: {
  db: FoundDatabase;
  initial?: Account;
  onNext: (account: Account) => void;
}) {
  const { t } = useTranslation('connections');
  const { t: tp } = useTranslation('project');
  const hint = useId();
  // The DB's own (managed) secret first.
  const secrets = [...db.secrets].sort(
    (a, b) => Number(b.origin === 'managed') - Number(a.origin === 'managed'),
  );
  const [database, setDatabase] = useState(initial?.database ?? db.database);
  const [choice, setChoice] = useState(
    initial ? (initial.newSecret ? NEW : initial.secretArn) : secrets.length === 0 ? NEW : '',
  );
  const [username, setUsername] = useState(initial?.newSecret?.username ?? '');
  const [password, setPassword] = useState(initial?.newSecret?.password ?? '');
  const creating = choice === NEW;
  const ready =
    database.trim() !== '' &&
    (creating ? username.trim() !== '' && password !== '' : choice !== '');
  const sql = readOnlyUserSql(db.engine, username, database);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready) return;
    onNext({
      database: database.trim(),
      secretArn: creating ? '' : choice,
      newSecret: creating ? { username: username.trim(), password } : null,
    });
  }

  return (
    <form className="managed-step" onSubmit={submit}>
      <div className="managed-heading">
        <h3>{t('account.title')}</h3>
        <p className="connect-intro">
          {db.label || db.identifier} · {t(`engine.${db.engine}`)} · {t(`kind.${db.kind}`)}
        </p>
      </div>

      <div className="managed-field">
        <label className="field">
          {t('account.database')}
          <input
            required
            aria-describedby={hint}
            value={database}
            onChange={(event) => setDatabase(event.target.value)}
          />
        </label>
        <span className="field-hint" id={hint}>
          {t('account.databaseHint')}
        </span>
      </div>

      <fieldset className="managed-accounts">
        <legend>{t('account.secrets')}</legend>
        {secrets.length === 0 && <p className="field-hint">{t('account.noSecrets')}</p>}
        {secrets.map((secret) => (
          <label key={secret.arn} className="managed-account">
            <input
              type="radio"
              name="managed-account"
              checked={choice === secret.arn}
              onChange={() => setChoice(secret.arn)}
            />
            <KeyRound size={16} aria-hidden="true" />
            <span>
              <strong>{secret.name}</strong>
              <span>{t(secret.origin === 'managed' ? 'account.managed' : 'account.found')}</span>
            </span>
          </label>
        ))}
        <label className="managed-account">
          <input
            type="radio"
            name="managed-account"
            checked={creating}
            onChange={() => setChoice(NEW)}
          />
          <UserPlus size={16} aria-hidden="true" />
          <span>
            <strong>{t('account.newUser')}</strong>
            <span>{t('account.newUserCaption')}</span>
          </span>
        </label>
      </fieldset>

      {creating && (
        <div className="managed-new-user">
          <div className="connect-row managed-credentials">
            <label className="field">
              {t('account.username')}
              <input
                required
                autoComplete="off"
                placeholder="knoria_reader"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
              />
            </label>
            <label className="field">
              {t('account.password')}
              <input
                required
                type="password"
                autoComplete="new-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </label>
          </div>
          <span className="field-hint">{t('account.passwordHint')}</span>
        </div>
      )}

      <div className="managed-sql">
        <p className="field-hint">{t('account.recommend')}</p>
        <div className="managed-sql-heading">
          <strong>{t('account.sql', { engine: t(`engine.${db.engine}`) })}</strong>
          <span className="connect-trust-value">
            <CopyButton
              text={sql}
              said={{
                copy: t('account.copySql'),
                copied: tp('desk.copied'),
                failed: tp('desk.copyFailed'),
              }}
            />
          </span>
        </div>
        <pre>
          <code>{sql}</code>
        </pre>
      </div>

      <div className="connect-actions">
        <Button type="submit" disabled={!ready}>
          {t('account.next')}
        </Button>
      </div>
    </form>
  );
}
