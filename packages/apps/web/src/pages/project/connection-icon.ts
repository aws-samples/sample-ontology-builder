import {
  Blocks,
  Database,
  DatabaseBackup,
  FileSpreadsheet,
  Plug,
  Table2,
  type LucideIcon,
} from 'lucide-react';
import type { Connection } from '../../lib/sources';

/** One picture per way of connecting, wherever a source shows. */
export const CONNECTION_ICON: Record<Connection, LucideIcon> = {
  glue: Database,
  s3tables: Table2,
  jdbc: Plug,
  connector: Blocks,
  csv: FileSpreadsheet,
  file: FileSpreadsheet,
  copy: DatabaseBackup,
};
