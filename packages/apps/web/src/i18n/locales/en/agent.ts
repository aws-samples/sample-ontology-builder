import type { Messages } from '../../messages';
import type ko from '../ko/agent';
export default {
  title: 'What was checked',
  thinking: 'Choosing the knowledge and tools this question needs',
  waiting: 'Waiting for an active data query to finish',
  cancelled: 'Stopped',
  completed: 'Checks complete',
  failed: 'Some checks could not finish',
  resume: 'Reconnect',
  result: 'Open data result {{number}}',
  calls: '{{count}} tool calls',
  repeated: '×{{count}}',
  models: '{{count}} model calls',
  cost: 'Estimated model cost',
  tools: {
    list_metrics: 'Find related metrics',
    get_metric: 'Read the metric definition',
    describe_knowledge: 'Read the data structure',
    get_source_context: 'Read the data description materials',
    list_documents: 'Find related documents',
    search_documents: 'Search document text',
    get_document_knowledge: 'Read document knowledge',
    get_document_evidence: 'Check the original evidence',
    ask: 'Query the data',
    get_question: 'Read query results',
    reply: 'Query using your clarification',
  },
} satisfies Messages<typeof ko>;
