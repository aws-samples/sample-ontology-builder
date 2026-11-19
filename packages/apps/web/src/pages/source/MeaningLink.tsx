import { Link2, X } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { tableTitle, type Change, type KnowledgeSnapshot, type Meaning } from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { EditDialog, Field } from './edit-parts';

// Items a person links as one business meaning (edit.MeaningLink): metrics, words and
// concepts that name the same thing, each keeping its own definition. The decision is the
// person's, with what it rests on; it goes into the draft and is reviewed with its
// impact like every edit. The server mints a new meaning's id and records who decided.

type Kind = 'metric' | 'term' | 'concept';
type Item = { kind: Kind; id: string; label: string; detail: string; meaning?: string | null };

const SHOWN = 30;

function itemsOf(snapshot: KnowledgeSnapshot): Item[] {
  const tables = new Map(snapshot.tables.map((t) => [t.id, t]));
  return [
    ...snapshot.metrics.map((m) => {
      const table = tables.get(m.table);
      return {
        kind: 'metric' as const,
        id: m.id,
        label: m.label,
        detail: table ? tableTitle(table) : m.table,
        meaning: m.meaning_id,
      };
    }),
    ...(snapshot.terms ?? []).map((w) => ({
      kind: 'term' as const,
      id: w.term,
      label: w.term,
      detail: w.meaning,
      meaning: w.meaning_id,
    })),
    ...(snapshot.concepts ?? []).map((c) => ({
      kind: 'concept' as const,
      id: c.name,
      label: c.label,
      detail: c.name,
      meaning: (c as { meaning_id?: string | null }).meaning_id,
    })),
  ];
}

const nameOf = (meaning: Meaning) => Object.values(meaning.labels)[0] ?? meaning.id;

export function meaningLink(
  picked: Item[],
  said: { name: string; definition: string; evidence: string },
  language: string,
  now: Date,
): Change {
  const of = (kind: Kind) => picked.filter((i) => i.kind === kind).map((i) => i.id);
  return {
    kind: 'meaning.link',
    meaning: 'new',
    labels: { [language]: said.name.trim() },
    ...(said.definition.trim() ? { definition: said.definition.trim() } : {}),
    metrics: of('metric'),
    terms: of('term'),
    concepts: of('concept'),
    evidence: [said.evidence.trim()],
    decided_by: '',
    decided_at: now.toISOString(),
  };
}

/** "같은 뜻 묶기": two or more items chosen by search, a name, and what it rests on. */
export function MeaningLinkButton({ snapshot }: { snapshot: KnowledgeSnapshot }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [words, setWords] = useState('');
  const [picked, setPicked] = useState<Item[]>([]);
  const [name, setName] = useState('');
  const [definition, setDefinition] = useState('');
  const [evidence, setEvidence] = useState('');
  const all = useMemo(() => itemsOf(snapshot), [snapshot]);
  if (!draft) return null;
  const key = (i: Item) => `${i.kind}:${i.id}`;
  const chosen = new Set(picked.map(key));
  const asked = words.trim().toLowerCase();
  const found = asked
    ? all
        .filter((i) => !chosen.has(key(i)))
        .filter((i) => `${i.label} ${i.detail} ${i.id}`.toLowerCase().includes(asked))
        .slice(0, SHOWN)
    : [];
  const reset = () => {
    setWords('');
    setPicked([]);
    setName('');
    setDefinition('');
    setEvidence('');
  };
  const ready = picked.length >= 2 && name.trim() && evidence.trim();
  return (
    <>
      <button type="button" className="edit-button" onClick={() => setOpen(true)}>
        <Link2 size={13} aria-hidden="true" />
        {t('meanings.link')}
      </button>
      <EditDialog
        title={t('meanings.linkTitle')}
        open={open}
        ready={Boolean(ready)}
        onClose={() => {
          setOpen(false);
          reset();
        }}
        onSave={() => {
          if (!ready) return;
          draft.add(
            meaningLink(
              picked,
              { name, definition, evidence },
              snapshot.base_language ?? 'ko',
              new Date(),
            ),
          );
          reset();
        }}
      >
        <p className="field-hint">{t('meanings.linkHint')}</p>
        <Field label={t('meanings.find')}>
          <input
            value={words}
            placeholder={t('meanings.findPlaceholder')}
            onChange={(e) => setWords(e.target.value)}
          />
        </Field>
        {found.length > 0 && (
          <ul className="meaning-found" aria-label={t('meanings.found')}>
            {found.map((i) => (
              <li key={key(i)}>
                <button
                  type="button"
                  disabled={Boolean(i.meaning)}
                  title={i.meaning ? t('meanings.alreadyLinked') : undefined}
                  onClick={() => setPicked((p) => [...p, i])}
                >
                  <em>{t(`meanings.kind.${i.kind}`)}</em> {i.label}
                  <small>{i.detail}</small>
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="meaning-picked" aria-label={t('meanings.picked')}>
          {picked.length === 0 ? (
            <small>{t('meanings.pickTwo')}</small>
          ) : (
            picked.map((i) => (
              <span key={key(i)} className="meaning-chip">
                <em>{t(`meanings.kind.${i.kind}`)}</em> {i.label}
                <button
                  type="button"
                  aria-label={t('meanings.unpick', { name: i.label })}
                  onClick={() => setPicked((p) => p.filter((x) => key(x) !== key(i)))}
                >
                  <X size={11} aria-hidden="true" />
                </button>
              </span>
            ))
          )}
        </div>
        <Field label={t('meanings.name')}>
          <input
            value={name}
            required
            placeholder={t('meanings.namePlaceholder')}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <Field label={t('meanings.definition')}>
          <textarea rows={2} value={definition} onChange={(e) => setDefinition(e.target.value)} />
        </Field>
        <Field label={t('meanings.evidence')}>
          <input
            value={evidence}
            required
            placeholder={t('meanings.evidencePlaceholder')}
            onChange={(e) => setEvidence(e.target.value)}
          />
        </Field>
      </EditDialog>
    </>
  );
}

/** The meanings a person linked, each with its items; an item can be taken out of one. */
export function MeaningList({ snapshot }: { snapshot: KnowledgeSnapshot }) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const meanings = snapshot.meanings ?? [];
  const all = useMemo(() => itemsOf(snapshot), [snapshot]);
  if (!meanings.length) return null;
  return (
    <section className="meaning-list" aria-label={t('meanings.title')}>
      <h6>{t('meanings.title')}</h6>
      <ul className="item-list">
        {meanings.map((m) => {
          const members = all.filter((i) => i.meaning === m.id);
          return (
            <li key={m.id} className="item">
              <div className="item-body">
                <strong>{nameOf(m)}</strong>
                {m.definition && <p>{m.definition}</p>}
                <p className="chips">
                  {members.map((i) => (
                    <span key={`${i.kind}:${i.id}`} className="meaning-chip">
                      <em>{t(`meanings.kind.${i.kind}`)}</em> {i.label}
                      {draft && (
                        <button
                          type="button"
                          aria-label={t('meanings.takeOut', { name: i.label })}
                          onClick={() =>
                            draft.add({
                              kind: 'meaning.unlink',
                              meaning: m.id,
                              metrics: i.kind === 'metric' ? [i.id] : [],
                              terms: i.kind === 'term' ? [i.id] : [],
                              concepts: i.kind === 'concept' ? [i.id] : [],
                            })
                          }
                        >
                          <X size={11} aria-hidden="true" />
                        </button>
                      )}
                    </span>
                  ))}
                </p>
                {m.decision.evidence.length > 0 && (
                  <small>
                    {t('meanings.restsOn', { evidence: m.decision.evidence.join(' · ') })}
                  </small>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
