import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { CopyButton } from '../../components/CopyButton';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { ApiError } from '../../lib/api';
import {
  promptGroups,
  promptKeys,
  promptRefusals,
  promptsApi,
  shortId,
  type PromptRefusal,
  type PromptState,
} from '../../lib/prompt-screen';
import { appliedAt, PromptApplications } from './PromptApplications';
import { PromptEditor, useRefusalText } from './PromptEditor';
import { PromptList } from './PromptList';
import './prompt-screen.css';

const TABS = ['prompts', 'history'] as const;

function without<T>(record: Record<string, T>, name: string): Record<string, T> {
  return Object.fromEntries(Object.entries(record).filter(([key]) => key !== name));
}

/**
 * The prompts the models are sent: read a stored set, edit prompts into a new one (the
 * service unchanged), and apply a set to every function, or the repository's back.
 * Opened by its shortcut (PromptShortcut); what is typed stays while it is closed.
 */
export default function PromptScreen({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useTranslation('prompts');
  const cache = useQueryClient();
  const tabsId = useId();
  const refusalText = useRefusalText();
  const state = useQuery({
    queryKey: promptKeys.state,
    queryFn: ({ signal }) => promptsApi.state(signal),
    enabled: open,
  });
  // The set shown: one opened or just saved, else the one the functions run.
  const [viewing, setViewing] = useState<string | null>(null);
  const shown = viewing ?? state.data?.live;
  // A stored set never changes (its id is its content's hash).
  const set = useQuery({
    queryKey: promptKeys.set(shown ?? ''),
    queryFn: ({ signal }) => promptsApi.set(shown!, signal),
    enabled: Boolean(shown),
    staleTime: Infinity,
  });
  const [diff, setDiff] = useState(false);
  const deployedId = state.data?.deployed;
  const deployed = useQuery({
    queryKey: promptKeys.set(deployedId ?? ''),
    queryFn: ({ signal }) => promptsApi.set(deployedId!, signal),
    enabled: diff && Boolean(deployedId),
    staleTime: Infinity,
  });
  const [tab, setTab] = useState<(typeof TABS)[number]>('prompts');
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [refused, setRefused] = useState<Record<string, PromptRefusal>>({});
  const [saved, setSaved] = useState<string | null>(null);
  // The set an application waits to be confirmed for.
  const [confirming, setConfirming] = useState<string | null>(null);
  const [applied, setApplied] = useState(false);

  const texts = set.data?.texts ?? {};
  const names = Object.keys(texts);
  const current =
    selected && selected in texts ? selected : (promptGroups(names)[0]?.names[0] ?? undefined);
  const unsaved = Object.keys(drafts);
  const edited = new Set(set.data?.edited ?? []);

  const save = useMutation({
    mutationFn: () => promptsApi.store(shown!, drafts),
    onMutate: () => setRefused({}),
    onSuccess: ({ id }) => {
      setViewing(id);
      setDrafts({});
      setSaved(id);
    },
    onError: (error) => {
      const reasons = promptRefusals(error);
      setRefused(reasons);
      const first = promptGroups(Object.keys(reasons))[0]?.names[0];
      if (first) setSelected(first);
    },
  });
  const apply = useMutation({
    mutationFn: ({ setId, revision }: { setId: string; revision: number }) =>
      promptsApi.apply(setId, revision),
    onSuccess: (next: PromptState) => {
      cache.setQueryData(promptKeys.state, next);
      setViewing(null);
      setConfirming(null);
      setSaved(null);
      setApplied(true);
    },
  });
  const conflict = apply.error instanceof ApiError && apply.error.status === 409;

  const edit = (name: string, text: string) => {
    // An edit holds the set it was made over, though another is applied meanwhile.
    if (!viewing && shown) setViewing(shown);
    setDrafts((now) => (text === texts[name] ? without(now, name) : { ...now, [name]: text }));
    setRefused((now) => without(now, name));
    setSaved(null);
    setApplied(false);
  };
  const discard = (name: string) => {
    setDrafts((now) => without(now, name));
    setRefused((now) => without(now, name));
  };
  const openSet = (setId: string | null) => {
    setViewing(setId);
    setSaved(null);
    setRefused({});
    setTab('prompts');
  };
  const reload = () => {
    apply.reset();
    setConfirming(null);
    void state.refetch();
  };

  const live = state.data?.live;
  const body = state.isError ? (
    <LoadError error={state.error} onRetry={() => void state.refetch()} />
  ) : !state.data ? (
    <p className="prompt-screen-wait">{t('loading')}</p>
  ) : (
    <>
      <div className="prompt-screen-status">
        <div>
          <span className="prompt-screen-label">{t('live')}</span>
          <code title={state.data.live}>{shortId(state.data.live)}</code>
          <span data-mark={live === deployedId ? 'repository' : 'applied'}>
            {t(live === deployedId ? 'repository' : 'appliedHere')}
          </span>
          {state.data.applied && (
            <small>
              {t('appliedBy', {
                by: state.data.applied.by,
                at: appliedAt(state.data.applied.at),
              })}
            </small>
          )}
        </div>
        <p className="field-hint">{t('deployNote')}</p>
        <p className="field-hint">{t('scope')}</p>
        {live !== deployedId && (
          <Button
            variant="secondary"
            disabled={apply.isPending}
            onClick={() => {
              apply.reset();
              setConfirming(deployedId!);
            }}
          >
            {t('revert')}
          </Button>
        )}
      </div>
      <div className="prompt-screen-body">
        <aside>
          <TabList
            className="prompt-screen-tabs"
            label={t('tabs.label')}
            idBase={tabsId}
            tabs={TABS}
            value={tab}
            onChange={setTab}
            render={(key) => t(`tabs.${key}`)}
          />
          <div
            role="tabpanel"
            id={panelId(tabsId, tab)}
            aria-labelledby={tabId(tabsId, tab)}
            className="prompt-screen-panel"
          >
            {tab === 'prompts' ? (
              set.isError ? (
                <LoadError compact error={set.error} onRetry={() => void set.refetch()} />
              ) : (
                <PromptList
                  names={names}
                  selected={current}
                  onSelect={setSelected}
                  edited={edited}
                  unsaved={new Set(unsaved)}
                  refused={refused}
                  filter={filter}
                  onFilter={setFilter}
                />
              )
            ) : (
              <PromptApplications
                history={state.data.history}
                live={state.data.live}
                deployed={state.data.deployed}
                blocked={unsaved.length > 0}
                onOpen={openSet}
              />
            )}
          </div>
        </aside>
        <div className="prompt-screen-main">
          <div className="prompt-screen-viewing">
            <span className="prompt-screen-label">{t('viewing')}</span>
            {shown && <code title={shown}>{shortId(shown)}</code>}
            {shown === deployedId && <span data-mark="repository">{t('repository')}</span>}
            {set.data && <small>{t('editedCount', { count: set.data.edited.length })}</small>}
            {shown !== live && (
              <Button
                variant="ghost"
                disabled={unsaved.length > 0}
                title={unsaved.length > 0 ? t('history.blocked') : undefined}
                onClick={() => openSet(null)}
              >
                {t('backToLive')}
              </Button>
            )}
          </div>
          {current !== undefined && (
            <PromptEditor
              key={`${shown}-${current}`}
              name={current}
              base={texts[current]}
              text={drafts[current] ?? texts[current]}
              deployed={deployed.data?.texts[current]}
              edited={edited.has(current)}
              unsaved={current in drafts}
              refusal={refused[current]}
              diff={diff}
              onDiff={setDiff}
              onChange={(text) => edit(current, text)}
              onDiscard={() => discard(current)}
            />
          )}
        </div>
      </div>
      <footer className="prompt-screen-actions">
        <div className="prompt-screen-said">
          {save.error && (
            <div role="alert" className="form-error">
              <p>{save.error.message}</p>
              {Object.keys(refused).length > 0 && (
                <ul>
                  {Object.entries(refused).map(([name, reason]) => (
                    <li key={name}>
                      <code>{name}</code>: {refusalText(reason, texts[name] ?? '')}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {apply.error && (
            <div role="alert" className="form-error">
              <p>{apply.error.message}</p>
              {conflict && (
                <Button variant="secondary" onClick={reload}>
                  {t('reload')}
                </Button>
              )}
            </div>
          )}
          {confirming ? (
            <div className="prompt-screen-confirm">
              <p>
                {confirming === deployedId
                  ? t('confirmRevert')
                  : t('confirmApply', { id: shortId(confirming) })}
              </p>
              <Button
                disabled={apply.isPending}
                onClick={() => apply.mutate({ setId: confirming, revision: state.data!.revision })}
              >
                {t(apply.isPending ? 'applying' : 'confirm')}
              </Button>
              <Button
                variant="ghost"
                disabled={apply.isPending}
                onClick={() => setConfirming(null)}
              >
                {t('cancel')}
              </Button>
            </div>
          ) : saved ? (
            <div className="prompt-screen-saved" role="status">
              <p>
                {t('saved', { id: shortId(saved) })}{' '}
                <CopyButton
                  text={saved}
                  said={{
                    copy: t('copy.copy'),
                    copied: t('copy.copied'),
                    failed: t('copy.failed'),
                  }}
                />
              </p>
              <p className="field-hint">{t('evaluateHint')}</p>
            </div>
          ) : applied ? (
            <p role="status">{t('applied')}</p>
          ) : (
            <p className="field-hint">
              {unsaved.length > 0 ? t('unsaved', { count: unsaved.length }) : t('saveHint')}
            </p>
          )}
        </div>
        <div className="prompt-screen-buttons">
          <Button
            variant="secondary"
            disabled={unsaved.length === 0 || save.isPending || !shown}
            onClick={() => save.mutate()}
          >
            {t(save.isPending ? 'saving' : 'save')}
          </Button>
          <Button
            disabled={unsaved.length > 0 || !shown || shown === live || apply.isPending}
            title={unsaved.length > 0 ? t('applyUnsaved') : undefined}
            onClick={() => {
              apply.reset();
              setConfirming(shown!);
            }}
          >
            {t('apply')}
          </Button>
        </div>
      </footer>
    </>
  );
  return (
    <Dialog open={open} title={t('title')} onClose={onClose} className="prompt-screen-dialog">
      <div className="prompt-screen">{body}</div>
    </Dialog>
  );
}
