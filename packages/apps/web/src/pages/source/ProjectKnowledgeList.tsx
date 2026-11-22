import { ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { LoadError } from '../../components/LoadError';
import { DocumentLoading } from '../documents/DocumentLoading';
import { projectFocus, type Focus, type KnowledgeScope } from './knowledge-focus';
import { nodeText } from '../../lib/unified-concept-graph';

export function ProjectKnowledgeList({
  scope,
  onFocus,
  onOpenDocument,
}: {
  scope: KnowledgeScope;
  onFocus: (focus: Focus) => void;
  onOpenDocument?: (id: string) => void;
}) {
  const { t } = useTranslation('concepts');
  const list = scope.projectList;
  if (!list) return null;
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">{t('projectGraph.title')}</p>
        <h3>
          {t('projectGraph.allKnowledge')} <span className="inspector-count">{list.total}</span>
        </h3>
      </header>
      {list.error ? (
        <LoadError error={list.error} />
      ) : (
        <>
          <ul className="item-list">
            {list.nodes.map((node) => (
              <li key={node.id} className="item">
                <button
                  type="button"
                  className="item-head"
                  onClick={() => {
                    if (node.kind === 'document') onOpenDocument?.(node.origin_id);
                    else {
                      const focus = projectFocus(node, scope.snapshot);
                      if (focus) onFocus(focus);
                    }
                  }}
                >
                  <span>
                    <strong>{nodeText(node).label}</strong>
                    <small>
                      {t(`projectGraph.kinds.${node.kind}`, { defaultValue: node.kind })} ·{' '}
                      {t(node.applied ? 'projectGraph.applied' : 'projectGraph.sourceBased')}
                    </small>
                  </span>
                  <ChevronRight size={14} className="item-chevron" />
                </button>
              </li>
            ))}
          </ul>
          {list.loading && <DocumentLoading />}
          {list.more && (
            <Button variant="secondary" disabled={list.loading} onClick={list.loadMore}>
              {t('projectGraph.more')}
            </Button>
          )}
          {!list.loading && !list.nodes.length && (
            <p className="inspector-note">{t('projectGraph.empty')}</p>
          )}
        </>
      )}
    </div>
  );
}
