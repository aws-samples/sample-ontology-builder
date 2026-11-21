# 문서 → 온톨로지 설계

회사의 비정형 문서(PDF·이미지·Office·텍스트·HTML·음성·영상)를 올리면 분석해서 **DB와 같은 온톨로지**에
쌓는다. 검색용 동시 언급 그래프(이름만 있는 엔티티, 엔티티–페이지 엣지 하나)가 아니라, 타입이 있는
개체와 관계, 정의·규칙, 그리고 모든 주장의 원문 근거를 남긴다. 분석한 것은 전부 저장하고 볼 수 있다.

## 원칙

1. **모든 주장에 근거.** 개체·관계·정의는 원문 인용(조각 안의 정확한 부분 문자열), 조각 위치(쪽·시간·
   좌표), 모델·프롬프트 버전을 가진다. 인용이 원문에 없으면 그 주장은 버린다(검증은 결정적으로).
2. **하나의 온톨로지.** 추출은 이미 아는 개념(DB에서 나온 유저·게임·상품…)과 관계를 먼저 쓴다. 문서에만
   있는 타입(사람·조직·정책·이벤트…)은 모델이 **제안**하고 사람이 승인해 스키마가 자란다.
3. **식별은 결정적으로.** 문서의 값이 DB 개체의 키·코드 값·용어와 맞으면 같은 개체 IRI
   (`entity/game/PC_ASTRARI`)에 붙인다. 맞는 것이 없으면 그 개념 안의 이름으로 식별하는 문서 개체
   (`named/{개념}/{정규화한 이름}`)가 된다: 같은 개념의 같은 이름은 문서가 달라도 하나다. 그 밖의 같다는
   판단(별칭, 사람의 판단)은 합치기 제안이며, 후보가 둘 이상이면 고르지 않는다.
4. **반영.** 기존 스키마 안의 개체·관계·근거는 자동 반영. 새 클래스·새 관계·용어 정의·개체 합치기는
   대기 변경(검토 후 한 버전으로).
5. **원문 보관.** 원문과 페이지 이미지는 프로젝트 S3에 둔다(DB 실데이터를 복사하지 않는 원칙과 다르다:
   문서는 근거 보기·재분석·검색에 원문이 필요하다). 삭제하면 원문·분석·그래프에서 모두 지운다.

## 흐름

```
업로드(presigned PUT) → complete → Step Functions
  0. transcribe 음성·영상만: Amazon Transcribe(같은 계정·리전)로 말을 받아 적는다. 원본의 그
                파일 버전을 평이한 키로 복사해 맡기고, 상태 머신이 20초마다 확인한다. 받아 적은
                글은 파일 버전마다 한 번(다시 분석해도 다시 맡기지 않음), 다 되면 복사본과 작업은
                지운다. 프로젝트 설정(transcribe_media, 기본 켬, 소유자만 바꿈)으로 끌 수 있다.
                말의 뜻은 다른 문서처럼 Claude가 읽는다(application/documents/transcription.py).
  1. prepare    형식별로 조각(segment)을 만든다: 텍스트 + 블록(좌표) + 페이지 이미지
                PDF 텍스트층과 페이지 이미지 / 텍스트층 없는 쪽·이미지는 비전 모델이 원문 전사 /
                docx·pptx·xlsx는 파서 / HTML·md·txt는 제목으로 구획
                음성·영상은 받아 적은 글: 말차례마다 `[mm:ss S1] 말` 한 줄(블록에 시작·끝 초),
                3분 안팎에서 조각을 자른다(core/documents/transcript.py)
  2. extract    조각 묶음마다 모델 1회(병렬): 온톨로지 문맥(개념·관계·코드 값·용어)을 주고
                개체·관계·정의/규칙을 구조화 출력으로. 인용 검증.
  3. resolve    문서 안 같은 개체 묶기(개념+이름·별칭) → DB 개체 IRI에 결정적 연결
                (코드 사전 값, 컬럼 값, 용어, 개념 테이블 정확 일치 조회)
                문서끼리는 이름으로 묶지 않는다. 프로젝트 그래프가 읽힐 때, 읽는 사람이 볼 수
                있는 문서 개체 가운데 개념과 이름(대소문자·띄어쓰기 무시)이 같고 DB와 연결되지
                않은 것을 "같은 것일 수 있음" 후보로 보여 준다. 편집자가 같은 것/다른 것으로
                정하면 그 판정만 저장하고(ENTITY_IDENTITY#), 같은 것은 같은 범위 안에서 한
                노드로 보인다(core/project_graph/namesakes.py). 답과 문서 그래프(Neptune)는 그대로.
  4. publish    문서 분석 저장(S3, 버전) → 문서별 named graph를 Neptune에 → 새 개념·관계 종류·
                용어는 문서마다 대기 변경 하나
```

## 저장

- S3 `projects/{p}/documents/{d}/`
  - `original/{파일명}`: 원문
  - `segments/{index:05d}.json`: 조각(텍스트·블록·이미지 키)
  - `pages/{index:05d}.png`: 페이지 이미지(있을 때)
  - `analysis/v{n}.json`: 문서 분석(개체·관계·주장·제안, 근거 포함) — 문서 지식의 원본
  - `analysis/v{n}.ttl`: 그 분석의 RDF(named graph `urn:knoria:{p}:document/{d}`)
- DynamoDB: 문서 레코드(상태·진행·현재 분석 버전), 기존 테이블.
- 지식 스냅샷에는 **스키마 수준**만 들어간다: 문서에서 승인된 클래스·관계 종류·용어. 문서를 올릴 때마다
  지식 버전이 바뀌지 않도록 문서 목록은 스냅샷에 넣지 않는다. 대신 문서 레코드가 현재 분석의 요약과
  개념별 개체 수(`concepts`)를 가진다. 개체·언급 같은 **인스턴스 수준**은 문서 분석과 문서별 named graph에 있다.

## 데이터 모델 (`core/documents/model.py`)

- `Document`: id, 이름, 형식, 크기, sha256, 올린 사람·시각, 상태(uploaded/processing/analyzed/failed),
  단계·진행(조각 수, 추출 완료 수), 현재 분석 버전, 오류.
- `Segment`: index, 종류(page/slide/sheet/section/audio/video), 쪽 번호 또는 시간 구간, 텍스트(마크다운),
  블록(텍스트·좌표), 이미지 키.
- `Evidence`: 조각 index, 인용(정확한 부분 문자열), 조각 텍스트 안 위치(start, end), 좌표(있으면).
- `DocumentEntity`: 문서 안 id, 이름, 다른 이름, 클래스(개념 이름; 새 타입이면 제안된 클래스 이름),
  속성(이름·값·근거), 언급(근거들), 식별(연결된 개체 IRI, 방법: key/code/term/none, 근거, 후보).
- `DocumentRelation`: 주어·술어(관계 id 또는 제안된 관계 이름)·목적어, 근거.
- `DocumentStatement`: 종류(definition/rule/metric/fact), 용어, 문장, 가리키는 것, 근거.
- `ClassProposal` / `RelationProposal`: 이름·설명·상위 클래스 또는 정의역·치역, 근거.
- `DocumentAnalysis`: 문서 id, 버전, 모델·프롬프트 버전, 요약, 위의 목록들.

## API (계약)

- `POST /projects/{p}/documents` {files:[이름]} → 업로드 URL
- `POST /projects/{p}/documents/{d}/complete` → 분석 시작
- `GET  /projects/{p}/documents` / `GET .../{d}` (상태·진행)
- `GET  .../{d}/file` (원문 보기 URL), `GET .../{d}/segments?start&limit`, `GET .../{d}/pages/{i}` (이미지 URL)
- `GET  .../{d}/analysis` (현재 버전, `?version=`)
- `POST .../{d}/reanalyze`, `DELETE .../{d}`
- 제안은 기존 `/knowledge/changes`의 대기 변경으로 나온다(새 변경 종류: 관계 종류 추가, 개체 합치기).
