# 지식 참조 정리와 검토량 감소

게시 직전에 참조 무결성을 검사한다. 사라진 지표에 대한 비교처럼 파생된 기록은 새 버전에서 정리하고, 실제 계산의 분모가 없으면 게시와 승격을 거부한다. 예전 버전의 파일은 수정하지 않는다.

## 적용 범위

- 일반 게시, 분석 결과, 번역, 편집, 복원에 같은 검사를 적용한다.
- `promote_version()`으로 과거 버전을 되살릴 때도 정리할 파생 기록이 있으면 정리된 새 버전을 게시한다. 원래 버전 번호와 정리 내역은 결정 기록에 남는다. 기존 인접 버전·강제 승격 조건은 유지한다.
- 새 버전 게시 후 근거가 사라진 대기 검토를 `superseded`로 닫고 이전 내용과 이유를 보존한다. 기존 읽기 배포와 호환되도록 case의 저장 상태는 `resolved`, 변경 묶음은 `discarded`로 유지하며 별도 대체 정보를 제공한다.
- Registry 후보의 분모가 없으면 후보를 남겨 두고 적용 불가 이유를 표시한다. 현재 지식 기준으로 다시 검사하므로 분모가 해결되면 적용할 수 있다. 비슷한 이름으로 자동 치환하지 않는다.
- 분석의 자동 개수 비교 후보는 같은 대상 범위라는 측정 근거가 있는 경우로 좁힌다. 명시적인 질문의 비교 기능은 유지한다.
- `last_update` 같은 관리 시각을 실적의 암묵적 날짜로 선택하지 않는다. 명시적으로 수정일 컬럼을 선택한 질문은 허용한다. 생성일은 업무상 가입·등록일일 수 있으므로 일괄 제외하지 않는다.

AI를 통한 새 지식 추가·시험 적용 흐름은 이번 변경에 포함하지 않는다.

## Pagila 오프라인 미리보기

2026-11-03에 보관한 Pagila v8 스냅샷으로 검사했다. 원본과 상세 보고서는 git에서 제외되는 `docs/local/knowledge-review-baseline/`에 있다.

| 항목 | 정리 전 | 정리 후 |
| --- | ---: | ---: |
| 지표 | 83 | 83 |
| 전체 비교 기록 | 1,497 | 11 |
| 비교에서 생성되는 우선 결정 | 713 | 8 |
| 제거한 무효 비교 | — | 1,486 |
| 비교 이외 지식 변경 | — | 0 |
| `carried` 손실·개념 회귀·차단되는 연결 손실 | — | 0 |

화면의 기존 우선 결정 727건 중 무효 비교에서 나온 705건이 이 단계의 감소 대상이다. 따라서 비교 정리만으로는 22건이 남는다. 별도 저장된 검토함 정리 결과나 재분석 후의 추가 감소는 이 숫자에 미리 합산하지 않는다. 남아 있는 업무 의미의 차이를 임의로 승인하지 않는다.

스냅샷의 편집 로그는 0건이었다. 이를 보완하여 지표와 다른 지식 전체도 비교했으며, 비교 목록 외에는 바뀌지 않았다. 사람의 편집 로그가 있는 경우의 보존은 별도 회귀 테스트로 확인한다.

동일하게 보관한 활성 프로젝트 10개, 지표 4,445개에 새 정리·검증 함수를 실행했다. 정리 대상은 Pagila의 비교 1,486개뿐이었다. 지표가 가장 많은 다른 프로젝트의 보관된 후보 3,340개에는 적용 가능성 검사를 실행했고, 기존에 확인한 분모 누락 후보 14개만 적용 불가로 나왔다. 실제 저장소의 후보는 변경하지 않았다. 상세 결과는 `all-projects-20261103T023607Z/post-implementation-reference-check.json`에 있다.

Pagila 스냅샷으로 메모리 저장소에서 일반 후보 게시와 승격까지 실행했다. 후보는 승격 전까지 비활성이었고, 승격 후에도 이전 스냅샷은 그대로였다. 원본 그래프 파일은 보관 자료에 없으므로 그래프는 저장된 스냅샷에서 재생성했다. 이 검증은 운영 게시·그래프 서비스 호출을 포함하지 않는다. 결과는 `project-8adaa98a1e9e-v8/reference-repair-simulation.json`에 있다.

## 운영 적용 절차

이번 작업에서는 운영 배포, 운영 후보 생성, 운영 활성화를 실행하지 않았다. 적용 대상은 Pagila 하나다. 도구 자체는 프로젝트 ID를 받아 같은 검사를 수행하지만 전체 프로젝트를 순회하여 수정하는 옵션은 없다.

먼저 변경 코드를 검토·배포한다. 운영 적용 직전 새 미리보기를 만들어 결과를 확인한다. 이전 오프라인 보고서의 지문을 현재 운영 버전에 그대로 사용하지 않는다.

```sh
uv run python scripts/repair_knowledge_references.py preview \
  project-8adaa98a1e9e \
  --out docs/local/pagila-reference-preview.json
```

준비 단계는 위 보고서의 `base_version`과 `digest`를 요구한다. 둘 중 하나라도 바뀌면 다시 검토해야 한다. 이 단계는 일반 게시 경로로 **비활성 후보**만 만든다.

```sh
uv run python scripts/repair_knowledge_references.py prepare \
  project-8adaa98a1e9e \
  --expected-version <base_version> --expected-digest <digest> \
  --out docs/local/pagila-reference-candidate.json

uv run python scripts/knoria_ops.py carried \
  project-8adaa98a1e9e <base_version> <candidate_version>
```

미리보기·후보 비교 결과를 보여 주고 운영 활성화 확인을 받은 후 실행한다. 승격 단계에서도 원본 지문, 소스 변경 번호, 후보 내용, `carried`를 다시 확인한다.

```sh
uv run python scripts/repair_knowledge_references.py promote \
  project-8adaa98a1e9e <candidate_version> \
  --by <operator> --reason "검토한 무효 참조 정리 적용" \
  --out docs/local/pagila-reference-applied.json
```

승격 후 일반 그래프·번역 후속 처리를 호출하고 검토함 정리 완료를 확인한다. 이미 승격된 동일 후보의 후속 처리만 실패했다면 같은 명령을 재실행할 수 있다. 다른 버전이 활성화된 경우에는 재실행을 거부한다.

로컬에 보관한 자료만으로 같은 보고서를 재현할 수도 있다. 이 명령은 서비스에 연결하지 않는다.

```sh
uv run python scripts/repair_knowledge_references.py preview \
  project-8adaa98a1e9e \
  --snapshot docs/local/knowledge-review-baseline/project-8adaa98a1e9e-v8/knowledge.json \
  --out docs/local/knowledge-review-baseline/project-8adaa98a1e9e-v8/reference-repair-preview.json
```

## 복원 시 주의점

파생 기록을 정리하는 복원은 현재 배포의 작성기로 새 RDF·매핑을 만든다. 따라서 훨씬 오래된 코드로 되돌릴 때는 그 코드가 해당 매핑 형식을 읽는지 기존 `rollback-check`와 `rollback-to` 검사를 계속 통과해야 한다. 무효 비교 때문에 복원을 거부하지 않는다는 보장과, 모든 과거 코드 배포가 새 매핑을 읽는다는 보장은 서로 다르다.

## 검증 기록

| 검사 | 결과 |
| --- | --- |
| 지식·분석·검토 API·저장소 통합 테스트 | 227개 통과 |
| 검토함 수명주기·API·원자적 저장·후보 등록 집중 테스트 | 43개 통과 |
| 마이그레이션 서비스·오프라인 CLI 테스트 | 10개 통과 |
| 기존 식별자 이관·게시·분모 참조 회귀 테스트 | 72개 통과 |
| 웹 전체 테스트 | 164개 파일, 1,177개 통과 |
| 날짜·비교 생성·해석 집중 테스트 | 95개 통과 |
| oracle (`KNORIA_ORACLE=1`, 예제 수 1,000) | 35개 통과 |
| `mutation_gate.py --modules resolve_fields` | 3,058개 완료, 2,667개 검출·391개 잔존, 87.21%로 기준선 86.83% 충족, 종료 코드 0 |
| `rollback-check.py 070cf5e9c` | 43/43 통과, 매핑 형식 5 읽기 확인 |
| mypy | 설정된 209개 소스 파일 통과 |
| 웹 타입·ESLint·Prettier·변경 Python의 Ruff/format | 통과 |
| API 생성 타입 일치 | 통과 |

테스트 그룹 사이에는 일부 중복이 있으므로 위 숫자를 합산하지 않는다. 명시적인 수정일 검증은 질의 계획의 `period.column`과 `time_grain` 경로를 검사하며, 외부 모델을 호출한 자연어 정확도 시험은 포함하지 않는다.

mutation의 기준선이나 golden 파일은 변경하지 않았다. 기존 생성 캐시에 오래된 테스트 자료가 있어 현재 소스로 갱신한 뒤 전체 모듈 검사를 실행했다. 변형이 남아 있다는 것은 모든 가능한 결함을 검출했다는 뜻이 아니며, 이번 검사는 저장소의 기존 회귀 기준을 충족했다는 결과다.

완료된 통합 테스트 로그, mutation 전체 로그·잔존 목록·점수 JSON은 `docs/local/knowledge-review-baseline/implementation-validation-20261103/`에 보관했다. Oracle 파일은 실행 결과를 기록한 요약이며 전체 표준 출력 로그는 아니다.
