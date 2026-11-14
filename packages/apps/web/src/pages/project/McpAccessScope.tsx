import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { ApiError, request } from '../../lib/api';
import type { McpConnection } from '../../lib/mcp-connection';
import { projectsApi, type Project } from '../../lib/projects';
import { ScopedConnections } from './ScopedConnections';

type Mode = 'current' | 'selected' | 'all';

export function McpAccessScope({
  projectId,
  config,
  onPrepared,
}: {
  projectId: string;
  config: McpConnection;
  onPrepared: (config: McpConnection | null) => void;
}) {
  const { t } = useTranslation('project');
  const [mode, setMode] = useState<Mode>('current');
  const [selected, setSelected] = useState([projectId]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(false);
  const [listFailed, setListFailed] = useState(false);
  const [pending, setPending] = useState(false);
  const [prepared, setPrepared] = useState(false);
  const [error, setError] = useState('');
  const [made, setMade] = useState(0);
  const [listOpen, setListOpen] = useState(false);
  const [preparedClient, setPreparedClient] = useState('');
  const revision = useRef(0);
  useEffect(() => {
    if (mode !== 'selected') return;
    const controller = new AbortController();
    projectsApi.list(controller.signal).then(
      ({ projects }) => {
        if (!controller.signal.aborted) {
          setProjects(projects);
          setLoading(false);
        }
      },
      () => {
        if (!controller.signal.aborted) {
          setListFailed(true);
          setLoading(false);
        }
      },
    );
    return () => controller.abort();
  }, [mode]);
  useEffect(
    () => () => {
      revision.current++;
    },
    [],
  );
  const reset = () => {
    revision.current++;
    setPrepared(false);
    setPreparedClient('');
    setPending(false);
    setError('');
    onPrepared(null);
  };
  const choose = (value: Mode) => {
    reset();
    setMode(value);
    setLoading(value === 'selected');
    setListFailed(false);
    if (value === 'all') {
      onPrepared({ ...config, projectIds: null });
      setPrepared(true);
    }
  };
  const prepare = async () => {
    const at = ++revision.current;
    setPending(true);
    setError('');
    try {
      const result = await request<{ client_id: string; project_ids: string[]; subject: string }>(
        `/projects/${encodeURIComponent(projectId)}/mcp-connections`,
        { method: 'POST', body: JSON.stringify({ mode, project_ids: selected }) },
      );
      if (at !== revision.current) return;
      onPrepared({
        ...config,
        clientId: result.client_id,
        projectIds: result.project_ids,
        subject: result.subject,
      });
      setPrepared(true);
      setPreparedClient(result.client_id);
      setMade((value) => value + 1);
    } catch (failure) {
      if (at !== revision.current) return;
      if (failure instanceof ApiError && failure.status === 429) setListOpen(true);
      setError(
        t(
          failure instanceof ApiError && failure.status === 503
            ? 'mcp.access.unavailable'
            : failure instanceof ApiError && failure.status === 429
              ? 'mcp.access.limit'
              : 'mcp.access.failed',
        ),
      );
    } finally {
      if (at === revision.current) setPending(false);
    }
  };
  return (
    <fieldset className="mcp-access">
      <legend>{t('mcp.access.title')}</legend>
      <div className="mcp-access-modes">
        {(['current', 'selected', 'all'] as const).map((value) => (
          <label key={value}>
            <input
              type="radio"
              name={`mcp-scope-${projectId}`}
              checked={mode === value}
              onChange={() => choose(value)}
            />
            <span>{t(`mcp.access.${value}`)}</span>
          </label>
        ))}
      </div>
      {mode === 'selected' && (
        <div className="mcp-access-projects">
          {loading && <p role="status">{t('mcp.access.loading')}</p>}
          {listFailed && <p role="alert">{t('mcp.access.failed')}</p>}
          {projects.map((project) => (
            <label key={project.id}>
              <input
                type="checkbox"
                checked={selected.includes(project.id)}
                onChange={(event) => {
                  reset();
                  setSelected(
                    event.target.checked
                      ? [...selected, project.id]
                      : selected.filter((id) => id !== project.id),
                  );
                }}
              />
              <span>{project.name}</span>
            </label>
          ))}
        </div>
      )}
      <p className="field-hint">
        {t(mode === 'all' ? 'mcp.access.allHint' : 'mcp.access.limitedHint')}
      </p>
      {error && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
      {mode !== 'all' && !prepared && (
        <Button
          onClick={() => void prepare()}
          disabled={pending || (mode === 'selected' && (loading || listFailed || !selected.length))}
        >
          {t(pending ? 'mcp.access.preparing' : 'mcp.access.prepare')}
        </Button>
      )}
      {prepared && (
        <>
          <p role="status" className="mcp-access-ready">
            {t('mcp.access.ready')}
          </p>
          <p className="field-hint">{t('mcp.access.reconnect')}</p>
        </>
      )}
      <ScopedConnections
        projectId={projectId}
        revision={made}
        open={listOpen}
        onToggle={setListOpen}
        onRevoked={(clientId) => {
          // The copied settings of a revoked connection can no longer sign in.
          if (clientId === preparedClient) reset();
        }}
      />
    </fieldset>
  );
}
