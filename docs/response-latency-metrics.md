# 응답 지연 지표

서버에서 결과가 준비된 시간과 브라우저에서 실제로 표시한 시간을 구분한다. 기존
`first_result_ms`·`total_ms` trace와 브라우저 Performance 기록을 유지하면서, 같은 설치의
EMF namespace(`Settings.metric_namespace`)로 숫자와 고정된 분류값을 기록한다. 질문,
응답, DOM 내용, SQL, 사용자·프로젝트·질문 ID는 EMF에 넣지 않는다.

## 서버에서 준비된 시간

`application/questions/response_metrics.py`의 서버 기록은 종료 checkpoint를 저장한
실행기만 출력한다. 중복 방지 표식은 기존 종료 저장에 함께 들어가므로 응답 경로에
추가 데이터베이스 요청을 만들지 않는다. CloudWatch에 직접 호출하지 않고 기존 로그로
EMF 한 줄을 출력한다. 새 IAM 권한은 필요하지 않다.

| 지표 | 의미 |
| --- | --- |
| `ResponseSamples` | 기록한 종료 턴 수 |
| `ResponseFirstFeedbackMs` | 접수부터 첫 구체적인 단계·안내·결과가 준비될 때까지 |
| `ResponseFirstResultMs` | 완료된 턴에서 확정된 결과·답변이 준비될 때까지. 실행 중 미리보기는 제외 |
| `ResponseFirstPreviewMs` | 접수부터 첫 계산 미리보기가 준비될 때까지 |
| `ResponseTotalMs` | 접수부터 저장된 종료까지 |
| `ResponseMaxMilestoneGapMs` | 저장된 단계·안내·결과·종료 시점 사이의 가장 긴 간격 |
| `ResponseFeedbackObserved` / `ResponseResultObserved` | 해당 시점을 관측했으면 1, 아니면 0 |
| `ResponsePreviewObserved` | 계산 미리보기 준비를 관측했으면 1, 아니면 0 |

분류는 `Outcome=completed|failed|cancelled` 하나다. 첫 단계의 일반적인
`understanding`은 구체적 안내로 세지 않는다. 위 시점은 서버에 준비된 시점이며,
화면을 봤다는 증거가 아니다. `ResponseMaxMilestoneGapMs`에는 저장되지 않은 스트리밍
문자 변화가 포함되지 않는다.

미리보기 준비 시각은 공개 인증서와 분리된 비공개 기록으로 남긴다. 완료·취소·권한 변경으로
인증서를 지워도 첫 안내와 최대 간격 계산에서 그 관측을 잃지 않는다. 같은 인증서를 다시
읽는 것은 새 관측으로 세지 않는다. `ResponseFirstPreviewMs`는 나중에 실패·취소·비공개가
된 미리보기도 포함하므로 최종 결과의 정확성이나 접근 가능성을 뜻하지 않는다.

미리보기와 최종 답의 동일성을 질문 ID만으로 추정하지 않는다. 같은 질문의 실행이
재할당될 수 있고, 현재 최종 MCP 응답에는 앞선 미리보기의 실행 인증서가 없기 때문이다.
따라서 성공한 질문도 `ResponseFirstResultMs`를 미리보기 시각으로 소급하지 않는다.
실제 조기 표시는 `ResponseFirstPreviewMs`와 브라우저 `DisplayFirstResultMs`로 확인한다.
실패·취소로 끝난 턴에는 서버 `ResponseFirstResultMs`를 기록하지 않는다.

## 브라우저에 표시된 시간

`useResponseTiming`이 애니메이션 프레임에서 표시 가능한 DOM을 관측한다.
화면 밖 요소와 실제 픽셀 페인트 완료까지 검증하는 지표는 아니다.
단계·계산 기준·답변 문장·검증 결과의
내용이 달라질 때 의미 있는 변화로 세고, 타이머와 heartbeat는 세지 않는다. 인증된
`POST /projects/{project_id}/chat/turns/{turn_id}/display-timing`에 완료 시 한 번 보낸다.
경로의 ID는 해당 턴의 소유권 확인에만 쓰며 지표에 포함하지 않는다.

| 지표 | 의미 |
| --- | --- |
| `DisplaySamples` | 받은 완료 관측 수 |
| `DisplayFirstFeedbackMs` | 측정 시작부터 첫 의미 있는 표시까지 |
| `DisplayFirstResultMs` | 첫 검증 결과 표·미리보기 표시까지 |
| `DisplayTotalMs` | 턴과 공개 질문의 완료가 화면에 반영될 때까지 |
| `DisplayMaxSilenceMs` | 의미 있는 표시 변화가 없었던 가장 긴 구간 |
| `DisplayFeedbackObserved` / `DisplayResultObserved` | 해당 표시를 관측했으면 1, 아니면 0 |

분류는 다음 고정값만 허용한다.

- `Origin=submit|resume`: 이 브라우저에서 질문 제출 직전 시작했는지, 실행 중인 질문에
  나중에 붙었는지. 두 값을 섞어 접수부터의 속도로 해석하지 않는다.
- `Visibility=foreground|backgrounded`: 측정 중 숨겨진 탭 상태를 거쳤는지. 숨겨진
  동안의 DOM은 표시로 세지 않는다.
- `Outcome=completed|failed|cancelled`: 서버의 저장된 종료 상태. 클라이언트가 지정하지
  못한다.

서버는 현재 프로젝트 권한과 턴 소유자를 확인한다. 값은 엄격한 정수 밀리초이며
0~3,600,000 범위로 제한한다. milestone은 total을 넘지 못하고, 결과 표시는 첫 안내보다
이를 수 없다. 임의의 지표명·개수·추가 필드는 거절한다. 실행 중인 턴, 종료 후 하루가
지난 턴, 서버 접수 시점과 비교해 불가능한 길이의 관측은 기록하지 않는다.

턴별 조건부 저장으로 재전송·여러 탭이 하나만 기록하게 한다. 브라우저는 5초 제한의
비동기 요청을 한 번만 보내며, 재시도·응답 본문 파싱·401에 따른 화면 이동을 하지
않는다. 지표 저장이나 출력 실패는 답변에 영향을 주지 않는다. 조건부 저장 충돌은
최대 3회 재확인하지만, 표식 저장 후 EMF 출력과 브라우저 전송은 재시도하지 않는다.
따라서 중복을 피하는 대신 장애 순간에는 표본이 빠질 수 있다.

## p50/p90을 읽는 기준

배포 후 `Origin=submit`, `Visibility=foreground`, `Outcome=completed` 조합의
`DisplayFirstFeedbackMs`, `DisplayFirstResultMs`, `DisplayTotalMs`,
`DisplayMaxSilenceMs`에 p50/p90을 적용한다. 밀리초를 초로 변환해 표시한다. 서버
`Outcome=completed`의 `ResponseFirstResultMs`·`ResponseTotalMs`도 함께 본다.

같은 구간의 `DisplaySamples`와 `ResponseSamples`, 관측 여부 Count의 Sum을 함께
확인한다. 브라우저를 닫거나 네트워크가 끊긴 관측, 아직 끝나지 않은 턴, 한 시간 이상
지난 관측은 화면 지표에 없을 수 있다. 첫 결과가 없으면 0ms를 기록하지 않고 그 지표
자체를 생략한다. 텍스트 답변·되묻기에는 검증 결과 표가 없을 수 있으므로 전체 완료 수와
결과 관측 수가 같다고 가정하지 않는다. 여러 탭 중 먼저 기록한 관측만 남는다.

이 지표는 완료된 관측의 분포다. 중도 이탈률이나 전체 사용자 모집단의 정확한 비율을
나타내지 않는다. 브라우저 값은 제한된 클라이언트 관측값이므로 서버 실행시간의
권위 있는 기록으로 사용하지 않는다.
