# 지식 확장 통합 검토 묶음

후속 검토의 지적과 변경된 운영 기본값은 [검토 보완](KNOWLEDGE-EXPANSION-CORRECTIONS.md)을 따른다.
이번 보완의 검증과 이전 묶음의 검증을 아래에 구분했다.

브랜치: `knowledge-expansion-next`. 로컬 기준점은 `d2f9d7a3`이다.
전체를 한 번에 검토하되 다음 순서로 통합·배포한다.

| 순서 | 커밋 | 계약 |
|---|---|---|
| 1 | `f479f607` | 기존/새 식별자 읽기, 기존 형식 쓰기 |
| 2 | `80942c05` | 새 식별자 쓰기, registry·manifest·후보·검증·승격 도구와 이관 복구 보완 |
| 3 | `2c55e8cc` | 관찰·후보·판단·검토 UI·추천·제한 자동화·에셋, 후속 필드 읽기 |
| 4 | `85b1995b` | 판단 전제·수명주기·기존 정의 대조, 입력/checkpoint/RDF 성능, 운영 측정 |
| 5 | `7386abe6` | 추가 검토 보완: 발행 전제, 복구 경합, import 격리, 관찰·읽기 저장 비용 |

검토 중인 reader `f479f607`은 변경하지 않았다. 이관 수정은 writer에 합쳤다.
이전 `32f2e021`, `8f2cf3cb`, `d6c4c3fb`는 각각 위 2·3·4번 커밋으로 재배치됐다.
직전 writer `e09a4155`에 복구 결함 두 건을 합쳤고, 후속 커밋은 그 위로 재배치했다.
3~5번은 후속 기능 묶음으로 함께 검토·반영한다.

F1·F2 reader가 먼저 운영에 있어야 writer와 이관을 진행할 수 있다. 운영 프로젝트의
활성 지식 승격은 manifest와 기준 질의 비교 결과를 확인받은 뒤 수행한다.
이번 작업에서는 운영 이관·승격·배포·자동화 활성화를 수행하지 않았다.

## 검토할 자료

- [전체 진행과 배포 경계](KNOWLEDGE-EXPANSION-REMAINING.md)
- [F1·F2 이관 절차](KNOWLEDGE-IDENTIFIER-MIGRATION.md)
- [후보·판단 계층 계약](KNOWLEDGE-EXPANSION-REGISTRY.md)
- [후속 성능·운영·검토 보완](KNOWLEDGE-EXPANSION-PERFORMANCE.md)
- 합성 추천 평가: `docs/evals/knowledge-synthetic.json`, `knowledge-synthetic-result.json`
- 합성 I/O 측정: `docs/evals/knowledge-performance.json`

## 검증

이관 복구 두 건 보완 이후:

- 이관 테스트 **25 passed**, 커밋 훅의 관련 Python **438 passed / 2 skipped**.
- Python lint·format, 생성 API 타입 검사, mypy **169 files** 통과.
- 분리한 writer `80942c05`의 이관·저장 계약·권한·AWS 호출 검사: **110 passed**.
- writer `80942c05` → reader `f479f607` 롤백 읽기: **31/31**.
- 웹·인프라 코드는 바꾸지 않았고 이번에는 해당 검사를 다시 실행하지 않았다.

직전 검토 보완 시점의 기록:

- 영향 범위 Python: **141 passed / 2 skipped**.
- writer 커밋의 커밋 훅: **780 passed / 2 skipped / 2 xfailed**.
- 후속 수정 커밋의 커밋 훅: **979 passed / 2 skipped**. 위 영향 범위와 중복되므로 합산하지 않는다.
- 분리한 writer `e09a4155` 자체의 이관·저장 계약·권한·AWS 호출 검사: **105 passed**.
- 웹 검토·영향 화면: **24 passed**. 웹 lint와 TypeScript 검사 통과.
- 인프라: **101 passed**, lint 통과. Python lint·format과 mypy **169 files** 통과.
- writer `e09a4155` → reader `f479f607` 롤백 읽기: **31/31**.
- 최종 코드 `3184d2f7` → 직전 코드 `a5a17632` 롤백 읽기: **32/32**.
- 이번 보완 뒤 전체 Python, 운영 6개 프로젝트 읽기 검사, 실제 모델 스모크는 재실행하지 않았다.

이전 묶음 시점의 기록(이번 보완 이후 결과가 아님):

- 전체 Python: **5,550 passed / 51 skipped / 2 xfailed**. 운영 oracle/Athena opt-in 검사 등은 건너뛴 범위다.
- 웹 영향 범위: **65 passed**. 웹 lint와 TypeScript 검사 통과.
- 인프라: **101 passed**.
- Python lint·format, mypy **169 files**, 생성 API 타입 검사 통과.
- 최종 후속 커밋의 롤백 읽기: **32/32**, 기준 `8f2cf3cb`. 준비 중 변경 비노출과
  새 후보 메타데이터 읽기, 삭제된 문서 비복원도 포함한다.
- 앞 단계 롤백: reader → `d2f9d7a3` **30/30**, writer → `f479f607` **31/31**,
  후보·판단 → `32f2e021` **32/32**.
- 실제 모델 스모크: 변경 경로 **4/4**. 전체 배포 모델 게이트를 대신하는 결과는 아니다.

이전 묶음에서 운영 활성 지식 6개를 읽기 전용으로 확인했다. 당시 기존 결함 기준 발행 검증은
6/6 통과했다. 기존 v37 분모 누락은 남아 있으며 독립 무결성 검사에서 한 건으로 표시된다.
새 RDF 모듈 생성도 여섯 스냅샷 모두 로컬 메모리에서 통과했다. 운영 S3·Neptune에는 쓰지 않았다.

## 운영에서 확인할 범위

- 후속 배포의 기본값은 `legacy`다. `observe`를 명시적으로 켜고 대량 import와 관찰 등록을
  측정한 뒤 `review` 전환을 결정한다. observe 등록 실패는 기존 분석을 실패시키지 않는다.
- 기존 문서 분석은 기본 재사용한다. 전체 재추출은 별도 결정 후
  `KNORIA_DOCUMENT_REEXTRACT_GENERATION`을 변경하고 import해야 한다.
- 자동화는 기본 꺼짐이다. 승인한 범위의 정확히 같은 정의에 근거만 연결한다.
  의미가 비슷하다는 이유로 지식을 병합하지 않는다.
- 합성 평가·로컬 I/O 측정은 고객 자료의 정확도, 실제 검토 시간, 운영 p95가 아니다.
  고객 라벨링과 실제 부하 관측 이후 범위를 확대한다.
- 에셋은 공통 개념·관계·용어를 재사용한다. 고객별 물리 연결은 별도로 검증한다.
- 롤백 호환용 전체 Turtle과 checkpoint를 유지한다. 이전 데이터 정리는 롤백 기간 이후다.

원격 `git fetch origin`은 SSH 공개키 인증 실패로 완료하지 못했다. 따라서 원격 최신 main과의
무충돌 여부는 확인하지 못했다. 통합 담당 환경에서 fetch 후 스택의 기준점을 확인해야 한다.
