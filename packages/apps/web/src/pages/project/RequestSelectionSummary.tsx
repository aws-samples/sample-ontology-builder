import { ChevronDown } from 'lucide-react';
import { memo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { ClarifyReply, Question, ScopeSelection } from '../../lib/questions';
import { clarificationOffer } from './clarification-batch';
import { questionLabels } from './question-labels';
import { selectionSubject } from './selection-subject';
import { readScopeSelection } from './ScopeSelectionCard';
import './request-selection-summary.css';

export type SubmittedSelection = {
  questionId: string;
  conversationId: string;
  reply: ClarifyReply;
  submittedAt: string;
  signature: string;
};

type Selection =
  | { kind: 'scope'; source: Question; parts: ScopeSelection['parts'] }
  | { kind: 'answer'; source: Question; value: string; conditionKey: string };

type ReplyValues = {
  option?: number | null;
  text?: string | null;
  scope_selection_id?: string | null;
  selected_parts?: number[] | null;
};

const identity = (question: Question) => `${question.conversation_id}\0${question.id}`;
const readable = (question: Question) =>
  !question.withheld && !question.cancel_requested && question.status !== 'cancelled';
const chronology = (left: Question, right: Question) =>
  Date.parse(left.asked_at) - Date.parse(right.asked_at) || left.id.localeCompare(right.id);

function selectionFrom(source: Question, reply: ReplyValues): Selection | undefined {
  const scope = readScopeSelection(source.answer?.scope_selection);
  const indexes = reply.selected_parts;
  if (source.answer?.scope_selection || reply.scope_selection_id != null || indexes != null) {
    if (
      !scope ||
      scope.id !== reply.scope_selection_id ||
      reply.option != null ||
      Boolean(reply.text?.trim()) ||
      !Array.isArray(indexes) ||
      !indexes.length ||
      indexes.length > scope.max_selected ||
      new Set(indexes).size !== indexes.length ||
      !indexes.every(
        (index) => Number.isSafeInteger(index) && scope.parts.some((part) => part.index === index),
      )
    )
      return undefined;
    return {
      kind: 'scope',
      source,
      parts: scope.parts.filter((part) => indexes.includes(part.index)),
    };
  }
  const clarification = source.answer?.clarification;
  if (!clarification) return undefined;
  const text = reply.text?.trim();
  if (text)
    return reply.option == null
      ? {
          kind: 'answer',
          source,
          value: text,
          conditionKey: JSON.stringify([clarification, 'text', text]),
        }
      : undefined;
  const option = reply.option;
  if (option == null || !Number.isSafeInteger(option) || option < 0) return undefined;
  const value = clarification.options[option]?.label;
  return value
    ? {
        kind: 'answer',
        source,
        value,
        conditionKey: JSON.stringify([clarification, 'option', option]),
      }
    : undefined;
}

/** Keep every submitted step; a later retry updates only its own original question. */
function selectedQuestions(
  questions: Question[],
  requestIds: readonly string[],
  submitted: SubmittedSelection[],
) {
  const wanted = new Set(requestIds);
  const current = questions.filter((question) => wanted.has(question.id));
  const byId = new Map(current.map((question) => [identity(question), question]));
  const readableLineage = (question: Question) => {
    const seen = new Set<string>();
    const visit = [question];
    while (visit.length) {
      const entry = visit.pop()!;
      const key = identity(entry);
      if (seen.has(key)) continue;
      seen.add(key);
      if (!readable(entry)) return false;
      for (const id of [entry.parent_id, entry.agent_turn_id, entry.term_answer?.question_id]) {
        if (!id) continue;
        const parent = byId.get(`${entry.conversation_id}\0${id}`);
        if (parent) visit.push(parent);
      }
    }
    return true;
  };
  const selections = new Map<string, Selection>();
  const savedAt = new Map<string, number>();
  const protectedSources = new Set<string>();
  for (const receipt of [...current].sort(chronology)) {
    const reply = receipt.term_answer;
    if (!reply) continue;
    const source = byId.get(`${receipt.conversation_id}\0${reply.question_id}`);
    if (!source) continue;
    const key = identity(source);
    if (!readableLineage(receipt) || !readableLineage(source)) {
      protectedSources.add(key);
      continue;
    }
    const selection = selectionFrom(source, reply);
    if (selection) {
      selections.set(key, selection);
      savedAt.set(key, Date.parse(receipt.asked_at));
    }
  }
  for (const key of protectedSources) selections.delete(key);
  // Intake may take time. Preserve the exact submitted choice until its saved receipt arrives.
  for (const item of [...submitted].sort((left, right) =>
    left.submittedAt.localeCompare(right.submittedAt),
  )) {
    const source = byId.get(`${item.conversationId}\0${item.questionId}`);
    if (
      !source ||
      protectedSources.has(identity(source)) ||
      (savedAt.get(identity(source)) ?? -Infinity) >= Date.parse(item.submittedAt) ||
      !readableLineage(source) ||
      clarificationOffer(source)?.signature !== item.signature
    )
      continue;
    const selection = selectionFrom(source, item.reply);
    if (selection) selections.set(identity(source), selection);
  }
  const depth = (selection: Selection) => {
    const seen = new Set<string>([identity(selection.source)]);
    const ancestors = new Set<string>();
    const visit = [selection.source];
    while (visit.length) {
      const entry = visit.pop()!;
      for (const id of [entry.parent_id, entry.agent_turn_id, entry.term_answer?.question_id]) {
        if (!id) continue;
        const key = `${entry.conversation_id}\0${id}`;
        if (seen.has(key)) continue;
        seen.add(key);
        if (selections.has(key)) ancestors.add(key);
        const parent = byId.get(key);
        if (parent) visit.push(parent);
      }
    }
    return ancestors.size;
  };
  return [...selections.values()]
    .map((selection) => ({ selection, depth: depth(selection) }))
    .sort(
      (left, right) =>
        left.depth - right.depth || chronology(left.selection.source, right.selection.source),
    )
    .map(({ selection }) => selection);
}

/** Refer to the first selected question only when its exact lineage identifies it. */
function selectionReferences(
  selections: Selection[],
  questions: Question[],
  requestIds: readonly string[],
) {
  const first = selections[0];
  const references = new Map<string, number>();
  if (first?.kind !== 'scope') return references;
  const wanted = new Set(requestIds);
  const byId = new Map(
    questions
      .filter((question) => wanted.has(question.id))
      .map((question) => [identity(question), question]),
  );
  for (const selection of selections.slice(1)) {
    const seen = new Set<string>([identity(first.source)]);
    let layer = [selection.source];
    while (layer.length) {
      const matches = new Set<number>();
      const next: Question[] = [];
      for (const source of layer) {
        const key = identity(source);
        if (seen.has(key)) continue;
        seen.add(key);
        first.parts.forEach((part, index) => {
          if (source.question === part.question) matches.add(index + 1);
        });
        for (const id of [
          source.parent_id,
          source.agent_turn_id,
          source.term_answer?.question_id,
        ]) {
          if (!id) continue;
          const parent = byId.get(`${source.conversation_id}\0${id}`);
          if (parent) next.push(parent);
        }
      }
      if (matches.size) {
        if (matches.size === 1) references.set(identity(selection.source), [...matches][0]);
        break;
      }
      layer = next;
    }
  }
  return references;
}

function RequestSelectionSummaryContent({
  questions,
  requestIds,
  snapshot,
  submitted = [],
}: {
  questions: Question[];
  requestIds: readonly string[];
  snapshot?: KnowledgeSnapshot;
  submitted?: SubmittedSelection[];
}) {
  const selections = selectedQuestions(questions, requestIds, submitted);
  return selections.length ? (
    <SelectionSummary
      key={identity(selections[0].source)}
      selections={selections}
      references={selectionReferences(selections, questions, requestIds)}
      snapshot={snapshot}
    />
  ) : null;
}

export const RequestSelectionSummary = memo(
  RequestSelectionSummaryContent,
  // Family arrays are rebuilt on polling; the saved questions themselves are immutable.
  // Membership, local selections and catalog changes must still redraw the summary.
  (before, after) =>
    before.snapshot === after.snapshot &&
    before.submitted === after.submitted &&
    before.questions.length === after.questions.length &&
    before.questions.every((question, index) => question === after.questions[index]) &&
    before.requestIds.length === after.requestIds.length &&
    before.requestIds.every((id, index) => id === after.requestIds[index]),
);

/** Abbreviate only an explicit parenthetical difference, retaining full text below. */
function scopeLabels(questions: string[]): string[] | undefined {
  if (questions.length < 2) return undefined;
  const candidates = questions.map((question) => [...question.matchAll(/\(([^()]*)\)/g)]);
  for (const [index, first] of candidates[0].entries()) {
    const template =
      questions[0].slice(0, first.index) + '\0' + questions[0].slice(first.index + first[0].length);
    const labels: string[] = [];
    for (const [at, question] of questions.entries()) {
      const match = candidates[at][index];
      if (
        !match ||
        !match[1].trim() ||
        match[1].length > 40 ||
        question.slice(0, match.index) + '\0' + question.slice(match.index + match[0].length) !==
          template
      )
        break;
      labels.push(match[1]);
    }
    if (labels.length === questions.length && new Set(labels).size === labels.length) return labels;
  }
  return undefined;
}

function SelectionOverview({
  root,
  selections,
  references,
  snapshot,
}: {
  root: Extract<Selection, { kind: 'scope' }>;
  selections: Selection[];
  references: Map<string, number>;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  const remaining = selections.filter(
    (selection) => selection !== root && !references.has(identity(selection.source)),
  );
  return (
    <>
      <ol className="request-selection-targets">
        {root.parts.map((part, index) => {
          const items = selections.filter(
            (selection) => references.get(identity(selection.source)) === index + 1,
          );
          const scopes = items.filter(
            (selection): selection is Extract<Selection, { kind: 'scope' }> =>
              selection.kind === 'scope',
          );
          const expanded = new Set(scopes.map((selection) => selection.source.question));
          const queries = scopes.flatMap((selection) =>
            selection.parts
              .filter((query) => !expanded.has(query.question))
              .map((query) => ({ ...query, source: selection.source })),
          );
          const labels = scopeLabels(
            queries.map((query) => questionLabels(query.question, snapshot, query.source.question)),
          );
          const values = new Map<string, { value: string; sources: Question[] }>();
          for (const item of items) {
            if (item.kind !== 'answer') continue;
            const group = values.get(item.conditionKey) ?? { value: item.value, sources: [] };
            group.sources.push(item.source);
            values.set(item.conditionKey, group);
          }
          return (
            <li
              className="request-selection-target"
              data-target-number={index + 1}
              key={part.index}
            >
              <p className="request-selection-target-title">
                {questionLabels(part.question, snapshot, root.source.question)}
              </p>
              {values.size > 0 && (
                <ul className="request-selection-values">
                  {[...values].map(([key, group]) => {
                    const allTargets =
                      group.sources.some((source) => source.question === part.question) ||
                      (queries.length > 0 &&
                        queries.every((query) =>
                          group.sources.some((source) => source.question === query.question),
                        ));
                    return (
                      <li key={key}>
                        <p className="request-selection-value">{group.value}</p>
                        {(!allTargets || values.size > 1) && (
                          <ul className="request-selection-value-context">
                            {[
                              ...new Set(
                                group.sources.map((source) =>
                                  questionLabels(source.question, snapshot),
                                ),
                              ),
                            ].map((subject) => (
                              <li key={subject}>{subject}</li>
                            ))}
                          </ul>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
              {queries.length > 0 && (
                <details className="request-selection-scopes">
                  <summary>
                    {t('requestSelection.scopeCount', { count: queries.length })}
                    {labels && ` · ${labels.join(' · ')}`}
                  </summary>
                  <ol>
                    {queries.map((query) => (
                      <li key={`${identity(query.source)}:${query.index}`}>
                        {questionLabels(query.question, snapshot, query.source.question)}
                      </li>
                    ))}
                  </ol>
                </details>
              )}
            </li>
          );
        })}
      </ol>
      {remaining.length > 0 && (
        <div className="request-selection-unassigned">
          {remaining.map((selection) => (
            <section key={identity(selection.source)}>
              <p className="request-selection-subject">
                {questionLabels(selection.source.question, snapshot)}
              </p>
              {selection.kind === 'answer' ? (
                <p className="request-selection-value">{selection.value}</p>
              ) : (
                <ol>
                  {selection.parts.map((part) => (
                    <li key={part.index}>
                      {questionLabels(part.question, snapshot, selection.source.question)}
                    </li>
                  ))}
                </ol>
              )}
            </section>
          ))}
        </div>
      )}
    </>
  );
}

function SelectionEntries({
  selections,
  references,
  snapshot,
}: {
  selections: Selection[];
  references: Map<string, number>;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  const first = selections[0];
  const singleScope = selections.length === 1 && first.kind === 'scope';
  return (
    <div className="request-selection-entries">
      {selections.map((selection) => (
        <section
          className="request-selection-entry"
          data-selection-id={selection.source.id}
          data-reference={references.has(identity(selection.source)) || undefined}
          key={identity(selection.source)}
        >
          {!singleScope && (
            <p
              className="request-selection-subject"
              title={questionLabels(selection.source.question, snapshot)}
            >
              {selection === first && first.kind === 'scope'
                ? t('requestSelection.title', { count: first.parts.length })
                : selectionSubject(selection.source.question, snapshot)}
            </p>
          )}
          {selection.kind === 'scope' ? (
            <ol>
              {selection.parts.map((part) => (
                <li key={part.index}>
                  {questionLabels(part.question, snapshot, selection.source.question)}
                </li>
              ))}
            </ol>
          ) : (
            <p className="request-selection-value">{selection.value}</p>
          )}
        </section>
      ))}
    </div>
  );
}

function SelectionSummary({
  selections,
  references,
  snapshot,
}: {
  selections: Selection[];
  references: Map<string, number>;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(true);
  const first = selections[0];
  const compact = first.kind === 'scope' && selections.length > 1;
  return (
    <details
      className="request-selection-summary"
      open={open}
      onToggle={(event) => {
        if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
      }}
    >
      <summary>
        <span>
          {first.kind === 'scope'
            ? t('requestSelection.title', { count: first.parts.length })
            : t('requestSelection.allTitle')}
        </span>
        <ChevronDown size={13} aria-hidden="true" />
      </summary>
      {compact ? (
        <>
          <SelectionOverview
            root={first}
            selections={selections}
            references={references}
            snapshot={snapshot}
          />
          <details className="request-selection-history">
            <summary>{t('requestSelection.history')}</summary>
            <SelectionEntries selections={selections} references={references} snapshot={snapshot} />
          </details>
        </>
      ) : (
        <SelectionEntries selections={selections} references={references} snapshot={snapshot} />
      )}
    </details>
  );
}
