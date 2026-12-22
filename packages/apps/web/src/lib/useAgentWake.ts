import { useEffect } from 'react';
import { wakeAgent } from './agentChat';

/**
 * Wakes what answers a question as a person opens the chat, comes back to it, or begins to
 * write: what was started for them before may have stopped since (wakeAgent asks once in a
 * while, however often it is called).
 */
export function useAgentWake(projectId: string, enabled: boolean, writing: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const wake = () => {
      if (document.visibilityState === 'visible') wakeAgent(projectId);
    };
    wake();
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('focus', wake);
    return () => {
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('focus', wake);
    };
  }, [projectId, enabled, writing]);
}
