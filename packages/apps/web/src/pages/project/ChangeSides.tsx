import { useTranslation } from 'react-i18next';
import { changeSides } from '../../lib/change-sides';
import { changeFamily, type Change, type KnowledgeSnapshot } from '../../lib/knowledge';
import './change-sides.css';

const SHOWN = 3;

/** What a prepared change replaces, beside what it puts there: read before it is judged. */
export function ChangeSides({
  changes,
  snapshot,
}: {
  changes: Change[];
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('review');
  if (!changes.length) return null;
  return (
    <section className="change-sides" aria-label={t('sides.label')}>
      <span className="decision-section-label">{t('sides.label')}</span>
      <ul>
        {changes.slice(0, SHOWN).map((change, index) => (
          <li key={index}>
            <ChangeBeside change={change} snapshot={snapshot} />
          </li>
        ))}
      </ul>
      {changes.length > SHOWN && (
        <p className="change-sides-more">{t('sides.more', { count: changes.length - SHOWN })}</p>
      )}
    </section>
  );
}

/** One change: what it is about, and the two sides of it. Within a `.change-sides`. */
export function ChangeBeside({
  change,
  snapshot,
}: {
  change: Change;
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('review');
  const { t: tp } = useTranslation('project');
  const { about, now, then } = changeSides(change, snapshot);
  return (
    <>
      <p className="change-sides-about">
        <span>{tp(`review.family.${changeFamily(change)}`)}</span>
        {about && <strong>{about}</strong>}
      </p>
      <dl>
        {now !== null && (
          <div>
            <dt>{t('sides.now')}</dt>
            <dd data-nothing={!now || undefined}>{now || t('sides.nothing')}</dd>
          </div>
        )}
        <div data-then="">
          <dt>{t('sides.then')}</dt>
          <dd>{then}</dd>
        </div>
      </dl>
    </>
  );
}
