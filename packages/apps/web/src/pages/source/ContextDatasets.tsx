import { ArrowRight, CheckCircle2, CircleDashed, FileText, HelpCircle } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Select } from '../../components/Select';
import {
  collectionName,
  datasetGroups,
  datasetName,
  withChoice,
  type CollectionEvidence,
  type ContextChoice,
  type ContextCollection,
  type ContextDataset,
  type ContextReview,
  type DatasetMatch,
} from '../../lib/source-context';

type Save = (choices: ContextChoice[]) => void;
type Row = { dataset: ContextDataset; match?: DatasetMatch };

/** A search box only where the list is long enough to need one. */
const SEARCH_FROM = 12;

/** "이름·필드 11/12 일치": what the choice rests on, in one chip. */
function Evidence({ evidence }: { evidence?: CollectionEvidence }) {
  const { t } = useTranslation('sourceContext');
  if (!evidence) return null;
  const counts = { matched: evidence.matched, declared: evidence.declared };
  const named = evidence.name === 'exact' || evidence.name === 'service';
  const part = evidence.name === 'suffix' || evidence.name === 'prefix';
  const text = !evidence.declared
    ? t(named || part ? 'match.name' : 'match.noFields')
    : t(named ? 'match.nameFields' : part ? 'match.partFields' : 'match.fields', counts);
  return (
    <span
      className="context-evidence"
      data-strong={named || undefined}
      title={t('match.detail', {
        ...counts,
        covered: evidence.covered,
        fields: evidence.fields,
      })}
    >
      {text}
    </span>
  );
}

function FileLabel({ dataset }: { dataset: ContextDataset }) {
  const { t } = useTranslation('sourceContext');
  return (
    <span
      className="context-file"
      title={t('physical', { table: dataset.root_table, count: dataset.tables.length })}
    >
      <FileText size={14} aria-hidden="true" />
      <strong>{datasetName(dataset)}</strong>
    </span>
  );
}

/** One file's own choice, opened from its line: another collection, none, a range, or
 * the evidence's choice again. */
function Editor({
  view,
  row,
  disabled,
  save,
  onDone,
}: {
  view: ContextReview;
  row: Row;
  disabled: boolean;
  save: Save;
  onDone: () => void;
}) {
  const { t } = useTranslation('sourceContext');
  const id = useId();
  const { dataset, match } = row;
  const [collection, setCollection] = useState(dataset.collection_id ?? '');
  const [region, setRegion] = useState(dataset.origin?.region ?? '');
  const person = match?.basis === 'person';
  const offered = new Set(match?.candidates.map((c) => c.collection));
  const ordered = [
    ...view.collections.filter((c) => offered.has(c.id)),
    ...view.collections.filter((c) => !offered.has(c.id)),
  ];
  function choose() {
    const chosen = view.collections.find((c) => c.id === collection);
    const kept = collection === (dataset.collection_id ?? '') && !person;
    save(
      withChoice(
        view,
        dataset.id,
        // A range alone on the evidence's choice keeps that choice the evidence's.
        kept
          ? { dataset: dataset.id, collection: null, region, pin: false }
          : {
              dataset: dataset.id,
              collection: collection || null,
              service: chosen ? chosen.service || chosen.group || '' : null,
              region,
              pin: true,
            },
      ),
    );
    onDone();
  }
  return (
    <div className="context-editor">
      <div className="context-editor-fields">
        <div className="field">
          <label htmlFor={`${id}-collection`}>
            {t('chooseFor', { name: datasetName(dataset) })}
          </label>
          <Select
            id={`${id}-collection`}
            value={collection}
            disabled={disabled}
            onChange={(event) => setCollection(event.target.value)}
          >
            <option value="">{t('doNotBind')}</option>
            {ordered.map((c) => (
              <option key={c.id} value={c.id}>
                {offered.has(c.id) ? `${t('suggested')} · ` : ''}
                {collectionName(c)}
              </option>
            ))}
          </Select>
        </div>
        <label className="field">
          {t('region')}
          <input
            value={region}
            maxLength={120}
            disabled={disabled}
            onChange={(event) => setRegion(event.target.value)}
          />
        </label>
      </div>
      <div className="context-editor-actions">
        {person && (
          <Button
            variant="ghost"
            disabled={disabled}
            onClick={() => {
              save(withChoice(view, dataset.id, null));
              onDone();
            }}
          >
            {t('backToAuto')}
          </Button>
        )}
        <Button variant="ghost" onClick={onDone}>
          {t('cancel')}
        </Button>
        <Button variant="secondary" disabled={disabled} onClick={choose}>
          {t('save')}
        </Button>
      </div>
    </div>
  );
}

/** A file only the person can decide: the close candidates side by side, none chosen. */
function OpenCard({
  view,
  row,
  disabled,
  save,
}: {
  view: ContextReview;
  row: Row;
  disabled: boolean;
  save: Save;
}) {
  const { t } = useTranslation('sourceContext');
  const [other, setOther] = useState(false);
  const { dataset, match } = row;
  const byId = new Map(view.collections.map((c) => [c.id, c]));
  const name = datasetName(dataset);
  function pick(collection: ContextCollection | null) {
    save(
      withChoice(view, dataset.id, {
        dataset: dataset.id,
        collection: collection?.id ?? null,
        service: collection ? collection.service || collection.group || '' : null,
        pin: true,
      }),
    );
  }
  return (
    <li className="context-card">
      <div className="context-card-head">
        <FileLabel dataset={dataset} />
        <span className="context-chip" data-tone="warning">
          {t(`why.${match?.basis === 'suggested' ? 'suggested' : 'ambiguous'}`)}
        </span>
      </div>
      <div className="context-options" role="group" aria-label={t('chooseFor', { name })}>
        {match?.candidates
          .filter((c) => byId.has(c.collection) && !c.other_service)
          .map((candidate) => {
            const collection = byId.get(candidate.collection)!;
            return (
              <button
                type="button"
                key={candidate.collection}
                className="context-option"
                disabled={disabled}
                onClick={() => pick(collection)}
              >
                <span className="context-option-name">{collectionName(collection)}</span>
                <Evidence evidence={candidate} />
              </button>
            );
          })}
        <button
          type="button"
          className="context-option context-option-none"
          disabled={disabled}
          onClick={() => pick(null)}
        >
          <span className="context-option-name">{t('doNotBind')}</span>
        </button>
      </div>
      {other ? (
        <Editor
          view={view}
          row={row}
          disabled={disabled}
          save={save}
          onDone={() => setOther(false)}
        />
      ) : (
        <Button variant="ghost" className="context-more" onClick={() => setOther(true)}>
          {t('otherCollection')}
        </Button>
      )}
    </li>
  );
}

/** A bound or unbound file in one line; opening it shows its own choice. */
function Line({
  view,
  row,
  disabled,
  save,
}: {
  view: ContextReview;
  row: Row;
  disabled: boolean;
  save: Save;
}) {
  const { t } = useTranslation('sourceContext');
  const [editing, setEditing] = useState(false);
  const { dataset, match } = row;
  const collection = view.collections.find((c) => c.id === dataset.collection_id);
  const evidence = match?.candidates.find((c) => c.collection === dataset.collection_id);
  const other = !collection && match?.candidates.some((c) => c.other_service);
  return (
    <li className="context-line" data-editing={editing || undefined}>
      <FileLabel dataset={dataset} />
      <span className="context-line-target">
        {collection ? (
          <>
            <ArrowRight size={13} aria-hidden="true" />
            <span title={collectionName(collection)}>{collection.label || collection.name}</span>
          </>
        ) : (
          <span className="context-line-none">
            {t(
              match?.basis === 'person'
                ? 'why.personNone'
                : other
                  ? 'why.otherService'
                  : 'why.none',
            )}
          </span>
        )}
      </span>
      <span className="context-line-meta">
        {match?.basis === 'person' ? (
          <span className="context-chip" data-tone="info">
            {t('why.person')}
          </span>
        ) : (
          collection && <Evidence evidence={evidence} />
        )}
        {!!dataset.origin?.region && <span className="context-chip">{dataset.origin.region}</span>}
      </span>
      {!editing && (
        <Button
          variant="ghost"
          className="context-line-action"
          disabled={disabled}
          aria-label={t('changeFor', { name: datasetName(dataset) })}
          onClick={() => setEditing(true)}
        >
          {t(collection ? 'change' : 'choose')}
        </Button>
      )}
      {editing && (
        <Editor
          view={view}
          row={row}
          disabled={disabled}
          save={save}
          onDone={() => setEditing(false)}
        />
      )}
    </li>
  );
}

function Lines({
  view,
  rows,
  disabled,
  save,
  grouped,
}: {
  view: ContextReview;
  rows: Row[];
  disabled: boolean;
  save: Save;
  grouped: boolean;
}) {
  const { t } = useTranslation('sourceContext');
  const [search, setSearch] = useState('');
  const byId = new Map(view.collections.map((c) => [c.id, c]));
  const shown = rows.filter((row) =>
    `${row.dataset.file_name} ${row.dataset.root_table} ${byId.get(row.dataset.collection_id ?? '')?.name ?? ''}`
      .toLowerCase()
      .includes(search.trim().toLowerCase()),
  );
  // By service, as the dictionary is laid out; a service of none comes last.
  const services = new Map<string, Row[]>();
  for (const row of shown) {
    const collection = byId.get(row.dataset.collection_id ?? '');
    const service = grouped ? collection?.service || collection?.group || '' : '';
    services.set(service, [...(services.get(service) ?? []), row]);
  }
  return (
    <>
      {rows.length >= SEARCH_FROM && (
        <input
          type="search"
          className="context-search"
          aria-label={t('datasetSearch')}
          placeholder={t('datasetSearch')}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      )}
      {[...services].map(([service, members]) => (
        <div className="context-service" key={service || '-'}>
          {grouped && service && (
            <h4>
              {service}
              <small>{members.length}</small>
            </h4>
          )}
          <ul className="context-lines">
            {members.map((row) => (
              <Line key={row.dataset.id} view={view} row={row} disabled={disabled} save={save} />
            ))}
          </ul>
        </div>
      ))}
      {!shown.length && <p className="field-hint">{t('noMatch')}</p>}
    </>
  );
}

/** The data tab: what was bound by itself folded away with its evidence, the files only the
 * person can decide open, and the ones no collection describes. */
export function ContextDatasets({
  view,
  disabled,
  save,
}: {
  view: ContextReview;
  disabled: boolean;
  save: Save;
}) {
  const { t } = useTranslation('sourceContext');
  const groups = datasetGroups(view);
  const people = groups.bound.filter((row) => row.match?.basis === 'person').length;
  const missing = view.collections.filter(
    (collection) => !view.datasets.some((data) => data.collection_id === collection.id),
  );
  return (
    <div className="context-datasets">
      {!!groups.open.length && (
        <section className="context-group" data-tone="warning" aria-labelledby="context-open">
          <header>
            <HelpCircle size={16} aria-hidden="true" />
            <h3 id="context-open">{t('groups.open')}</h3>
            <span className="context-count">{groups.open.length}</span>
          </header>
          <p className="field-hint">{t('groups.openHint')}</p>
          <ul className="context-cards">
            {groups.open.map((row) => (
              <OpenCard
                key={row.dataset.id}
                view={view}
                row={row}
                disabled={disabled}
                save={save}
              />
            ))}
          </ul>
        </section>
      )}
      {!!groups.bound.length && (
        <details className="context-group" data-tone="success">
          <summary>
            <CheckCircle2 size={16} aria-hidden="true" />
            <span className="context-group-title">{t('groups.bound')}</span>
            <span className="context-count">{groups.bound.length}</span>
            {!!people && <small>{t('groups.byPerson', { count: people })}</small>}
          </summary>
          <p className="field-hint">{t('groups.boundHint')}</p>
          <Lines view={view} rows={groups.bound} disabled={disabled} save={save} grouped />
        </details>
      )}
      {!!groups.unbound.length && (
        <details className="context-group" data-tone="muted">
          <summary>
            <CircleDashed size={16} aria-hidden="true" />
            <span className="context-group-title">{t('groups.unbound')}</span>
            <span className="context-count">{groups.unbound.length}</span>
          </summary>
          <p className="field-hint">{t('groups.unboundHint')}</p>
          <Lines
            view={view}
            rows={groups.unbound}
            disabled={disabled}
            save={save}
            grouped={false}
          />
        </details>
      )}
      {!!missing.length && (
        <details className="context-group context-missing" data-tone="muted">
          <summary>
            <span className="context-group-title">{t('missingCollections')}</span>
            <span className="context-count">{missing.length}</span>
          </summary>
          <p className="field-hint">{t('missingHint')}</p>
          <ul>
            {missing.map((collection) => (
              <li key={collection.id}>{collectionName(collection)}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
