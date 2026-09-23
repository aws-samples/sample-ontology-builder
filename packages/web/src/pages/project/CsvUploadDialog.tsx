import { useMutation, useQueryClient } from '@tanstack/react-query';
import { FileSpreadsheet, Upload, X } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import {
  csvApi,
  type ColumnType,
  type CsvPreview,
  type CsvTableSpec,
  type Source,
} from '../../lib/sources';

const TYPES: { value: ColumnType; label: string }[] = [
  { value: 'string', label: '문자열' },
  { value: 'bigint', label: '정수' },
  { value: 'double', label: '실수' },
  { value: 'date', label: '날짜' },
  { value: 'timestamp', label: '일시' },
  { value: 'boolean', label: '참/거짓' },
];

type Item = {
  key: string;
  file: File;
  progress: number;
  preview?: CsvPreview;
  spec?: CsvTableSpec;
  error?: string;
};

const ACCEPT = '.csv,.tsv,.txt,text/csv,text/tab-separated-values';

/**
 * Upload CSV files and confirm each as a table. With `source` the files are added
 * to that source; otherwise they become a new source.
 */
export function CsvUploadDialog({
  projectId,
  source,
  open,
  onClose,
}: {
  projectId: string;
  source?: Source;
  open: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [items, setItems] = useState<Item[]>([]);
  const [name, setName] = useState('');

  const update = (key: string, change: Partial<Item>) =>
    setItems((current) =>
      current.map((item) => (item.key === key ? { ...item, ...change } : item)),
    );

  async function addFiles(files: FileList | null) {
    const added = Array.from(files ?? []).map((file) => ({
      key: `${file.name}-${file.size}-${crypto.randomUUID()}`,
      file,
      progress: 0,
    }));
    setItems((current) => [...current, ...added]);
    await Promise.all(
      added.map(async (item) => {
        try {
          const preview = await csvApi.upload(projectId, item.file, (progress) =>
            update(item.key, { progress }),
          );
          update(item.key, { preview, spec: preview.spec, progress: 1 });
        } catch (error) {
          update(item.key, { error: (error as Error).message });
        }
      }),
    );
  }

  const ready = items.filter((item) => item.preview && item.spec);
  const busy = items.some((item) => !item.preview && !item.error);
  const submit = useMutation({
    mutationFn: () => {
      const tables = ready.map((item) => ({
        upload_id: item.preview!.upload_id,
        spec: item.spec!,
      }));
      return source
        ? csvApi.addTables(projectId, source.id, tables)
        : csvApi.createSource(projectId, name.trim(), tables);
    },
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: ['sources', projectId] });
      close();
      navigate(`/projects/${encodeURIComponent(projectId)}/sources/${saved.id}`);
    },
  });

  function close() {
    setItems([]);
    setName('');
    submit.reset();
    onClose();
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    submit.mutate();
  }

  function setSpec(key: string, spec: CsvTableSpec) {
    update(key, { spec });
  }

  return (
    <Dialog open={open} title={source ? '파일 추가' : 'CSV 업로드'} onClose={close} wide>
      <form className="csv-upload" onSubmit={onSubmit}>
        <p className="connect-intro">
          <FileSpreadsheet size={16} aria-hidden="true" />
          파일 하나가 테이블 하나가 됩니다. 첫 줄은 컬럼 이름이어야 하며, UTF-8과 CP949(엑셀 한글)
          파일을 읽을 수 있습니다.
        </p>

        <label className="csv-drop">
          <Upload size={20} aria-hidden="true" />
          <span>파일 선택 (여러 개 가능)</span>
          <input
            type="file"
            accept={ACCEPT}
            multiple
            className="visually-hidden"
            onChange={(event) => {
              void addFiles(event.target.files);
              event.target.value = '';
            }}
          />
        </label>

        {items.map((item) => (
          <section key={item.key} className="csv-file" aria-label={item.file.name}>
            <header>
              <strong>{item.file.name}</strong>
              <button
                type="button"
                className="csv-remove"
                aria-label={`${item.file.name} 빼기`}
                onClick={() => setItems((current) => current.filter((i) => i.key !== item.key))}
              >
                <X size={15} aria-hidden="true" />
              </button>
            </header>
            {item.error ? (
              <p className="form-error" role="alert">
                {item.error}
              </p>
            ) : !item.preview || !item.spec ? (
              <progress value={item.progress} max={1} aria-label={`${item.file.name} 업로드`} />
            ) : (
              <TableEditor
                preview={item.preview}
                spec={item.spec}
                onChange={(spec) => setSpec(item.key, spec)}
              />
            )}
          </section>
        ))}

        {!source && (
          <label className="field">
            소스 이름
            <input
              required
              maxLength={80}
              placeholder="예: 운영팀 보조 데이터"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
        )}
        {submit.isError && (
          <p className="form-error" role="alert">
            {submit.error.message}
          </p>
        )}
        <div className="connect-actions">
          <Button variant="ghost" onClick={close}>
            취소
          </Button>
          <Button
            type="submit"
            disabled={ready.length === 0 || busy || (!source && !name.trim()) || submit.isPending}
          >
            {submit.isPending ? '가져오는 중' : `테이블 ${ready.length}개 가져오기`}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function TableEditor({
  preview,
  spec,
  onChange,
}: {
  preview: CsvPreview;
  spec: CsvTableSpec;
  onChange: (spec: CsvTableSpec) => void;
}) {
  const setColumn = (index: number, type: ColumnType) =>
    onChange({
      ...spec,
      columns: spec.columns.map((c, i) => (i === index ? { ...c, type } : c)),
    });
  return (
    <div className="csv-table-editor">
      <div className="csv-meta">
        <label className="field">
          테이블 이름
          <input
            value={spec.table_name}
            pattern="[a-z_][a-z0-9_]*"
            title="영문 소문자, 숫자, 밑줄"
            onChange={(event) => onChange({ ...spec, table_name: event.target.value })}
          />
        </label>
        <span className="field-hint">
          {preview.encoding === 'cp949' ? 'CP949' : 'UTF-8'} · 구분자{' '}
          {preview.delimiter === '\t' ? '탭' : `"${preview.delimiter}"`}
        </span>
      </div>
      <table className="csv-columns">
        <thead>
          <tr>
            <th>컬럼</th>
            <th>원래 이름</th>
            <th>예시</th>
            <th>타입</th>
          </tr>
        </thead>
        <tbody>
          {spec.columns.map((column, index) => (
            <tr key={column.name}>
              <td>
                <code>{column.name}</code>
              </td>
              <td>{column.source_name}</td>
              <td className="csv-sample">
                {preview.rows
                  .map((row) => row[index])
                  .filter(Boolean)
                  .slice(0, 2)
                  .join(', ')}
              </td>
              <td>
                <select
                  aria-label={`${column.name} 타입`}
                  value={column.type}
                  onChange={(event) => setColumn(index, event.target.value as ColumnType)}
                >
                  {TYPES.map((t) => (
                    <option key={t.value} value={t.value}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
