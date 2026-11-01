import { useEffect, useRef, useState } from 'react';
import type { Question } from '../../lib/questions';

/** HTTP acceptance can precede data intake; a still-pending choice must be retryable at idle. */
export function useChoiceSubmission(status: Question['status'], busy: boolean, failed: boolean) {
  const [sent, setSent] = useState(false);
  const [retry, setRetry] = useState(false);
  const submitted = useRef(false);
  const sawOwnBusy = useRef(false);
  const failedBefore = useRef(failed);

  useEffect(() => {
    const failure = failed && !failedBefore.current;
    failedBefore.current = failed;
    if (!sent) return;
    if (busy) sawOwnBusy.current = true;
    if (status !== 'needs_clarification' || (!failure && !(sawOwnBusy.current && !busy))) return;
    submitted.current = false;
    sawOwnBusy.current = false;
    setSent(false);
    setRetry(true);
  }, [status, busy, failed, sent]);

  const begin = () => {
    if (submitted.current) return false;
    submitted.current = true;
    sawOwnBusy.current = false;
    setRetry(false);
    setSent(true);
    return true;
  };

  return { sent, retry, submitted, begin };
}
