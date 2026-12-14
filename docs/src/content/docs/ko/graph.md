---
title: "지식 그래프"
description: "프로젝트의 온톨로지를 그래프로 쓴 것: 그래프에 무엇이 담기는지, 지식 버전과 문서가 어떻게 그래프에 들어가는지, 무엇이 그래프를 읽는지"
---

## 개요

Knoria는 데이터베이스, 문서, 개념 정의라는 세 가지 소스에서 프로젝트 데이터의 온톨로지를 만듭니다. 제품에서는 이 온톨로지를 프로젝트 지식이라고 부릅니다. 지식 그래프는 그 온톨로지를 그래프로 쓴 것입니다. 업무 개념과 개념 사이의 관계가 데이터의 테이블, 컬럼, 코드 목록, 용어, 지표에 이어져 있습니다. 분석된 문서마다 그래프가 하나씩 더해집니다. 여기에는 문서에서 찾은 개체와 진술이 인용문과 함께 담기고, 온톨로지의 항목에 연결됩니다.

Knoria는 지식 버전을 게시할 때와 문서를 분석할 때 그래프를 쓰고, Amazon Neptune에 둡니다. 이 그래프는 파생된 뷰입니다. 그래프 안의 모든 명명된 그래프(named graph)는 게시 과정에서 S3에 쓴 파일로 다시 만들 수 있습니다. 기준 원본은 여전히 [지식 모델과 버전](./knowledge.md)에서 설명하는 지식 스냅샷이며, SQL은 언제나 그래프가 아니라 이 스냅샷에서 컴파일됩니다.

| 그래프에 있는 것 | 그래프에 없는 것 |
|--------------|------------------|
| 게시된 각 지식 버전의 온톨로지: 개념과 그 관계, 테이블, 컬럼, 코드 목록, 용어, 지표 | 웨어하우스의 행. 소스 테이블의 행은 하나도 Neptune에 복사되지 않습니다 |
| 게시된 각 버전의 R2RML 매핑: 테이블의 행을 트리플(주어, 서술어, 목적어로 이루어진, 그래프의 기본 단위)로 읽는 규칙 | 후보 지식 버전과 버려진 지식 버전 |
| 문서의 분석 버전마다 그래프 하나: 개체, 인용문이 달린 진술, 지식 항목으로 이어지는 링크 | 문서 파일과 본문 전체 |

매핑 그래프에는 `urn:knoria:{project_id}:row/{table}/{key}` 같은 템플릿만 있고, 행 자체는 들어 있지 않습니다. 인스턴스 IRI(고객 한 명처럼 데이터 속의 특정한 대상 하나를 가리키는 식별자)가 노드로 나타나는 것은, 문서가 그 IRI로 해석되는 키 값, 코드 또는 용어 값을 언급한 경우뿐입니다.

질문에 답할 때 이 그래프에서 읽는 것은 문서 그래프뿐이며, 두 가지를 찾습니다. 답을 뒷받침하는 문서 근거와, 질문에 선택된 테이블에 관해 문서에 적힌 규칙입니다. 이 조회를 맡은 Lambda 함수인 그래프 리더는 진술을 찾는 쿼리에서 읽을 문서 그래프를 지정하고, 링크를 찾는 쿼리에서는 문서 그래프에만 있는 `kn:linkedTo` 트리플을 찾습니다. 한 버전의 온톨로지 그래프와 매핑 그래프도 문서 그래프 옆에 적재되지만(문서의 링크는 온톨로지 그래프가 정의하는 IRI를 가리킵니다), 제품의 어떤 부분도 그 트리플을 다시 읽지 않습니다. 그래프를 Neptune에 쓰는 Lambda 함수인 그래프 로더도 어떤 명명된 그래프가 있는지만 Neptune에 묻습니다. 모듈(버전의 그래프를 나눈 조각)을 적재할 때와 프로젝트의 그래프를 삭제하거나 셀 때입니다.

```
v{NNNN} 게시                             문서 분석 (v{NNNN})
  ├─ ontology.ttl, mapping.ttl             └─ analysis/v{NNNN}.ttl
  └─ graph-modules.json                          ↓
        ↓                                        ↓
그래프 로더 Lambda (그래프 VPC 안, 그래프에 쓰는 유일한 함수)
        ↓
Neptune의 명명된 그래프
        ↓
그래프 리더 Lambda (읽기 전용 역할) → 질문에 대한 문서 근거와 문서 규칙
```

---

## 명명된 그래프와 IRI

지식 그래프는 하나의 큰 그래프가 아니라, 이름이 붙은 여러 그래프(명명된 그래프)의 모음입니다. 게시된 각 버전의 온톨로지와 매핑, 그리고 문서의 각 분석 버전이 저마다 그래프를 하나씩 가지므로, 그래프 하나를 이름으로 지정해 읽거나 교체하거나 삭제할 수 있습니다. 모든 그래프 이름은 프로젝트의 네임스페이스인 `urn:knoria:{project_id}:`로 시작합니다. 그래프를 쓰기 전에 그 이름을 DynamoDB에도 등록해 두므로(`PK PROJECT#{project_id}`, `SK NAMED_GRAPH#{name}`), 프로젝트나 문서를 삭제할 때 거기에 딸린 그래프를 이름으로 삭제할 수 있습니다.

| 명명된 그래프 | 내용 |
|-------------|---------|
| `urn:knoria:{project_id}:graph/ontology/v{NNNN}` | 게시된 지식 버전 하나의 온톨로지 |
| `urn:knoria:{project_id}:graph/mapping/v{NNNN}` | 같은 버전의 R2RML 매핑 |
| `urn:knoria:{project_id}:graph/module/{kind}/{digest}` | 버전 그래프를 조립하는 데 쓰는 모듈 하나. 모듈의 이름은 그 내용의 해시로 정해집니다(`kind`는 `ontology` 또는 `mapping`) |
| `urn:knoria:{project_id}:graph/document/{document_id}/v{NNNN}` | 문서 하나의 분석 버전 하나 |

버전을 적재해도 다른 버전의 그래프는 지워지지 않습니다. 그래프 안의 항목은 저마다 IRI(그 항목을 가리키는 식별자)를 가지며, 형식은 다음과 같습니다.

| 항목 | `urn:knoria:{project_id}:` 아래의 IRI |
|------|--------------------------------------|
| 테이블, 컬럼 | `table/{table}`, `column/{table}/{column}` |
| 조인 | `join/{join_id}` |
| 개념, 관계 종류, 개념 관계 | `concept/{name}`, `relation-type/{name}`, `relation/{id}` |
| 용어, 지표 | `term/{term}`, `metric/{metric_id}` |
| 코드 목록, 코드 | `codes/{domain}`, `codes/{domain}/{code}` |
| 개념 인스턴스(키 값을 채워 넣는 템플릿) | `entity/{concept}/{key}` |
| 행(같은 방식의 템플릿, 매핑 그래프에만 있음) | `row/{table}/{key}` |
| 문서, 진술, 세그먼트 | `document/{document_id}`, `document/{document_id}/statement/{id}`, `document/{document_id}/segment/{index}` |

IRI에서 ID로 만든 경로 구간은 점을 `__`로 바꾸고, ASCII 영문자, 숫자, `-`, `_`, `~` 이외의 문자를 퍼센트 인코딩해서 씁니다. 그래서 테이블 `sakila.rental`은 `table/sakila__rental`이 됩니다. `scoped-v1` 식별자 형식(테이블마다 불투명한 ID를 주는 형식)의 스냅샷에서는 이 구간을 `v1/` 뒤에 UTF-8 바이트의 16진수를 붙인 형태로 쓰고, 개념 인스턴스는 `entity-v1/{scope}/{concept}/{key}`로 씁니다. 두 이름이 같은 IRI로 인코딩되는 스냅샷은 게시가 거절됩니다(`knowledge.rdf_identifier_collision`).

---

## 어휘

그래프는 RDF로 씁니다. RDF는 사실 하나하나를 트리플로 적는 W3C 표준이고, 어휘는 트리플에 쓰는 클래스와 프로퍼티 이름의 모음입니다. Knoria는 표준 어휘로 적을 수 있는 것은 표준 어휘로 적고, 표준에 없는 것만 자체 어휘(표의 마지막 행)로 적습니다.

| 어휘 | 용도 |
|------------|----------|
| RDF, RDFS | 테이블 클래스(`rdfs:Class`), 컬럼 프로퍼티(`rdf:Property`), 레이블과 주석 |
| OWL | 개념은 `owl:Class`, 관계는 `rdfs:domain`과 `rdfs:range`를 가진 `owl:ObjectProperty` |
| SKOS | 언어별 레이블(`skos:prefLabel`, `skos:altLabel`), 정의, `skos:broader`, `skos:ConceptScheme`으로 나타낸 코드 목록, `skos:exactMatch`와 `skos:broadMatch`로 나타낸 수락된 문서 링크 |
| R2RML | 매핑 그래프 전체 |
| PROV | 문서의 `prov:generatedAtTime` |
| SHACL | 품질 검사 모양. 네임스페이스는 `urn:knoria:shapes#`입니다 |
| `kn:` (`urn:knoria:vocab#`) | 표준 어휘에 없는 것: `kn:tableRole`, `kn:grain`, `kn:columnRole`, `kn:aggregation`, `kn:filter`, `kn:timeColumn`, `kn:appearsIn`, `kn:viaJoin`, `kn:coverage`, 그리고 문서에 쓰는 어휘 `kn:Statement`, `kn:evidence`, `kn:quote`, `kn:linkedTo` |

### 온톨로지 그래프

온톨로지 그래프는 지식 버전 하나에 담긴 개념과 그 관계, 테이블, 컬럼, 코드 목록, 용어, 지표를 적은 그래프입니다. 모든 텍스트에는 언어 태그가 붙습니다. 기본 말(지식의 기본 언어로 쓴 말)에는 기본 언어의 태그가, 번역된 각 표현에는 그 표현의 언어 태그가 붙습니다. 아래는 일부만 보인 예시입니다.

```turtle
@prefix kn:   <urn:knoria:vocab#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

<urn:knoria:PROJECT_ID:concept/customer> a owl:Class, skos:Concept ;
    skos:prefLabel "Customer"@en, "고객"@ko ;
    kn:identifiedBy <urn:knoria:PROJECT_ID:column/sakila__customer/customer_id> .

<urn:knoria:PROJECT_ID:table/sakila__rental> a rdfs:Class ;
    rdfs:label "Rentals"@en ;
    kn:tableRole "event" ;
    kn:physicalTable "sakila.rental" .

<urn:knoria:PROJECT_ID:metric/sakila__rental__rental_count> a kn:Metric, skos:Concept ;
    skos:prefLabel "Rentals"@en ;
    kn:onTable <urn:knoria:PROJECT_ID:table/sakila__rental> ;
    kn:aggregation "count" ;
    kn:timeColumn <urn:knoria:PROJECT_ID:column/sakila__rental/rental_date> ;
    kn:status "valid" .
```

다른 개념의 한 종류인 개념은 그 상위 개념을 `rdfs:subClassOf`와 `skos:broader`로 모두 가리킵니다. 용어는 `skos:Concept`이면서 `kn:Term`이고, 그 용어가 가리키는 테이블과 컬럼을 `kn:refersTo`로 적습니다.

### 매핑 그래프

매핑 그래프는 테이블의 행을 트리플로 읽는 규칙을 적은 그래프입니다. 테이블은 클래스가 되고, 컬럼과 조인은 프로퍼티가 됩니다. 규칙은 관계형 데이터를 RDF로 매핑하는 W3C 표준 언어인 R2RML만으로 적습니다. 그래서 온톨로지에 대한 쿼리를 SQL로 바꿔 주는 OBDA(온톨로지 기반 데이터 접근) 엔진이 이 그래프를 그대로 읽을 수 있습니다. 이 제품에서는 아래에서 설명하는 Ontop이 그 엔진입니다. 테이블은 행 키가 고유하다는 것을 세어서 확인한 경우(`key_verified`)에만 클래스로 매핑됩니다. R2RML로 읽은 결과는 집합이어서, IRI가 같은 두 행은 하나로 합쳐지기 때문입니다. 행 키가 그렇게 확인되지 않은 부모 테이블이라도, 조인에서 부모 쪽 키가 고유하다고 측정됐다면 그 조인을 따라 닿을 수 있습니다. 이때 부모 테이블은 클래스가 아니라 그 조인의 대상으로만 나타납니다. 매핑된 테이블은 테이블을 직접 읽지 않고 행 뷰를 읽습니다. 행 뷰는 테이블에서 제외 규칙(테스트 사용자의 행처럼 모든 수치에서 빼는 행을 정한 규칙)에 걸리는 행을 뺀 것이며, 지식 버전의 이름을 딴 스키마에 놓입니다. 아래 예시에서는 컬럼마다 하나씩 생기는 `rr:predicateObjectMap`을 생략했습니다.

```turtle
@prefix rr: <http://www.w3.org/ns/r2rml#> .

<urn:knoria:PROJECT_ID:map/sakila__rental> a rr:TriplesMap ;
    rr:logicalTable [ rr:tableName "\"knoria_rows_v0012\".\"sakila__rental\"" ] ;
    rr:subjectMap [
        rr:template "urn:knoria:PROJECT_ID:row/sakila__rental/{knoria_key_0}" ;
        rr:class <urn:knoria:PROJECT_ID:table/sakila__rental> ] ;
    rr:predicateObjectMap [
        rr:predicate <urn:knoria:PROJECT_ID:join/sakila__rental-%3Esakila__customer%3Acustomer_id> ;
        rr:objectMap [
            rr:parentTriplesMap <urn:knoria:PROJECT_ID:map/sakila__customer> ;
            rr:joinCondition [ rr:child "\"customer_id\"" ; rr:parent "\"customer_id\"" ] ] ] .
```

행 뷰(`knoria_rows_v{NNNN}` 아래의 릴레이션)는 Ontop에만 선언되고, 웨어하우스에는 만들어지지 않습니다. SQL을 실행하기 전에 각 행 뷰는 테이블에서 남길 행을 고르는 쿼리로 바뀝니다.

---

## 그래프 모듈과 로더

지식 버전을 게시할 때 온톨로지 그래프와 매핑 그래프는 각각 모듈이라는 조각으로 나뉩니다. 내용이 바뀌지 않은 모듈은 다음 버전에서도 같은 모듈이므로, 새 버전은 달라진 부분만 적재합니다.

| 단계 | 세부 내용 |
|------|--------|
| 분할 | IRI가 있는 주어와 그 주어에 딸린 빈 노드(blank node)를 구성 단위 하나로 묶습니다 |
| 버킷 배치 | 구성 단위를 주어 이름의 해시에 따라 그래프마다 최대 32개의 버킷에 나누어 넣습니다 |
| 주소 지정 | 버킷 하나의 트리플을 정렬해 N-Triples로 쓴 것이 모듈 하나이며, 모듈의 이름은 본문의 SHA-256입니다: `projects/{project_id}/knowledge/graph-modules/{digest}.nt` |
| 재사용 | 이전 버전에 같은 다이제스트의 모듈이 이미 있으면 다시 쓰지 않습니다 |
| 매니페스트 | 버전 폴더의 `graph-modules.json`에 `ontology`와 `mapping` 각각의 모듈 목록이 적힙니다 |

그래프 로더는 새 버전이 게시될 때마다 그 버전에 대해 호출됩니다. 분석에서 게시된 버전은 분석 상태 머신의 `LoadGraph` 단계가, 그 밖의 버전은 게시 과정이 호출합니다.

```
그래프 로더 (project_id, version)
  ├─ 버전이 `published`가 아님            → 건너뜀 (후보는 적용될 때 적재됨)
  ├─ 그래프 이름을 DynamoDB에 등록
  ├─ 아직 Neptune에 없는 모듈마다: SHA-256을 확인하고 해당 모듈 그래프에 삽입
  ├─ 업데이트 한 번: 버전 그래프를 CLEAR하고 각 모듈 그래프를 버전 그래프에 ADD
  │    (온톨로지와 매핑이 함께 보이게 됨)
  ├─ 성공 → graph_loaded: true, 이어서 품질 검사
  └─ 실패 → 재시도한 뒤 버전에 graph_error 기록
```

| 항목 | 값 |
|------|-------|
| 모듈 크기 한도 | 모듈당 30 MiB, 업데이트 요청당 32 MiB |
| 시도 횟수 | 호출 한 번에 최대 3회, 재시도 간격을 늘려 가며(백오프) 시도 |
| Lambda | 제한 시간 10분, 메모리 2048 MB, 그래프 VPC의 격리된 서브넷에서 실행 |
| 문서 그래프 | 요청 한 번으로 교체됩니다. `CLEAR SILENT GRAPH` 다음에 `INSERT DATA`(한도 32 MiB) |
| 매니페스트가 없는 버전 | `ontology.ttl`과 `mapping.ttl`에서 직접 적재됩니다 |

적재에 실패해도 게시는 실패하지 않습니다. 그 버전은 그대로 활성 버전이 되어 자신의 스냅샷으로 질문에 답하고, 버전 레코드에는 `graph_error`가 남습니다.

---

## 문서 그래프와 링크

문서 그래프는 문서 하나를 분석해 찾은 내용을 적은 그래프이며, 분석 버전마다 하나씩 있습니다. 여기에는 문서 노드, 개체(문서가 이름을 들어 말하는 대상), 개체 사이의 관계, 그리고 종류가 `definition`, `rule`, `metric`, `fact` 중 하나인 진술(`kn:Statement`)이 담깁니다. 개체의 타입은 지식의 개념이거나 문서가 제안하는 개념이고, 문서가 제안하는 개념은 문서 범위의 IRI(그 문서의 IRI 아래에 만든 IRI)를 가집니다. 모든 언급, 관계, 진술은 세그먼트(문서를 나눈 조각 하나)를 가리키고 인용한 말을 함께 담습니다(`kn:segment`와 `kn:quote`를 가진 `kn:evidence`). 그래프는 분석 결과 옆에 Turtle로 기록되고(문서 접두사 아래의 `analysis/v{NNNN}.ttl`), 그 분석 버전이 문서의 보이는 버전이 되기 전에 적재됩니다.

개체의 IRI는 모델을 거치지 않고 고정된 규칙으로 정하므로, 입력이 같으면 IRI도 항상 같습니다.

| 정한 근거 | 조건 | IRI |
|-------------|------|-----|
| `key`, `code` | 개체의 이름, 별칭 또는 속성 값이 데이터베이스에 있는 그 개념의 키 값이거나, 코드 목록에 있는 코드의 이름일 때 | 개념 인스턴스 IRI, `entity/{concept}/{key}` |
| `term` | 개체의 이름이 프로젝트 용어이고, 그 용어가 위와 같은 값을 가리킬 때 | 같은 인스턴스 IRI |
| `document` | 일치하는 것이 없을 때 | 그 문서 범위의 IRI |

일치하는 값이 둘 이상이면 그중 하나를 고르지 않고 모두 `kn:maybeSameAs` 후보로 기록합니다. 다만 그 가운데 정확히 하나만 그 개념 자신의 테이블(행 하나하나가 그 개념의 인스턴스인 테이블)에 있는 키라면 그 하나를 택합니다. 문서에서 인용한 말이 아니라 모델이 쓴 말에만 근거한 일치라면, 그래프에서는 문서 범위의 IRI를 그대로 둡니다. 아래의 링크 판정에서 어떤 개념의 한 종류로 판정된 개체는, 그 이름이 그 개념 자신의 테이블에서 정확히 한 행과 일치하면 그 행의 인스턴스 IRI를 받습니다.

링크는 문서의 개체를 지식 항목에 잇는 연결입니다. 문서가 게시된 뒤, 모델이 각 개체를 가장 가까운 지식 항목들과 견주어 판정합니다. 개체가 그 항목 자체인지(`same`), 그 항목의 인스턴스이거나 더 좁은 종류인지(`kind_of`), 관련만 있는지(`related`)를 가립니다.

| 항목 | 값 |
|------|-------|
| 대상 종류 | 개념, 용어, 테이블, 컬럼, 지표 |
| 판정 | `same`, `kind_of`, `related` 중 하나와 신뢰도 |
| 사람의 결정 없이 수락되는 링크 | 신뢰도 0.85 이상의 `same` 또는 `kind_of` |
| 그 밖의 링크 | 제안(`proposed`)으로 저장됩니다. 한 개체에서 그 신뢰도에 이른 `same` 링크가 둘 이상이면 모두 제안으로 남깁니다 |
| 배치 | 모델 호출 한 번에 개체 20개, 개체마다 후보 5개, 문서마다 개체 최대 400개 |
| 저장 | `analysis/v{NNNN}.links.json`에 저장한 뒤, 문서 그래프를 다시 쓰고 적재합니다 |

수락된 링크는 문서 그래프에 SKOS 매치로 기록됩니다(`same`은 `skos:exactMatch`, `kind_of`는 `skos:broadMatch`). 여기에 온톨로지 그래프에 있는 그 항목의 IRI를 가리키는 `kn:linkedTo` 트리플이 하나 더해지고, 항목이 컬럼이면 그 컬럼의 테이블을 가리키는 트리플도 더해집니다. 수락된 링크든 제안 상태의 링크든, 모든 링크는 `kn:target`, `kn:relation`, `kn:status`, `kn:confidence`와 판정 이유를 담은 `kn:link` 노드로도 기록됩니다. 아래는 예시 ID를 쓴, 일부만 보인 발췌입니다.

```turtle
@prefix kn:   <urn:knoria:vocab#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

<urn:knoria:PROJECT_ID:document/DOC_ID/statement/s1> a kn:Statement ;
    kn:kind "rule" ;
    rdfs:comment "A film is returned within its rental period."@en ;
    kn:about <urn:knoria:PROJECT_ID:document/DOC_ID/entity/e1> ;
    kn:inDocument <urn:knoria:PROJECT_ID:document/DOC_ID> ;
    kn:evidence [ kn:segment <urn:knoria:PROJECT_ID:document/DOC_ID/segment/3> ;
                  kn:quote "Films must be returned within the rental period." ] .

<urn:knoria:PROJECT_ID:document/DOC_ID/entity/e1> rdfs:label "rental period" ;
    skos:exactMatch <urn:knoria:PROJECT_ID:column/sakila__film/rental_duration> ;
    kn:linkedTo <urn:knoria:PROJECT_ID:column/sakila__film/rental_duration>,
                <urn:knoria:PROJECT_ID:table/sakila__film> .
```

문서 그래프와 온톨로지 그래프는 이렇게 연결됩니다. 링크를 만들어도 지식 자체는 아무것도 바뀌지 않습니다. **지식 그래프** 화면과 MCP 탐색 도구에서는 수락된 링크가 확인된 연결로, 신뢰도 0.7 이상의 `related` 링크가 후보로 나타납니다. 개체를 찾아내는 분석은 [문서](./documents.md)에서 설명합니다.

---

## 그래프를 읽는 구성 요소

질문에 답할 때 그래프에서 읽는 것은 두 가지입니다. 답을 뒷받침하는 문서 근거와, 질문에 답하기 전에 읽는 문서 규칙입니다. 둘 다 그래프 리더 Lambda가 읽으며, 답변 시점에 Neptune을 조회하는 것은 이 함수뿐입니다. 쿼리는 고정되어 있어 IRI와 단어만 채워 넣고, 그래프 이름은 프로젝트 자신의 `graph/document/` 접두사 아래에 있는 것만 받습니다.

| 조회 | 반환하는 것 | 한도 |
|------|-----------------|--------|
| 답을 뒷받침하는 문서 근거 | 답의 조건이 고른 인스턴스(예를 들어 조건에 지정된 특정 고객)에 관한 진술, 답에 쓰인 지표와 용어의 정의, 그리고 답이 읽은 테이블, 컬럼, 지표에 링크된 문서 개체에 관한 진술 | 근거 항목 최대 8개, 조회하는 지식 항목 최대 12개, 인스턴스를 찾아볼 문서 그래프 최대 24개, 전체 30초 이내 |
| 질문에 답하기 전에 읽는 문서 규칙 | 종류가 `rule`, `definition`, `metric`인 진술 가운데 다음 항목에 링크된 개체에 관한 것: 질문에 선택된 테이블, 그 테이블에 담긴 개념과 그 상위 개념, 그 테이블을 가리키는 용어 | 진술 최대 8개, 3초 이내 |

두 조회는 데이터 전체를 읽을 수 있는 사람의 질문에서만 실행됩니다. 문서에는 어느 테이블에 관한 내용이든 들어 있을 수 있어서, 데이터의 일부만 보도록 제한된 구성원에게는 보여 주지 않기 때문입니다. 조회가 실패하거나 늦어지면 질문은 조회 결과 없이 그대로 진행되고, 근거 조회를 다 마치지 못한 답에는 그 사실이 표시됩니다. 링크 조회는 수락된 링크만 따라갑니다. 링크 쿼리는 처음에는 그래프를 지정하지 않고 보내며, 돌아온 행 가운데 요청하지 않은 그래프의 행은 버립니다(아래 쿼리의 항목은 예시입니다).

```sparql
PREFIX kn: <urn:knoria:vocab#>
SELECT DISTINCT ?g ?node ?named WHERE {
  VALUES ?item { <urn:knoria:PROJECT_ID:table/sakila__rental> }
  GRAPH ?g { ?named kn:linkedTo ?item . ?node kn:about ?named . }
} LIMIT 64
```

### 품질 검사

품질 검사는 프로젝트의 그래프가 네 가지 조건을 지키는지 확인합니다. 모든 개념에 레이블이 있는지, 모든 진술에 인용문이 있는지 같은 조건입니다. 조건은 SHACL 모양(shape)으로 적혀 있습니다. SHACL은 그래프가 갖춰야 할 형태를 적는 W3C 표준입니다. 버전을 적재할 때마다 그래프 로더가 프로젝트의 그래프를 이 모양 4개로 검증하고, 요약을 버전 레코드의 `graph_quality`에 저장합니다. 검사 대상은 Neptune에서 다시 읽은 내용이 아니라 게시된 파일입니다(스냅샷에서 다시 만든 온톨로지와, S3에 있는 분석된 각 문서의 Turtle). 검사가 실패해도 적재를 되돌리지 않습니다. 모양은 웹 앱의 **온톨로지로 내려받기**(**품질 검사 모양(SHACL)**)에서 내려받을 수 있습니다.

| 모양 | 검사 내용 |
|-------|--------|
| `ConceptLabels` | 모든 개념에 프로젝트의 각 언어로 된 레이블이 있는지 |
| `ConceptHierarchy` | 상위 개념을 따라 올라가다가 자기 자신으로 돌아오는 개념이 없는지 |
| `LinkTargets` | 문서 개체가 링크된 대상이 온톨로지에 있는 개념, 테이블, 컬럼, 용어, 지표 중 하나인지 |
| `StatementEvidence` | 모든 진술에 인용문이 있고, 그 진술이 어느 문서의 것인지 적혀 있는지 |

### Neptune을 읽지 않는 구성 요소

| 구성 요소 | 대신 읽는 것 |
|-----------|---------------|
| SQL 컴파일(QuerySpec, 모델이 작성한 SQL) | `snapshot.json` |
| Ontop | S3의 `mapping.ttl`, `ontology.ttl`, `ontop-metadata.json` |
| **지식 그래프** 화면과 MCP 탐색 도구 | 스냅샷, 문서 분석, 링크 파일을 읽어 만든 프로젝트 그래프 |

---

## Ontop

Ontop은 OBDA 엔진입니다. 그래프용 쿼리 언어인 SPARQL로 쓴 쿼리를 매핑에 따라 SQL로 바꿉니다. Knoria는 Ontop을 써서 한 버전의 매핑을 가상 그래프로 제공합니다. SPARQL이 들어가고 SQL이 나올 뿐, 데이터의 트리플은 하나도 저장되지 않습니다. Ontop은 두 번째 답변 경로이며, QuerySpec 다음, 모델이 작성한 SQL 이전에 시도됩니다([질문과 답](./answering.md) 참고). Ontop은 선택 사항인 스택이고, 배포할 때 `KNORIA_ONTOP`으로 켭니다.

```
질문 → 모델이 매핑의 클래스와 프로퍼티로 SPARQL 작성
  → 번역기 Lambda → ECS Fargate의 Ontop (재작성만 수행)
  → SQL → 행 뷰 전개 → 다른 모든 답과 같은 방화벽과 실행기
```

모델에는 테이블마다 클래스 하나, 컬럼과 측정된 조인마다 프로퍼티 하나가 보이므로, 쿼리는 다음과 같은 형태가 됩니다(예시).

```sparql
SELECT ?customer (COUNT(?rental) AS ?rentals) WHERE {
  ?rental a <urn:knoria:PROJECT_ID:table/sakila__rental> ;
          <urn:knoria:PROJECT_ID:join/sakila__rental-%3Esakila__customer%3Acustomer_id> ?customer .
}
GROUP BY ?customer
```

| 항목 | 값 |
|------|-------|
| 엔진 | ECS Fargate의 Ontop 5.5.0(ARM64, 2 vCPU, 8192 MiB), 그래프 VPC의 격리된 서브넷에 있는 태스크 하나 |
| 프로세스 | 프로젝트와 지식 버전의 조합마다 Ontop 프로세스가 하나씩, 필요할 때 시작됩니다. 스택은 동시에 8개까지 허용하며(`KNORIA_ONTOP_PROCESSES`), 프로세스마다 힙은 640 MB입니다 |
| 입력 | S3에서 복사한 해당 버전의 `mapping.ttl`, `ontology.ttl`, `ontop-metadata.json` |
| 데이터베이스 연결 | 없습니다. JDBC URL은 자리표시자이며, Ontop은 `ontop-metadata.json`에 선언된 키를 바탕으로 번역합니다 |
| 네트워크 | 포트 8080. 그래프 클라이언트 보안 그룹(그래프 로더, 그래프 리더, 번역기 Lambda에 붙는 보안 그룹)에서만 도달할 수 있고, 프라이빗 DNS로 찾습니다 |
| 번역기 Lambda | 워커는 그래프 VPC 밖에 있으므로, 이 함수가 워커의 SPARQL 쿼리를 Ontop에 전달합니다. 제한 시간 110초. SQL을 돌려줄 뿐 실행하지는 않습니다 |

Ontop이 매핑만으로 그 쿼리의 결과에 행이 있을 수 없음을 증명한 경우에는, 이 경로로 답하지 않고 질문이 다음 답변 경로로 넘어갑니다. 이미 답한 질문을 Ontop으로도 답하게 해서 두 답을 나란히 비교할 수도 있습니다(`POST .../questions/{question_id}/compare`).

---

## 그래프 탐색

웹 앱의 **지식 그래프** 화면은 활성 지식 버전을 보여 주며, 지난 버전이나 후보 버전을 골라 열 수도 있습니다. 도구 모음에는 **지식 검색**, **그래프**와 **3D 모형** 사이를 오가는 **표현 방식** 스위치, 그리고 **개념**, **테이블**, **지표** 같은 개수 칩이 있습니다. 활성 버전을 **그래프**로 볼 때는 문서와 웹 페이지에 적힌 내용도 함께 보여 줍니다. 이때 **출처**에서 **문서**, **웹**, **DB**를 골라 걸러 보고, **관점**에서 **업무 개념**, **데이터 구조**, **API** 사이를 전환하며, **전체 지식 목록**에서 모든 항목을 목록으로 봅니다. 항목을 선택하면 그 항목의 **연결된 지식**과 **원문 근거**가 표시됩니다. 서로 다른 문서에 개념도 이름도 같은 개체가 있으면 같은 것인지 아직 알 수 없으므로, 편집자가 **같은 것으로** 또는 **다른 것으로**를 선택할 때까지 그 쌍은 **같은 것일 수 있음**으로 표시됩니다. 편집자는 **지식 새로고침**을 선택해 이 화면을 연결된 소스의 현재 상태로 갱신할 수 있습니다.

![그래프 표현 방식의 지식 그래프 화면에서 개념 Repeat buyer를 선택한 모습: 오른쪽에 연결된 지식과 원문 근거](../assets/knowledge-graph.png)

에이전트는 읽기 전용 MCP 도구 두 개로 같은 내용을 볼 수 있습니다([MCP](./mcp.md) 참고).

| 도구 | 입력 | 반환하는 것 |
|------|-------|---------|
| `explore_project_knowledge` | `project_id`, `query` 또는 `node` ID, `manifest`, `offset`, `limit`(기본값 20) | 노드, 링크, 원문 그대로의 근거. 반환된 `basis`의 `manifest`를 다음 호출에 넘기면 같은 상태를 이어서 탐색합니다 |
| `get_related_knowledge` | `project_id`와, `document_id`, `table`, `metric` 중 정확히 하나 | 문서를 지정하면: 그 문서의 말이 연결된 데이터와, 같은 대상을 말하는 다른 문서. 테이블이나 지표를 지정하면: 그 테이블이나 지표에 관한 문서 |

이 도구들이 돌려주는 출처의 주장은 인용한 출처에 그렇게 적혀 있다는 것을 알려 줄 뿐입니다. 그 내용을 SQL의 정의, 필터, 조인, 식별자로 써도 된다는 승인이 아닙니다.

---

## 인프라

그래프 스택은 그래프 VPC와 Neptune 클러스터로 이루어집니다. 선택 사항인 Ontop 스택과 달리 항상 배포됩니다.

| 항목 | 값 |
|------|-------|
| VPC | 가용 영역 2개, 격리된 서브넷만 사용, NAT 게이트웨이 없음 |
| 엔드포인트 | S3와 DynamoDB용 게이트웨이 엔드포인트 |
| Neptune | 서버리스, 엔진 버전 `1.4.8.0`, 인스턴스 클래스 `db.serverless` |
| 용량 | 1~2.5 NCU(Neptune 용량 단위). Neptune Serverless는 0으로 축소되지 않습니다 |
| 인증 | IAM. 클라이언트는 SPARQL 요청을 SigV4로 서명해 보냅니다(서비스 이름 `neptune-db`, 포트 8182) |
| 암호화 | 스토리지 암호화 켜짐 |
| 보호 | 삭제 방지 켜짐, 스택을 삭제해도 클러스터와 인스턴스는 보존됨 |
| 백업 | 매일 백업하고 7일 동안 보관 |
| 네트워크 접근 | Neptune 보안 그룹은 그래프 클라이언트 보안 그룹에서 오는 TCP 8182만 받고, 아웃바운드 트래픽은 허용하지 않습니다 |

| 함수 | 역할 | 설정 |
|----------|------|----------|
| 그래프 로더 | 그래프에 쓰는 유일한 함수: `neptune-db:connect`, `ReadDataViaQuery`, `WriteDataViaQuery`, `DeleteDataViaQuery` | 제한 시간 10분, 메모리 2048 MB |
| 그래프 리더 | `neptune-db:connect`와 `neptune-db:ReadDataViaQuery`만 가짐 | 제한 시간 30초, 메모리 512 MB |

두 함수 모두 그래프 VPC의 격리된 서브넷에서 실행되고, 그래프 클라이언트 보안 그룹을 사용합니다. 배포 단계와 스택 목록은 [배포](./deployment.md)에 있습니다.
