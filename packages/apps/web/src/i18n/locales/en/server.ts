import type ko from '../ko/server';

/** Fixed messages emitted by the service; keys preserve existing stored errors. */
export default {
  '조회 결과의 순서를 확인하지 못해 답을 확정하지 못했습니다.':
    'The result order could not be verified, so the answer could not be finalized.',
  '권한 범위가 변경되었습니다. 다시 시도해 주세요.': 'The access scope changed. Please try again.',
  '이 답이 읽은 데이터를 지금 권한으로는 볼 수 없습니다.':
    'Your current permissions do not allow you to view the data used in this answer.',
  '평가 작업을 시작하지 못했습니다.': 'The evaluation could not be started.',
  '선택한 후보를 현재 지식에 적용할 수 없습니다. 참조하는 지표와 테이블을 확인해 주세요.':
    'The selected candidate cannot be applied to the current knowledge. Check its referenced metrics and tables.',
  '답할 수 없는 질문입니다.': 'This question cannot be answered.',
  ' 그 다음 기간은 아직 없습니다. 끝난 기간으로 물어 주세요.':
    ' The following period is not available yet. Ask about a completed period.',
  ' column {{column}}이(가) 있는 테이블: {{tables}}.':
    ' Tables containing column {{column}}: {{tables}}.',
  ' {{label}}은(는) 안쪽 {{inner}}입니다: table "over", column "{{column}}".':
    ' {{label}} is inner column {{inner}}: table "over", column "{{column}}".',
  ' 지금까지의 대상 수는 대상마다 첫 날을 구한 뒤(over) 그 날로 세세요.':
    ' To count subjects to date, find each subject’s first day (over), then count by that day.',
  ' 하루로 묻거나, 날짜를 일 단위 기준으로 넣어 그날 안에서 구하세요.':
    ' Ask for one day, or group by day and calculate within each day.',
  ' 대신 (1) 기간의 마지막 날({{end}}) 하루로 물어 그날의 {{groups}}별 비중을 구하거나, (2) {{day}}을(를) 일 단위 기준으로도 넣어 날마다 그날 안의 비중(within)을 구하세요.':
    ' Instead, (1) ask for the last day of the period ({{end}}) to calculate shares by {{groups}} on that day, or (2) also group {{day}} by day and calculate shares within each day (within).',
  ' 대신 (1) 기간 없이 최신일 하루로 물어 그날의 {{groups}}별 비중을 구하거나, (2) {{day}}을(를) 일 단위 기준으로도 넣어 날마다 그날 안의 비중(within)을 구하세요.':
    ' Instead, (1) ask for the latest day without a period to calculate shares by {{groups}} on that day, or (2) also group {{day}} by day and calculate shares within each day (within).',
  ' 두 테이블의 같은 값은 각자의 행 번호일 수 있어 같은 대상으로 보지 않았습니다 ({{reasons}}). 같은 대상이면 지식에서 확인해 주세요.':
    ' Matching values in the two tables may be independent row numbers, so they were not treated as the same subject ({{reasons}}). Confirm them in the knowledge if they identify the same subject.',
  ' 이을 수 있는 테이블: {{tables}}.': ' Tables that can be linked: {{tables}}.',
  ' 두 테이블의 같은 값은 각자의 행 번호일 수 있어 같은 대상으로 보지 않았습니다 ({{reasons}}). 같은 대상이면 지식에서 확인해 주세요. 이을 수 있는 테이블: {{tables}}.':
    ' Matching values in the two tables may be independent row numbers, so they were not treated as the same subject ({{reasons}}). Confirm them in the knowledge if they identify the same subject. Tables that can be linked: {{tables}}.',
  '{{measure}}: 창의 시작(start_days={{start}})은 끝(end_days={{end}})보다 앞이어야 합니다. 끝은 포함하지 않으니, 기준일 전 7일은 -7과 0입니다.':
    '{{measure}}: the window start (start_days={{start}}) must precede its end (end_days={{end}}). The end is excluded, so the 7 days before the reference day use -7 and 0.',
  '{{measure}}: 창의 기준일(anchor)이 세는 행의 날짜 자신({{column}})이라 행마다 늘 창 안이거나 늘 밖입니다. 특정 날짜의 앞뒤 며칠이면 창 대신 그 측정값의 조건(filters)에 날짜 범위를 between으로 적으세요(예: 3월 10일 전 3일은 between [3월 7일, 3월 9일]). 대상마다의 가장 이른·늦은 날 기준이면 anchor_pick을 적으세요.':
    '{{measure}}: using each row’s date ({{column}}) as its own reference date cannot distinguish which rows fall within the requested period. For a period around a specific date, include the start and end dates in your question. For a separate reference date per subject, say whether to use its earliest or latest day.',
  '{{column}}은(는) 날짜로 나뉜 파티션의 기준일입니다: 질문의 기간이 고른 하루와 이 기준일이 서로 맞지 않습니다. 기준일은 조건이 아니라 period(start·end, column은 그 기준일)로 적으세요.':
    '{{column}} is the reference day of a date-partitioned table: The day selected by the question’s period does not match this reference day. Specify it in period (start/end, with column set to the reference day), rather than in a condition.',
  '{{column}}은(는) 날짜로 나뉜 파티션의 기준일입니다: 한 수치에만 붙은 기준일은 다른 수치의 기준일과 섞입니다. 기준일은 조건이 아니라 period(start·end, column은 그 기준일)로 적으세요.':
    '{{column}} is the reference day of a date-partitioned table: A reference day applied to only one figure would mix with the reference days of other figures. Specify it in period (start/end, with column set to the reference day), rather than in a condition.',
  '{{column}}은(는) 날짜로 나뉜 파티션의 기준일입니다: 기준일 조건이 여럿입니다. 기준일은 조건이 아니라 period(start·end, column은 그 기준일)로 적으세요.':
    '{{column}} is the reference day of a date-partitioned table: There are multiple reference-day conditions. Specify it in period (start/end, with column set to the reference day), rather than in a condition.',
  '{{column}}은(는) 날짜로 나뉜 파티션의 기준일입니다: 하루(=) 또는 이어진 날들(between)이 아닙니다. 기준일은 조건이 아니라 period(start·end, column은 그 기준일)로 적으세요.':
    '{{column}} is the reference day of a date-partitioned table: The condition is neither one day (=) nor consecutive days (between). Specify it in period (start/end, with column set to the reference day), rather than in a condition.',
  '{{column}}은(는) 문자로 저장된 시각 컬럼입니다: 이 컬럼의 시각은 UTC가 아닌 시차로 저장되어 시각끼리 견줄 수 없습니다. 하루 단위 period로 적으세요. 날짜는 조건이 아니라 period(start·end, column은 이 컬럼)로 적으세요.':
    '{{column}} stores timestamps as text: its values use non-UTC offsets, so the timestamps cannot be compared directly. Use a day-based period. Specify dates in period (start/end, with column set to this column), rather than in a condition.',
  '실행 실패: {{detail}}': 'Execution failed: {{detail}}',
  '쿼리 실행 실패: {{detail}}': 'Query execution failed: {{detail}}',
  "'{{name}}' 분석이 진행 중입니다. 끝난 뒤에 지워 주세요.":
    "'{{name}}' is being analyzed. Wait for the analysis to finish before deleting.",
  "'{{name}}' 파일을 가져오는 중입니다. 끝난 뒤에 지워 주세요.":
    "Files for '{{name}}' are being imported. Wait for the import to finish before deleting.",
  'AWS 리전 형식이 아닙니다 (예: ap-northeast-2).':
    'Invalid AWS region format (for example, ap-northeast-2).',
  'Athena 결과 위치는 s3:// 로 시작해야 합니다.':
    'The Athena results location must start with s3://.',
  'Athena 카탈로그 이름 형식이 아닙니다 (영문·숫자·_·-·@).':
    'Invalid Athena catalog name. Use letters, numbers, _, -, or @.',
  'CSV 기능을 쓰려면 KNORIA_DATALAKE_BUCKET 설정이 필요합니다.':
    'Set KNORIA_DATALAKE_BUCKET to use CSV imports.',
  'CSV 소스가 아닙니다.': 'This is not a CSV source.',
  'CSV 소스는 파일을 추가하거나 삭제하면 테이블 정보가 갱신됩니다.':
    'CSV table information updates when files are added or deleted.',
  'IAM 역할 ARN 형식이 아닙니다 (arn:aws:iam::<계정>:role/<이름>).':
    'Invalid IAM role ARN format (arn:aws:iam::<account>:role/<name>).',
  'JSON 관계의 변환 계획이 저장된 버전과 다릅니다.':
    'The JSON relationship transformation plan differs from the saved version.',
  'JSON 구조 키의 타입은 변경할 수 없습니다.':
    'The type of a JSON structure key cannot be changed.',
  'JSON 미리보기가 변경되었습니다. 다시 확인해 주세요.':
    'The JSON preview changed. Please review it again.',
  'JSON 변환 계획이 미리보기와 다릅니다.': 'The JSON transformation plan differs from the preview.',
  'JSON 변환 테이블이 없습니다.': 'There are no JSON conversion tables.',
  'JSON 컬럼 이름과 순서가 미리보기와 다릅니다.':
    'The JSON column names or order differ from the preview.',
  'JSON 테이블은 파일 소스로 저장해야 합니다.': 'JSON tables must be saved as a file source.',
  'JSON 파일 준비 작업이 설정되지 않았습니다.': 'The JSON file preparation task is not configured.',
  'JSON 파일 준비가 끝나지 않았습니다.': 'The JSON file is not ready yet.',
  'JSON 파일에는 확인한 변환 계획이 필요합니다.':
    'A reviewed transformation plan is required for a JSON file.',
  'JSON 파일은 CSV로 가져올 수 없습니다.': 'JSON files cannot be imported as CSV.',
  'JSON 파일은 파일 업로드에서 가져오세요.': 'Import JSON files through file upload.',
  'JSON 파일의 하위 테이블을 함께 가져와야 합니다.':
    'Import the child tables of the JSON file together.',
  'JSON 하위 테이블은 원본 파일과 함께 삭제하세요.':
    'Delete JSON child tables together with their original file.',
  'NATURAL JOIN은 읽지 않습니다: 어떤 컬럼으로 잇는지 적어 주세요.':
    'NATURAL JOIN is not supported. Specify the columns to join on.',
  'PDF는 30페이지씩 나누어 주세요.': 'Split the PDF into files of up to 30 pages.',
  'S3 테이블 버킷 이름 형식이 아닙니다 (소문자·숫자·하이픈 3~63자).':
    'Invalid S3 table bucket name. Use 3–63 lowercase letters, numbers, or hyphens.',
  'S3 테이블 버킷과 Athena 카탈로그는 함께 지정할 수 없습니다.':
    'An S3 table bucket and an Athena catalog cannot be specified together.',
  'SQL로 답한 질문만 예시로 남깁니다.':
    'Only questions answered with SQL can be saved as examples.',
  'SQL은 한 문장이어야 합니다.': 'SQL must contain a single statement.',
  'SQL을 해석하지 못했습니다: {{value0}}': 'The SQL could not be parsed: {{value0}}',
  'SQL의 구조를 읽지 못했습니다: {{value0}}': 'The SQL structure could not be read: {{value0}}',
  'SQL의 이름을 모두 풀지 못했습니다: {{value0}}':
    'Not all names in the SQL could be resolved: {{value0}}',
  'SQL의 일부 컬럼이 어느 쿼리 단계에 속하는지 읽지 못했습니다.':
    'Could not determine which query stage some SQL columns belong to.',
  'SQL의 컬럼 참조 범위를 확인하지 못했습니다.':
    'The scope of the SQL column references could not be verified.',
  'USING ({{value0}})의 컬럼이 이 쿼리의 테이블에 없습니다.':
    "A column in USING ({{value0}}) does not exist in this query's tables.",
  '[rows.policy_context] 재귀 집계의 제외 범위를 확인하지 못했습니다.':
    '[rows.policy_context] The exclusion scope for the recursive aggregation could not be verified.',
  '[rows.policy_context] 중첩 집계의 제외 범위를 확인하지 못했습니다.':
    '[rows.policy_context] Could not verify the exclusion scope of the nested aggregation.',
  '[rows.policy_context] 집계 출력의 위치를 확인하지 못했습니다.':
    '[rows.policy_context] The location of the aggregate output could not be verified.',
  '[rows.policy_context] 집계 컬럼의 원본을 확인하지 못했습니다.':
    '[rows.policy_context] The source of an aggregated column could not be verified.',
  '[rows.policy_context] 집계별 제외 범위를 검증하려면 질문으로 조회해 주세요.':
    '[rows.policy_context] Submit a question to verify the exclusion scope for each aggregation.',
  '[rows.policy_missing] 필수 행 제외 규칙을 확인하지 못한 SQL은 실행하지 않습니다.':
    '[rows.policy_missing] SQL is not executed unless its required row exclusion rules can be verified.',
  '[{{value0}}] 읽을 수 있는 범위 밖의 테이블입니다.':
    '[{{value0}}] This table is outside your data access scope.',
  'xlsx, csv, tsv, pdf, docx, txt, md 파일을 사용하세요.':
    'Use an xlsx, csv, tsv, pdf, docx, txt, or md file.',
  '{{file}}: 원문 일부만 읽었습니다. 남은 부분은 파일을 나누어 추가하세요.':
    '{{file}}: Only part of the source was read. Split the file and add the remaining parts.',
  '{{value0}} 끝난 뒤에 지워 주세요.': 'Wait until {{value0}} finishes before deleting.',
  '{{value0}}.{{value1}}은(는) 이 소스의 지식에 없는 테이블입니다.':
    "{{value0}}.{{value1}} is not a table in this source's knowledge.",
  '{{value0}}.{{value1}}은(는) 지식에 없는 컬럼입니다.':
    '{{value0}}.{{value1}} is not a column in the knowledge.',
  '{{value0}}.{{value1}}은(는) 파티션 컬럼이라 숨길 수 없습니다: 최신 데이터를 이 컬럼으로 찾습니다. 숨기려면 테이블을 범위에서 빼 주세요.':
    '{{value0}}.{{value1}} is a partition column used to find the newest data and cannot be hidden. Remove the table from the access scope to hide it.',
  '{{value0}}.{{value1}}을(를) 볼 권한이 없습니다.':
    'You do not have permission to view {{value0}}.{{value1}}.',
  '{{value0}}: 없는 상위 개념 {{value1}}': '{{value0}}: no such broader concept {{value1}}',
  '{{value0}}: 상위 개념이 자기 자신으로 돌아옵니다':
    '{{value0}}: its broader concepts lead back to itself',
  '{{value0}}: 대화에서 정한 정의는 지식에 넣지 않습니다':
    '{{value0}}: a definition given in a conversation is not added to the knowledge',
  '{{value0}}: 미리보기를 먼저 확인해 주세요.': '{{value0}}: Check the preview first.',
  '{{value0}}: 분석이 확인한 제안이 아니라, 원천에서 확인하지 않고는 적용하지 않습니다.':
    '{{value0}}: This proposal was not verified by analysis and must be checked against the source before it can be applied.',
  '{{value0}}에는 {{value1}} 컬럼이 없습니다.': '{{value0}} has no column named {{value1}}.',
  '{{value0}}을(를) 볼 권한이 없습니다.': 'You do not have permission to view {{value0}}.',
  '{{value0}}의 행 전체는 읽지 않습니다.': 'Whole rows of {{value0}} are not read.',
  '{{value0}}이(가) 무엇인지 이 쿼리에서 찾지 못했습니다.':
    '{{value0}} could not be resolved in this query.',
  '{{value0}}이(가) 바깥 쿼리와 안쪽 쿼리에서 같은 이름으로 쓰였습니다. 안쪽 테이블의 별칭을 다른 이름으로 바꿔 주세요.':
    '{{value0}} is used as an alias in both the outer and inner queries. Give the inner table a different alias.',
  '가져오기가 중단되었습니다.': 'The import was stopped.',
  '같은 JSON 테이블을 두 번 선택했습니다.': 'The same JSON table was selected twice.',
  '같은 대상과 범위에 다른 정의가 있습니다.':
    'Different definitions exist for the same subject and scope.',
  '같은 실행 ID로 다른 조회 범위를 선택할 수 없습니다.':
    'The same execution ID cannot be used for a different query scope.',
  '같은 언어를 두 번 고를 수 없습니다.': 'The same language cannot be selected twice.',
  '같은 에셋 버전에 다른 내용이 있습니다.': 'The same asset version has different content.',
  '같은 연결 제안이 이미 검토되었습니다. 기존 결정을 확인하세요.':
    'This connection proposal has already been reviewed. Check the existing decision.',
  '같은 요청 ID를 다른 질문에 사용할 수 없습니다.':
    'The same request ID cannot be used for a different question.',
  '같은 이름의 다른 테이블이 이미 있습니다.': 'Another table with the same name already exists.',
  '같은 전제로 제외한 제안입니다. 제외 기억을 해제한 뒤 다시 검토하세요.':
    'This proposal was excluded under the same conditions. Clear the saved exclusion before reviewing it again.',
  '같은 조회에서 나온 확인 질문만 함께 답할 수 있습니다.':
    'Only clarification questions from the same query can be answered together.',
  '같은 지식에 서로 다른 값을 쓰는 변경이 있습니다. 하나의 기준으로 정리하세요.':
    'Some changes assign different values to the same knowledge. Resolve them into one consistent set.',
  '같은 파일의 다른 테이블을 가져오지 못했습니다.':
    'Another table from the same file could not be imported.',
  '개념을 찾을 수 없습니다.': 'The concept could not be found.',
  '개념의 식별 컬럼을 선택하세요.': 'Select the identifying columns for the concept.',
  '개선 기록의 지문이 맞지 않습니다.': 'The improvement record fingerprint does not match.',
  '개선 기록의 프로젝트가 맞지 않습니다.': 'The improvement record belongs to a different project.',
  '거절한 제안을 먼저 다시 열어 주세요.': 'Reopen the rejected proposal first.',
  '검사할 기준을 입력하세요.': 'Enter the criteria to check.',
  '검증 조건이 바뀌었습니다. 기준을 다시 검토하세요.':
    'The validation conditions changed. Review the criteria again.',
  '검토 목록을 읽는 동안 대안이 바뀌었습니다.':
    'The alternatives changed while the review list was being loaded.',
  '검토 전제가 바뀌었습니다. 목록부터 다시 확인하세요.':
    'The review conditions have changed. Check the list again.',
  '검토를 기다리는 후보 버전이 아닙니다.': 'This is not a candidate version awaiting review.',
  '검토한 뒤 지식이 바뀌었습니다. 다시 확인하세요.':
    'The knowledge changed after your review. Check it again.',
  '검토한 뒤 지식이 바뀌었습니다. 현재 지식에서 다시 확인하세요.':
    'The knowledge has changed since your review. Check again against the current knowledge.',
  '검토한 변경 내용이 달라졌습니다. 다시 확인하세요.':
    'The changes you reviewed have changed. Review them again.',
  '검토한 변경 내용이 달라졌습니다. 영향을 다시 확인하세요.':
    'The changes you reviewed have changed. Check their impact again.',
  '검토한 변경 내용이나 지식 버전이 바뀌었습니다.':
    'The reviewed changes or knowledge version have changed.',
  '검토한 영향이나 지식 버전이 바뀌었습니다.': 'The reviewed impact or knowledge version changed.',
  '검토한 평가와 자동화 범위를 지정하세요.':
    'Specify the evaluation you reviewed and the scope of automation.',
  '결과가 NULL입니다.': 'The result is NULL.',
  '결과를 받지 못했습니다: {{status}}': 'No result was received: {{status}}',
  '계산할 수 있는 접근 범위나 지식 기준이 바뀌었습니다.':
    'The access scope or knowledge used for the calculation has changed.',
  '공통 표현: {{words}}': 'Shared wording: {{words}}',
  '과거 N/A 항목을 이번 평가에 포함할지 확인해 주세요.':
    'Confirm whether to include previously N/A items in this evaluation.',
  '과거 오답을 구분할 수 있도록 기대 내용이나 결과 기준을 추가하세요.':
    'Add expected content or result criteria to distinguish the previous incorrect answers.',
  '과거 추출의 거절 범위를 확인해야 합니다. 원문은 계속 조회할 수 있습니다.':
    'The rejection scope of the previous extraction needs review. The original source remains available.',
  '관계에 필요한 개념을 함께 선택하세요: {{value0}}':
    'Also select the concepts required by the relationship: {{value0}}',
  '관찰 등록 모드를 켠 뒤 문서 등록을 재시도하세요.':
    'Enable observation registration mode, then retry document registration.',
  '구독 요청을 확인해 주세요.': 'Check the subscription request.',
  '구독을 다시 요청해 주세요.': 'Request the subscription again.',
  '그 버전의 지식이 없습니다.': 'That knowledge version is unavailable.',
  '그 사이 지식이 바뀌었습니다. 버전 목록을 다시 확인하세요.':
    'The knowledge has changed in the meantime. Check the version list again.',
  '그 제안의 근거를 찾을 수 없습니다.': 'The evidence for that proposal could not be found.',
  '근거 기록을 찾을 수 없습니다.': 'The evidence record could not be found.',
  '근거 기록의 프로젝트 또는 지식 버전이 맞지 않습니다.':
    'The evidence record has a different project or knowledge version.',
  '근거를 확인할 지식의 프로젝트 또는 버전이 맞지 않습니다.':
    'The project or version of the knowledge being verified does not match.',
  '기대 답변이 거절인데 다른 답변 상태 기준이 있습니다. not_answerable로 고쳐 주세요.':
    'The expected answer is a refusal, but another answer status is specified. Change it to not_answerable.',
  '기대하는 답변 내용이나 결과를 확인하는 필수 기준을 함께 등록하세요.':
    'Also register a required check for the expected answer content or result.',
  '기록된 도구 호출이 아닙니다.': 'This tool call is not recorded.',
  '기록된 묶음 응답이 아닙니다.': 'This is not a recorded batch response.',
  '기본 언어 말고는 만들 언어가 없어 번역할 것이 없습니다.':
    'There is nothing to translate because no language other than the base language is requested.',
  '기억할 검토 단위와 제외 이유가 필요합니다. 이전 제안은 새로 분석한 뒤 설정하세요.':
    'A review unit and an exclusion reason are required. Analyze older proposals again before setting these.',
  '기존 검증을 확인하거나 기준을 다시 검토한 뒤 새 검증을 시작하세요.':
    'Check the existing validation or review the criteria again before starting a new validation.',
  '기존 변경의 적용·철회는 해당 검토 화면에서 처리하세요.':
    'Apply or withdraw existing changes from their review screen.',
  '기존 실행 SQL을 정답 기준으로 사용할지 사람이 확인해야 합니다.':
    'A person must confirm whether the previous execution SQL can be used as the answer reference.',
  '기존 정의가 바뀌었습니다. 새 제안에서 다시 검토하세요.':
    'The existing definition changed. Review it again in a new proposal.',
  '기준 SQL 결과가 잘렸습니다. 전체 결과를 비교하지 못했습니다.':
    'The reference SQL result was truncated. The full results could not be compared.',
  '기준 SQL에는 프로젝트의 데이터베이스와 테이블을 명시하세요.':
    "Specify the project's database and tables in the reference SQL.",
  '기준 SQL을 포함해 관련 테이블은 40개까지 지정할 수 있습니다.':
    'You can specify up to 40 related tables, including those in the reference SQL.',
  '기준 SQL의 소스를 하나로 식별할 수 없습니다.':
    'A single source for the reference SQL could not be identified.',
  '기준 SQL이 기대는 전제가 확인되지 않았습니다: {{value0}}':
    'What the reference SQL relies on could not be confirmed: {{value0}}',
  '기준 결과가 너무 큽니다. 집계된 기준 SQL로 나누어 주세요.':
    'The reference result is too large. Split it into aggregated reference queries.',
  '기준 질문을 찾을 수 없습니다.': 'The reference question could not be found.',
  '기준 질문의 설정이 너무 큽니다. 여러 사례로 나누어 주세요.':
    'The reference question configuration is too large. Split it into multiple cases.',
  '기준 질문이 너무 큽니다. 여러 사례로 나누어 주세요.':
    'The reference question is too large. Split it into several cases.',
  '기준 질문이 수정되었습니다. 현재 기준을 확인한 뒤 평가하세요.':
    'The reference question was edited. Check the current criteria before evaluating.',
  '기준은 12개까지입니다. 거절 상태 기준을 넣을 자리를 비워 주세요.':
    'Up to 12 checks are allowed. Leave room for the refusal status check.',
  '기준일은 1970년부터 2100년 사이로 지정하세요.': 'Set the reference date between 1970 and 2100.',
  '남은 스캔 예산이 없습니다. 새 평가를 시작하세요.':
    'No scan budget remains. Start a new evaluation.',
  '다른 AWS 계정 연결에는 IAM 역할 ARN이 필요합니다.':
    'An IAM role ARN is required to connect to another AWS account.',
  '다른 사람의 제안은 편집 권한이 있어야 취소할 수 있습니다.':
    "Editor permission is required to cancel another person's proposal.",
  '다른 사용자의 질문은 중지할 수 없습니다.': "You cannot stop another user's question.",
  '다른 소스의 제외 규칙은 한 소스의 SQL로 적용하지 않습니다.':
    'Exclusion rules from another source are not applied through SQL for a single source.',
  '다른 요청이 이 문서를 방금 분석하기 시작했습니다.':
    'Another request has just started analyzing this document.',
  '다른 요청이 이 변경을 이미 처리했습니다.': 'Another request has already processed this change.',
  '다른 요청이 이 변경을 처리하고 있거나 이미 처리했습니다.':
    'Another request is processing this change or has already processed it.',
  '다른 자료 검토가 먼저 확정되었습니다.': 'Another source review was finalized first.',
  '다시 가져올 실패한 파일이 없습니다.': 'There are no failed files to import again.',
  '답변 결과가 잘려 전체 SQL 결과를 비교하지 못했습니다.':
    'The answer result was truncated. The full SQL results could not be compared.',
  '답변 결과가 잘려 전체 내용을 판정하지 못했습니다.':
    'The answer was truncated, so its full contents could not be evaluated.',
  '답변 결과가 잘려 전체 내용의 포함 여부를 확인하지 못했습니다.':
    'The answer was truncated, so we could not verify whether it contains all required content.',
  '답변 결과가 잘려 전체 행 수나 수치를 확인하지 못했습니다.':
    'The answer result was truncated. The total row count or numeric values could not be verified.',
  '답변 구간의 근거를 확인하지 못했습니다.':
    'The evidence for an answer section could not be verified.',
  '답변 저장을 확인하지 못했습니다. 잠시 후 다시 연결해 주세요.':
    'Could not confirm that the answer was saved. Reconnect in a moment.',
  '답변에 사용한 자료 묶음이 삭제되거나 철회되었습니다.':
    'A collection used in the answer has been deleted or withdrawn.',
  '답변에 사용한 자료가 삭제되거나 철회되었습니다. 다시 질문해 주세요.':
    'A source used in the answer was deleted or withdrawn. Ask again.',
  '답변에 사용한 자료의 버전이나 판단이 바뀌었습니다. 다시 질문해 주세요.':
    'The version or assessment of material used in the answer changed. Please ask again.',
  '답변에 사용한 자료의 읽기 권한이 바뀌었습니다.':
    'Read permissions for material used in the answer have changed.',
  '답변을 준비하는 동안 접근 범위가 바뀌었습니다. 다시 연결해 주세요.':
    'Your access scope changed while the answer was being prepared. Reconnect.',
  '답변이 판정 모델의 확인 범위를 넘었습니다. 기준을 나누어 주세요.':
    'The answer exceeds what the judging model can review. Split the criteria into smaller parts.',
  '답을 만드는 중인 대화는 삭제할 수 없습니다. 끝나거나 중지한 뒤 삭제하세요.':
    'A conversation cannot be deleted while an answer is being generated. Wait for it to finish or stop it first.',
  '답이 나온 질문만 비교할 수 있습니다.': 'Only questions with answers can be compared.',
  '답이 달라지거나 회귀한 사례가 있습니다. 평가에서 의도한 변경인지 검토하세요.':
    'Some answers changed or regressed. Review whether those changes were intended in the evaluation.',
  '대화가 방금 바뀌었습니다. 다시 삭제하세요.':
    'The conversation just changed. Try deleting it again.',
  '대화를 시작한 사람이나 프로젝트 소유자만 대화를 삭제할 수 있습니다.':
    'Only the person who started the conversation or the project owner can delete it.',
  '이 요청의 대화 생성이 완료되지 않았습니다. 잠시 후 다시 시도하세요.':
    'Creating the conversation for this request has not finished. Please try again shortly.',
  '이 소스의 분석이나 후보 준비가 이미 진행 중입니다.':
    'An analysis or candidate preparation for this source is already in progress.',
  '대화를 찾을 수 없습니다.': 'The conversation could not be found.',
  '데이터 범위는 뷰어에게만 정합니다. 편집자와 소유자는 모든 데이터를 봅니다.':
    'Data scope applies only to viewers. Editors and owners can see all data.',
  '데이터 연결을 저장한 뒤 적용할 설명을 선택해 주세요.':
    'Save the data connection before choosing descriptions to apply.',
  '데이터 일부만 볼 수 있는 멤버는 문서를 볼 수 없습니다.':
    'Members with access to only part of the data cannot view documents.',
  '데이터 일부만 볼 수 있는 멤버는 원본 정보를 볼 수 없습니다.':
    'Members with access to only part of the data cannot view the original source information.',
  '데이터 접근 범위가 바뀌어 답변을 중단했습니다.':
    'The answer was stopped because your data access scope changed.',
  '데이터 접근 범위가 바뀌었습니다.': 'The data access scope changed.',
  '독립 근거가 변경되었습니다.': 'The independent evidence has changed.',
  '독립 근거가 삭제되었습니다.': 'The independent evidence was deleted.',
  '독립 근거의 버전이 바뀌었습니다.': 'The independent evidence version changed.',
  '독립 문서의 정의를 프로젝트 용어 범위에 적용한다고 확인했습니다.':
    'Confirmed that the definition from an independent document applies within the project terminology scope.',
  '독립된 원천의 변경 정의가 필요합니다.':
    'A change definition from an independent source is required.',
  '동시에 실행할 수 있는 질문은 사용자당 {{value0}}개입니다. 진행 중인 질문과 분할 작업이 끝난 뒤 다시 요청하세요.':
    'Each user can run up to {{value0}} questions at once. Try again after the current questions and their subtasks finish.',
  '동점 비교에 필요한 전체 기준 결과를 확인하지 못했습니다.':
    'The full reference result needed to compare ties could not be verified.',
  '되묻기가 발생했습니다. 필요한 선택인지 독립 업무 근거로 확인해야 합니다.':
    'A clarification was requested. Use independent business evidence to check whether the selection was necessary.',
  '되묻기의 답변은 2,000자 이내로 입력하세요.':
    'Keep clarification replies within 2,000 characters.',
  '되묻기의 데이터 접근 범위가 바뀌었습니다.':
    'The data access scope for the clarification has changed.',
  '되묻는 중인 질문이 아닙니다.': 'This question is not awaiting clarification.',
  '두 평가를 돌린 빌드가 다릅니다({{value0}} / {{value1}}). 같은 빌드로 다시 평가하거나, 다른 빌드끼리 비교함을 밝히세요(--other-builds).':
    'The evaluations use different builds ({{value0}} / {{value1}}). Evaluate them with the same build, or explicitly allow different builds (--other-builds).',
  '두 평가를 물은 날이 다릅니다({{value0}} / {{value1}}). 같은 날로 다시 평가하거나(--today), 다른 날끼리 비교함을 밝히세요(--other-days).':
    'The evaluations use different reference dates ({{value0}} / {{value1}}). Evaluate them with the same date (--today), or explicitly allow different dates (--other-days).',
  '두 평가의 프로젝트가 다릅니다.': 'The two evaluations belong to different projects.',
  '등록 도우미가 작업을 마치지 못했습니다. 저장된 초안을 확인하고 이어서 요청하세요.':
    'The registration assistant could not finish. Review the saved drafts and ask it to continue.',
  '등록 작업이 중단되었습니다. 저장된 초안부터 계속할 수 있습니다.':
    'Registration was interrupted. You can continue from the saved drafts.',
  '등록할 기준 초안을 선택하세요.': 'Select the reference drafts to register.',
  '로그인이 필요합니다.': 'Please sign in.',
  '메시지가 너무 큽니다.': 'The message is too large.',
  '멤버를 찾을 수 없습니다.': 'The member could not be found.',
  '모델 비교는 한 번에 세 쌍까지 실행하세요.':
    'Run model comparisons for at most three pairs at a time.',
  '모델 응답이 허용 크기를 넘었습니다.': 'The model response exceeded the allowed size.',
  '모델이 응답을 반환하지 않았습니다.': 'The model did not return a response.',
  '묶음 문서는 자료 묶음에서 새 버전을 가져와 주세요.':
    'For a document in a collection, import a new version from that collection.',
  '묶음 문서는 자료 묶음의 가져오기 검토에서 제외해 주세요.':
    "Exclude collection documents from the collection's import review.",
  "문서 '{{name}}'을(를) 분석하는 중입니다. 끝난 뒤에 지워 주세요.":
    "Document '{{name}}' is being analyzed. Wait for the analysis to finish before deleting.",
  '문서 검색 기준이 바뀌었거나 검색 조건이 유효하지 않습니다.':
    'The document search basis changed, or the search conditions are invalid.',
  '문서 분석에 고정한 지식 v{{value0}}을 읽을 수 없습니다.':
    'The knowledge version pinned for document analysis, v{{value0}}, cannot be read.',
  '문서 분석에 사용할 활성 지식 v{{value0}}을 읽을 수 없습니다.':
    'The active knowledge version for document analysis, v{{value0}}, cannot be read.',
  '문서 분석의 입력 지식 버전이 없습니다.':
    'The input knowledge version for document analysis is unavailable.',
  '문서 분석의 입력 지식 버전이 없습니다. 새 분석으로 다시 시작하세요.':
    'The input knowledge version for the document analysis is missing. Start a new analysis.',
  '문서 분석의 입력 지식 범위나 버전이 일치하지 않습니다.':
    'The knowledge scope or version used for document analysis does not match.',
  '문서 전체 요약을 확인하지 못했습니다.': 'Could not verify the full document summary.',
  '문서가 다른 요청에서 변경되었습니다. 다시 확인한 뒤 삭제하세요.':
    'Another request changed the document. Check it again before deleting it.',
  '문서를 찾을 수 없습니다.': 'The document could not be found.',
  '문항 revision이 다릅니다.': 'The question revision does not match.',
  '미리 보기의 견적을 확인해야 시작합니다.': 'Review the estimate in the preview before starting.',
  '미리보기에 없는 JSON 테이블입니다.': 'This JSON table is not in the preview.',
  '반영할 변경의 기준 버전과 확인한 영향이 필요합니다.':
    'The base version and reviewed impact are required to apply the changes.',
  '발행 이력이 바뀌었습니다.': 'The publication history has changed.',
  '버전 {{value0}}에서 시작한 변경인데 지식은 지금 버전 {{value1}}입니다. 새 지식에서 다시 확인하세요.':
    'The change started from version {{value0}}, but the current knowledge is version {{value1}}. Review it against the new knowledge.',
  '변경을 구독할 권한이 없습니다.': 'You do not have permission to subscribe to these changes.',
  '변경을 찾을 수 없습니다.': 'The change could not be found.',
  '변경의 근거 경로가 맞지 않습니다.': 'The evidence path for the change is incorrect.',
  '변경의 근거 기록이 맞지 않습니다.': 'The evidence record for the change does not match.',
  '보관된 원문이 이 분석 버전과 맞지 않습니다.':
    'The stored source text does not match this analysis version.',
  '볼 수 없는 규칙이 있는 테이블은 직접 쓴 SQL로 읽지 않습니다.':
    'Tables with rules you cannot view cannot be read using manually written SQL.',
  '볼 수 없는 규칙이 있는 테이블은 직접 쓴 SQL로 읽지 않습니다. 질문으로 물어 주세요.':
    'Tables with rules you cannot view cannot be queried with directly written SQL. Ask a question instead.',
  '볼 수 없는 컬럼이 있는 테이블은 *로 읽지 않습니다.':
    'Tables containing inaccessible columns cannot be read with *.',
  '부분 편집은 기존 변경 검토에서 함께 반영하세요.':
    'Apply partial edits together in the existing change review.',
  '분석 ID가 다른 연결이나 캡처에 사용됐습니다.':
    'This analysis ID was used for another connection or capture.',
  '분석 기록을 찾을 수 없습니다.': 'The analysis record could not be found.',
  '분석 버전 {{value0}}이(가) 없습니다.': 'Analysis version {{value0}} does not exist.',
  '분석 버전을 찾을 수 없습니다.': 'The analysis version could not be found.',
  '분석 시작 작업을 완료하지 못했습니다. 다시 시도해 주세요.':
    'The analysis start task could not be completed. Try again.',
  '분석 중인 문서는 지울 수 없습니다.': 'A document cannot be deleted while it is being analyzed.',
  '분석 중인 문서입니다.': 'This document is being analyzed.',
  '분석을 시작하지 못했습니다. 다시 시도해 주세요.':
    'The analysis could not be started. Try again.',
  '분석이 완료된 문서만 다시 등록할 수 있습니다.':
    'Only documents with completed analysis can be registered again.',
  '분석할 수 없는 형식입니다: {{value0}}. 지원 형식: {{value1}}':
    'This format cannot be analyzed: {{value0}}. Supported formats: {{value1}}',
  '비공개 검증 문항은 모델 진단 입력으로 사용할 수 없습니다.':
    'Private validation questions cannot be used as input to model diagnosis.',
  '사용자가 답한 되묻기만 이어갈 수 있습니다.':
    'Only a clarification answered by the user can be continued.',
  '새 지식 검토함에서 정의와 전제를 함께 검토하세요.':
    'Review the definition and its assumptions together in the new knowledge review inbox.',
  '샘플 SQL은 선택한 테이블 하나를 조회해야 합니다.':
    'The sample SQL must query only the selected table.',
  '샘플 결과가 너무 큽니다. 조회할 컬럼이나 행 수를 줄여 주세요.':
    'The sample result is too large. Reduce the number of columns or rows.',
  '생성용으로 고정한 문항만 제안에 사용할 수 있습니다.':
    'Only questions pinned for generation can be used in a proposal.',
  '서로 다른 값을 쓰는 변경을 정리한 뒤 평가하세요.':
    'Resolve changes that assign different values before evaluating them.',
  '서버가 선택 범위와 실제 실행 참조의 불일치를 기록했습니다.':
    'The server recorded a mismatch between the selected scope and the references used in execution.',
  '선택지 또는 직접 입력 중 하나로 답해 주세요.':
    'Choose an option or enter your own answer, but not both.',
  '선택지가 바뀌었습니다. 내용을 다시 확인해 주세요.':
    'The choices changed. Please review them again.',
  '선택지를 고르거나 직접 입력하세요.': 'Select an option or enter your own answer.',
  '선택한 과거 자료 버전을 사용할 수 없습니다.':
    'The selected historical source version is unavailable.',
  '선택한 과거 자료의 내용이나 판단이 바뀌었습니다.':
    'The content or assessment of the selected historical material changed.',
  '선택한 기준 질문의 revision만 지정하세요.':
    'Specify revisions only for the selected reference questions.',
  '선택한 기준 질문이 없거나 보관되었습니다.':
    'The selected reference question is missing or archived.',
  '선택한 기준은 원래 질문에 이어서 적용해야 합니다.':
    'The selected criteria must be applied as a continuation of the original question.',
  '선택한 모델의 비용 상한을 계산할 수 없습니다.':
    'The cost limit for the selected model could not be calculated.',
  '선택한 정의가 같은 대상에 서로 다른 값을 씁니다.':
    'The selected definitions assign different values to the same target.',
  '선택한 정의를 지금 검토할 수 없습니다.': 'The selected definition cannot be reviewed right now.',
  '선택한 질문을 찾을 수 없습니다.': 'The selected question could not be found.',
  '선택한 질문의 결과를 현재 권한으로 볼 수 없습니다.':
    "Your current permissions do not allow viewing the selected question's result.",
  '선택한 타입으로 값이 보존되지 않습니다. 컬럼 타입을 확인해 주세요.':
    'The selected type does not preserve the values. Check the column type.',
  '선택한 테이블이 이 소스의 카탈로그에 없습니다.':
    "The selected table is not in this source's catalog.",
  '선택한 프로젝트에서만 사용할 수 있습니다.':
    'This operation is only available within the selected project.',
  '설명 자료 작업을 완료하지 못했습니다. 다시 시도해 주세요.':
    'The documentation task could not be completed. Try again.',
  '설명 자료 준비 작업이 설정되지 않았습니다.':
    'The task for preparing explanatory material is not configured.',
  '설명 자료를 먼저 확정해 주세요.': 'Confirm the explanatory material first.',
  '설명 자료를 준비하지 못했습니다.': 'The documentation could not be prepared.',
  '소스를 찾을 수 없습니다.': 'The source could not be found.',
  '수정할 초안 ID가 이 대화에 없습니다.': 'The draft ID to edit is not in this conversation.',
  '수치 검사는 한 행의 결과에 적용합니다. 표는 SQL 결과 비교를 사용하세요.':
    'Numeric checks apply to a single-row result. Use SQL result comparison for tables.',
  '시간대나 시간 정밀도를 잃지 않도록 이 컬럼은 문자열로 유지하세요.':
    'Keep this column as a string to preserve its time zone and time precision.',
  '신뢰 역할은 역할=프로젝트로 적습니다: {{value0}}':
    'Specify trusted roles as role=project: {{value0}}',
  '실시간 연결을 사용할 수 없습니다.': 'The realtime connection is unavailable.',
  '실제로 읽은 시트·행·페이지 위치를 지정하세요.':
    'Specify the sheet, row, or page locations that were actually read.',
  '실행 시간이 끝났습니다. 남은 사례부터 이어서 실행하세요.':
    'The execution time limit was reached. Resume from the remaining cases.',
  '실행 중이거나 비용을 확인하지 못한 진단입니다.':
    'This diagnostic is still running, or its cost could not be verified.',
  '실행이 끝나지 않아 기대 행동을 확인하지 못했습니다.':
    'The expected behavior could not be verified because the run did not finish.',
  '실행이 중단되었습니다. 완료한 사례는 보존했습니다.':
    'The execution was interrupted. Completed cases have been preserved.',
  '아직 공개된 분석 버전이 아닙니다.': 'This analysis version has not been published yet.',
  '아직 분석 결과가 없습니다.': 'No analysis results are available yet.',
  '볼 수 있는 행을 정한 규칙이 가리키던 대상을 지금 지식에서 찾을 수 없어 데이터를 읽지 않습니다. 프로젝트 소유자에게 데이터 범위를 다시 정해 달라고 해 주세요.':
    'A rule on which rows you may read points to something the current knowledge no longer holds, so no data was read. Ask the project owner to set your data scope again.',
  '아직 적용된 지식이 없습니다.': 'No knowledge has been applied yet.',
  '아직 적용된 지식이 없습니다. 소스 분석이 끝난 뒤 질문하세요.':
    'No knowledge has been applied yet. Ask after source analysis finishes.',
  '아직 테이블 정보를 가져오는 중입니다.': 'Table information is still being loaded.',
  '알 수 없는 필드입니다: {{value0}}': 'Unknown fields: {{value0}}',
  '암호를 해제한 PDF를 사용하세요.': 'Use a PDF with password protection removed.',
  '압축을 푼 파일이 너무 큽니다. 필요한 시트나 문단만 나누어 주세요.':
    'The decompressed file is too large. Split out only the sheets or passages you need.',
  '앞의 말에 아직 답하는 중입니다.': 'The previous message is still being answered.',
  '업로드를 찾을 수 없습니다.': 'The upload could not be found.',
  '업로드한 원본이 바뀌었습니다. 파일을 새로 추가하세요.':
    'The uploaded source changed. Add the file again.',
  '업로드한 파일이 없습니다. 파일을 먼저 올려 주세요.':
    'No file has been uploaded. Upload the file first.',
  '없는 선택지입니다.': 'That option does not exist.',
  '없는 판단입니다.': 'That judgment does not exist.',
  '에셋 버전이 바뀌었습니다.': 'The asset version has changed.',
  '에이전트 자체 확인 질문은 묶어서 답할 수 없습니다.':
    "The agent's own clarification questions cannot be answered as a batch.",
  '에이전트 챗봇은 아직 기본 경로로 켜지지 않았습니다.':
    'Agent chat has not been enabled as the default path yet.',
  '에이전트가 이전 질문을 처리 중입니다. 완료한 뒤 다시 질문하세요.':
    'The agent is processing the previous question. Ask again after it finishes.',
  '연결 설명 자료 기능이 아직 활성화되지 않았습니다.':
    'Connection documentation is not enabled yet.',
  '연결 설명 자료에서 사용 중인 문서입니다.':
    'This document is in use as explanatory material for a connection.',
  '연결을 다시 열어 주세요.': 'Reopen the connection.',
  '연결을 찾지 못했습니다.': 'The connection could not be found.',
  '예시로 남길 수 없는 SQL입니다: {{value0}}': 'This SQL cannot be saved as an example: {{value0}}',
  '예시를 찾을 수 없습니다.': 'The example could not be found.',
  '오답으로 기록된 실행 SQL입니다. 올바른 비교 SQL이 필요합니다.':
    'This SQL was recorded as producing an incorrect answer. Correct comparison SQL is required.',
  '올라오지 않은 파일이 있습니다: {{files}} 외 {{count}}개. 폴더를 다시 올려 주세요.':
    'Some files were not uploaded: {{files}} and {{count}} more. Upload the folder again.',
  '올라오지 않은 파일이 있습니다: {{value0}}. 폴더를 다시 올려 주세요.':
    'Some files were not uploaded: {{value0}}. Upload the folder again.',
  '완료한 파일은 새 파일로 추가하세요.': 'Add a completed file as a new file.',
  '외부 정의를 포함한 문서는 읽을 수 없습니다.':
    'Documents containing external definitions cannot be read.',
  '원문 근거를 확인할 수 없습니다.': 'The original source evidence could not be verified.',
  '원문 일부가 잘려 전체 내용을 확인해야 합니다.':
    'Part of the source was truncated. Review the full contents.',
  '원문 질문을 그대로 옮겨 주세요. 질문의 뜻을 바꾸어 만들지 않습니다.':
    'Copy the original question exactly. Do not change its meaning.',
  '원문이 바뀌었습니다. 다시 검토하세요.': 'The source text changed. Review it again.',
  '원본 경로는 상위 폴더를 벗어나지 않는 상대 경로여야 합니다.':
    'The original path must be relative and must not leave its parent folder.',
  '원본 내용의 동일성을 확인할 수 없습니다.':
    'The identity of the original content could not be verified.',
  '원천에서 확인되지 않는 지표가 있어 적용하지 않았습니다. {{value0}}':
    'The changes were not applied because some metrics could not be verified against the source. {{value0}}',
  '원천이 지금 확인에 답하지 못해 적용하지 않았습니다. 잠시 뒤 다시 적용해 주세요.':
    'Not applied: the source could not answer the check just now. Apply it again in a moment.',
  '웹 자료 처리를 시작하지 못했습니다. 다시 시도해 주세요.':
    'Web material processing could not be started. Please try again.',
  '웹 자료를 찾지 못했습니다.': 'The web source could not be found.',
  '웹 자료의 상태가 바뀌었습니다. 새로 확인해 주세요.':
    'The web source status changed. Check it again.',
  '유한한 수치가 아닙니다.': 'This is not a finite number.',
  '이 JSON 업로드는 다른 소스에서 사용 중입니다. 새로 업로드하세요.':
    'This JSON upload is being used by another source. Upload it again.',
  '이 대화에서 답할 수 있는 되묻기가 아닙니다.':
    'This clarification cannot be answered in this conversation.',
  '이 대화에서 읽은 파일을 지정하세요.': 'Specify a file that was read in this conversation.',
  '이 대화에서 읽을 수 있는 파일이 아닙니다.': 'This file cannot be read in this conversation.',
  '이 대화의 확인 질문을 찾을 수 없습니다.':
    'The clarification question for this conversation could not be found.',
  '이 변경은 이전에 적용된 뒤 롤백되었습니다. 다시 적용하려면 새 변경을 검토하세요.':
    'This change was applied and then rolled back. Review a new change to apply it again.',
  '이 변경의 평가 결과가 바뀌었습니다. 다시 확인하세요.':
    'The evaluation results for this change have changed. Check again.',
  '이 분석에 해당 테이블의 프로파일이 없습니다.': 'This analysis has no profile for that table.',
  '이 상태의 제안은 기준을 바꿀 수 없습니다.':
    'The criteria cannot be changed for a proposal in this state.',
  '이 소스에 이미 등록한 파일입니다.': 'This file is already registered with this source.',
  '이 소스에 파일이 없습니다.': 'This source has no files.',
  '이 소스의 분석이 이미 진행 중입니다.': 'Analysis of this source is already in progress.',
  '이 소스의 파일을 가져오는 중입니다. 끝난 뒤 다시 시도해 주세요.':
    'Files are being imported for this source. Try again after the import finishes.',
  '이 실행 ID는 다른 질문에 사용되었습니다.': 'This run ID was used for a different question.',
  '이 실행 환경은 에이전트 경로로 평가할 수 없습니다.':
    'This runtime cannot be evaluated through the agent path.',
  '이 실행에는 되묻기를 판정할 모델이 연결되지 않았습니다.':
    'No model is connected to evaluate clarifications for this execution.',
  '이 실행에는 설명을 판정할 모델이 연결되지 않았습니다.':
    'No model is connected to this run to judge explanations.',
  '이 실행의 모델 비용 또는 스캔 예산에 도달했습니다. 완료한 사례만 판정했습니다.':
    'This run reached its model cost or scan budget. Only completed cases were assessed.',
  '이 원문 조각은 조회 크기 상한을 넘었습니다.': 'This source segment exceeds the read size limit.',
  '이 입력의 보수적 호출 상한이 지정한 예산을 넘습니다.':
    'The conservative upper bound on calls for this input exceeds the specified budget.',
  '이 작업을 할 권한이 없습니다.': 'You do not have permission to perform this action.',
  '이 정의를 거절한 판단이 있습니다. 기존 검토에서 먼저 확인하세요.':
    'A decision rejects this definition. Check the existing review first.',
  '이 정의를 프로젝트 용어로 사용할 범위를 먼저 확인하세요.':
    'First confirm the scope in which this definition will be used as a project term.',
  '이 조각에는 페이지 이미지가 없습니다.': 'This segment has no page image.',
  '이 질문에는 선택할 조회 항목이 없습니다.': 'This question has no query items to select.',
  '이 질문은 조회 범위 선택을 기다리고 있지 않습니다.':
    'This question is not waiting for a query scope selection.',
  '이 질문의 조회 범위를 이어 실행할 수 없습니다.':
    'The selected query scope for this question cannot be resumed.',
  '이 턴은 중지되었거나 다른 실행이 처리하고 있습니다.':
    'This turn was stopped or is being handled by another execution.',
  '이 프로젝트의 다른 소스가 이미 읽는 데이터베이스입니다: {{value0}}':
    'Another source in this project already reads these databases: {{value0}}',
  '이 확인 질문에는 조회 항목 선택이 없습니다.': 'This clarification has no query items to select.',
  '이력 지문이 맞지 않습니다.': 'The history fingerprint does not match.',
  '이력의 프로젝트가 맞지 않습니다.': "The history's project does not match.",
  '이미 등록한 기준은 기준 질문 목록에서 수정하세요.':
    'Edit registered criteria in the reference question list.',
  '이미 분석을 시작한 문서입니다.': 'Analysis has already started for this document.',
  '이미 지금 버전입니다.': 'This is already the current version.',
  '이미 처리된 변경입니다.': 'This change has already been processed.',
  '이미지에서 읽은 질문과 기준을 원문 페이지에서 확인해 주세요.':
    'Verify the questions and criteria read from the image against the original page.',
  '이어갈 선택지를 찾을 수 없습니다.': 'The option needed to continue could not be found.',
  '이전 미확정 비용까지 포함하면 지정한 상한을 넘습니다.':
    'Including the previous unconfirmed cost would exceed the specified limit.',
  '이전 분석의 원문 위치가 별도로 보관되지 않았습니다.':
    'The source location from the previous analysis was not stored separately.',
  '인증된 턴 실행 문맥이 필요합니다.': 'An authenticated turn execution context is required.',
  '일부 기준을 등록하지 못했습니다. 등록된 항목을 보존했고 나머지를 다시 선택할 수 있습니다.':
    'Some references could not be registered. Registered items were preserved; you can select the remaining ones again.',
  '읽을 수 있는 질문이나 표가 없습니다. 파일 내용을 확인하세요.':
    'No readable questions or tables were found. Check the file contents.',
  '자동화는 지식 검토 모드에서 설정할 수 있습니다.':
    'Automation can be configured in knowledge review mode.',
  '자료 대조를 완료하지 못했습니다. 자료 준비를 다시 시도해 주세요.':
    'The source comparison could not be completed. Try preparing the sources again.',
  "자료 묶음 '{{name}}'을(를) 처리하는 중입니다. 끝난 뒤에 지워 주세요.":
    "Collection '{{name}}' is being processed. Wait for processing to finish before deleting.",
  '자료 묶음 또는 가져오기 기록을 찾지 못했습니다.':
    'The document collection or import record could not be found.',
  '자료 묶음에 없는 파일입니다.': 'This file is not in the collection.',
  '자료 상태가 바뀌었습니다. 새로 확인해 주세요.':
    "The material's status has changed. Check it again.",
  '자료 작업 시간이 지났습니다. 다시 시도해 주세요.':
    'The source processing time limit was reached. Try again.',
  '자료 준비 시간이 지났습니다. 다시 준비해 주세요.':
    'The source preparation time limit was reached. Prepare the sources again.',
  '자료 처리 제한 시간을 넘었습니다.': 'The material processing time limit was exceeded.',
  '자료 처리 제한 시간을 넘었습니다. 완료된 문서는 유지됩니다. 다시 시도해 주세요.':
    'The source processing time limit was reached. Completed documents are preserved. Try again.',
  '자료 처리를 시작하지 못했습니다. 다시 시도해 주세요.':
    'Material processing could not be started. Please try again.',
  '자료가 바뀌어 연결 갱신을 다시 시작해야 합니다.':
    'The sources changed. Restart the connection update.',
  '자료가 바뀌었습니다. 새 지식을 불러오세요.': 'The material changed. Reload the knowledge.',
  '자료를 찾을 수 없습니다.': 'The material could not be found.',
  '작성된 기준 초안을 확인해 주세요.': 'Review the reference drafts.',
  '저장된 실행 근거만으로 원인을 확정할 수 없습니다.':
    'The stored execution evidence is not enough to determine the cause.',
  '저장된 조회 범위 선택을 확인할 수 없습니다.':
    'The saved query scope selection could not be verified.',
  '적용 범위가 다릅니다. 같은 정의로 합치지 않습니다.':
    'The scopes differ; these definitions are not merged.',
  '적용 중이거나 적용된 제안은 이 동작으로 바꿀 수 없습니다.':
    'This action cannot modify a proposal that is being applied or has already been applied.',
  '적용된 적 없는 후보 버전은 되돌릴 대상이 아닙니다.':
    'A candidate version that has never been applied cannot be a rollback target.',
  '적용할 설명을 한 가지 방식으로 선택해 주세요.':
    'Choose one way to select the descriptions to apply.',
  '접근 범위 또는 지식이 바뀌었습니다. 다시 질문해 주세요.':
    'The access scope or knowledge changed. Please ask again.',
  '접수 시 고정한 입력 지식이 없습니다. 문서 분석을 새로 시작하세요.':
    'The input knowledge fixed at submission is missing. Start the document analysis again.',
  '정의 또는 원문이 바뀌었습니다. 다시 검토하세요.':
    'The definition or original source changed. Review it again.',
  '정의가 달라지는 에셋 용어는 기존 지식 편집에서 적용 범위를 먼저 정하세요.':
    'For an asset term that changes an existing definition, first set its scope in the existing knowledge editor.',
  '제공하지 않은 문항이나 근거가 진단에 포함됐습니다.':
    'The diagnosis included questions or evidence that were not provided.',
  '제목과 질문을 입력하세요.': 'Enter a title and a question.',
  '제시된 조회 범위 중에서 선택해 주세요.': 'Choose from the offered query scopes.',
  '제시된 조회 항목 중에서 선택해 주세요.': 'Select one of the query items offered.',
  '제안 또는 전제 정의를 찾을 수 없습니다.':
    'The proposal or prerequisite definition could not be found.',
  '제안 상태나 revision이 변경되었습니다.': 'The proposal status or revision changed.',
  '제안을 검토함으로 보낸 뒤 정의와 근거를 확인해 주세요.':
    'Send the proposal to the review inbox, then check its definition and evidence.',
  '제안을 찾을 수 없습니다.': 'The proposal could not be found.',
  '제외 기억이 바뀌었습니다. 다시 확인하세요.':
    'The remembered exclusions changed. Check them again.',
  '조회 범위 선택은 용어 학습과 함께 처리할 수 없습니다.':
    'Query scope selection cannot be processed together with term learning.',
  '조회 범위 선택은 용어로 기억할 수 없습니다.':
    'A query scope selection cannot be saved as a term.',
  '조회 범위 선택지가 바뀌었습니다. 다시 확인해 주세요.':
    'The query scope choices changed. Review them again.',
  '조회 범위를 선택한 질문을 찾을 수 없습니다.':
    'The question for the selected query scope could not be found.',
  '조회(SELECT)만 실행합니다.': 'Only read queries (SELECT) are executed.',
  '준비한 JSON 데이터의 보존 기간이 지났습니다. 파일을 삭제하고 새로 업로드하세요.':
    'The prepared JSON data has expired. Delete the file and upload it again.',
  '중복된 도구 호출 ID입니다.': 'The tool call ID is duplicated.',
  '지식 또는 원문이 바뀌었습니다. 다시 읽으세요.':
    'The knowledge or original source changed. Read it again.',
  '지식 또는 자료를 찾을 수 없습니다.': 'The knowledge or material could not be found.',
  '지식 또는 조회 범위 선택지가 바뀌었습니다. 다시 질문해 주세요.':
    'The knowledge or query scope options have changed. Please ask again.',
  '지식 버전이 바뀌었습니다. 새 질문에서 다시 확인해 주세요.':
    'The knowledge version changed. Check again in a new question.',
  '지식 버전이 바뀌었습니다. 현재 지식에서 다시 평가하세요.':
    'The knowledge version changed. Evaluate again using the current knowledge.',
  '지식에 없는 이름입니다: {{value0}}': 'These names are not in the knowledge: {{value0}}',
  '이 제안은 지금 지식과 맞지 않습니다. 프로젝트 소유자나 편집자에게 알려 주세요.':
    'This proposal does not fit the knowledge as it is now. Tell the project owner or an editor.',
  '지식을 바로 적용하려면 편집 권한이 필요합니다. 제안으로 보내세요.':
    'Editing permission is required to apply knowledge directly. Submit it as a proposal instead.',
  '지식이 바뀌었습니다. 확인할 항목을 다시 불러와 주세요.':
    'The knowledge changed. Reload the items to review.',
  '지식이 적용된 뒤에 테이블과 컬럼을 골라 정합니다.':
    'Select the tables and columns after knowledge has been applied.',
  '지원하지 않는 검사입니다.': 'This check is not supported.',
  '지원하지 않는 답변 상태입니다.': 'This answer status is not supported.',
  '직접 확정하는 이유를 적어 주세요.': 'Enter a reason for confirming this manually.',
  '진단 근거의 범위가 맞지 않습니다.': 'The diagnosis evidence has an incorrect scope.',
  '진단 근거의 지문이 맞지 않습니다.': 'The diagnostic evidence fingerprint does not match.',
  '진단 문항이 중복됐습니다.': 'The diagnostic questions contain duplicates.',
  '진단 응답이 잘렸습니다. 일부를 완료로 처리하지 않았습니다.':
    'The diagnosis response was truncated. Partial output was not treated as complete.',
  '진단 중 평가가 변경되었습니다.': 'The evaluation changed during diagnosis.',
  '진행 중인 평가가 끝난 뒤 결과를 확인하세요.':
    'Check the results after the current evaluation finishes.',
  '질문 ID가 턴 기록과 다릅니다.': 'The question ID differs from the turn record.',
  '질문 접수 시간이 지나 자리가 반환되었습니다. 다시 요청하세요.':
    'The question admission expired and its slot was released. Submit it again.',
  '질문 접수 시간이 지났습니다. 다시 요청하세요.':
    'The question acceptance window expired. Submit it again.',
  '질문 조회 결과가 턴 기록과 다릅니다.': 'The retrieved question differs from the turn record.',
  '질문 중지가 아직 켜지지 않았습니다.': 'Stopping questions is not enabled yet.',
  '질문과 기대 결과, 기준 SQL의 형식을 확인해 주세요.':
    'Check the format of the question, expected result, and reference SQL.',
  '질문에 쓸 모델은 Claude만 둡니다(고객 데이터가 갑니다): {{value0}}':
    'Only Claude models can answer questions because customer data is sent to them: {{value0}}',
  '질문을 찾을 수 없습니다.': 'The question could not be found.',
  '질문자 소속은 프로젝트 공통 용어로 만들 수 없습니다.':
    "The asker's affiliation cannot be made a project-wide term.",
  '문서를 다시 분석한 뒤 이 정의를 후보로 쓸 수 있습니다.':
    'Analyze the document again before using this definition as a candidate.',
  '처리를 마치지 못한 문서가 있습니다. 문서를 확인해 주세요.':
    'Some documents were not fully processed. Check the documents.',
  '초안이 바뀌었거나 등록 중입니다. 다시 확인하세요.':
    'The draft changed or is being registered. Check it again.',
  '최솟값 또는 최댓값을 입력하세요.': 'Enter a minimum or maximum value.',
  '최솟값은 최댓값보다 클 수 없습니다.': 'The minimum cannot be greater than the maximum.',
  '추천을 비교하는 동안 후보가 바뀌었습니다.':
    'The candidate changed while recommendations were being compared.',
  '카탈로그를 지정한 테이블({{value0}})은 읽지 않습니다.':
    'Tables specifying a catalog are not read: {{value0}}.',
  '컬럼 이름 {{value0}}은 영문 소문자·숫자·밑줄만 쓸 수 있습니다.':
    'Column name {{value0}} may contain only lowercase letters, numbers, and underscores.',
  '컬럼 이름이 겹칩니다.': 'Column names are duplicated.',
  '고칠 수 없는 프롬프트가 있습니다.': 'Some prompts cannot be changed this way.',
  '다른 사람이 먼저 프롬프트를 적용했습니다. 새로 불러온 뒤 다시 적용하세요.':
    'Someone else applied prompts first. Reload, then apply again.',
  '이 화면에서 고칠 수 없는 프롬프트까지 바뀐 판본은 여기서 적용할 수 없습니다.':
    'This version also changes prompts this screen cannot change, so it cannot be applied here.',
  '저장된 프롬프트 세트를 찾을 수 없습니다.': 'The stored prompt set was not found.',
  '코드나 실행 설정이 바뀌었습니다. 새 평가를 시작하세요.':
    'The code or execution settings changed. Start a new evaluation.',
  '턴 상태가 바뀌었습니다. 다시 중지해 주세요.': 'The turn status changed. Try stopping it again.',
  '턴을 찾을 수 없습니다.': 'The turn could not be found.',
  '턴의 기록 한도에 도달했습니다.': "The turn's history limit was reached.",
  '턴이 중지되어 질문을 시작하지 않았습니다.':
    'The turn was stopped, so the question was not started.',
  '테이블 {{value0}}에 데이터베이스가 없습니다.': 'Table {{value0}} has no database specified.',
  '테이블 이름 {{value0}}은 영문 소문자·숫자·밑줄만 쓸 수 있습니다.':
    'Table name {{value0}} may contain only lowercase letters, numbers, and underscores.',
  '테이블 이름 {{value0}}이(가) 이미 있습니다.': 'A table named {{value0}} already exists.',
  '테이블 이름이 겹칩니다.': 'Table names are duplicated.',
  '테이블 정보를 먼저 가져와 주세요.': 'Fetch the table information first.',
  '테이블을 찾을 수 없습니다.': 'The table could not be found.',
  '통과하지 못한 평가 범위를 확인한 뒤 반영하세요.':
    'Review the evaluation checks that did not pass before applying.',
  '파일 가져오기 작업이 설정되지 않았습니다.': 'The file import task is not configured.',
  '파일 미리보기를 먼저 요청하세요.': 'Request a file preview first.',
  '파일 삭제를 완료하지 못했습니다. 삭제를 다시 시도하세요.':
    'The file could not be fully deleted. Try deleting it again.',
  '파일 소스 종류와 설정이 맞지 않습니다.': 'The file source type and configuration do not match.',
  '파일 소스의 테이블 명세가 저장 상한을 넘었습니다. 더 작은 묶음으로 가져오세요.':
    "The file source's table specification exceeds the storage limit. Import a smaller collection.",
  '파일 업로드 기능이 아직 활성화되지 않았습니다.': 'File uploads are not enabled yet.',
  '파일 업로드가 끝나지 않았습니다.': 'The file upload has not finished.',
  '파일 없는 출처 위치를 만들 수 없습니다.': 'A source location cannot be created without a file.',
  '파일 크기가 다릅니다.': 'The file size does not match.',
  '파일 크기를 확인하세요. 4 MiB 이하 파일을 사용합니다.':
    'Check the file size. Use a file no larger than 4 MiB.',
  '파일에서 가져온 질문에는 원문의 파일과 행·페이지 위치가 필요합니다.':
    'Questions imported from files require the original file and row or page location.',
  '파일을 가져오는 중에는 설정을 바꿀 수 없습니다.':
    'Settings cannot be changed while files are being imported.',
  '파일을 가져오는 중입니다. 완료 후 다시 시도하세요.':
    'The file is being imported. Try again after it finishes.',
  '파일을 찾을 수 없습니다.': 'The file could not be found.',
  '파일의 숨은 컬럼($path 등)은 읽지 않습니다.': 'Hidden file columns such as $path are not read.',
  '파일이 너무 큽니다. 최대 {{value0}}MB까지 올릴 수 있습니다.':
    'The file is too large. The maximum upload size is {{value0}} MB.',
  '파일이 모두 업로드되지 않았거나 크기가 다릅니다.':
    'Some files have not been uploaded, or their sizes do not match.',
  '파일이 아직 업로드되지 않았습니다.': 'The file has not been uploaded yet.',
  '파일이 업로드 크기 상한을 넘었습니다.': 'The file exceeds the upload size limit.',
  '판단의 전제가 바뀌었습니다. 다시 확인하세요.':
    'The basis for the decision changed. Check again.',
  '판정하지 못한 검사가 있습니다. 답변 오류와 채점 한계를 구분해야 합니다.':
    'Some checks could not be evaluated. Distinguish answer errors from scoring limitations.',
  '평가 revision이 바뀌었습니다.': 'The evaluation revision changed.',
  '평가 revision이 변경되었습니다.': 'The evaluation revision has changed.',
  '평가 결과가 너무 큽니다. 기준 질문을 나누어 주세요.':
    'The evaluation result is too large. Split the reference questions.',
  '평가 기준 원본의 동일성을 확인할 수 없습니다.':
    'Could not verify the identity of the original evaluation criteria.',
  '평가 기준으로 사용한 문서와 그 복사본은 독립 근거로 선택할 수 없습니다.':
    'Documents used as evaluation references and their copies cannot be selected as independent evidence.',
  '평가 기준을 충족하지 못했습니다.': 'The evaluation criteria were not met.',
  '평가 기준을 통과하지 못했습니다. 독립 업무 근거로 원인을 확인하세요.':
    'The evaluation criteria were not met. Use independent business evidence to investigate the cause.',
  '평가 모델이 유효한 점수를 반환하지 않았습니다.':
    'The evaluation model did not return a valid score.',
  '평가 모델이 판정 결과를 반환하지 않았습니다.': 'The evaluation model did not return a verdict.',
  '평가 실행을 찾을 수 없습니다.': 'The evaluation execution could not be found.',
  '평가 전용 실행기가 아직 연결되지 않았습니다.':
    'The dedicated evaluation runner is not connected yet.',
  '평가 정답과 독립된 문서의 기존 정의를 후보로 선택했습니다.':
    'An existing definition from a document independent of the evaluation answers was selected as a candidate.',
  '평가가 끝난 뒤 진단할 수 있습니다.': 'Diagnosis is available after the evaluation finishes.',
  '평가에 선택한 모델이 더 이상 허용되지 않습니다.':
    'The model selected for the evaluation is no longer allowed.',
  '평가의 자료·지식·권한 기준이 바뀌었습니다. 새 평가를 시작하세요.':
    'The evaluation sources, knowledge, or permissions changed. Start a new evaluation.',
  '평가하려는 변경이 검토한 내용과 다릅니다.':
    'The changes to evaluate differ from those you reviewed.',
  '평가할 후보를 현재 프로젝트에서 찾을 수 없습니다.':
    'The candidate to evaluate could not be found in the current project.',
  '표현이 겹치는 후보입니다. 동일성은 확인되지 않았습니다.':
    'The wording overlaps, but equivalence has not been established.',
  '프로젝트 권한이 바뀌었습니다. 다시 시도해 주세요.': 'Project permissions changed. Try again.',
  '프로젝트 기준이 바뀌었습니다. 다시 확인하세요.':
    'The project criteria changed. Review them again.',
  '프로젝트 멤버에게만 자료 읽기를 허용할 수 있습니다.':
    'Read access to material can only be granted to project members.',
  '프로젝트 삭제를 시작하지 못했습니다. 잠시 뒤 다시 시도해 주세요.':
    'Project deletion could not be started. Try again shortly.',
  '프로젝트 이름이 맞지 않습니다.': 'The project name does not match.',
  '프로젝트를 찾을 수 없습니다.': 'The project could not be found.',
  '프로젝트별로 한 번만 구독해 주세요.': 'Subscribe only once per project.',
  '프로젝트에서 허용한 모델을 선택하세요.': 'Select a model allowed by the project.',
  '필수 검사 하나 이상을 선택하세요.': 'Select at least one required check.',
  '한 기준 질문이 너무 큽니다. 나누어 주세요.':
    'A reference question is too large. Split it into smaller parts.',
  '한 대화에는 파일을 5개까지 추가할 수 있습니다.': 'You can add up to 5 files per conversation.',
  '한 대화의 파일 합계는 8 MiB까지입니다. 나누어 추가해 주세요.':
    'Files in one conversation can total up to 8 MiB. Split them up before adding them.',
  '한 등록 대화에는 초안을 200개까지 준비할 수 있습니다.':
    'Up to 200 drafts can be prepared in one registration conversation.',
  '한 번에 {{value0}}개 이하의 초안을 작성하세요.':
    'Create no more than {{value0}} drafts at once.',
  '한 번에 검토할 독립 묶음은 100개까지 선택하세요.':
    'Select up to 100 independent groups to review at a time.',
  '한 번에 작성한 초안이 너무 길어 멈췄습니다. 저장된 초안을 확인하고 이어서 요청하면 더 적게 나눠 작성합니다.':
    'The drafts were too long to create at once. Review the saved drafts and ask to continue in smaller batches.',
  '한 번에 테이블 {{value0}}개까지 가져올 수 있습니다.':
    'Up to {{value0}} tables can be imported at once.',
  '한 번에 파일 {{value0}}개까지 가져올 수 있습니다.':
    'Up to {{value0}} files can be imported at once.',
  '한 번에 평가할 변경은 100개까지 선택하세요.': 'Select up to 100 changes to evaluate at a time.',
  '한 번에 확인할 수 있는 지표는 {{value0}}개입니다({{value1}}개). 나눠서 적용해 주세요.':
    'Up to {{value0}} metrics can be verified at once ({{value1}} selected). Apply them in smaller groups.',
  '허용된 Claude 모델만 사용할 수 있습니다.': 'Only approved Claude models can be used.',
  '현재 계정 연결에는 IAM 역할 ARN을 지정하지 않습니다.':
    'Do not specify an IAM role ARN when connecting to the current account.',
  '현재 계정의 S3 Tables 카탈로그에는 실행 계정 ID가 필요합니다.':
    "The current account's S3 Tables catalog requires the execution account ID.",
  '현재 권한으로 답할 수 있는 되묻기가 아닙니다.':
    'Your current permissions do not allow answering this clarification.',
  '현재 권한으로 선택한 조회 범위를 사용할 수 없습니다.':
    'Your current permissions do not allow the selected query scope.',
  '현재 권한으로 확인 질문에 답할 수 없습니다.':
    'Your current permissions do not allow you to answer the clarification.',
  '현재 사용할 수 없는 자료 묶음입니다.': 'This document collection is currently unavailable.',
  '현재 사용할 수 있는 원문 분석이 필요합니다.':
    'An available analysis of the source text is required.',
  '현재 원천에서 확인한 후보를 다시 선택하세요.':
    'Select the candidate verified against the current source again.',
  '확인 질문의 상태가 바뀌었습니다. 다시 확인해 주세요.':
    "The clarification question's state changed. Check again.",
  '확인한 뒤 지식 버전이 바뀌었습니다.': 'The knowledge version changed after it was checked.',
  '확인한 영향이 지금 변경이나 지식과 맞지 않습니다. 영향을 다시 확인하세요.':
    'The reviewed impact does not match the current changes or knowledge. Check the impact again.',
  '확인한 평가가 이 변경과 맞지 않습니다.': 'The reviewed evaluation does not match this change.',
  '확인할 결과 컬럼을 지정하세요.': 'Specify the result column to check.',
  '활성 지식의 프로젝트가 맞지 않습니다.': 'The active knowledge belongs to a different project.',
  '후보 v{{value0}}은(는) {{value1}} 만들어졌고, 그 뒤 지금 지식 v{{value2}}이 적용되었습니다. 그 사이의 변경이 후보에 없어 적용하지 않습니다. 분석을 다시 실행해 지금 지식 위에 새 후보를 만들거나 이 후보를 버리세요.':
    'Candidate v{{value0}} was created {{value1}}, before the current knowledge v{{value2}} was applied. It lacks the intervening changes and cannot be applied. Run analysis again to create a candidate on the current knowledge, or discard this candidate.',
  '후보 v{{version}}은(는) v{{base}}에서 만들어졌고, 그 뒤 지금 지식 v{{active}}이 적용되었습니다. 그 사이의 변경이 후보에 없어 적용하지 않습니다. 분석을 다시 실행해 지금 지식 위에 새 후보를 만들거나 이 후보를 버리세요.':
    'Candidate v{{version}} was created from v{{base}}, before the current knowledge v{{active}} was applied. It lacks the intervening changes and cannot be applied. Run analysis again to create a candidate on the current knowledge, or discard this candidate.',
  '후보 v{{version}}은(는) 기준을 알 수 없이 만들어졌고, 그 뒤 지금 지식 v{{active}}이 적용되었습니다. 그 사이의 변경이 후보에 없어 적용하지 않습니다. 분석을 다시 실행해 지금 지식 위에 새 후보를 만들거나 이 후보를 버리세요.':
    'Candidate v{{version}} was created from an unknown base, before the current knowledge v{{active}} was applied. It lacks the intervening changes and cannot be applied. Run analysis again to create a candidate on the current knowledge, or discard this candidate.',
  '프로젝트별 MCP 접근 제한이 아직 배포되지 않았습니다.':
    'Project-limited MCP access is not deployed yet.',
  '프로젝트별 MCP 연결은 계정당 {{value0}}개까지 만들 수 있습니다. 사용하지 않는 연결을 철회하거나 전체 프로젝트 연결을 사용하세요.':
    'Each account can have up to {{value0}} project-limited MCP connections. Revoke one you no longer use, or use an all-projects connection.',
  '대화를 시작한 사람이나 프로젝트 소유자만 이름을 바꿀 수 있습니다.':
    'Only the person who started the conversation or the project owner can rename it.',
  'SQL로 답한 질문만 기준 질문으로 남깁니다.':
    'Only a question answered with SQL is kept as a reference question.',
  '다시 확인할 값이 없는 답은 기준 질문으로 남기지 않습니다.':
    'An answer with no value to check again is not kept as a reference question.',
  '검토한 후보나 지식 버전이 바뀌었습니다.':
    'The reviewed candidate or knowledge version has changed.',
  '후보 버전은 다른 변경과 함께 검토하지 않습니다.':
    'A candidate version is not reviewed together with other changes.',
  '빈틈 묶음을 찾을 수 없습니다.': 'The gap group was not found.',
  '테이블이나 지표 하나를 지정하세요.': 'Name one table or one metric.',
  '두 문서에 다르게 적힌 그 용어가 없습니다.':
    'The two documents do not word that term differently.',
  '뜻을 비교하지 못했습니다. 다시 시도해 주세요.':
    'Could not compare the meanings. Please try again.',
  '같은 이름의 후보를 찾을 수 없습니다.': 'No candidate of the same name was found.',
  '음성·영상 받아쓰기는 프로젝트 소유자만 바꿀 수 있습니다.':
    'Only the project owner can change speech transcription for audio and video.',
  '원문 근거가 맞지 않는 요약 항목을 제외했습니다.':
    'Summary items whose evidence did not match the source were left out.',
  '요약할 원문이 없습니다.': 'There is no source text to summarize.',
  '전체 요약 종합 실패: {{value0}}': 'The whole summary could not be put together: {{value0}}',
  '전체 요약의 종합 단계 상한에 도달했습니다.':
    'The whole summary reached its limit of combining steps.',
  '전체 요약을 충분히 줄이지 못해 검증된 부분 요약을 유지합니다.':
    'The whole summary could not be shortened enough; the verified partial summaries are kept.',
  '원문에 없는 수치가 들어간 목적 설명을 제외했습니다.':
    'A purpose statement with figures not in the source was left out.',
  '문서 요약 묶음 {{value0}} 실패: {{value1}}':
    'Document summary batch {{value0}} failed: {{value1}}',
  '도형·차트의 시각적 배치는 렌더링이 필요합니다.':
    'The visual layout of shapes and charts needs rendering.',
  '차트 데이터·참조를 읽었습니다. 시각적 배치는 렌더링이 필요합니다.':
    'The chart’s data and references were read; its visual layout needs rendering.',
  '차트의 데이터·참조를 읽었습니다. 시각적 배치는 렌더링이 필요합니다.':
    'The chart’s data and references were read; its visual layout needs rendering.',
  '{{value0}}: 이미지 준비 실패({{value1}})':
    '{{value0}}: the image could not be prepared ({{value1}})',
  '삽입 이미지 판독 준비 실패: {{value0}}':
    'An embedded image could not be prepared for reading: {{value0}}',
  '페이지 렌더링을 완료하지 못했습니다: {{value0}}': 'The pages could not be rendered: {{value0}}',
  '페이지 렌더링이 준비되지 않아 원본 구조와 삽입 이미지를 읽었습니다.':
    'Page rendering was not ready, so the file’s structure and embedded images were read.',
  '페이지 설명을 완료하지 못했습니다.': 'The page could not be fully described.',
  '본문 없이 머리말(메타데이터)만 있는 페이지라 그 정보만 반영했습니다.':
    'The page has only its header (metadata) and no body, so only that was used.',
  '이미지 {{value0}}개는 함께 올라오지 않아 alt 텍스트만 반영했습니다.':
    '{{value0}} images were not uploaded with it, so only their alt text was used.',
  '묶음 {{value0}}: {{value1}}': 'Batch {{value0}}: {{value1}}',
  '대화에서 배운 용어: {{value0}}': 'Term learned in a conversation: {{value0}}',
  'Knoria AI와의 대화: {{value0}}': 'Conversation with Knoria AI: {{value0}}',
  '{{value0}} · DB 연결': '{{value0}} · DB connection',
  '변경 {{value0}}개': '{{value0}} changes',
  '{{value0}}: 질문에 싣는 지식이 약 {{value1}} 토큰으로 한도 {{value2}} 토큰을 넘어 이 경로로 묻지 않았습니다.':
    '{{value0}}: the knowledge sent with the question, about {{value1}} tokens, is past the limit of {{value2}} tokens, so this path was not asked.',
  '{{value0}}: 모델이 지금 요청이 많아 답하지 못했습니다. 잠시 뒤 다시 물어 주세요.':
    '{{value0}}: the model is too busy to answer right now. Please ask again in a moment.',
  '{{value0}}: 모델이 정해진 시간 안에 답을 다 쓰지 못했습니다. 질문을 나누거나 잠시 뒤 다시 물어 주세요.':
    '{{value0}}: the model did not finish its answer in time. Please split the question, or ask again in a moment.',
  '{{value0}}: {{value1}}번째 메시지({{value2}})의 글이 비어 있어 묻지 않았습니다.':
    '{{value0}}: message {{value1}} ({{value2}}) was empty, so it was not asked.',
  '쪽이 너무 많습니다({{value0}}쪽). 최대 {{value1}}쪽까지 분석합니다.':
    'It has too many pages ({{value0}}). Up to {{value1}} pages are analyzed.',
  '받아쓰기를 하지 못했습니다: {{value0}}': 'It could not be transcribed: {{value0}}',
  '현재 계정의 제한된 조회 권한이 설정되지 않았습니다.':
    'The limited read access of your account is not set up.',
  '스코프에 이 소스의 테이블이 없습니다.': 'The scope holds no table of this source.',
  '{{value0}}의 데이터 위치를 알 수 없습니다.':
    'Where the data of {{value0}} is stored is not known.',
  '{{value0}}개 테이블을 읽지 못했습니다: {{value1}}':
    '{{value0}} tables could not be read: {{value1}}',
  // Question, turn and path failures (question_runner, agent_loop, paths, intent, direct, sparql, Ontop, MCP client, Athena scan).
  '모델 응답 연결이 완료 전에 끝났습니다.':
    'The model response connection ended before it finished.',
  '쿼리가 스캔 상한({{value0}}GB)을 넘어 멈췄습니다. 기간이나 조건을 좁혀 주세요.':
    'The query stopped after passing the scan limit ({{value0}} GB). Narrow the period or conditions.',
  '답변을 이어 쓸 수 있는 작업 한도에 도달했습니다. 다시 질문해 주세요.':
    'The work limit for continuing the answer was reached. Please ask again.',
  '답변 생성이 길이 한도에서 중단되었습니다. 다시 질문해 주세요.':
    'The answer stopped at the length limit. Please ask again.',
  'Ontop이 만든 SQL의 중첩이 너무 깊어 검증할 수 없습니다.':
    'The SQL generated by Ontop is nested too deeply to verify.',
  '이 대화 차례에서 Ontop이 이미 실패해 건너뜁니다.':
    'Ontop already failed in this conversation turn, so it is skipped.',
  'Ontop이 매핑만으로 빈 결과를 증명했습니다: 질의가 그래프에 없는 것을 묻습니다.':
    'Ontop proved an empty result from the mapping alone: the query asks for something not in the graph.',
  '{{value0}}: GROUP BY가 두지 않는 값을 SELECT가 읽습니다(묶는 식은 GROUP BY (식 AS ?v)로 이름 붙여야 합니다).':
    '{{value0}}: SELECT reads a value GROUP BY does not keep (a grouping expression must be named with GROUP BY (expression AS ?v)).',
  '{{value0}}: 이 경로에서는 조인으로 닿은 행을 세거나 더하지 않습니다(그 테이블의 행이 아니라 조인된 행입니다).':
    "{{value0}}: this path does not count or sum rows reached through a join (they are joined rows, not that table's rows).",
  '{{value0}}: 같은 이름의 지표가 이 경로로 읽을 수 없는 테이블에도 있어, 어느 것을 묻는지 여기서 정하지 않습니다.':
    '{{value0}}: a metric with the same name is also on a table this path cannot read, so which one is asked is not decided here.',
  'Ontop의 SQL이 SPARQL이 고른 값보다 적은 컬럼을 돌려줍니다: 묶는 기준이 번역에서 빠졌습니다.':
    "Ontop's SQL returns fewer columns than the values SPARQL chose: a grouping was lost in translation.",
  '질문을 중지했습니다.': 'The question was stopped.',
  '테이블 {{value0}}개로 답하지 못해 {{value1}}개로 넓혀 다시 물으려 했지만, 질문에 싣는 지식이 재시도 한도(약 {{value2}} 토큰) 안에 들지 않아 다시 묻지 않았습니다. 첫 시도의 결과입니다.':
    "It could not answer with {{value0}} tables and tried to ask again with {{value1}}, but the knowledge sent with the question did not fit the retry limit (about {{value2}} tokens), so it was not asked again. This is the first attempt's result.",
  '이 환경에는 Ontop이 없습니다.': 'Ontop is not available in this environment.',
  '되물은 질문을 찾을 수 없습니다.': 'The question that was asked back could not be found.',
  '{{value0}}의 소스 {{value1}}가 없습니다.': '{{value0}} has no source {{value1}}.',
  'Ontop의 SQL이 지식 v{{value0}}이 아닌 {{value1}}의 매핑으로 번역됐습니다.':
    "Ontop's SQL was translated with the mapping of {{value1}}, not knowledge v{{value0}}.",
  'Ontop의 SQL이 매핑에 없는 {{value0}}을(를) 읽습니다.':
    "Ontop's SQL reads {{value0}}, which is not in the mapping.",
  'Ontop의 SQL이 {{value0}}에 없는 컬럼을 읽습니다: {{value1}}':
    "Ontop's SQL reads columns not in {{value0}}: {{value1}}",
  '질문에서 읽은 조건 가운데 이 경로의 SQL에 없는 것이 있어 이 답을 쓰지 않았습니다.':
    "This path's SQL leaves out a condition read from the question, so its answer was not used.",
  'Ontop의 SQL에 있던 조인이나 조건이 실행할 SQL에서 빠졌습니다.':
    "A join or condition in Ontop's SQL is missing from the SQL to run.",
  '질문이 고르지 않은 {{value0}}을(를) 읽었습니다.':
    'It read {{value0}}, which the question did not choose.',
  '{{value0}}에 정해진 수가 없어 그 행들이 계산에서 빠졌습니다.':
    'No number is given for {{value0}}, so those rows were left out of the calculation.',
  '질문이 고르지 않은 서비스의 {{value0}}을(를) 읽었습니다.':
    'It read {{value0}} of a service the question did not choose.',
  '{{value0}}인 행을 어떻게 세는지 문서에 적혀 있지 않습니다.':
    'The document does not say how to count the rows where {{value0}}.',
  '모델이 SQL을 쓰지 않았습니다.': 'The model did not write SQL.',
  '모델이 SQL을 다 쓰기 전에 출력 한도에 닿았습니다.':
    'The model reached its output limit before it finished the SQL.',
  '질문에 싣는 내용이 모델이 읽을 수 있는 길이를 넘어 SQL을 쓰지 못했습니다.':
    'What is sent with the question is longer than the model can read, so it could not write the SQL.',
  '모델 제공자가 이 요청의 SQL 작성을 거절했습니다.':
    'The model provider declined to write SQL for this request.',
  '모델이 탐색 한도를 넘어 계속 조회만 요청해 SQL을 쓰지 않았습니다.':
    'The model kept asking to look at the data past its limit and did not write the SQL.',
  '계산이 기대는 전제를 지금 데이터에서 확인하지 못해 답을 확정하지 못했습니다.':
    'The answer could not be confirmed: what the calculation relies on could not be verified in the current data.',
  '모델의 SQL 답이 읽을 수 없는 형식입니다.':
    "The model's SQL answer is in a form that cannot be read.",
  'SQL 답이 형식에 맞지 않습니다: {{value0}}':
    'The SQL answer is not in the expected format: {{value0}}',
  '모델이 질문을 해석하지 못했습니다.': 'The model could not interpret the question.',
  '물리 테이블 이름 대신 카탈로그에 표시된 테이블 id를 그대로 사용하세요.':
    'Use the table id shown in the catalog as is, not the physical table name.',
  '해석 결과가 형식에 맞지 않습니다(필드: {{value0}}).':
    'The interpretation is not in the expected format (fields: {{value0}}).',
  'Ontop이 SQL 하나로 번역하지 못했습니다 (NATIVE {{value0}}개).':
    'Ontop could not translate it into a single SQL (NATIVE {{value0}}).',
  '모델이 SPARQL을 쓰지 않았습니다.': 'The model did not write SPARQL.',
  '모델의 답이 출력 한도에서 잘렸습니다.': "The model's answer was cut at the output limit.",
  'MCP 요청을 처리하지 못했습니다.': 'The MCP request could not be processed.',
  'MCP 응답 형식이 올바르지 않습니다.': 'The MCP response format is not valid.',
  'MCP 응답을 받지 못했습니다. 대화 이력을 확인해 주세요.':
    'No MCP response was received. Check the conversation history.',
  'MCP 원본 데이터가 온전하지 않습니다.': 'The MCP source data is incomplete.',
  '답을 저장하지 못했습니다: {{value0}}': 'The answer could not be saved: {{value0}}',
  '이미 선택한 조건을 계산에 적용하지 못했습니다. 같은 선택을 다시 요청하지 않고 중단했습니다.':
    'The conditions already selected could not be applied to the calculation. It stopped rather than ask for the same choice again.',
  '넓힌 후보(테이블 {{value0}}개) 중 한도 안에 드는 것이 처음 물은 테이블과 같아 다시 묻지 않았습니다.':
    'Of the widened candidates ({{value0}} tables), those within the limit were the same as the tables first asked with, so it was not asked again.',
  '넓힌 후보(테이블 {{value0}}개)가 처음 물은 테이블과 같아 다시 묻지 않았습니다.':
    'The widened candidates ({{value0}} tables) were the same as the tables first asked with, so it was not asked again.',
  '행은 있지만 수치가 모두 비어 있습니다.': 'There are rows, but all their figures are empty.',
  '{{value0}}: 해당 기준일까지 적재된 자료가 없습니다.':
    '{{value0}}: no data has been loaded up to that reference date.',
  '{{value0}}: 해당 기준일까지의 자료 범위를 확인하지 못했습니다.':
    '{{value0}}: the data range up to that reference date could not be confirmed.',
  '{{value0}}: 대화 {{value1}}가 없습니다.': '{{value0}}: conversation {{value1}} does not exist.',
  '선택한 범위와 실제 조회 테이블이 다릅니다. 선택을 유지해 실행 명세를 수정해야 합니다.':
    'The selected scope differs from the tables actually queried. The query spec must be corrected while keeping the selection.',
  '응답 서버가 이 질문을 끝내지 못해 다음 질문으로 넘어갔습니다.':
    'The response server did not finish this question, so it moved on to the next question.',
  '에이전트 연결을 완료하지 못했습니다.': 'The agent connection could not be completed.',
  '이 프로젝트에서 사용할 수 있는 질문 경로가 없습니다.':
    'No question path is available in this project.',
  '다른 실행이 이 턴을 처리 중입니다.': 'Another run is processing this turn.',
  '질문 또는 되묻기 응답을 확인해 주세요.':
    'Please check the question or the reply to the follow-up.',
  '응답 연결이 끊겼습니다. 대화 이력에서 진행 상태를 확인해 주세요.':
    'The response connection was lost. Check the progress in the conversation history.',
  // Knowledge edits and promotion (edit.EditError, human_joins, partitions, change_store, knowledge_store, republish, references, sql).
  '후보 준비 작업을 시작하지 못했습니다.': 'The candidate preparation could not be started.',
  '검토 기억을 모두 읽지 못했습니다. 다시 시도하세요.':
    'Not all review memories could be read. Please try again.',
  '변경 기록을 모두 읽지 못했습니다. 다시 시도하세요.':
    'Not all change records could be read. Please try again.',
  '검토 기억의 범위가 맞지 않습니다.': "The review memory's scope does not match.",
  '변경 기록의 범위가 맞지 않습니다.': "The change record's scope does not match.",
  '저장된 분석에서 만든 검토 후보만 다시 준비할 수 있습니다.':
    'Only a review candidate made from a saved analysis can be prepared again.',
  '소스나 분석이 바뀌었습니다. 최신 분석의 후보를 확인해 주세요.':
    'The source or analysis changed. Check the candidate of the latest analysis.',
  '검토할 계산 기준이 변경되었습니다. 다시 확인해 주세요.':
    'The calculation rule has changed. Review it again.',
  '현재 문서와 지식에서 이 계산 기준을 적용할 수 없습니다.':
    'This rule cannot be applied with the current document and project knowledge.',
  '현재 적용된 지식이 없습니다.': 'There is no knowledge applied yet.',
  '후보 준비 기록이 없습니다.': 'There is no record of the candidate preparation.',
  '후보 준비 작업이 끝났거나 기한이 지났습니다.':
    'The candidate preparation has finished or its deadline has passed.',
  '후보 준비 기한 안에 새 검증을 시작할 시간이 부족합니다.':
    "Not enough time is left before the candidate preparation's deadline to start a new verification.",
  '후보의 분석이 바뀌었습니다.': "The candidate's analysis changed.",
  '소스가 바뀌었습니다. 최신 분석을 확인해 주세요.':
    'The source changed. Check the latest analysis.',
  '준비된 후보가 없습니다.': 'There is no prepared candidate.',
  '{{value0}}=1 이후에 기록합니다: 되돌릴 릴리스가 이 변경을 읽게 된 뒤입니다.':
    'Recorded only after {{value0}}=1: once the release to roll back to reads this change.',
  '{{value0}}: 선택한 정의가 기존 정의와 다릅니다. 별개의 이름으로 정의하거나 기존 정의를 먼저 정리하세요.':
    '{{value0}}: the selected definition differs from the existing one. Define it under a separate name or clean up the existing definition first.',
  '시간 안에 세지 못했습니다.': 'Could not count it in time.',
  '이 지식 버전을 해석하려면 더 새로운 읽기 배포가 필요합니다.':
    'Reading this knowledge version needs a newer read deployment.',
  '새 식별자 형식은 읽기만 지원합니다. 이관 쓰기 배포가 필요합니다.':
    'The new identifier format is read-only. A migration write deployment is needed.',
  '지식 v{{value0}}은(는) 더 새로운 배포가 쓴 것이라 이 배포는 덮어쓰지 않습니다. 새 배포로 돌아간 뒤에 바꿔 주세요.':
    'Knowledge v{{value0}} was written by a newer deployment, so this deployment does not overwrite it. Change it after returning to the new deployment.',
  '이 지식 버전을 변경하려면 이관 쓰기 배포가 필요합니다.':
    'Changing this knowledge version needs a migration write deployment.',
  '새 식별자를 사용하는 지식을 옛 형식으로 덮어쓸 수 없습니다.':
    'Knowledge that uses new identifiers cannot be overwritten in the old format.',
  '이유를 적어 주세요.': 'Please give a reason.',
  '지식 v{{value0}}이(가) 없습니다.': 'Knowledge v{{value0}} does not exist.',
  '이 형식의 승격은 이관 쓰기 배포 이후에 가능합니다.':
    'Promotion in this format is possible after the migration write deployment.',
  'v{{value0}}은(는) 폐기된 버전입니다.': 'v{{value0}} is a discarded version.',
  'v{{value0}}은(는) 이미 적용된 버전입니다.': 'v{{value0}} is already the applied version.',
  'v{{value0}}은(는) {{value1}} 만들어졌고 지금은 v{{value2}}이 적용되어 있습니다. 그 사이에 적용된 변경(사람의 수정 포함)이 v{{value3}}에 없습니다. 후보의 분석을 지금 버전 위에 다시 게시한 뒤(knoria_ops.py republish) 승격하거나, 그 변경을 버리려면 force로 승격하세요.':
    "v{{value0}} was made {{value1}}, and v{{value2}} is applied now. Changes applied in between (including people's edits) are not in v{{value3}}. Republish the candidate's analysis on the current version (knoria_ops.py republish) before promoting it, or promote with force to drop those changes.",
  'v{{value0}}은(는) 후보가 아닙니다 ({{value1}}).': 'v{{value0}} is not a candidate ({{value1}}).',
  '식별자 이관 후보의 필수 파일을 복구한 뒤 다시 준비하세요.':
    'Restore the required files of the identifier migration candidate, then prepare it again.',
  '옛 식별자 형식의 후보 버전이 남아 있습니다. 그 후보를 폐기하거나 이관하세요.':
    'A candidate version in the old identifier format remains. Discard or migrate that candidate.',
  '{{value0}}은(는) v{{value1}}의 평가가 아닙니다 (v{{value2}}).':
    '{{value0}} is not an evaluation of v{{value1}} (v{{value2}}).',
  '비교한 평가는 v{{value0}}과 v{{value1}}의 것입니다. 지금 버전 v{{value2}}과 v{{value3}}을(를) 비교해 주세요.':
    'The compared evaluations are of v{{value0}} and v{{value1}}. Compare the current versions v{{value2}} and v{{value3}}.',
  '옛 식별자 형식의 후보 버전이 남아 있어 새 형식으로 처음 쓸 수 없습니다. 그 후보를 폐기하거나 이관한 뒤 다시 하세요.':
    'A candidate version in the old identifier format remains, so the new format cannot be written for the first time. Discard or migrate that candidate, then try again.',
  '식별자 전환은 대응표를 가진 후보 버전으로 먼저 준비하세요.':
    'Prepare an identifier switch first as a candidate version with a mapping table.',
  '식별자 이관 후보는 대응표와 비교 결과를 확인한 경로로 승격하세요.':
    'Promote an identifier migration candidate through the path that checks its mapping table and comparison results.',
  '식별자 이관 비교 결과의 범위나 기준이 바뀌었습니다.':
    'The scope or basis of the identifier migration comparison changed.',
  '평가 {{value0}}을(를) 읽지 못했습니다: {{value1}}':
    'Could not read evaluation {{value0}}: {{value1}}',
  '식별자 후보의 대응표와 발행 작업이 다릅니다.':
    "The identifier candidate's mapping table and its publish job differ.",
  '식별자 대응표 밖의 변경은 이관 후보에 포함할 수 없습니다.':
    'Changes outside the identifier mapping table cannot be included in a migration candidate.',
  '참조 개체 범위 정책을 검증한 새 이관 후보를 준비하세요.':
    'Prepare a new migration candidate whose reference scope policy has been verified.',
  '없는 개념 {{value0}}': 'No concept {{value0}}',
  '알 수 없는 변경 {{value0}}': 'Unknown change {{value0}}',
  '분모 지표가 없습니다: {{value0}}': 'The denominator metric does not exist: {{value0}}',
  '분모 지표는 같은 테이블의 지표여야 합니다.':
    'The denominator metric must be a metric of the same table.',
  '분모 지표가 다시 비율일 수는 없습니다.': 'The denominator metric cannot itself be a ratio.',
  '대상 컬럼 없이 계산할 수 있는 것은 행 수(count)뿐입니다.':
    'Without a target column, only the row count (count) can be computed.',
  '{{value0}}은(는) 숫자 컬럼에만 쓸 수 있습니다.':
    '{{value0}} can only be used on numeric columns.',
  '기본 언어의 이름과 설명은 항목 자체를 고쳐 주세요. 다른 언어의 표현만 따로 둡니다.':
    "Edit the item itself for its name and description in the default language. Only other languages' wording is kept separately.",
  '없는 항목 {{value0}} {{value1}}': 'No item {{value0}} {{value1}}',
  '{{value0}}: 라벨은 짧은 이름이어야 합니다({{value1}}자 이하, 문장이 아닌 것). 설명은 description에 적어 주세요.':
    '{{value0}}: a label must be a short name ({{value1}} characters or fewer, not a sentence). Write explanations in the description.',
  '테이블을 자기 자신과 잇지 않습니다': 'A table is not joined to itself',
  '사람이 더한 조인은 데이터로 측정한 뒤에 씁니다':
    'A join a person adds is written after it is measured on the data',
  '이미 있는 조인입니다: {{value0}}': 'This join already exists: {{value0}}',
  '{{value0}}: 의미 ID 형식이 아닙니다': '{{value0}}: not a meaning ID format',
  '{{value0}}: {{value1}}에 없는 컬럼 {{value2}}':
    '{{value0}}: {{value1}} has no column {{value2}}',
  '{{value0}}: {{value1}}는 원천 설명에 별도의 의미가 제시되어 있습니다. 결측으로 확인하기 전에 원천 근거를 검토하세요.':
    '{{value0}}: {{value1}} has its own meaning given in the source description. Review the source evidence before confirming it as missing.',
  '원천 정의나 적용 범위가 바뀌었습니다.': 'The source definition or its scope changed.',
  '의미 결정과 이전 방식의 표시값 결정은 따로 요청하세요.':
    'Request a meaning decision and an old-style display value decision separately.',
  '검토한 컬럼 집합에 대상 컬럼이 없습니다.': 'The reviewed column set has no target column.',
  '원천 근거와 의미 결정이 충돌합니다.': 'The source evidence and the meaning decision conflict.',
  '{{value0}}: 합쳐 읽도록 확인된 묶음이 아닙니다':
    '{{value0}}: not a group confirmed to be read together',
  '없는 {{value0}}: {{value1}}': 'No {{value0}}: {{value1}}',
  '다른 의미에 연결된 항목입니다(먼저 해제): {{value0}}':
    'This item is linked to another meaning (unlink it first): {{value0}}',
  '의미에 연결할 항목이 없습니다': 'There are no items to link to the meaning',
  '없는 의미 {{value0}}': 'No meaning {{value0}}',
  '{{value0}}: 이 의미에 연결된 항목이 아닙니다': '{{value0}}: not an item linked to this meaning',
  '값 없음 표시: {{value0}}': 'No-value marker: {{value0}}',
  '{{value0}}: 원천 정의나 컬럼 구조가 달라졌습니다. 값 없음 판단을 다시 검토하세요.':
    '{{value0}}: the source definition or column structure changed. Review the no-value judgment again.',
  '이미 있는 지표 {{value0}}': 'Metric {{value0}} already exists',
  '이 지표에는 검토할 제안이 없습니다.': 'This metric has no proposal to review.',
  '없는 용어 {{value0}}': 'No term {{value0}}',
  '{{value0}}: 같은 수치의 두 정의로 잰 짝이 없습니다':
    '{{value0}}: no pair measured with two definitions of the same figure',
  '{{value0}}: 이 짝의 지표가 아닙니다': '{{value0}}: not a metric of this pair',
  '없는 조인 {{value0}}': 'No join {{value0}}',
  '이미 있는 개념 {{value0}}': 'Concept {{value0}} already exists',
  '개념을 참조하는 관계를 먼저 삭제하세요: {{value0}}':
    'Delete the relations that refer to the concept first: {{value0}}',
  '같은 개념끼리는 합칠 수 없습니다.': 'A concept cannot be merged with itself.',
  '이미 있는 관계 {{value0}}': 'Relation {{value0}} already exists',
  '{{value0}}: 좌표 컬럼(위도·경도)이 없어 거리를 잴 수 없습니다':
    '{{value0}}: no coordinate columns (latitude, longitude), so no distance can be measured',
  '{{value0}}: {{value1}}와(과) {{value2}}은(는) 서로 다른 소스의 테이블이라 한 질의로 거리를 잴 수 없습니다':
    '{{value0}}: {{value1}} and {{value2}} are tables of different sources, so one query cannot measure their distance',
  '{{value0}}: {{value1}}와(과) {{value2}} 사이의 실현이 이미 있습니다':
    '{{value0}}: a realization between {{value1}} and {{value2}} already exists',
  '{{value0}}: {{value1}}와(과) {{value2}} 사이의 실현이 없습니다':
    '{{value0}}: no realization between {{value1}} and {{value2}}',
  '없는 관계 {{value0}}': 'No relation {{value0}}',
  '변경 {{value0}}: {{value1}}': 'Change {{value0}}: {{value1}}',
  '다른 프로젝트의 의미 결정을 적용할 수 없습니다.':
    "Another project's meaning decision cannot be applied.",
  '{{value0}}: 대신할 컬럼은 다른 컬럼이어야 합니다':
    '{{value0}}: the replacement column must be a different column',
  '{{value0}}의 식별 컬럼이 아닙니다. 측정된 조인으로 이어졌다면 그 조인을 지우세요.':
    'Not an identifying column of {{value0}}. If it was joined through a measured join, delete that join.',
  '변경 {{value0}}: 없는 의미 {{value1}}': 'Change {{value0}}: no meaning {{value1}}',
  '규약은 승인한 소스 범위를 넘을 수 없습니다.':
    'A convention cannot go beyond the approved source scope.',
  '타입이 다른 컬럼은 별도로 검토하세요.': 'Review columns of different types separately.',
  '제외 값: {{value0}}': 'Excluded values: {{value0}}',
  '적용 대상 컬럼을 확인할 수 없습니다.': 'The target columns cannot be identified.',
  '규약 범위 확장은 별도 승인이 필요합니다.':
    "Widening a convention's scope needs a separate approval.",
  '부모 쪽 키가 한 행이 아닙니다: 한 키에 최대 {{value0}}행 {{value1}}':
    "The parent side's key is not one row: up to {{value0}} rows for one key {{value1}}",
  '대부분의 행이 부모를 찾지 못했습니다 {{value0}}': 'Most rows did not find a parent {{value0}}',
  '없는 컬럼입니다: {{value0}} → {{value1}}': 'Column does not exist: {{value0}} → {{value1}}',
  '두 컬럼의 타입이 달라 이을 수 없습니다: {{value0}}({{value1}}) → {{value2}}({{value3}})':
    'The two columns have different types and cannot be joined: {{value0}}({{value1}}) → {{value2}}({{value3}})',
  '조인을 측정하지 못했습니다: {{value0}}': 'Could not measure the join: {{value0}}',
  '다른 소스가 이미 같은 이름의 테이블을 읽습니다: {{value0}}. 한 테이블은 한 소스에서만 읽습니다.':
    'Another source already reads a table with the same name: {{value0}}. A table is read from one source only.',
  '지표 {{value0}}의 분모 지표가 없습니다: {{value1}}':
    'Metric {{value0}} has no denominator metric: {{value1}}',
  '현재 지표와 맞지 않는 비교·제안·거절 참조를 먼저 정리해 주세요.':
    'First clean up the comparison, proposal and rejection references that do not match the current metrics.',
  '관계 {{value0}}이 참조하는 개념이 없습니다: {{value1}}':
    'The concept relation {{value0}} refers to does not exist: {{value1}}',
  '같은 구조의 테이블 묶음 하나를 빠짐없이 적어야 합니다: {{value0}}':
    'List every table of one group with the same structure: {{value0}}',
  '묶음의 테이블들은 컬럼과 그 읽는 법이 모두 같아야 합쳐 읽을 수 있습니다.':
    "A group's tables can be read together only if their columns and how they are read are all the same.",
  '묶음의 테이블들이 한 소스에 있어야 합니다.': "A group's tables must be in one source.",
  '테이블마다 식별 키가 충분하고(각 {{value0}}개 이상) 서로 겹치지 않는다는 측정이 있어야 합니다.':
    'Each table needs a measurement showing enough identifying keys ({{value0}} or more each) that do not overlap.',
  '전체 집합 측정의 자료·스키마 기준이 바뀌었습니다.':
    'The data or schema basis of the whole-set measurement changed.',
  '이 묶음에는 기본 범위 용어가 있습니다. 합쳐 읽으려면 그 용어의 기본 범위를 먼저 풀어 주세요.':
    "This group has a default scope term. To read it together, remove that term's default scope first.",
  '확인된 질문 {{value0}}개({{value1}}{{value2}})의 답이 바뀌거나 답하지 못하게 됩니다. 영향을 검토하고 의도한 변경이면 동의한 뒤 적용하세요.':
    'The answers of {{value0}} verified questions ({{value1}}{{value2}}) would change or no longer be answered. Review the impact and, if the change is intended, agree before applying it.',
  '같은 분석을 v{{value0}}(으)로 다시 게시했습니다.':
    'The same analysis was republished as v{{value0}}.',
  // Sources and connections (source_context ContextError, bind, schema_sheet, SourceUnreachable, CSV and JSON imports, link).
  '현재 계정 연결의 접근 설정을 읽지 못했습니다.':
    'The access settings of the current account connection could not be read.',
  '이 역할의 신뢰 정책이 External ID를 확인하지 않아, 다른 프로젝트도 이 역할로 접속할 수 있습니다. 신뢰 정책의 Condition에 "sts:ExternalId": "{{value0}}"를 넣은 뒤 다시 연결하세요.':
    'This role\'s trust policy does not check the External ID, so other projects could connect with this role too. Add "sts:ExternalId": "{{value0}}" to the trust policy\'s Condition, then connect again.',
  '고객 역할에 접속하지 못했습니다. {{value0}}':
    'Could not connect to the customer role. {{value0}}',
  '고객 역할을 확인하지 못했습니다. {{value0}}': 'Could not verify the customer role. {{value0}}',
  'Glue 데이터베이스 목록을 읽지 못했습니다. {{value0}}':
    'Could not read the list of Glue databases. {{value0}}',
  '테이블 목록을 읽지 못했습니다. {{value0}}': 'Could not read the list of tables. {{value0}}',
  'Athena 카탈로그 {{value0}}의 데이터베이스 목록을 읽지 못했습니다. {{value1}}':
    'Could not read the list of databases in Athena catalog {{value0}}. {{value1}}',
  '현재 AWS 계정을 확인하지 못했습니다.': 'Could not identify the current AWS account.',
  '설명 자료를 적용할 테이블을 분석하지 못했습니다.':
    'The tables the reference material applies to could not be analyzed.',
  '분석 시작 이후 설명 자료가 적용되었습니다. 다시 분석해 주세요.':
    'Reference material was applied after the analysis started. Please analyze again.',
  '업로드한 파일을 찾을 수 없습니다.': 'The uploaded file could not be found.',
  '타입으로 변환할 수 없는 값이 있습니다: {{value0}}. 타입을 문자열로 바꾸거나 파일을 고쳐 주세요.':
    'Some values cannot be converted to their type: {{value0}}. Change the type to string or fix the file.',
  '현재 계정의 데이터 저장소가 설정되지 않았습니다.':
    "The current account's data storage is not set up.",
  '이 프로젝트에 허용된 현재 계정 연결이 없습니다. 소유한 복사본을 사용하거나 관리자에게 카탈로그 접근 설정을 요청하세요.':
    'No current account connection is allowed for this project. Use a copy you own, or ask an administrator to set up catalog access.',
  '현재 계정 연결의 워크그룹과 결과 위치 설정이 서로 다릅니다.':
    "The current account connection's workgroup and result location settings do not match.",
  '이 프로젝트에 연결할 수 없는 현재 계정 데이터베이스입니다.':
    'This current-account database cannot be connected to this project.',
  '현재 계정의 워크그룹과 결과 위치는 자동 설정된 값을 사용하세요.':
    'Use the automatically set workgroup and result location for the current account.',
  '파일 크기가 상한을 넘었습니다.': 'The file is larger than the limit.',
  '삭제된 프로젝트의 설명 자료는 변경할 수 없습니다.':
    'The reference material of a deleted project cannot be changed.',
  '분석에 고정한 자료와 카탈로그가 다릅니다.':
    'The material pinned for the analysis differs from the catalog.',
  '설명 자료를 현재 데이터 구조에 다시 연결해 주세요.':
    'Please connect the reference material to the current data structure again.',
  '설명 자료 검토를 찾지 못했습니다.': 'The reference material review could not be found.',
  '설명 자료는 1~{{value0}}개 선택하세요.': 'Select 1 to {{value0}} reference materials.',
  '같은 문서를 두 번 선택했습니다.': 'The same document was selected twice.',
  '자료를 먼저 준비해 주세요.': 'Please prepare the material first.',
  '자료의 고정한 버전과 저장된 해석이 다릅니다.':
    "The material's pinned version differs from the saved reading.",
  '확정된 자료는 새 검토로 준비해 주세요.': 'Prepare confirmed material as a new review.',
  '기존 연결의 자료 검토를 새 연결에 사용할 수 없습니다.':
    'A material review of the previous connection cannot be used for the new connection.',
  '연결 설정이 바뀌었습니다. 자료를 새 검토로 연결해 주세요.':
    'The connection settings changed. Connect the material through a new review.',
  '설명 자료 준비가 끝난 뒤 연결해 주세요.':
    'Connect it after the reference material has been prepared.',
  '데이터 카탈로그를 먼저 가져와야 합니다.': 'The data catalog must be imported first.',
  '데이터와 설명 자료를 아직 대조하지 않았습니다.':
    'The data and the reference material have not been compared yet.',
  '확정한 자료는 새 검토에서 변경하세요.': 'Change confirmed material in a new review.',
  '데이터를 가져온 뒤 자료를 연결할 수 있습니다.':
    'Material can be connected after the data is imported.',
  '다른 연결의 자료 검토입니다.': 'This is a material review of another connection.',
  '지식이 바뀌었습니다. 자료를 다시 대조해 주세요.':
    'The knowledge changed. Please compare the material again.',
  '데이터 구조가 바뀌었습니다. 자료를 다시 대조해 주세요.':
    'The data structure changed. Please compare the material again.',
  '데이터 구조가 바뀌었습니다. 다시 확인해 주세요.':
    'The data structure changed. Please check again.',
  '검토 중 지식이 바뀌었습니다. 자료를 다시 대조해 주세요.':
    'The knowledge changed during the review. Please compare the material again.',
  '서로 다른 용어 정의 중 적용할 정의를 먼저 선택해 주세요.':
    'First select which of the differing term definitions to apply.',
  '선택한 정의의 범위·근거가 달라졌습니다. 용어 선택을 다시 저장하세요.':
    "The selected definition's scope or evidence changed. Save the term selection again.",
  '적용할 설명이나 용어를 선택해 주세요.': 'Select the descriptions or terms to apply.',
  '확정 기록이 올바르지 않습니다.': 'The confirmation record is not valid.',
  '확정 후 데이터 구조가 바뀌었습니다. 다시 검토해 주세요.':
    'The data structure changed after confirmation. Please review again.',
  '확정한 자료만 분석에 반영할 수 있습니다.':
    'Only confirmed material can be applied to the analysis.',
  '첨부 자료의 검토 화면에서 설명을 확정하고 분석을 시작해 주세요.':
    "Confirm the descriptions on the attached material's review screen, then start the analysis.",
  '분석에 고정한 설명 자료 기록을 찾지 못했습니다.':
    'The record of the reference material pinned for the analysis could not be found.',
  '이 프로젝트에 없는 문서입니다.': 'This document is not in this project.',
  '스키마 자료는 Excel(.xlsx) 파일을 선택하세요.':
    'Select an Excel (.xlsx) file for schema material.',
  '이미 다른 용도로 준비한 문서입니다. 새 파일로 첨부해 주세요.':
    'This document was already prepared for another use. Attach it as a new file.',
  '자료가 준비 이후 바뀌었습니다. 새로 확인해 주세요.':
    'The material changed after it was prepared. Please check it again.',
  '검토 내용이 허용 형식이나 한도를 벗어나 저장하지 않았습니다.':
    'The review was not saved because it is outside the allowed format or limits.',
  '조회 대상 용어에는 원본 컬렉션을 지정해 주세요.':
    'Specify the source collection for a lookup term.',
  '일부만 분석한 문서는 설명 자료로 확정할 수 없습니다.':
    'A partly analyzed document cannot be confirmed as reference material.',
  '고정할 수 없는 원본 파일이 변경되었습니다.': 'A source file that cannot be pinned was changed.',
  "'{{value0}}'에 이미 다른 정의가 있습니다. 지식에서 정의를 검토하거나 이 자료의 용어 선택에서 제외해 주세요.":
    "'{{value0}}' already has another definition. Review the definition in the knowledge, or leave it out of this material's term selection.",
  '전체 이력의 보장에는 확인할 컬럼 근거가 필요합니다.':
    'Guaranteeing the full history needs column evidence to check.',
  '이력 근거는 적용할 설명으로 선택한 정확한 컬럼 연결이어야 합니다.':
    'The history evidence must be an exact column link selected as a description to apply.',
  '이력 근거가 용어의 원본 컬렉션 범위와 다릅니다.':
    "The history evidence differs from the scope of the term's source collection.",
  '중복되거나 빈 용어·동의어가 있습니다.': 'There are duplicate or empty terms or synonyms.',
  'JSON 변환 계획의 버전이 다릅니다.': "The JSON conversion plan's version differs.",
  '설명 자료 revision의 형식이 올바르지 않습니다.':
    "The reference material revision's format is not valid.",
  '설명 자료 revision의 범위가 다릅니다.': "The reference material revision's scope differs.",
  'Ontop이 배포되지 않았습니다.': 'Ontop is not deployed.',
  '결과가 {{value0}}행에서 잘려 전부 읽지 못했습니다 ({{value1}}): 부분 결과로 재지 않습니다.':
    'The result was cut at {{value0}} rows and could not be read in full ({{value1}}): it is not measured from a partial result.',
  '키 타입 변환의 비교 규칙을 명시적으로 확인해야 합니다.':
    'The comparison rule for the key type conversion must be checked explicitly.',
  '날짜 맞춤을 재지 못함: {{value0}}': 'Could not measure the date alignment: {{value0}}',
  '같은 데이터셋을 두 번 지정했습니다.': 'The same dataset was specified twice.',
  '이 소스에 없는 데이터셋입니다.': 'This dataset is not in this source.',
  '자료에 없는 컬렉션을 선택했습니다.': 'A collection not in the material was selected.',
  '용어가 자료에 없는 컬렉션을 가리킵니다.': 'A term points to a collection not in the material.',
  '서로 다른 설명 중에서만 적용할 설명을 선택할 수 있습니다.':
    'A description to apply can be chosen only among differing descriptions.',
  '없는 연결을 승인할 수 없습니다.': 'A connection that does not exist cannot be approved.',
  '경로·타입이 맞지 않는 연결은 먼저 해결해야 합니다.':
    'A connection whose path or type does not match must be resolved first.',
  '같은 컬럼의 설명을 하나만 선택해 주세요.': 'Select only one description per column.',
  '테이블명과 컬럼명(또는 컬렉션과 필드 경로)이 있는 스키마 항목을 찾지 못했습니다.':
    'No schema entries with a table name and column name (or a collection and field path) were found.',
  '스키마 Excel을 열 수 없습니다.': 'The schema Excel file cannot be opened.',
  '스키마 문서의 시트 수가 상한을 넘었습니다.':
    'The schema document has more sheets than the limit.',
  '스키마 문서의 압축 해제 크기가 상한을 넘었습니다.':
    "The schema document's uncompressed size is past the limit.",
  '외부 정의를 포함한 스키마 문서는 읽을 수 없습니다.':
    'Schema documents that contain external definitions cannot be read.',
  '스키마 문서의 행 수가 상한을 넘었습니다.': 'The schema document has more rows than the limit.',
  '스키마 문서의 열 수가 상한을 넘었습니다.':
    'The schema document has more columns than the limit.',
  '스키마 문서의 텍스트가 상한을 넘었습니다.': "The schema document's text is past the limit.",
  '스키마 항목의 원문 위치를 확인하지 못했습니다.':
    'The source location of a schema entry could not be confirmed.',
  '용어 {{value0}}의 정의·범위가 검토 한도를 초과했습니다.':
    "Term {{value0}}'s definition and scope are past the review limit.",
  '용어 {{value0}}의 동의어·범위 보충 결과가 검토 한도를 초과했습니다. 항목을 줄인 뒤 다시 저장해 주세요.':
    "Term {{value0}}'s synonyms and scope additions are past the review limit. Reduce the items and save again.",
  '테이블명과 컬럼명이 있는 스키마 항목을 찾지 못했습니다.':
    'No schema entries with a table name and column name were found.',
  '스키마 선언의 원문 셀을 문서에서 확인하지 못했습니다.':
    'The source cell of a schema declaration could not be found in the document.',
  '스키마 선언의 인용 셀이 비어 있습니다.': 'The quoted cell of a schema declaration is empty.',
  'UTF-8 또는 CP949로 읽을 수 없는 파일입니다.': 'The file cannot be read as UTF-8 or CP949.',
  '비어 있는 파일입니다.': 'The file is empty.',
  'JSON 배열에 레코드가 없습니다.': 'The JSON array has no records.',
  '압축을 해제한 JSON 파일이 크기 상한을 넘었습니다.':
    'The uncompressed JSON file is past the size limit.',
  'JSON 레코드 하나가 크기 상한을 넘었습니다.': 'A JSON record is past the size limit.',
  'JSON에 {{value0}}자리 이상 이어진 숫자열이 있습니다. 문자열 안의 숫자열도 이 상한에 걸립니다.':
    'The JSON has a run of {{value0}} or more digits. Digit runs inside strings also count toward this limit.',
  'JSON 파일이 비어 있습니다.': 'The JSON file is empty.',
  'JSON 레코드 앞의 공백이 너무 깁니다.': 'The whitespace before a JSON record is too long.',
  'JSON 중첩 깊이가 상한을 넘었습니다.': 'The JSON nesting depth is past the limit.',
  'JSON에서 생성되는 행 수가 상한을 넘었습니다.':
    'The number of rows made from the JSON is past the limit.',
  '변환된 JSON 데이터가 임시 저장 상한을 넘었습니다.':
    'The converted JSON data is past the temporary storage limit.',
  'gzip 파일을 끝까지 읽지 못했습니다.': 'The gzip file could not be read to the end.',
  'JSON 필드 이름이 길이 상한을 넘었습니다.': 'A JSON field name is past the length limit.',
  '같은 JSON 객체에 중복된 필드 이름이 있습니다.': 'A JSON object has duplicate field names.',
  'JSON 또는 gzip을 끝까지 읽지 못했습니다. 파일 형식을 확인해 주세요.':
    'The JSON or gzip could not be read to the end. Check the file format.',
  'JSON에서 생성되는 테이블 수가 상한을 넘었습니다.':
    'The number of tables made from the JSON is past the limit.',
  'JSON 테이블의 컬럼 수가 상한을 넘었습니다.': 'A JSON table has more columns than the limit.',
  'JSON 파일의 전체 컬럼 수가 상한을 넘었습니다.':
    "The JSON file's total column count is past the limit.",
  'JSON의 각 레코드는 객체여야 합니다.': 'Each JSON record must be an object.',
  'JSON 레코드 하나의 값 개수가 상한을 넘었습니다.':
    'A JSON record has more values than the limit.',
  '테이블로 변환할 수 없는 JSON 값입니다.': 'This JSON value cannot be converted to a table.',
  '잘못된 Extended JSON 타입입니다: {{value0}}': 'Invalid Extended JSON type: {{value0}}',
  'JSON에는 유한한 숫자만 사용할 수 있습니다.': 'JSON can only use finite numbers.',
  '스코프의 테이블이 많아({{value0}}개) 엔진이 지킬 정책({{value1}}자)이 {{value2}}자를 넘습니다. 데이터베이스 단위로 넓히거나 테이블을 줄여 주세요.':
    'The scope has many tables ({{value0}}), so the policy the engine must enforce ({{value1}} characters) is over {{value2}} characters. Widen it to whole databases or reduce the tables.',
  'JSON 파일 준비를 시작하지 못했습니다.': 'The JSON file preparation could not be started.',
  'JSON 파일 준비에 실패했습니다.': 'The JSON file preparation failed.',
  // Document reading failures (UnsupportedDocument, extract, reading, document_pipeline, collections).
  '입력 지식 버전이 없는 가져오기입니다. 분석을 새로 시작하세요.':
    'This import has no input knowledge version. Start a new analysis.',
  '검토한 뒤 제안이나 지식이 바뀌었습니다.': 'The proposals or knowledge changed after the review.',
  '검토 전제가 바뀌었습니다.': "The review's premises changed.",
  '선택한 정의의 상태가 바뀌었습니다. 다시 확인하세요.':
    "The selected definition's state changed. Please check it again.",
  '같은 전제로 제외한 조합입니다. 제외 기억을 해제하세요.':
    'This combination was excluded on the same premises. Clear the exclusion memory.',
  '이 프로젝트는 음성·영상 받아쓰기를 끄고 있습니다. 프로젝트 설정에서 켜면 분석합니다.':
    'This project has audio and video transcription turned off. It is analyzed once it is turned on in the project settings.',
  '이 환경에서는 음성·영상을 받아쓸 수 없습니다.':
    'Audio and video cannot be transcribed in this environment.',
  '이 형식의 녹음은 받아쓸 수 없습니다. MP4, MP3, WAV, M4A, FLAC, WebM으로 올려 주세요.':
    'Recordings in this format cannot be transcribed. Upload MP4, MP3, WAV, M4A, FLAC or WebM.',
  '이 Office 형식에는 문서 변환기가 필요합니다.': 'This Office format needs a document converter.',
  '소스 {{value0}}가 없습니다.': 'Source {{value0}} does not exist.',
  '다시 분석하던 중 {{value0}}개 묶음이 실패해 이전 분석을 유지합니다. 다시 분석해 주세요.':
    '{{value0}} batches failed during the re-analysis, so the previous analysis is kept. Please analyze again.',
  'Office 원문 구조를 변환하지 못했습니다.':
    "The Office document's structure could not be converted.",
  '이 Office 문서의 변환을 완료하지 못했습니다.':
    'The conversion of this Office document could not be completed.',
  'Office 문서의 압축 해제 크기 또는 항목 수가 상한을 넘었습니다.':
    "The Office document's uncompressed size or entry count is past the limit.",
  'Office 파일을 열 수 없습니다.': 'The Office file cannot be opened.',
  '외부 XML 정의를 포함한 문서는 읽을 수 없습니다.':
    'Documents that contain external XML definitions cannot be read.',
  '문서에 읽을 글이 없습니다.': 'The document has no text to read.',
  'CSV 파일을 글로 읽지 못했습니다.': 'The CSV file could not be read as text.',
  '추출 결과를 읽지 못했습니다: {{value0}}': 'Could not read the extraction result: {{value0}}',
  '조각 {{value0}}의 {{value1}}자도 추출 결과가 출력 한도({{value2}} 토큰)를 넘어 더 나누지 못했습니다':
    'Even {{value1}} characters of piece {{value0}} gave an extraction result past the output limit ({{value2}} tokens), and it could not be split further',
  '추출 결과가 출력 한도({{value0}} 토큰)를 넘었습니다':
    'The extraction result passed the output limit ({{value0}} tokens)',
  'Word 문서에 읽을 내용이 없습니다.': 'The Word document has no content to read.',
  '{{value0}}: 이 형식은 조각으로 나눌 수 없습니다 ({{value1}}).':
    '{{value0}}: this format cannot be split into pieces ({{value1}}).',
  '슬라이드가 없습니다.': 'There are no slides.',
  '이미지의 픽셀 수가 상한을 넘었습니다.': "The image's pixel count is past the limit.",
  'PDF를 열 수 없습니다: {{value0}}': 'The PDF cannot be opened: {{value0}}',
  'Word 문서를 열 수 없습니다: {{value0}}': 'The Word document cannot be opened: {{value0}}',
  'PowerPoint 문서를 열 수 없습니다: {{value0}}':
    'The PowerPoint document cannot be opened: {{value0}}',
  'PDF 페이지 크기가 유효하지 않습니다.': 'The PDF page size is not valid.',
  '조각을 읽지 못했습니다: {{value0}}': 'Could not read the piece: {{value0}}',
  '읽기 결과가 출력 한도({{value0}} 토큰)를 넘었습니다':
    'The reading result passed the output limit ({{value0}} tokens)',
  '조각 {{value0}}의 {{value1}}자도 읽기 결과가 출력 한도({{value2}} 토큰)를 넘어 더 나누지 못했습니다':
    'Even {{value1}} characters of piece {{value0}} gave a reading result past the output limit ({{value2}} tokens), and it could not be split further',
  '시트에 읽을 내용이 없습니다.': 'The sheet has no content to read.',
  'Excel 문서를 열 수 없습니다: {{value0}}': 'The Excel document cannot be opened: {{value0}}',
  'Excel 문서의 시트 수가 상한을 넘었습니다.': 'The Excel document has more sheets than the limit.',
  'Excel 문서의 전체 셀 범위가 상한을 넘었습니다.':
    "The Excel document's total cell range is past the limit.",
  'Excel 시트의 행 또는 열 범위가 상한을 넘었습니다.':
    "An Excel sheet's row or column range is past the limit.",
  'Excel 문서의 셀 또는 행 수가 상한을 넘었습니다.':
    'The Excel document has more cells or rows than the limit.',
  'Excel의 한 셀에 담긴 내용이 상한을 넘었습니다.':
    'The content of one Excel cell is past the limit.',
  'Excel 문서의 텍스트 크기가 상한을 넘었습니다.':
    "The Excel document's text size is past the limit.",
  '분석에 실패했습니다.': 'The analysis failed.',
  // Evaluation runs, registration and the steward (evaluation_store/runs/import, evaluation_agent, conversation).
  '등록 초안이 변경되었습니다. 최신 내용을 다시 확인하세요.':
    'The registration draft changed. Check the latest content again.',
  '프로젝트나 개선 기록이 변경되었습니다.': 'The project or its improvement record changed.',
  '중단된 평가만 이어서 실행할 수 있습니다.': 'Only a stopped evaluation can be resumed.',
  '평가 결과가 바뀌었습니다. 다시 읽어 주세요.': 'The evaluation result changed. Please reload it.',
  '평가 결과를 찾을 수 없습니다.': 'The evaluation result could not be found.',
  '이 프로젝트에서 이미 평가가 실행 중입니다.': 'An evaluation is already running in this project.',
  '평가가 다른 요청에서 변경되었습니다. 다시 읽어 주세요.':
    'The evaluation was changed by another request. Please reload it.',
  '기준 질문이 변경되었거나 프로젝트의 1,000개 등록 한도에 도달했습니다.':
    'The reference questions changed, or the project reached its limit of 1,000.',
  '평가는 운영 산출물을 삭제하지 않습니다.': 'An evaluation does not delete production outputs.',
  '평가는 운영 산출물을 저장하지 않습니다.': 'An evaluation does not save production outputs.',
  '등록 대화를 찾을 수 없습니다.': 'The registration conversation could not be found.',
  '등록 초안이 바뀌었습니다. 최신 내용을 다시 확인하세요.':
    'The registration draft changed. Check the latest content again.',
  '앞의 작업을 마친 뒤 변경할 수 있습니다.': 'This can be changed once the previous task finishes.',
  '이 대화의 파일을 찾을 수 없습니다.': "This conversation's file could not be found.",
  '등록 작업이 취소되었거나 다른 요청에서 바뀌었습니다.':
    'The registration was cancelled or changed by another request.',
  '기준 초안이 바뀌었거나 이미 등록되었습니다.':
    'The reference draft changed or was already registered.',
  '등록 도우미는 기준 질문을 게시할 수 없습니다.':
    'The registration assistant cannot publish reference questions.',
  '선택한 초안이 바뀌었거나 확인할 내용이 남았습니다.':
    'The selected draft changed or still has items to check.',
  '이미 등록된 기준과 달라졌습니다. 기준 질문 목록에서 수정하세요.':
    'It now differs from the registered reference. Edit it in the reference question list.',
  '개선 기록이 변경되었습니다. 다시 읽어 주세요.':
    'The improvement record changed. Please reload it.',
  '프로젝트가 삭제되었습니다.': 'The project was deleted.',
  '평가는 학습 예시를 저장하지 않습니다.': 'An evaluation does not save learned examples.',
  '평가는 학습 예시를 삭제하지 않습니다.': 'An evaluation does not delete learned examples.',
  '평가 작업자가 상태를 기록하지 못하고 멈췄습니다(메모리·실행 시간 한도 등). 완료한 사례를 보존했고 남은 사례부터 이어서 실행할 수 있습니다.':
    'The evaluation worker stopped without recording its state (memory or run time limit, for example). Completed cases were kept, and the run can resume from the remaining cases.',
  '의도한 변화로 검토할 결과가 아닙니다.': 'This is not a result to review as an intended change.',
  '이 평가를 처리하던 실행 권한이 만료되었습니다.':
    'The run permission that was processing this evaluation has expired.',
  '다른 사람이 기준 질문을 수정했습니다. 다시 읽어 주세요.':
    'Someone else edited the reference questions. Please reload them.',
  '프로젝트에는 기준 질문을 1,000개까지 등록할 수 있습니다.':
    'A project can register up to 1,000 reference questions.',
  '이미 있는 평가입니다.': 'This evaluation already exists.',
  '기준 SQL의 물리 테이블을 소스 하나로 식별할 수 없습니다.':
    'The physical tables of the reference SQL cannot be identified with a single source.',
  '평가에서는 Ontop 비교를 하지 않습니다.': 'Evaluations do not compare with Ontop.',
  '평가는 지식을 저장하지 않습니다.': 'An evaluation does not save knowledge.',
  '평가 질문을 시작하지 못했습니다.': 'The evaluation question could not be started.',
  '평가의 질문은 평가 안에서 답합니다.':
    "An evaluation's questions are answered within the evaluation.",
  '다음 평가를 시작하지 못했습니다: {{value0}}':
    'The next evaluation could not be started: {{value0}}',
  '에이전트가 답을 끝내지 못했습니다.': 'The agent did not finish its answer.',
  '작성을 중지했습니다. 저장된 초안은 유지합니다.':
    'Drafting was stopped. The saved draft is kept.',
  '답이 너무 길어져 멈췄습니다. 범위를 좁혀 다시 물어 주세요.':
    'The answer became too long and stopped. Narrow the scope and ask again.',
  '정의를 정리하지 못했습니다. 다시 시도해 주세요.':
    'The definition could not be drafted. Please try again.',
  '{{value0}}: 정의에 쓴 개념 {{value1}}이(가) 없습니다':
    '{{value0}}: the concept {{value1}} used in the definition does not exist',
  '{{value0}}: 정의가 자기 자신을 거쳐 이어집니다':
    '{{value0}}: the definition leads back to itself',
  '개체의 이름이 비어 있습니다': 'The named thing has no name.',
  '{{value0}}: 없는 개념 {{value1}}': '{{value0}}: no concept {{value1}}',
  '{{value0}}: 정의에 쓴 관계 {{value1}}이(가) 없습니다':
    '{{value0}}: the relation {{value1}} used in the definition does not exist',
  '{{value0}}: 정의에 쓴 {{value1}}이(가) 없습니다':
    '{{value0}}: {{value1}} used in the definition does not exist',
  '없는 개체 {{value0}}': 'No named thing {{value0}}',
  '{{value0}}: 정의 {{value1}}이(가) 이 개체를 씁니다':
    '{{value0}}: the definition {{value1}} uses this named thing',
  '{{value0}}: 정의 {{value1}}이(가) 이 관계를 씁니다':
    '{{value0}}: the definition {{value1}} uses this relation',
  '{{value0}}: 정의를 읽을 수 없습니다 ({{value1}})':
    '{{value0}}: the definition cannot be read ({{value1}})',
  '{{value0}}: 이 정의는 기본 조건으로 쓸 수 없습니다':
    '{{value0}}: this definition cannot be used as a default filter',
  '개체 {{value0}}이(가) 속한 개념이 없습니다: {{value1}}':
    'The concept the named thing {{value0}} belongs to does not exist: {{value1}}',
  '{{value0}}: 정의 {{value1}}이(가) 이 개념을 씁니다':
    '{{value0}}: the definition {{value1}} uses this concept',
  '{{value0}}: 정의가 {{value1}}의 한 종류가 아닙니다':
    '{{value0}}: the definition is not a kind of {{value1}}',
  '{{value0}}: 정의한 개념은 다시 정의해서 바꿉니다':
    '{{value0}}: a defined concept is changed by defining it again',
  '정의 {{value0}}이(가) 쓰는 개념이 없습니다: {{value1}}':
    'The definition {{value0}} uses concepts that do not exist: {{value1}}',
  '{{value0}}: 정의가 서로 맞지 않습니다 ({{value1}})':
    '{{value0}}: the definition contradicts itself ({{value1}})',
  '지식이 방금 바뀌었습니다. 다시 시도해 주세요.': 'The knowledge just changed. Please try again.',
  '그 버전에는 삭제한 소스의 테이블이 있어 되돌릴 수 없습니다. 소스를 다시 연결해 분석하거나 더 최근 버전을 고르세요.':
    'That version has tables of a deleted source, so it cannot be restored. Connect and analyze the source again, or choose a more recent version.',
  '복사해 온 소스는 아직 여기서 지울 수 없습니다. 관리자에게 요청해 주세요.':
    'A copied source cannot be deleted here yet. Please ask an administrator.',
  '업로드한 파일을 지우려면 데이터 레이크 설정이 필요합니다.':
    'Deleting uploaded files needs the data lake to be configured.',
  '이 소스를 분석하는 중입니다. 끝난 뒤 다시 시도해 주세요.':
    'This source is being analyzed. Please try again when it finishes.',
  '이 설치에서는 Knoria가 연결을 만들지 않습니다.':
    'This installation does not make connections itself.',
  '연결을 찾을 수 없습니다.': 'The connection was not found.',
  'Knoria가 만든 DB 연결을 지우는 중입니다. 몇 분 뒤 다시 지워 주세요.':
    'Removing the DB connections Knoria made. Please delete again in a few minutes.',
  '연결이 아직 준비되지 않았습니다.': 'The connection is not ready yet.',
  '이 연결은 이미 다른 소스로 저장되었습니다.':
    'This connection is already saved as another source.',
  '이 연결에 없는 스키마입니다: {{value0}}': 'Schemas this connection does not have: {{value0}}',
  '볼 수 있는 행이 정해지지 않은 테이블이라 읽지 않습니다.':
    'This table is not read: which of its rows you may see is not set.',
  '행 범위에는 볼 수 있는 값이 하나 이상 있어야 합니다.':
    'A row scope needs at least one value that may be seen.',
  '행 범위는 개념이나 테이블 중 하나로 정합니다.':
    'Set a row scope by either a concept or a table, not both.',
  '지식에 키가 없는 개념입니다: {{value0}}':
    'The knowledge holds no key for this concept: {{value0}}',
  '지식에 없는 이름입니다: {{value0}}.{{value1}}':
    'Not a name the knowledge holds: {{value0}}.{{value1}}',
  '이 카드를 만든 뒤 대상 항목이 바뀌었습니다. 다시 분석해 카드를 새로 받거나, 지식 편집에서 직접 고치세요.':
    'The item changed after this card was made. Analyze again for a new card, or fix it in the knowledge editor.',
  '이 결정은 이미 지금 원천에 적용되었거나 다시 결정되었습니다.':
    'This decision already applies to the current source, or was decided again.',
  '사라졌던 값이 다시 있거나 이 항목이 더 이상 그 값을 가리키지 않습니다.':
    'The values that were gone are back, or this item no longer points at them.',
  '{{value0}}: JSON 파일로는 CSV 테이블을 다시 가져올 수 없습니다.':
    '{{value0}}: a CSV table cannot be imported again from a JSON file.',
  '이 소스에 없는 테이블입니다: {{value0}}': 'This source has no such table: {{value0}}',
  '{{value0}}: 소수 컬럼의 자릿수를 재지 않았습니다.':
    "{{value0}}: the decimal column's digits were not measured.",
  'JSON 숫자는 decimal로 바꿀 수 없습니다. double을 쓰세요.':
    'A JSON number cannot be made decimal. Use double.',
  '처음 올린 파일의 보존 기간(7일)이 지나 다시 읽을 수 없습니다. 같은 파일을 다시 올려 미리보기한 뒤, 그 업로드로 다시 가져오세요.':
    'The file first uploaded is past its 7 days and cannot be read again. Upload the same file again, preview it, and re-import with that upload.',
  'JSON 파일의 숫자는 지금도 double로 가져오므로 바뀌는 것이 없습니다.':
    'Numbers in a JSON file are still imported as double, so nothing changes.',
  "가져오지 못한 테이블입니다. '다시 시도'로 가져오세요.":
    'This table was never imported. Import it with the retry first.',
  '{{value0}}: 파일의 컬럼이 처음 가져온 때와 다릅니다 (전에는 {{value1}}).':
    "{{value0}}: the file's columns differ from those first imported (they were {{value1}}).",
  '이 답은 모든 행을 이미 보여 줍니다.': 'This answer already shows every row.',
  '정한 개수나 가장 최근 행만 고른 답이라 전체 결과를 따로 만들지 않습니다.':
    'This answer chose a set number of rows, or only the newest, so there is no fuller result to prepare.',
  '이 답의 SQL로 모든 행을 빠짐없이 다시 조회할 수 있다고 확인하지 못해 전체 결과를 만들지 않습니다.':
    "We could not confirm that running this answer's SQL again returns every row, so the full result is not prepared.",
  '화면과 같은 열과 이름으로 만들 수 있다고 확인하지 못해 전체 결과를 만들지 않습니다.':
    'We could not confirm that the full result would have the same columns and names as the screen, so it is not prepared.',
  '결과가 1,000,000행이나 1GB를 넘어 파일로 만들지 않습니다. 기간이나 조건을 좁혀 다시 물어 주세요.':
    'The result is over 1,000,000 rows or 1 GB, so no file is made. Narrow the period or the conditions and ask again.',
  '지금 권한과 지식으로는 이 답의 전체 결과를 다시 조회할 수 없습니다.':
    'The full result of this answer cannot be read again with your current access and the current knowledge.',
  '데이터를 너무 많이 읽어 조회를 멈췄습니다. 기간이나 조건을 좁혀 다시 물어 주세요.':
    'The query was stopped because it read too much data. Narrow the period or the conditions and ask again.',
  '정해진 시간 안에 끝나지 않아 조회를 멈췄습니다. 기간이나 조건을 좁혀 다시 물어 주세요.':
    'The query was stopped because it did not finish in time. Narrow the period or the conditions and ask again.',
  '전체 결과를 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요.':
    'The full result could not be prepared. Try again in a moment.',
  '답이 나온 질문만 전체 결과를 받을 수 있습니다.':
    'Only a question that was answered has a full result to download.',
  '열 이름의 수가 답의 열과 다릅니다.':
    "The number of column titles differs from the answer's columns.",
  '이 답이 뺀 행을 그대로 빼고 다시 조회할 수 있다고 확인하지 못했습니다.':
    'We could not confirm that the rows this answer left out would be left out again.',
} satisfies Record<keyof typeof ko, string>;
