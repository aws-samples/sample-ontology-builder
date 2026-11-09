# DECIMAL 평균·감사 조회·로컬 로그 후속 보완

기준은 `0638b4d16`의 검토 브랜치다. 기존 검증 기록을 다시 쓴 것이 아니라 그 뒤의 보완이다.

## DECIMAL 평균

Athena engine version 3에서 고객 테이블을 참조하지 않는 VALUES 질의 한 건을 실행했다.
7개 입력에 대해 원래 AVG, 결과의 DOUBLE CAST, 입력의 DOUBLE CAST를 각각 확인했다.
21개 결과의 스캔량은 0바이트였다. SQL에는 물리 테이블 참조가 없다.

| DECIMAL 입력 | 기존 결과 CAST | 입력 변환 후 평균 |
| --- | --- | --- |
| scale0의 0,1 | 1.0 | 0.5 |
| scale2의 0.00,0.01 | 0.01 | 0.005 |
| scale0의 -1,0 | -1.0 | -0.5 |
| scale0의 0,NULL,1 | 1.0 | 0.5 |
| 전부 NULL | NULL | NULL |
| scale0의 1,0,0 | 0.0 | 약 0.3333333333333333 |
| scale0의 10^37+1,-10^37 | 1.0 | 0.0 |

마지막 행의 수학적 평균은 0.5다. DOUBLE 입력 평균은 개별 값의 binary64 변환으로 그
하위 단위를 잃는다. 이 변경은 입력 scale로 소수 부분이 잘리는 문제를 고치며 임의 정밀도를
보장하지 않는다. SUM과 정수·Decimal 비교의 exact 계약은 유지한다.

plan 컴파일러는 DECIMAL에만 `avg(CAST(x AS DOUBLE))`를 쓴다. 비DECIMAL의 기존 SQL은
유지한다. 적용 경로는 일반·그룹·조건부·HAVING·이동평균·내부 집계 위의 평균이다.
내부 집계는 일반화된 BoundColumn 타입이 아니라 실제 내부 Project 출력 타입을 사용한다.
새 IR 필드나 SQL 문자열 타입 추측은 추가하지 않았다.

독립 오라클은 선언된 DECIMAL 평균의 입력을 각각 float로 읽은 뒤 평균을 계산한다.
숫자 결과가 작은 경우에도 허용오차만으로 통과하지 않도록 실제 결과를 고정한 경계 검사를 둔다.
이동평균과 HAVING의 기존 오라클은 이미 입력별 float 계산을 사용한다.

`packages/core/tests/conformance/trino.json`에는 실제 응답·타입·기록 시각·단일 질의 SHA를
추가했다. 원래 probe는 변경하지 않았다. 입력 scale 반올림의 구식 형태는 plan이 쓰지 않는
경로로 표시하고, 컴파일 경로별 검사가 실제로 입력 CAST를 유지하는지 확인한다.
합성 입력에서 일치하는 NULL 사례까지 불일치로 표시하지 않는다.

이 수정은 타입을 아는 plan 컴파일러의 것이다. 모델이 작성한 임의 Direct SQL이나 Ontop
번역 SQL 전체를 새로 정규화하는 기능은 아니다. 저장된 고객 spec 비교에는 DECIMAL 변경이
나타난 사례가 없었으므로 그 비교를 이 수정의 native 근거로 대신하지 않는다.

## 문서·컬렉션 감사 조회

`DocumentAccess.changes(project, user, target=None)`가 owner 권한을 확인한 뒤 모든 감사
페이지를 읽는다. 정확한 대상 필터와 `(at,id)` 시간순 정렬을 제공하고 삭제된 대상의 이력도
조회할 수 있다. 손상된 모델이나 프로젝트 파티션과 본문의 불일치는 오류로 처리한다.
새 API·UI·IAM 권한이나 감사 저장 형식은 추가하지 않았다.

## 로컬 출력 마스킹

상위 checkout의 redacted `local.env`에 있던 `KNORIA_ANSWER_STREAM`,
`KNORIA_STOP_QUESTIONS` 두 플래그만 비마스킹 `mise.local.toml`로 옮겼다.
기존 파일에 같은 값을 남기고 override만 추가하면 마스킹이 계속되므로 원래 두 줄도 제거한다.
다른 설정과 비밀 값은 그대로 유지한다.

설치된 mise에서 synthetic before/after와 실제 작업 트리의 `mise run`으로 숫자 표시와
플래그 유지를 확인했다. 일반 및 숫자1을 포함한 가짜 비밀 값이 수정 후 통째로 가려지는지도
확인했다. 실제 비밀 값을 출력하거나 복사하지 않았다.

`KNORIA_SPLIT_QUESTIONS`처럼 배포 스크립트가 `local.env`를 직접 읽는 플래그는 이번 이동
대상이 아니다. 배포 스크립트와 `mise.toml`의 secret redaction 설정은 유지한다.

## 검증과 전달 상태

이 후속 후보에서 실행한 검사는 다음과 같다. 앞선 5개 커밋의 검사 횟수를 합산하지 않는다.

| 검사 | 결과 |
| --- | --- |
| DECIMAL·오라클 경계·conformance·감사·인접 API 집중 검사 | 314 통과, 기존 Athena 전체 재실행 1건 생략 |
| 독립 오라클 2,000개 규모 검사 | 351 통과 |
| golden·derived·combined·rows_in·query 회귀 | 497 통과, 기존 예상 실패 2건 |
| 공식 lint | 통과, strict mypy 244개 파일 포함 |
| 기준 `0638b4d16`의 읽기 호환성 | 44/44 통과 |
| 전체 mutation | 사용자 요청으로 중단, 최종 점수·기준선 미판정 |

mutation을 통과했다고 기록하지 않는다. 제품 소스는 위 검사를 시작한 이후 그대로이며,
이후 문서 정리와 로컬 커밋은 실행 동작을 바꾸지 않는다.

위 표는 최초 전달 당시의 기록이다. `19fcf9789` 배포 후 완료된 mutation에서는
`lower_figures`와 `lower_rows`가 기준선에 미달했다. 생존 변이의 구분과 테스트 보완,
이전 버전 비교는 [후속 mutation 검증](decimal-mutation-coverage.md)에 별도로 기록한다.

최초 전달 당시 병합과 배포는 사용자가 진행할 단계였고, 합쳐진 배포본의 58문항 실모델
배치는 실행 전이었다. 배포된 커밋을 확인하고 별도의 비용 동의를 받은 뒤 한 번 실행하는
후속 검증으로 남겼다.

원본 응답·코드·명령·검증 기록은 메인 checkout의
`docs/local/project-review-fixes-2026-11-08/followup-avg-2026-11-08/`에 보존한다.
