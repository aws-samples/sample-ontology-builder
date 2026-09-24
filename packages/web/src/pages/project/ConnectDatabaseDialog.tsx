import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Blocks,
  ChevronDown,
  Database,
  FileSpreadsheet,
  Plug,
  Table2,
  type LucideIcon,
} from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { sourcesApi, type AthenaGlueAccess } from '../../lib/sources';

const EMPTY_ACCESS: AthenaGlueAccess = {
  role_arn: '',
  region: 'ap-northeast-2',
  external_id: '',
  table_bucket: '',
  catalog: '',
};

/**
 * Every way but CSV is one path (the customer's role, Athena); only the catalog differs:
 * the account's Glue catalog, an S3 table bucket's, or one the customer made in Athena
 * (a JDBC data source, a connector).
 */
type Catalog = 'glue' | 's3tables' | 'jdbc' | 'connector';

const INTRO: Record<Catalog, string> = {
  glue: 'AWS Glue Data Catalog와 Athena로 조회하는 데이터베이스를 연결합니다.',
  s3tables:
    'S3 테이블 버킷을 Athena로 조회합니다. 버킷이 AWS 분석 서비스와 통합돼 있어야 하고(Glue의 s3tablescatalog), 역할에 그 카탈로그를 읽을 권한이 필요합니다.',
  jdbc: 'PostgreSQL·MySQL·Redshift·SQL Server·Oracle·Snowflake를 Athena 데이터 소스로 조회합니다. 고객 계정의 Athena에서 데이터 소스를 만든 뒤(Glue 연결, 관리형 커넥터) 그 카탈로그 이름을 입력하세요.',
  connector:
    'Athena 연합 커넥터(Databricks 등, Lambda)로 만든 카탈로그를 조회합니다. 역할에 그 커넥터 Lambda를 호출할 권한이 필요합니다.',
};

const METHODS: {
  id: Catalog | 'csv';
  icon: LucideIcon;
  title: string;
  caption: string;
}[] = [
  {
    id: 'glue',
    icon: Database,
    title: 'AWS Glue Data Catalog',
    caption: 'Athena로 조회하는 Glue 데이터베이스',
  },
  {
    id: 's3tables',
    icon: Table2,
    title: 'S3 Tables',
    caption: 'S3 테이블 버킷(Iceberg)의 네임스페이스',
  },
  {
    id: 'jdbc',
    icon: Plug,
    title: 'JDBC',
    caption: 'PostgreSQL·MySQL 등, Athena 데이터 소스로',
  },
  {
    id: 'connector',
    icon: Blocks,
    title: '커스텀 커넥터',
    caption: 'Databricks 등, Athena 연합 커넥터로',
  },
  { id: 'csv', icon: FileSpreadsheet, title: 'CSV 파일', caption: '파일을 올려 테이블로 만듭니다' },
];

/**
 * First how to connect; then, for a catalog, two steps: prove access (role → databases),
 * then choose what to capture. Nothing is saved until the capture succeeds.
 */
export function ConnectDatabaseDialog({
  projectId,
  open,
  onClose,
  onSaved,
  onChooseCsv,
}: {
  projectId: string;
  open: boolean;
  onClose: () => void;
  /** The source was created; its analysis has started. */
  onSaved: (sourceId: string) => void;
  /** CSV files are uploaded in their own dialog. */
  onChooseCsv: () => void;
}) {
  const queryClient = useQueryClient();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [name, setName] = useState('');
  const [access, setAccess] = useState(EMPTY_ACCESS);
  const [advanced, setAdvanced] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [workgroup, setWorkgroup] = useState('primary');
  const [output, setOutput] = useState('');

  const test = useMutation({
    mutationFn: () => sourcesApi.listDatabases(projectId, access),
    onSuccess: ({ databases }) => setSelected(databases.length === 1 ? databases : []),
  });
  const create = useMutation({
    mutationFn: () =>
      sourcesApi.create(projectId, name.trim(), {
        ...access,
        databases: selected,
        workgroup: workgroup.trim(),
        output_location: output.trim(),
      }),
    onSuccess: async (source) => {
      await queryClient.invalidateQueries({ queryKey: ['sources', projectId] });
      close();
      onSaved(source.id);
    },
  });

  function reset() {
    setName('');
    setAccess(EMPTY_ACCESS);
    setAdvanced(false);
    setSelected([]);
    setWorkgroup('primary');
    setOutput('');
    test.reset();
    create.reset();
  }

  function close() {
    reset();
    setCatalog(null);
    onClose();
  }

  function choose(id: (typeof METHODS)[number]['id']) {
    if (id === 'csv') {
      close();
      onChooseCsv();
    } else {
      reset();
      setCatalog(id);
    }
  }

  // Changing how we connect invalidates the databases found with the old settings.
  function editAccess(change: Partial<AthenaGlueAccess>) {
    setAccess((current) => ({ ...current, ...change }));
    test.reset();
    setSelected([]);
  }

  function submitTest(event: FormEvent) {
    event.preventDefault();
    test.mutate();
  }

  function submitCreate(event: FormEvent) {
    event.preventDefault();
    create.mutate();
  }

  const databases = test.data?.databases;
  const tables = catalog === 's3tables';
  const named = catalog === 'jdbc' || catalog === 'connector';
  // Namespaces are the databases of a table bucket.
  const unit = tables ? '네임스페이스' : '데이터베이스';
  const toggle = (database: string) =>
    setSelected((current) =>
      current.includes(database) ? current.filter((d) => d !== database) : [...current, database],
    );

  return (
    <Dialog open={open} title="데이터 연결" onClose={close} wide>
      {catalog === null ? (
        <div className="connect-db">
          <p className="connect-intro">어떤 데이터를 연결할지 고르세요.</p>
          <div className="connect-methods">
            {METHODS.map((method) => (
              <button
                key={method.id}
                type="button"
                className="connect-method"
                onClick={() => choose(method.id)}
              >
                <method.icon size={20} aria-hidden="true" />
                <strong>{method.title}</strong>
                <span>{method.caption}</span>
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="connect-db">
          <button type="button" className="connect-back" onClick={() => setCatalog(null)}>
            <ArrowLeft size={14} aria-hidden="true" />
            연결 방식
          </button>
          <p className="connect-intro">
            {tables ? (
              <Table2 size={16} aria-hidden="true" />
            ) : (
              <Database size={16} aria-hidden="true" />
            )}
            {INTRO[catalog]} 고객 계정의 IAM 역할로 접속하며, 데이터는 복사하지 않고 테이블·컬럼
            정보만 가져옵니다.
          </p>

          <form className="connect-step" onSubmit={submitTest}>
            <h3>1. 접속 확인</h3>
            <label className="field">
              IAM 역할 ARN
              <input
                required
                placeholder="arn:aws:iam::123456789012:role/DataAccess"
                value={access.role_arn}
                onChange={(event) => editAccess({ role_arn: event.target.value })}
              />
            </label>
            <label className="field">
              리전
              <input
                required
                value={access.region}
                onChange={(event) => editAccess({ region: event.target.value })}
              />
            </label>
            {named && (
              <label className="field">
                Athena 카탈로그
                <input
                  required
                  placeholder="예: game_postgres"
                  value={access.catalog}
                  onChange={(event) => editAccess({ catalog: event.target.value })}
                />
              </label>
            )}
            {tables && (
              <label className="field">
                S3 테이블 버킷
                <input
                  required
                  placeholder="버킷 이름 또는 arn:aws:s3tables:…:bucket/이름"
                  value={access.table_bucket}
                  onChange={(event) => editAccess({ table_bucket: event.target.value })}
                />
              </label>
            )}
            <button
              type="button"
              className="connect-advanced"
              aria-expanded={advanced}
              onClick={() => setAdvanced((value) => !value)}
            >
              <ChevronDown size={14} aria-hidden="true" />
              고급 설정
            </button>
            {advanced && (
              <label className="field">
                External ID (선택)
                <input
                  value={access.external_id}
                  onChange={(event) => editAccess({ external_id: event.target.value })}
                />
                <span className="field-hint">
                  역할의 신뢰 정책이 External ID를 요구할 때만 입력합니다.
                </span>
              </label>
            )}
            {test.isError && (
              <p className="form-error" role="alert">
                {test.error.message}
              </p>
            )}
            <div className="connect-actions">
              <Button
                type="submit"
                variant={databases ? 'secondary' : 'primary'}
                disabled={
                  !access.role_arn.trim() ||
                  (tables && !access.table_bucket.trim()) ||
                  (named && !access.catalog.trim()) ||
                  test.isPending
                }
              >
                {test.isPending ? '확인 중' : databases ? '다시 확인' : '연결 테스트'}
              </Button>
            </div>
          </form>

          {databases && (
            <form className="connect-step" onSubmit={submitCreate}>
              <h3>2. 가져올 {unit}</h3>
              {databases.length === 0 ? (
                <p className="field-hint">이 역할로 볼 수 있는 {unit}가 없습니다.</p>
              ) : (
                <fieldset className="connect-databases">
                  <legend className="visually-hidden">{unit}</legend>
                  {databases.map((database) => (
                    <label key={database}>
                      <input
                        type="checkbox"
                        checked={selected.includes(database)}
                        onChange={() => toggle(database)}
                      />
                      {database}
                    </label>
                  ))}
                </fieldset>
              )}
              <label className="field">
                소스 이름
                <input
                  required
                  maxLength={80}
                  placeholder="예: 게임 데이터 웨어하우스"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              <div className="connect-row">
                <label className="field">
                  Athena workgroup
                  <input
                    required
                    value={workgroup}
                    onChange={(e) => setWorkgroup(e.target.value)}
                  />
                </label>
                <label className="field">
                  쿼리 결과 위치
                  <input
                    required
                    placeholder="s3://bucket/athena-results/"
                    value={output}
                    onChange={(event) => setOutput(event.target.value)}
                  />
                </label>
              </div>
              {create.isError && (
                <p className="form-error" role="alert">
                  {create.error.message}
                </p>
              )}
              <div className="connect-actions">
                <Button variant="ghost" onClick={close}>
                  취소
                </Button>
                <Button
                  type="submit"
                  disabled={
                    selected.length === 0 || !name.trim() || !output.trim() || create.isPending
                  }
                >
                  {create.isPending ? '테이블 정보를 가져오는 중' : '연결하고 가져오기'}
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
    </Dialog>
  );
}
