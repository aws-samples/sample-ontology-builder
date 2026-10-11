// A review of description materials in the shape a live source takes, no one's data: three
// services' 39 dictionary collections named without their service, and 44 raw JSONL files
// named `aiready_<service>_<collection>` (packages/core/tests/synthetic_context.py is the
// same case through the real binding). 37 files bound by themselves, 3 only a person can
// decide, 4 the dictionary does not describe. `legacy` is the review as it was read before
// collections were chosen automatically: every file unbound, nothing applied.

type Basis = 'auto' | 'person' | 'ambiguous' | 'suggested' | 'none';
type Relation = 'exact' | 'service' | 'suffix' | 'prefix' | 'none';

const GENERIC = ['id', 'createdAt', 'updatedAt', 'tenantId'];
const SERVICES: Record<string, Record<string, string[]>> = {
  KAI: {
    agent_errors: ['errorCode', 'errorMessage', 'agentId', 'sessionId', 'stepIndex', 'severity'],
    agent_sessions: ['sessionId', 'agentId', 'userId', 'startedAt', 'endedAt', 'turns', 'steps'],
    agent_steps: ['stepId', 'sessionId', 'tool', 'inputTokens', 'outputTokens', 'durationMs'],
    prompts: ['promptId', 'title', 'ownerId', 'visibility', 'tags'],
    prompt_versions: ['versionId', 'promptId', 'body', 'version', 'publishedAt'],
    tool_calls: ['callId', 'tool', 'stepId', 'ok', 'durationMs', 'errorCode'],
    feedback: ['feedbackId', 'sessionId', 'rating', 'comment', 'userId'],
    users: ['userId', 'displayName', 'role', 'locale', 'lastSeenAt'],
    devices: ['deviceId', 'platform', 'osVersion', 'appVersion', 'model', 'pushToken'],
    events: ['name'],
    session_events: ['eventId', 'sessionId', 'name', 'payload', 'seq'],
    accounts: ['accountId', 'email', 'plan', 'status', 'seats', 'country'],
    model_usage: ['usageId', 'modelId', 'inputTokens', 'outputTokens', 'costUsd', 'day'],
    evaluations: ['evaluationId', 'suite', 'score', 'passed', 'modelId'],
  },
  MOA: {
    orders: ['orderId', 'buyerId', 'total', 'currency', 'status', 'placedAt', 'items'],
    order_items: ['orderItemId', 'orderId', 'sku', 'qty', 'price'],
    payments: ['paymentId', 'orderId', 'method', 'amount', 'capturedAt', 'status'],
    refunds: ['refundId', 'paymentId', 'amount', 'reason'],
    carts: ['cartId', 'buyerId', 'itemCount', 'abandoned'],
    products: ['sku', 'title', 'price', 'category', 'sellerId', 'active'],
    coupons: ['code', 'discount', 'expiresAt', 'usageLimit'],
    devices: ['deviceId', 'platform', 'osVersion', 'appVersion', 'model', 'pushToken'],
    accounts: ['accountId', 'email', 'plan', 'status', 'seats', 'country'],
    shipments: ['shipmentId', 'orderId', 'carrier', 'trackingNo', 'shippedAt', 'deliveredAt'],
    reviews: ['reviewId', 'sku', 'rating', 'body', 'buyerId'],
    inventory: ['sku', 'warehouse', 'onHand', 'reserved'],
    sellers: ['sellerId', 'name', 'rating', 'joinedAt', 'country'],
  },
  LUMI: {
    documents: ['documentId', 'title', 'mime', 'bytes', 'sourceId'],
    chunks: ['chunkId', 'documentId', 'ordinal', 'text', 'tokens'],
    embeddings: ['chunkId', 'modelId', 'dimensions', 'norm'],
    search_logs: ['queryId', 'query', 'hits', 'latencyMs', 'userId', 'clicked'],
    access_logs: ['logId', 'actorId', 'action', 'resource', 'ip', 'result', 'sessionId'],
    audit_logs: ['logId', 'actorId', 'action', 'resource', 'ip', 'result', 'before'],
    collections: ['collectionId', 'name', 'ownerId', 'documentCount'],
    sources: ['sourceId', 'kind', 'uri', 'lastSyncAt'],
    sync_jobs: ['jobId', 'sourceId', 'state', 'startedAt', 'finishedAt', 'documents'],
    quotas: ['quotaId', 'metric', 'limit', 'used'],
    alerts: ['alertId', 'rule', 'severity', 'firedAt', 'acked'],
    errors: ['errorCode', 'errorMessage', 'component', 'severity'],
  },
};
const GROUP: Record<string, string> = { KAI: 'Agent', MOA: 'Commerce', LUMI: 'Search' };

const collectionId = (service: string, name: string) => `${service.toLowerCase()}-${name}`;

export const COLLECTIONS = Object.entries(SERVICES).flatMap(([service, names]) =>
  Object.keys(names).map((name) => ({
    id: collectionId(service, name),
    group: GROUP[service],
    service,
    name,
    label: '',
    description: `${service} ${name} 기록`,
  })),
);

type File = {
  stem: string;
  basis: Basis;
  collection?: string;
  relation?: Relation;
  candidates?: { collection: string; name: Relation; other?: boolean }[];
};

const FILES: File[] = [
  ...Object.entries(SERVICES).flatMap(([service, names]) =>
    Object.keys(names)
      .filter((name) => !['devices', 'accounts'].includes(name))
      .map((name) => ({
        stem: `aiready_${service.toLowerCase()}_${name}`,
        basis: 'auto' as const,
        collection: collectionId(service, name),
        relation: 'service' as const,
      })),
  ),
  {
    stem: 'aiready_moa_orders_2026_09',
    basis: 'auto',
    collection: 'moa-orders',
    relation: 'prefix',
  },
  {
    stem: 'aiready_kai_agent_errors_archive',
    basis: 'auto',
    collection: 'kai-agent_errors',
    relation: 'prefix',
  },
  {
    stem: 'aiready_devices',
    basis: 'ambiguous',
    candidates: [
      { collection: 'kai-devices', name: 'suffix' },
      { collection: 'moa-devices', name: 'suffix' },
    ],
  },
  {
    stem: 'aiready_accounts',
    basis: 'ambiguous',
    candidates: [
      { collection: 'kai-accounts', name: 'suffix' },
      { collection: 'moa-accounts', name: 'suffix' },
    ],
  },
  {
    stem: 'aiready_lumi_logs',
    basis: 'ambiguous',
    candidates: [
      { collection: 'lumi-audit_logs', name: 'none' },
      { collection: 'lumi-access_logs', name: 'none' },
    ],
  },
  { stem: 'aiready_kai_tmp_export', basis: 'none' },
  { stem: 'aiready_lumi_debug_trace', basis: 'none' },
  { stem: 'aiready_moa_cache_dump', basis: 'none' },
  {
    stem: 'aiready_moa_agent_errors',
    basis: 'none',
    candidates: [
      { collection: 'kai-agent_errors', name: 'suffix', other: true },
      { collection: 'lumi-errors', name: 'suffix', other: true },
    ],
  },
];

const fieldsOf = (id: string) => {
  const found = COLLECTIONS.find((c) => c.id === id)!;
  return [...GENERIC, ...SERVICES[found.service][found.name]];
};

/** Evidence as the binding reports it: most declared fields there, a few the data adds. */
function evidence(collection: string, name: Relation, index: number, other = false) {
  const declared = fieldsOf(collection).length;
  const matched = declared - (index % 3);
  const fields = matched + 1 + (index % 2);
  const nameScore = { exact: 1, service: 1, suffix: 0.6, prefix: 0.5, none: 0 }[name];
  return {
    collection,
    name,
    matched,
    declared,
    covered: matched,
    fields,
    incompatible: 0,
    distinct_matched: matched - 4,
    distinct_declared: declared - 4,
    other_service: other,
    score:
      Math.round((nameScore + 0.7 * (matched / declared) + 0.3 * (matched / fields)) * 1e4) / 1e4,
  };
}

const material = {
  document_id: 'doc-dictionary',
  purpose: 'schema' as const,
  analysis_version: 1,
  name: 'AI Ready 데이터 명세서 v3.xlsx',
  file_version: 'v1',
  sha256: 'hash',
  parser_version: 'source-context-1',
};
const guide = {
  ...material,
  document_id: 'doc-guide',
  purpose: 'guide' as const,
  name: 'AI Ready 서비스 운영 가이드.pdf',
};

const datasetId = (stem: string) => `upload-${stem}`;

export function datasets(legacy: boolean) {
  return FILES.map((file) => ({
    id: datasetId(file.stem),
    source_id: 's1',
    upload_id: datasetId(file.stem),
    file_name: `${file.stem}.jsonl`,
    origin: { relative_path: '', service: '', region: '', collection: '' },
    root_table: `aiready_files.${file.stem}`,
    tables: [
      `aiready_files.${file.stem}`,
      ...(file.stem.endsWith('agent_sessions') ? [`aiready_files.${file.stem}_steps`] : []),
      ...(file.stem.includes('moa_orders') ? [`aiready_files.${file.stem}_items`] : []),
    ],
    collection_id: legacy ? null : (file.collection ?? null),
    suggested_collections: [
      ...(file.collection ? [file.collection] : []),
      ...(file.candidates ?? []).map((c) => c.collection),
    ],
  }));
}

export function matches() {
  return FILES.map((file, index) => ({
    dataset: datasetId(file.stem),
    basis: file.basis,
    collection: file.collection ?? null,
    candidates: file.collection
      ? [evidence(file.collection, file.relation!, index)]
      : (file.candidates ?? []).map((c) => evidence(c.collection, c.name, 0, c.other)),
  }));
}

const citation = (row: number, quote: string) => ({
  document_id: material.document_id,
  analysis_version: 1,
  segment: 0,
  sheet: 'KAI',
  row,
  cell: `G${row}`,
  quote,
  start: 0,
  end: quote.length,
});

type Status = 'exact' | 'structural' | 'ambiguous' | 'conflict' | 'unavailable';

/** Field descriptions of the bound files: most exact and applied; a few date fields whose
 * data is text; two documents that describe one field differently. */
export function bindings(legacy: boolean) {
  if (legacy) return [];
  const result = [];
  let row = 2;
  for (const file of FILES.filter((f) => f.collection)) {
    const collection = COLLECTIONS.find((c) => c.id === file.collection)!;
    for (const field of fieldsOf(collection.id)) {
      row += 1;
      const dated = /At$/.test(field) && field !== 'createdAt';
      const status: Status = dated
        ? 'conflict'
        : field === 'steps' || field === 'items'
          ? 'structural'
          : 'exact';
      result.push({
        id: `b-${file.stem}-${field}`,
        material: material.document_id,
        claim: {
          id: `c-${collection.id}-${field}`,
          collection: collection.id,
          kind: 'field' as const,
          path: [`k:${field}`],
          physical_name: '',
          declared_type: dated ? 'Date' : 'String',
          description: `${collection.name}의 ${field}`,
          key_note: '',
          term: '',
          synonyms: [],
          citation: citation(row, `${collection.name}의 ${field}`),
        },
        collection,
        status,
        targets:
          status === 'structural'
            ? [
                {
                  dataset: datasetId(file.stem),
                  table: `aiready_files.${file.stem}_${field}`,
                  column: null,
                  path: [`k:${field}`, '[]'],
                  type: '',
                },
              ]
            : [
                {
                  dataset: datasetId(file.stem),
                  table: `aiready_files.${file.stem}`,
                  column: field.toLowerCase(),
                  path: [`k:${field}`],
                  type: 'string',
                },
              ],
        reason: dated ? '명세 타입과 실제 컬럼 타입의 확인이 필요합니다.' : '',
        accepted: !dated,
        conflicts: [] as string[],
        resolved: false,
      });
    }
  }
  // The guide says what severity means otherwise: one of the two has to be chosen.
  const severity = result.find((b) => b.id === 'b-aiready_kai_agent_errors-severity')!;
  const other = {
    ...severity,
    id: 'b-guide-severity',
    material: guide.document_id,
    claim: {
      ...severity.claim,
      id: 'c-guide-severity',
      description: '운영 가이드의 장애 등급 (P1~P4)',
      citation: {
        ...severity.claim.citation,
        document_id: guide.document_id,
        sheet: '',
        cell: '',
        quote: '장애 등급은 P1~P4로 나눈다',
      },
    },
  };
  for (const [one, two] of [
    [severity, other],
    [other, severity],
  ]) {
    one.status = 'conflict';
    one.accepted = false;
    one.reason = '같은 컬럼을 서로 다르게 설명한 자료가 있습니다.';
    one.conflicts = [two.id];
  }
  result.push(other);
  return result;
}

export function terms() {
  return [
    {
      term: '활성 에이전트',
      meaning: '최근 7일 동안 세션이 한 번 이상 있는 에이전트',
      synonyms: ['active agent'],
      collections: ['kai-agent_sessions'],
      citation: citation(3, '최근 7일 동안 세션이 한 번 이상 있는 에이전트'),
      requirement: 'definition' as const,
      proof: 'unknown' as const,
      evidence_bindings: [],
    },
    {
      term: '구매 확정',
      meaning: '배송 완료 후 7일이 지난 주문',
      synonyms: [],
      collections: ['moa-orders', 'moa-shipments'],
      citation: citation(4, '배송 완료 후 7일이 지난 주문'),
      requirement: 'definition' as const,
      proof: 'unknown' as const,
      evidence_bindings: [],
    },
    {
      term: '검색 성공',
      meaning: '결과를 한 번 이상 클릭한 검색',
      synonyms: ['search success'],
      collections: ['lumi-search_logs'],
      citation: citation(5, '결과를 한 번 이상 클릭한 검색'),
      requirement: 'definition' as const,
      proof: 'unknown' as const,
      evidence_bindings: [],
    },
    {
      term: '장애',
      meaning:
        '에이전트 오류 중 재시도할 수 없는 것\n\n다른 자료의 정의: 운영 가이드의 P1·P2 등급 사건',
      synonyms: [],
      collections: ['kai-agent_errors'],
      citation: citation(6, '에이전트 오류 중 재시도할 수 없는 것'),
      requirement: 'definition_required' as const,
      proof: 'unknown' as const,
      evidence_bindings: [],
    },
  ];
}

export function review(legacy: boolean, phase = 'review', version = 4) {
  const all = bindings(legacy);
  const counts: Record<string, number> = {};
  for (const b of all) counts[b.status] = (counts[b.status] ?? 0) + 1;
  return {
    draft: {
      id: 'context-1',
      source_id: 's1',
      phase,
      version,
      created_at: '2026-10-11T00:00:00Z',
      updated_at: '2026-10-11T00:00:00Z',
      materials: [
        { document_id: material.document_id, purpose: 'schema' },
        { document_id: guide.document_id, purpose: 'guide' },
      ],
      material_refs: [material, guide],
      confirmed_revision: phase === 'review' ? '' : 'r'.repeat(64),
      analysis_id: '',
      base_version: null,
      error: '',
      analysis_status: '',
      knowledge_version: null,
      candidate: false,
    },
    datasets: datasets(legacy),
    matches: legacy ? [] : matches(),
    matched: !legacy,
    choices: [] as { dataset: string; collection: string | null; pin: boolean }[],
    collections: COLLECTIONS,
    terms: terms(),
    term_definitions: legacy
      ? {}
      : { 장애: ['에이전트 오류 중 재시도할 수 없는 것', '운영 가이드의 P1·P2 등급 사건'] },
    counts,
    accepted: all.filter((b) => b.accepted).length,
    open_conflicts: legacy ? 0 : 1,
    warnings: [],
    analysis: null,
  };
}
