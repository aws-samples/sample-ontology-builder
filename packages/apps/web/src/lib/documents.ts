import i18n, { locale } from '../i18n';
import { putFile, request } from './api';
import { pickText, type Readiness, type Worded } from './display-text';
import { serverMessage } from './server-messages';
import type { TextForm } from './knowledge';

// A document, the segments it is cut into, and what its analysis asserts, each claim
// resting on an exact quote of a segment. Mirrors core/documents/model.py.

export type DocumentStatus = 'uploaded' | 'processing' | 'analyzed' | 'failed';
export type DocumentStage =
  'prepare' | 'extract' | 'resolve' | 'summarize' | 'index' | 'publish' | 'done';

export type DocumentQuality = {
  state: 'complete' | 'partial' | 'failed';
  segments: number;
  described: number;
  images: number;
  tables: number;
  cells: number;
  issues: string[];
  /** What to know of the reading that is no failure of it (a Markdown file's pictures not
   * uploaded with it): a quiet line, never a reason to check. */
  notes: string[];
};

export type DocumentRecord = {
  id: string;
  project_id: string;
  name: string;
  media_type: string;
  size: number;
  uploaded_by: string;
  uploaded_at: string;
  status: DocumentStatus;
  stage: DocumentStage | null;
  /** Within resolve: the document read whole, then indexed (stored apart from stage). */
  step?: 'summarize' | 'index' | null;
  /** When its analysis last started. */
  started_at?: string | null;
  segments: number;
  extracted: number;
  analysis_version: number | null;
  /** What the editor asked its latest analysis to look for (empty: nothing added). */
  instructions?: string;
  error: string;
  /** Pieces of the current analysis that could not be read, each with why: the analysis
   * is of the rest, so it is partial. */
  failed_batches?: Record<string, string>;
  /** Filled when an analysis is published: what it says, and how many of each concept. */
  summary?: string;
  concepts?: Record<string, number>;
  quality?: DocumentQuality | null;
  content_version?: number | null;
  connection_material?: boolean;
  connections?: { source_id: string; source_name: string }[];
  /** Waiting its turn in the analysis queue: its ticket, and (in a list) its place in
   * line, 1 being next. Documents are analyzed one at a time. */
  queue_ticket?: number | null;
  queue_position?: number | null;
  /** A collection's document: its path in the folder and its free-form metadata. */
  source?: {
    collection_id: string;
    import_id: string;
    path: string;
    title: string;
    document_type: string;
    metadata?: Record<string, string>;
  } | null;
};

/** A region of a page, as fractions of its width and height. */
export type Box = { left: number; top: number; width: number; height: number };

/** A picture on the page as the model read it: what it shows and what can be read off it. */
export type Figure = {
  kind: 'chart' | 'table' | 'diagram' | 'photo' | 'screenshot' | 'other';
  title: string;
  description: string;
  facts: string[];
  /** Where on the page it is, when the reading said (fractions of the page). */
  box?: Box | null;
};

/** What the page is about, read from its image and text together. */
export type PageAnalysis = {
  /** A blank or decorative page carries nothing to read. */
  kind?: 'content' | 'blank' | 'decorative';
  document_type?: string;
  purpose?: string;
  summary: string;
  key_information?: string[];
  figures: Figure[];
  /** What the page leaves unclear: "연도가 없어 7월 29일이 어느 해인지 불확실". */
  uncertainties?: string[];
  model: string;
  status?: 'complete' | 'partial' | 'failed';
  checks?: {
    question: string;
    answer: string;
    box: Box | null;
    rotation: number;
    status: 'read' | 'failed' | 'refused';
  }[];
  transcriptions?: { text: string; box: Box | null; uncertain: boolean }[];
};

/** One segment, light: enough to list pages, pick one, and see where evidence is. */
export type OutlineItem = {
  index: number;
  kind: Segment['kind'];
  page: number | null;
  start_s: number | null;
  end_s: number | null;
  title: string;
  has_image: boolean;
  summary: string;
  evidence: number;
};

export type Outline = {
  document_id: string;
  analysis_version: number | null;
  items: OutlineItem[];
};

export type Segment = {
  source_locations?: { path: string; row: number | null; column: string; source_sha256: string }[];
  index: number;
  kind: 'page' | 'slide' | 'sheet' | 'section' | 'audio' | 'video';
  page: number | null;
  start_s: number | null;
  end_s: number | null;
  title: string;
  /** Markdown. */
  text: string;
  /** Its lines: where each is on its page, or when it is said in a recording. */
  blocks: { text: string; box: Box | null; start_s?: number | null; end_s?: number | null }[];
  image_key: string | null;
  analysis?: PageAnalysis | null;
  source_text?: string | null;
  origin?: 'native' | 'ocr' | 'vision' | 'rendered';
  issues?: string[];
  cells?: {
    address: string;
    value: string;
    formula: string;
    cached_value: string | null;
    number_format: string;
    comment: string;
    start: number;
    end: number;
  }[];
  merged_ranges?: string[];
};

/** `segments[segment].text.slice(start, end) === quote`. */
export type Evidence = {
  segment: number;
  quote: string;
  start: number;
  end: number;
  box: Box | null;
  origin?: 'native' | 'ocr' | 'vision' | 'rendered';
  /** An Office file's own words, where its rendered page draws them. */
  page?: { segment: number; box: Box } | null;
};

/** A span of a segment's text to mark, and what picking it opens. */
export type Mark = { evidence: Evidence; id: string; active: boolean };

export type EntityLink = {
  iri: string | null;
  by: 'key' | 'code' | 'term' | 'document' | 'none';
  reason: string;
  /** The words that matched were the model's (a name it knew); the data confirmed it. */
  model_read: boolean;
  candidates: string[];
};

export type DocumentEntity = {
  id: string;
  name: string;
  aliases: string[];
  concept: string;
  proposed_concept: boolean;
  attributes: { name: string; value: string; evidence: Evidence }[];
  mentions: Evidence[];
  link: EntityLink;
};

export type DocumentRelation = {
  id: string;
  subject: string;
  predicate: string;
  proposed_predicate: boolean;
  label: string;
  object: string;
  evidence: Evidence;
};

export type DocumentStatement = {
  id: string;
  kind: 'definition' | 'rule' | 'metric' | 'fact';
  term: string;
  text: string;
  entities: string[];
  evidence: Evidence;
  /** Its term (label) and text (description) in the project's other languages. */
  i18n?: Record<string, TextForm>;
};

/** Which of the project's languages an analysis's words are prepared in. */
export type PreparedTexts = { base: string; languages: Record<string, Readiness> };

/** An analysis item's own words with its forms and the analysis's readiness, to pick. */
export function analysisWords(
  analysis: Pick<DocumentAnalysis, 'texts'>,
  own: { label?: string; description?: string },
  forms?: Record<string, TextForm>,
): Worded {
  return {
    ...own,
    forms,
    base: analysis.texts?.base,
    languages: analysis.texts?.languages,
  };
}

/**
 * One of an analysis's other words (its overview, a relation's label, an attribute's name,
 * a page's reading) as the reader reads it: its form in the screen's language, as prepared
 * with the analysis, else `text`. A page's words are taken only while they are the words
 * the analysis was published with (a page read again since is said as it now is).
 */
export function documentText(
  analysis: Pick<DocumentAnalysis, 'texts' | 'document_texts' | 'page_words'>,
  id: string,
  text: string,
) {
  const stale = id.startsWith('page/') && analysis.page_words?.[id] !== text.trim();
  return pickText(
    analysisWords(
      analysis,
      { description: text },
      stale ? undefined : analysis.document_texts?.[id],
    ),
  );
}

/**
 * A reading's note or issue as the reader reads it. One is a page's uncertainty after its
 * page ("3: …", said as the page's reading is: documentText), or the reading's own words
 * (a fixed message, after a page or not: server-messages); anything else stays as written.
 */
export function readingNote(
  analysis: Pick<DocumentAnalysis, 'texts' | 'document_texts' | 'page_words'>,
  note: string,
): string {
  for (const [id, text] of Object.entries(analysis.page_words ?? {})) {
    if (id.includes('/doubt/') && note.endsWith(`: ${text}`)) {
      return (
        note.slice(0, note.length - text.length) + documentText(analysis, id, text).description
      );
    }
  }
  const whole = serverMessage(note);
  if (whole !== undefined) return whole;
  const at = note.indexOf(': ');
  const rest = at > 0 ? serverMessage(note.slice(at + 2)) : undefined;
  return rest !== undefined ? note.slice(0, at + 2) + rest : note;
}

export type DocumentAnalysis = {
  document_id: string;
  version: number;
  created_at: string;
  model: string;
  prompt_version: string;
  knowledge_version: number | null;
  summary: string;
  entities: DocumentEntity[];
  relations: DocumentRelation[];
  statements: DocumentStatement[];
  class_proposals: {
    name: string;
    label: string;
    description: string;
    evidence: Evidence[];
    i18n?: Record<string, TextForm>;
  }[];
  relation_proposals: {
    name: string;
    label: string;
    domain: string;
    range: string;
    evidence: Evidence[];
    i18n?: Record<string, TextForm>;
  }[];
  /** The summary in the project's other languages, and which languages are prepared. */
  summary_i18n?: Record<string, TextForm>;
  texts?: PreparedTexts | null;
  /** Its pages' readings' words as it was published with them, by text id. */
  page_words?: Record<string, string>;
  /** Its other words in other languages (overview, relation labels, attribute names, its
   * pages' readings), by text id and language (core.documents.texts). */
  document_texts?: Record<string, Record<string, TextForm>>;
  rejected: string[];
  quality?: DocumentQuality | null;
  content_version?: number | null;
  overview?: {
    document_type: string;
    purpose: string;
    topics: string[];
    findings: { text: string; evidence: Evidence[] }[];
    schema_tables: number;
    schema_fields: number;
    schema_names: string[];
    method: 'grounded' | 'structural' | 'fallback';
    issues: string[];
  } | null;
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/documents`;
const one = (projectId: string, id: string) => `${base(projectId)}/${encodeURIComponent(id)}`;

export type DocumentTicket = { document: DocumentRecord; url: string };

async function tickets(projectId: string, files: File[]): Promise<DocumentTicket[]> {
  const result = await request<{ uploads: DocumentTicket[] }>(base(projectId), {
    method: 'POST',
    body: JSON.stringify({ files: files.map((file) => file.name) }),
  });
  return result.uploads;
}

async function send(
  ticket: DocumentTicket,
  file: File,
  progress: (fraction: number) => void,
): Promise<void> {
  await putFile(ticket.url, file, progress, ticket.document.media_type);
}

const complete = (projectId: string, id: string) =>
  request<DocumentRecord>(`${one(projectId, id)}/complete`, { method: 'POST' });

/** The documents' languages and what each but the base holds (knoria_api/documents.py
 * DocumentTranslations): of the analyzed documents, how many are ready and missing. */
export type DocumentTranslations = {
  languages: string[];
  base_language: string;
  counts: Record<string, { done: number; missing: number }>;
  last: {
    at: string;
    round: number;
    prepared: number;
    failed: number;
    missing: Record<string, number>;
    error: string;
    more: boolean;
  } | null;
};

export const documentsApi = {
  tickets,
  send,
  complete,
  translations: (projectId: string) =>
    request<DocumentTranslations>(`${base(projectId)}/translations`),
  /** Write what the documents miss in the other languages again (an editor's retry). */
  translate: (projectId: string) =>
    request<null>(`${base(projectId)}/translations`, { method: 'POST' }),
  list: (projectId: string, signal?: AbortSignal) =>
    request<{ documents: DocumentRecord[] }>(`${base(projectId)}?standalone=true`, { signal }),
  get: (projectId: string, id: string) => request<DocumentRecord>(one(projectId, id)),
  /** Uploads each file to its presigned URL, then starts its analysis. */
  async upload(
    projectId: string,
    files: File[],
    onProgress: (name: string, fraction: number) => void,
  ): Promise<DocumentRecord[]> {
    const uploads = await tickets(projectId, files);
    return Promise.all(
      uploads.map(async ({ document, url }, i) => {
        await send({ document, url }, files[i], (f) => onProgress(files[i].name, f));
        return complete(projectId, document.id);
      }),
    );
  },
  file: (projectId: string, id: string) =>
    request<{ url: string; media_type: string }>(`${one(projectId, id)}/file`),
  page: (projectId: string, id: string, index: number, version?: number) =>
    request<{ url: string }>(
      `${one(projectId, id)}/pages/${index}${version ? `?version=${version}` : ''}`,
    ),
  outline: (projectId: string, id: string, version?: number) =>
    request<Outline>(`${one(projectId, id)}/outline${version ? `?version=${version}` : ''}`),
  segments: (projectId: string, id: string, start: number, limit = 50, version?: number) =>
    request<{ segments: Segment[]; total: number }>(
      `${one(projectId, id)}/segments?start=${start}&limit=${limit}${version ? `&version=${version}` : ''}`,
    ),
  analysis: (projectId: string, id: string, version?: number) =>
    request<DocumentAnalysis>(
      `${one(projectId, id)}/analysis${version ? `?version=${version}` : ''}`,
    ),
  /** Analyze again; `instructions` say what to look for this time (the rules stay). */
  reanalyze: (projectId: string, id: string, instructions = '') =>
    request<DocumentRecord>(`${one(projectId, id)}/reanalyze`, {
      method: 'POST',
      body: JSON.stringify({ instructions }),
    }),
  remove: (projectId: string, id: string) =>
    request<void>(one(projectId, id), { method: 'DELETE' }),
};

/** A stage of a document's analysis, in words; one this screen does not know, as working. */
export function stageLabel(stage: DocumentStage): string {
  return i18n.t(`documents:stage.${stage}` as never, {
    defaultValue: i18n.t('documents:progress.working'),
  });
}

// An analysis just asked for, by document: what its analysis was then, and when. A read
// can trail the write that started it (it may still say "analyzed" as before), so until a
// read shows it running, or anything that could only come after the start, such a read is
// shown as running: the start was answered, so it is. Defence in depth: the API's reads
// are being made consistent and its start made to answer with what it wrote; after that a
// trailing read can only come from a list. Bounded, in case nothing ever comes.
const started = new Map<string, { version: number | null; at: number }>();
const TRAILS_FOR_MS = 90_000;

/** Records that an analysis of `doc` (as it was before) has just been started. */
export function analysisStarted(doc: DocumentRecord): void {
  started.set(doc.id, { version: doc.analysis_version, at: Date.now() });
}

/** A document as read, with a read from before an analysis just started shown as running. */
export function asRead(doc: DocumentRecord): DocumentRecord {
  const start = started.get(doc.id);
  if (!start) return doc;
  // Seen running, the start is confirmed: every read after it is taken as it is.
  // Failed, analysed anew, or analysed with an error (a re-analysis that kept the analysis
  // before; the start cleared the error, so one is new): it has come. Or it never came.
  const settled =
    doc.status === 'processing' ||
    doc.status === 'uploaded' ||
    doc.status === 'failed' ||
    doc.analysis_version !== start.version ||
    Boolean(doc.error) ||
    Date.now() - start.at > TRAILS_FOR_MS;
  if (settled) {
    started.delete(doc.id);
    return doc;
  }
  return { ...doc, status: 'processing', stage: 'prepare', extracted: 0, error: '' };
}

/** "Reading 2/4" while analysing; the stage alone otherwise. */
export function documentProgress(doc: DocumentRecord): string {
  if (doc.status === 'failed') return i18n.t('documents:progress.failed');
  if (doc.status === 'analyzed')
    return i18n.t(
      doc.quality?.state === 'partial'
        ? 'documents:progress.partial'
        : 'documents:progress.analyzed',
    );
  if (doc.status === 'uploaded') return i18n.t('documents:progress.uploading');
  if (doc.queue_ticket != null)
    return doc.queue_position
      ? i18n.t('documents:progress.queued', { position: doc.queue_position })
      : i18n.t('documents:progress.waiting');
  const shown = doc.step ?? doc.stage;
  const stage = shown ? stageLabel(shown) : i18n.t('documents:progress.preparing');
  return doc.stage === 'extract' && doc.segments
    ? `${stage} ${doc.extracted}/${doc.segments}`
    : stage;
}

/** What kind of file it is, in words. */
/** What kind of file a document is, by its type: the one reading of it the list's icon, its
 * label and the viewer's wording all take. */
export type MediaFamily =
  | 'pdf'
  | 'image'
  | 'audio'
  | 'video'
  | 'slides'
  | 'spreadsheet'
  | 'word'
  | 'html'
  | 'markdown'
  | 'text';

export function mediaFamily(type: string): MediaFamily {
  if (type === 'application/pdf') return 'pdf';
  if (type.startsWith('image/')) return 'image';
  if (type.startsWith('audio/')) return 'audio';
  if (type.startsWith('video/')) return 'video';
  if (type.includes('presentation') || type === 'application/vnd.ms-powerpoint') return 'slides';
  if (type.includes('spreadsheet') || type.includes('excel')) return 'spreadsheet';
  if (type.includes('word')) return 'word';
  if (type === 'text/html') return 'html';
  if (type === 'text/markdown') return 'markdown';
  return 'text';
}

export function documentKind(doc: DocumentRecord): string {
  const family = mediaFamily(doc.media_type);
  if (family === 'pdf') return 'PDF';
  if (family === 'html') return 'HTML';
  return i18n.t(`documents:kind.${family}`);
}

function fileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)}MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)}KB`;
  return `${bytes}B`;
}

/** What a document is, in a line: its kind, its size and when it was uploaded. Its row in
 * the list and its own window say the same. */
export function documentFacts(doc: DocumentRecord): string {
  const uploaded = new Intl.DateTimeFormat(locale(), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(doc.uploaded_at));
  return `${documentKind(doc)} · ${fileSize(doc.size)} · ${uploaded}`;
}

/**
 * How an entity is tied to the ontology, for a person: a value found in the data, a
 * name the model read as a known one and the data confirmed, a word defined in the
 * project, or only the document's own.
 */
export function linkKind(link: EntityLink): 'data' | 'model' | 'term' | 'document' | 'none' {
  if (link.by === 'none') return 'none';
  if (link.by === 'document') return 'document';
  if (link.by === 'term') return 'term';
  return link.model_read ? 'model' : 'data';
}

/** `…:entity/game/PC_ASTRARI` → `entity/game/PC_ASTRARI`, readable. */
export function shortIri(iri: string): string {
  const path = iri.replace(/^urn:knoria:[^:]+:/, '');
  try {
    return decodeURIComponent(path);
  } catch {
    return path;
  }
}

type Place = Pick<Segment, 'kind' | 'page' | 'index' | 'start_s' | 'end_s'>;

/** A recording's moment as its transcript writes it (mm:ss, or h:mm:ss past an hour). */
export function clock(seconds: number): string {
  const whole = Math.floor(seconds);
  const [h, m, s] = [Math.floor(whole / 3600), Math.floor((whole % 3600) / 60), whole % 60];
  const two = (n: number) => String(n).padStart(2, '0');
  return h ? `${h}:${two(m)}:${two(s)}` : `${two(m)}:${two(s)}`;
}

export const isRecording = (mediaType: string) =>
  ['audio', 'video'].includes(mediaFamily(mediaType));

/** Where a segment is, as people count: page 3, slide 2, 01:20–02:05. */
export function segmentPlace(segment: Place): string {
  const number = segment.page ?? segment.index + 1;
  if (segment.kind === 'page') return i18n.t('documents:place.page', { number });
  if (segment.kind === 'slide') return i18n.t('documents:place.slide', { number });
  if (segment.kind === 'sheet')
    return i18n.t('documents:place.sheet', { number: segment.index + 1 });
  if (segment.start_s !== null)
    return `${clock(segment.start_s)}–${clock(segment.end_s ?? segment.start_s)}`;
  return i18n.t('documents:place.segment', { number: segment.index + 1 });
}
