# 진행 기록

자리를 비운 동안의 작업 기록. 최신 항목이 아래에 있다. 각 항목은 "무엇을 했고 / 무엇을 확인했고 /
무엇이 남았는지"를 구분한다.

## 2026-09-24

### 2a 배포 (분석 기반 + 프로파일링) + Neptune
- 배포: Knoria-Graph (VPC 사설 서브넷 2개, NAT 없음, S3·DynamoDB 게이트웨이 엔드포인트,
  Neptune Serverless 1~2.5 NCU, IAM 인증, 암호화, 삭제 방지) — CREATE_COMPLETE.
- Knoria-App: 분석 worker Lambda, 분석 Step Functions(준비 → 테이블별 병렬 프로파일 4개 → 집계, 실패 기록).
- 비용: Neptune 유휴 약 $142/월 (1 NCU × $0.1941/h).

### CSV 소스 (코드 완료, 배포 대기)
- 파일 하나 = 테이블 하나, 소스 하나에 여러 파일. 업로드(presigned PUT) → 미리보기(UTF-8/CP949·구분자·
  헤더·타입 추론) → 가져오기(Step Functions, 파일별 병렬: UTF-8 변환 → 임시 문자열 테이블 →
  변환 손실 검사 → Athena CTAS Parquet → 임시 정리) → 카탈로그 → 분석 자동 시작.
- 테이블 추가·삭제. 교체·append는 아직.
- 변환 손실이 있는 파일은 NULL로 넣지 않고 실패로 보고한다 (컬럼별 행 수).

### 운영 스크립트
- `scripts/knoria_ops.py`: 배포된 API의 설정을 읽어 같은 코드 경로로 분석을 시작·조회한다.
  화면 버튼 없이 customer_01 소스를 분석할 때 쓴다.

### 2a 실측 — customer_01 17개 테이블
- 1차(`LIMIT 5000`): 17개 전부 profiled, 18초, 스캔 6.97GB. 표본이 파일 앞부분에 치우침 발견
  (`table_01.col_12` 9종, 가입 시각 한 날에 몰림).
- 수정: 행 수 조회 후 `TABLESAMPLE BERNOULLI`로 파티션 전체에서 무작위 표본. 재배포·재분석.
- 2차: 17개 전부 profiled, 27초, 스캔 16.8GB(약 $0.08, 예산 100GB). `col_12` 68종, 기간 전체에 분포.
  파티션 행 수 기록(`table_01` 188,786행).
- 관찰: 이 데이터는 값 없음을 `_`로 표시한다(여러 코드 컬럼에서 최빈값). interpret에서 반영 필요.
- 이전 제품 분석 코드 조사 결과는 `docs/ANALYSIS-DESIGN.md`에 정리.
- CSV 소스 인프라·화면 배포 완료(데이터 레이크 버킷, workgroup `knoria`, CSV 가져오기 Step Functions).
