import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, Database } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { sourcesApi, type AthenaGlueAccess } from '../../lib/sources';

const EMPTY_ACCESS: AthenaGlueAccess = { role_arn: '', region: 'ap-northeast-2', external_id: '' };

/**
 * Two steps: prove access (role → Glue databases), then choose what to capture.
 * Nothing is saved until the capture succeeds.
 */
export function ConnectDatabaseDialog({
  projectId,
  open,
  onClose,
}: {
  projectId: string;
  open: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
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
      navigate(`/projects/${encodeURIComponent(projectId)}/sources/${source.id}`);
    },
  });

  function close() {
    setName('');
    setAccess(EMPTY_ACCESS);
    setAdvanced(false);
    setSelected([]);
    setWorkgroup('primary');
    setOutput('');
    test.reset();
    create.reset();
    onClose();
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
  const toggle = (database: string) =>
    setSelected((current) =>
      current.includes(database) ? current.filter((d) => d !== database) : [...current, database],
    );

  return (
    <Dialog open={open} title="데이터베이스 연결" onClose={close} wide>
      <div className="connect-db">
        <p className="connect-intro">
          <Database size={16} aria-hidden="true" />
          AWS Glue Data Catalog와 Athena로 조회하는 데이터베이스를 연결합니다. 고객 계정의 IAM
          역할로 접속하며, 데이터는 복사하지 않고 테이블·컬럼 정보만 가져옵니다.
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
              disabled={!access.role_arn.trim() || test.isPending}
            >
              {test.isPending ? '확인 중' : databases ? '다시 확인' : '연결 테스트'}
            </Button>
          </div>
        </form>

        {databases && (
          <form className="connect-step" onSubmit={submitCreate}>
            <h3>2. 가져올 데이터베이스</h3>
            {databases.length === 0 ? (
              <p className="field-hint">이 역할로 볼 수 있는 데이터베이스가 없습니다.</p>
            ) : (
              <fieldset className="connect-databases">
                <legend className="visually-hidden">데이터베이스</legend>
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
                <input required value={workgroup} onChange={(e) => setWorkgroup(e.target.value)} />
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
    </Dialog>
  );
}
