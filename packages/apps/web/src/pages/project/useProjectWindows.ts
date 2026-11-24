import { useState, type CSSProperties } from 'react';
import type { View } from '../source/knowledge-focus';
import type { AnswerTrace } from '../source/knowledge-search';
import type { ModalView } from './SourcesModal';
import type { StartWith } from './StartPath';
import { useWindowInUrl } from './window-url';

type Modal = {
  selected?: ModalView;
  sourceId?: string;
  knowledgeAt?: View;
  knowledgeVersion?: number;
  knowledgeTrace?: AnswerTrace;
  origin: CSSProperties;
};

const MODAL_VIEWS = ['databases', 'documents', 'definitions', 'apis', 'knowledge'] as const;
const blankModal = () => ({ origin: {} });

/** The modal grows out of whatever was clicked. */
export function originOf(rect: DOMRect): CSSProperties {
  return {
    '--source-entry-x': `${rect.x + rect.width / 2 - window.innerWidth / 2}px`,
    '--source-entry-y': `${rect.y + rect.height / 2 - window.innerHeight / 2}px`,
  } as CSSProperties;
}

/**
 * What is open over the project page: the sources window (in the address, window-url),
 * and the dialogs beside it: connecting a database, uploading a CSV, a review of changes,
 * the questions passed on. And the ways the page opens them.
 */
export function useProjectWindows() {
  const [modal, setModal] = useWindowInUrl<Modal>(MODAL_VIEWS, blankModal);
  const [connecting, setConnecting] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [passedOnOpen, setPassedOnOpen] = useState(false);
  const [reviewing, setReviewing] = useState<'pending' | 'proposals' | 'overlaps' | null>(null);
  const openKnowledge = (
    knowledgeAt?: View,
    knowledgeVersion?: number,
    knowledgeTrace?: AnswerTrace,
  ) =>
    setModal({ selected: 'knowledge', knowledgeAt, knowledgeVersion, knowledgeTrace, origin: {} });
  // A saved source opens in the sources window, where its analysis shows progress.
  const openSource = (sourceId: string) =>
    setModal({ selected: 'databases', sourceId, origin: {} });
  /** The sources window at a view, grown out of what was clicked. */
  const openSources = (selected: ModalView | undefined, rect: DOMRect) =>
    setModal({ selected, origin: originOf(rect) });
  /** A first step chosen: a database or a CSV in their dialogs, else the sources window. */
  const start = (how: StartWith) => {
    if (how === 'database') setConnecting(true);
    else if (how === 'csv') setUploading(true);
    else setModal({ selected: how === 'documents' ? 'documents' : 'databases', origin: {} });
  };
  return {
    modal,
    setModal,
    openKnowledge,
    openSource,
    openSources,
    start,
    connecting,
    setConnecting,
    uploading,
    setUploading,
    passedOnOpen,
    setPassedOnOpen,
    reviewing,
    setReviewing,
  };
}
