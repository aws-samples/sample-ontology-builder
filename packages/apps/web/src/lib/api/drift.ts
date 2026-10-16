/**
 * The screen's types against the API's (schema.gen.ts, made from its OpenAPI schema by
 * `mise run api-types`): a field the screen reads that the API does not send, or sends
 * with a type that does not fit the screen's (fits.ts), fails the build. The screen may
 * narrow a type (a status's values) or leave fields out.
 */
import { fieldsOf } from './fits';
import type { components } from './schema.gen';
import type { AnalysisRun, TableResult } from '../analyses';
import type {
  Box,
  DocumentAnalysis,
  DocumentEntity,
  DocumentRelation,
  DocumentStatement,
  EntityLink,
  Evidence,
  Figure,
  Outline,
  OutlineItem,
  PageAnalysis,
  Segment,
} from '../documents';
import type {
  ChangeSet,
  CodeDomain,
  ColumnKnowledge,
  ConceptBinding,
  ConceptRelation,
  Impact,
  JoinKnowledge,
  KnowledgeSnapshot,
  KnowledgeVersion,
  MetricKnowledge,
  Reached,
  RelationType,
  TableKnowledge,
  TermKnowledge,
  VersionChanges,
  VersionDecision,
} from '../knowledge';
import type { ChatAbout, ChatMessage, ChatProposal, KnowledgeChat } from '../knowledgeChat';
import type { Note } from '../notes';
import type { ProjectInput } from '../projects';
import type {
  Answer,
  Clarification,
  Conversation,
  ConversationDeleted,
  ConversationKept,
  Derived,
  Dimension,
  DocumentEvidence,
  Fallthrough,
  Measure,
  OntopRun,
  QuestionModel,
  QuestionOptions,
  TermRef,
} from '../questions';
import type {
  AnalysisBudget,
  AthenaGlueAccess,
  AthenaGlueConfig,
  Catalog,
  Column,
  CsvColumn,
  CsvConfig,
  CsvTable,
  CsvTableSpec,
  FileConfig,
  FilePreview,
  FileTablePreview,
  JsonSelection,
  Source,
  SourceSettings,
  Table,
  WarehouseCopyConfig,
} from '../sources';

type S = components['schemas'];

export const checked = {
  AnalysisRun: fieldsOf<AnalysisRun, S['AnalysisRun']>(true),
  TableResult: fieldsOf<TableResult, S['TableResult']>(true),
  Box: fieldsOf<Box, S['Box']>(true),
  DocumentAnalysis: fieldsOf<DocumentAnalysis, S['DocumentAnalysis']>(true),
  DocumentEntity: fieldsOf<DocumentEntity, S['DocumentEntity']>(true),
  DocumentRelation: fieldsOf<DocumentRelation, S['DocumentRelation']>(true),
  DocumentStatement: fieldsOf<DocumentStatement, S['DocumentStatement']>(true),
  EntityLink: fieldsOf<EntityLink, S['EntityLink']>(true),
  Evidence: fieldsOf<Evidence, S['Evidence']>(true),
  Figure: fieldsOf<Figure, S['Figure']>(true),
  Outline: fieldsOf<Outline, S['Outline']>(true),
  OutlineItem: fieldsOf<OutlineItem, S['OutlineItem']>(true),
  PageAnalysis: fieldsOf<PageAnalysis, S['PageAnalysis']>(true),
  Segment: fieldsOf<Segment, S['Segment']>(true),
  ChangeSet: fieldsOf<ChangeSet, S['ChangeSet']>(true),
  CodeDomain: fieldsOf<CodeDomain, S['CodeDomain']>(true),
  ColumnKnowledge: fieldsOf<ColumnKnowledge, S['ColumnKnowledge']>(true),
  ConceptBinding: fieldsOf<ConceptBinding, S['ConceptBinding']>(true),
  ConceptRelation: fieldsOf<ConceptRelation, S['ConceptRelation']>(true),
  Impact: fieldsOf<Impact, S['Impact']>(true),
  JoinKnowledge: fieldsOf<JoinKnowledge, S['JoinKnowledge']>(true),
  KnowledgeSnapshot: fieldsOf<KnowledgeSnapshot, S['KnowledgeSnapshot']>(true),
  KnowledgeVersion: fieldsOf<KnowledgeVersion, S['KnowledgeVersion']>(true),
  VersionDecision: fieldsOf<VersionDecision, S['VersionDecision']>(true),
  MetricKnowledge: fieldsOf<MetricKnowledge, S['MetricKnowledge']>(true),
  Reached: fieldsOf<Reached, S['Reached']>(true),
  RelationType: fieldsOf<RelationType, S['RelationType']>(true),
  TableKnowledge: fieldsOf<TableKnowledge, S['TableKnowledge']>(true),
  TermKnowledge: fieldsOf<TermKnowledge, S['TermKnowledge']>(true),
  VersionChanges: fieldsOf<VersionChanges, S['VersionChanges']>(true),
  ChatAbout: fieldsOf<ChatAbout, S['ChatAbout']>(true),
  ChatMessage: fieldsOf<ChatMessage, S['ChatMessage']>(true),
  ChatProposal: fieldsOf<ChatProposal, S['ChatProposal']>(true),
  KnowledgeChat: fieldsOf<KnowledgeChat, S['KnowledgeChat']>(true),
  Note: fieldsOf<Note, S['Note']>(true),
  ProjectInput: fieldsOf<ProjectInput, S['ProjectInput']>(true),
  Answer: fieldsOf<Answer, S['Answer']>(true),
  Clarification: fieldsOf<Clarification, S['Clarification']>(true),
  Conversation: fieldsOf<Conversation, S['Conversation']>(true),
  ConversationDeleted: fieldsOf<ConversationDeleted, S['ConversationDeleted']>(true),
  ConversationKept: fieldsOf<ConversationKept, S['ConversationKept']>(true),
  Derived: fieldsOf<Derived, S['Derived']>(true),
  Dimension: fieldsOf<Dimension, S['Dimension']>(true),
  DocumentEvidence: fieldsOf<DocumentEvidence, S['DocumentEvidence']>(true),
  Fallthrough: fieldsOf<Fallthrough, S['Fallthrough']>(true),
  Measure: fieldsOf<Measure, S['Measure']>(true),
  OntopRun: fieldsOf<OntopRun, S['OntopRun']>(true),
  QuestionModel: fieldsOf<QuestionModel, S['QuestionModel']>(true),
  QuestionOptions: fieldsOf<QuestionOptions, S['QuestionOptions']>(true),
  TermRef: fieldsOf<TermRef, S['TermRef']>(true),
  AnalysisBudget: fieldsOf<AnalysisBudget, S['AnalysisBudget']>(true),
  AthenaGlueAccess: fieldsOf<AthenaGlueAccess, S['AthenaGlueAccess']>(true),
  AthenaGlueConfig: fieldsOf<AthenaGlueConfig, S['AthenaGlueConfig']>(true),
  Catalog: fieldsOf<Catalog, S['Catalog']>(true),
  Column: fieldsOf<Column, S['Column']>(true),
  CsvColumn: fieldsOf<CsvColumn, S['CsvColumn']>(true),
  CsvConfig: fieldsOf<CsvConfig, S['CsvConfig']>(true),
  CsvTable: fieldsOf<CsvTable, S['CsvTable']>(true),
  CsvTableSpec: fieldsOf<CsvTableSpec, S['CsvTableSpec']>(true),
  FileConfig: fieldsOf<FileConfig, S['FileConfig']>(true),
  FilePreview: fieldsOf<FilePreview, S['FilePreview']>(true),
  FileTablePreview: fieldsOf<FileTablePreview, S['FileTablePreview']>(true),
  JsonSelection: fieldsOf<JsonSelection, S['JsonSelection']>(true),
  SourceSettings: fieldsOf<SourceSettings, S['SourceSettingsInput']>(true),
  Table: fieldsOf<Table, S['Table']>(true),
  WarehouseCopyConfig: fieldsOf<WarehouseCopyConfig, S['WarehouseCopyConfig']>(true),
};

/**
 * Every kind of source the API sends is one the screen has a type for. A narrower kind
 * passes the field check above, so a kind the screen lacked was drawn with another kind's
 * config, and the window showing it failed to draw.
 */
export const sourceKinds: [S['Source']['kind']] extends [Source['kind']] ? true : never = true;
