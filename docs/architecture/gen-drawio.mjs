// Converts the data arrays inside aws-architecture-draft.html into a
// standard draw.io (mxgraph.aws4) file that Design Inspector can open.
// Usage: node gen-drawio.mjs <input.html> <output.drawio> [dark-en]
//   dark-en: black background, white text, English labels and notes.
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

const htmlPath = process.argv[2];
const outPath = process.argv[3];
// 'dark-en': dark theme + Korean->English translation + built-in EN notes
// 'dark'   : dark theme, labels and notes taken from the HTML as-is
const mode = process.argv[4];
const dark = mode === 'dark-en' || mode === 'dark';
const translate = mode === 'dark-en';
const html = readFileSync(htmlPath, 'utf8');
// Official AWS icons (<glyph>.svg) beside the HTML; a glyph without one falls back to mxgraph.aws4.
const ICON_DIR = join(dirname(htmlPath), 'icons');

// Page size from the svg tag; notes panel geometry from its rx:6 rect.
const svgM = html.match(/<svg id="cv" width="(\d+)" height="(\d+)"/);
const [pageW, pageH] = svgM ? [+svgM[1], +svgM[2]] : [2860, 1720];
const notesM = html.match(/el\('rect', \{ x: (\d+), y: (\d+), width: (\d+), height: (\d+), rx: 6/);
const notesGeo = notesM ? notesM.slice(1, 5).map(Number) : [2440, 90, 350, 1530];
const titleM = html.match(/title\.textContent = '([^']+)'/);
const titleText = titleM ? titleM[1] : 'Architecture (draft)';

function source(name) {
  const m = html.match(new RegExp(`const ${name} = (\\[[\\s\\S]*?\\n\\]);`));
  if (!m) throw new Error(`cannot extract ${name}`);
  return m[1];
}
// A data file may build its nodes with a helper (const B = ...) and derive
// edges from NODE_LIST; both are made available when the arrays are evaluated.
const helperM = html.match(/^const B = .*$/m);
const helper = helperM ? helperM[0] + '\n' : '';
const extract = (name, prelude = '') => new Function(prelude + 'return ' + source(name))();
const GROUPS = extract('GROUPS');
const NODE_LIST = extract('NODE_LIST', helper);
const EDGES = extract('EDGES', helper + `const NODE_LIST = ${source('NODE_LIST')};\n`);
const BADGES = extract('BADGES');
const extraM = html.match(/const CAT_EXTRA = (\{[^\n]*\});/);
const CAT_EXTRA = extraM ? new Function('return ' + extraM[1])() : {};
// Builder helpers (e.g. B(...)) are evaluated with the arrays when present.


const CAT = {
  compute: '#ED7100', storage: '#7AA116', db: '#C925D1', integ: '#E7157B',
  ml: '#01A88D', sec: '#DD344C', net: '#8C4FFF', ana: '#8C4FFF', user: '#232F3E',
  ext: '#37475A', mgmt: '#E7157B',
};
Object.assign(CAT, CAT_EXTRA);
const ICON = {
  lambda: 'lambda', s3: 's3', s3tables: 's3', ddb: 'dynamodb', apigw: 'api_gateway',
  cf: 'cloudfront', cognito: 'cognito', oss: 'elasticsearch_service', athena: 'athena',
  neptune: 'neptune', bedrock: 'bedrock', agent: 'bedrock', memory: 'bedrock',
  gateway: 'bedrock', browser: 'bedrock', scheduler: 'eventbridge', sagemaker: 'sagemaker',
  fargate: 'fargate', sfn: 'step_functions', glue: 'glue', nat: 'vpc', sns: 'sns',
  cw: 'cloudwatch_2', eventbridge: 'eventbridge', waf: 'waf',
  sqs: 'sqs', kms: 'key_management_service', secrets: 'secrets_manager', codedeploy: 'codedeploy',
  cloudmap: 'cloud_map', xray: 'xray', layer: 'lambda', ssm: 'systems_manager', igw: 'vpc', vpce: 'vpc',
};
// Korean -> English label translations for the dark-en variant
const EN = {
  'OIDC 로그인': 'OIDC login',
  'Presigned PUT (엑셀·메뉴표)': 'Presigned PUT (Excel / menu chart)',
  'InvokeAgentRuntime (스트리밍 채팅)': 'InvokeAgentRuntime (streaming chat)',
  '온보딩 인터뷰 (Invoke)': 'Onboarding interview (Invoke)',
  '관리자: KG SFN 기동': 'Admin: start KG SFN',
  '관리자: 예측 재학습 SFN': 'Admin: forecast retrain SFN',
  '검색': 'search',
  'prompts·board presigned': 'prompts / board presigned',
  '이벤트': 'put events',
  '그룹 분할': 'split groups',
  'vision 표 추출': 'vision table extract',
  'result.json 저장': 'save result.json',
  'parse_jobs 상태': 'parse_jobs status',
  '푸시': 'push',
  '세션 기억': 'session memory',
  '주간 구성 위임': 'delegate weekly compose',
  'InvokeModel (전 런타임)': 'InvokeModel (all runtimes)',
  '크롤링': 'crawl',
  'SPARQL (KG 조회)': 'SPARQL (KG query)',
  '하이브리드 검색 (oss-svc)': 'hybrid search (oss-svc)',
  '식수 예측 추론': 'headcount inference',
  '벌크 로드 잡': 'bulk load job',
  '검증 쿼리': 'validation query',
  '피처 적재': 'write features',
  'Pipeline 실행': 'run pipeline',
  '모델': 'model',
  'run 기록 후 크롤': 'record run, then crawl',
  'InvokeAgentRuntime (동기 ≤14분)': 'InvokeAgentRuntime (sync ≤14 min)',
  '원문 dump': 'raw dump',
  'Nova-2 임베딩': 'Nova-2 embedding',
  '(영양사)': '(dietitian)',
  '(ops 테이블 ×15)': '(ops tables ×15)',
};
const tr = (s) => (translate && s ? EN[s] || s : s);
const T = dark
  ? { nodeFont: '#FFFFFF', edgeStroke: '#C9CDD2', edgeFont: '#E8EAED', labelBg: '#000000',
      notesFill: '#1A1A1A', notesFont: '#F0E6C8', titleFont: '#FFFFFF', userFill: '#FFFFFF',
      awsCloudColor: '#D5DBDB', background: '#000000' }
  : { nodeFont: '#232F3E', edgeStroke: '#545B64', edgeFont: '#37475a', labelBg: '#ffffff',
      notesFill: '#FFF7DC', notesFont: '#3b3b22', titleFont: '#232F3E', userFill: '#232F3E',
      awsCloudColor: null, background: null };

const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
  .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const label = (n) => {
  let v = `<b>${esc(n.label).replace(/\n/g, '<br>')}</b>`;
  if (n.sub) v += `<br><i style="font-size:10px">${esc(tr(n.sub)).replace(/\n/g, '<br>')}</i>`;
  return esc(v); // value attr holds the HTML markup XML-escaped once
};
const NODE_BY_ID = Object.fromEntries(NODE_LIST.map((n) => [n.id, n]));
const frac = (side, off, n) => {
  // Offsets are pixels; a box's side is its own size, an icon's is 60.
  const size = n && n.box ? (side === 'l' || side === 'r' ? n.box[1] : n.box[0]) : 60;
  const f = 0.5 + (off || 0) / size;
  if (side === 'l') return { x: 0, y: f };
  if (side === 'r') return { x: 1, y: f };
  if (side === 't') return { x: f, y: 0 };
  return { x: f, y: 1 };
};

const cells = [];
let eid = 0;

// Background rect (some draw.io hosts ignore the model background attr)
if (dark) {
  cells.push(`<mxCell id="bgrect" value="" style="rounded=0;whiteSpace=wrap;html=1;fillColor=#000000;strokeColor=none;" vertex="1" parent="1"><mxGeometry x="0" y="0" width="${pageW}" height="${pageH}" as="geometry"/></mxCell>`);
}

// Groups (plain rects, behind everything)
for (const g of GROUPS) {
  const color = g.color === '#232F3E' && T.awsCloudColor ? T.awsCloudColor : g.color;
  cells.push(`<mxCell id="grp${eid++}" value="${esc(g.label)}" style="rounded=0;whiteSpace=wrap;html=1;fillColor=none;strokeColor=${color};strokeWidth=2;${g.dash ? 'dashed=1;dashPattern=7 5;' : 'dashed=0;'}verticalAlign=top;align=left;fontStyle=1;fontSize=14;fontColor=${color};spacing=8;" vertex="1" parent="1"><mxGeometry x="${g.x}" y="${g.y}" width="${g.w}" height="${g.h}" as="geometry"/></mxCell>`);
}

// Edges
for (const e of EDGES) {
  const ex = frac(e.fs || 'r', e.fo, NODE_BY_ID[e.f]);
  const en = frac(e.ts || 'l', e.to, NODE_BY_ID[e.t]);
  const pts = (e.via || []).map(([x, y]) => `<mxPoint x="${x}" y="${y}"/>`).join('');
  const style = `edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;strokeColor=${T.edgeStroke};strokeWidth=1.5;fontSize=11;fontColor=${T.edgeFont};labelBackgroundColor=${T.labelBg};endArrow=block;endFill=1;${e.dash ? 'dashed=1;' : ''}exitX=${ex.x};exitY=${ex.y};exitDx=0;exitDy=0;entryX=${en.x};entryY=${en.y};entryDx=0;entryDy=0;`;
  // A label with a fixed position (la) becomes its own text cell, so it lands where the HTML put it.
  const inline = e.label && !e.la;
  cells.push(`<mxCell id="e${eid++}" value="${inline ? esc(tr(e.label)) : ''}" style="${style}" edge="1" parent="1" source="${e.f}" target="${e.t}"><mxGeometry relative="1" as="geometry">${pts ? `<Array as="points">${pts}</Array>` : ''}</mxGeometry></mxCell>`);
  if (e.label && e.la) {
    const w = Math.max(40, tr(e.label).length * 6.4 + 10);
    cells.push(`<mxCell id="el${eid++}" value="${esc(tr(e.label))}" style="text;html=1;align=center;verticalAlign=middle;fontSize=11;fontColor=${T.edgeFont};labelBackgroundColor=${T.labelBg};" vertex="1" parent="1"><mxGeometry x="${e.la[0] - w / 2}" y="${e.la[1] - 13}" width="${w}" height="18" as="geometry"/></mxCell>`);
  }
}

// Nodes
for (const n of NODE_LIST) {
  const fill = CAT[n.cat];
  let style;
  if (n.box) {
    const [w, h] = n.box;
    const lines = n.label.split('\n').map((ln, i) => (i === 0 ? `<b>${esc(ln)}</b>` : esc(ln)));
    style = `rounded=1;whiteSpace=wrap;html=1;fillColor=${fill};strokeColor=#879596;fontColor=#FFFFFF;fontSize=12;`;
    cells.push(`<mxCell id="${n.id}" value="${esc(lines.join('<br>'))}" style="${style}" vertex="1" parent="1"><mxGeometry x="${n.x - w / 2}" y="${n.y - h / 2}" width="${w}" height="${h}" as="geometry"/></mxCell>`);
    continue;
  }
  if (n.glyph === 'user' && !existsSync(join(ICON_DIR, 'user.svg'))) {
    style = `sketch=0;outlineConnect=0;fontColor=${T.nodeFont};gradientColor=none;fillColor=${T.userFill};strokeColor=none;dashed=0;verticalLabelPosition=bottom;verticalAlign=top;align=center;html=1;fontSize=12;fontStyle=1;aspect=fixed;pointerEvents=1;shape=mxgraph.aws4.user;`;
  } else if (existsSync(join(ICON_DIR, `${n.glyph}.svg`))) {
    // The official AWS icon inlined as an SVG image, the way Design Inspector stores
    // its own icons (its draw.io 10 lacks the newer mxgraph.aws4 resource icons).
    const b64 = readFileSync(join(ICON_DIR, `${n.glyph}.svg`)).toString('base64');
    style = `shape=image;verticalLabelPosition=bottom;verticalAlign=top;aspect=fixed;imageAspect=0;image=data:image/svg+xml,${b64};html=1;fontColor=${T.nodeFont};fontSize=12;labelBackgroundColor=${T.labelBg};`;
  } else {
    style = `sketch=0;points=[[0,0,0],[0.25,0,0],[0.5,0,0],[0.75,0,0],[1,0,0],[0,1,0],[0.25,1,0],[0.5,1,0],[0.75,1,0],[1,1,0],[0,0.25,0],[0,0.5,0],[0,0.75,0],[1,0.25,0],[1,0.5,0],[1,0.75,0]];outlineConnect=0;fontColor=${T.nodeFont};gradientColor=none;fillColor=${fill};strokeColor=#ffffff;dashed=0;verticalLabelPosition=bottom;verticalAlign=top;align=center;html=1;fontSize=12;fontStyle=0;aspect=fixed;shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.${ICON[n.glyph]};`;
  }
  cells.push(`<mxCell id="${n.id}" value="${label(n)}" style="${style}" vertex="1" parent="1"><mxGeometry x="${n.x - 30}" y="${n.y - 30}" width="60" height="60" as="geometry"/></mxCell>`);
}

// Badges
for (const b of BADGES) {
  cells.push(`<mxCell id="bg${eid++}" value="${b.n}" style="ellipse;whiteSpace=wrap;html=1;fillColor=#FBEAA0;strokeColor=#D9B43C;fontStyle=1;fontSize=14;fontColor=#7a5d00;" vertex="1" parent="1"><mxGeometry x="${b.x - 13}" y="${b.y - 13}" width="26" height="26" as="geometry"/></mxCell>`);
}

// Notes panel
const NOTES_EN = `
<b>1. Auth &amp; Hosting</b><br>
- Cognito User Pool (OIDC) + Identity Pool &#8594; every call SigV4-signed<br>
- CloudFront (+WAF) &#8594; static SPA on S3 (React 19 + Vite)<br><br>
<b>2. Upload &amp; Ingest (1)</b><br>
- Presigned PUT &#8594; uploads S3 &#8594; S3 Event &#8594; ingest Lambda (Docker) &#8594; S3 Tables (Iceberg, 25 SAP master/tx tables) / Athena<br>
- POST /parse-jobs &#8594; SFN: parse-read &#8594; Distributed Map (parse-map &#215;N, Claude vision) &#8594; parse-merge &#8594; result.json<br><br>
<b>3. App API (2)</b><br>
- API GW HTTP (IAM) &#8594; app-api &#8594; ddb-svc / oss-svc / event-svc dispatch, presigned URLs, prompts/board admin<br>
- Admin UI starts KG / forecast pipelines (SFN)<br><br>
<b>4. Realtime (3)</b><br>
- DDB Streams (parse_jobs, plan_drafts, menu_plan_snapshot, forecast_runs) &#8594; ws-broker &#8594; WebSocket push<br>
- ws-handlers keeps connection state via ddb-svc<br><br>
<b>5. AgentCore (4)</b><br>
- 4 runtimes: Dietitian (+Memory, MCP), Compose (one-shot weekly menu composer, streamed delegation), Onboarding (+Memory), TrendCrawler (+Browser)<br>
- MCP Gateway (IAM) &#8594; kg-mcp (alt recommend, constraint check, corner history, headcount forecast), trend-mcp (trend search)<br>
- Models: Claude Sonnet 4.6 / Nova-2 Multimodal Embeddings<br><br>
<b>6. KG Pipeline</b><br>
- kg-etl-svc single Docker Lambda, action dispatch: Stage A.1 canonical (silver) &#8594; Stage B gold TTL &#8594; Neptune Bulk Load &#8594; SHACL Validator<br>
- Neptune Serverless (VPC); SPARQL via kg-query-service<br>
- Neptune Analytics + embeddings &#8594; OSS entities/recipes indices<br><br>
<b>7. Headcount Forecast</b><br>
- graph signals (parallel) &#8594; features &#8594; SageMaker Pipeline (LightGBM v1/v2, GraphSAGE) &#8594; promote/evaluate<br>
- Inference: forecast-infer + graphsage-preview (what-if)<br><br>
<b>8. Trend Crawler (5)</b><br>
- EventBridge Scheduler (cron) &#8594; SFN &#8594; crawl-invoker &#8594; TrendCrawler runtime: Browser crawl &#8594; raw S3 dump &#8594; Nova embedding &#8594; trends-search upsert<br>
- Categories: ingredient prices, recalls, hygiene issues
`;
let notes = NOTES_EN;
if (!translate) {
  const nm = html.match(/const NOTES_HTML = `\n?([\s\S]*?)`;/);
  if (nm) {
    notes = nm[1]
      .replace(/<div[^>]*>/, '').replace(/<\/div>\s*$/, '')
      .replace(/<b style="font-size:13px">/g, '<b>');
  }
}
cells.push(`<mxCell id="notes" value="${esc(notes)}" style="rounded=1;whiteSpace=wrap;html=1;fillColor=${T.notesFill};strokeColor=#D9B43C;align=left;verticalAlign=top;spacing=12;fontSize=11;fontColor=${T.notesFont};" vertex="1" parent="1"><mxGeometry x="${notesGeo[0]}" y="${notesGeo[1]}" width="${notesGeo[2]}" height="${notesGeo[3]}" as="geometry"/></mxCell>`);
cells.push(`<mxCell id="title" value="${esc(`<b>${titleText}</b>`)}" style="text;html=1;fontSize=15;fontColor=${T.titleFont};align=left;" vertex="1" parent="1"><mxGeometry x="100" y="${pageH - 40}" width="700" height="30" as="geometry"/></mxCell>`);

const bgAttr = T.background ? ` background="${T.background}"` : '';
const xml = `<mxfile host="app.diagrams.net" type="device">
  <diagram id="aws-arch" name="AWS Architecture">
    <mxGraphModel dx="1400" dy="800" grid="0" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="${pageW}" pageHeight="${pageH}" math="0" shadow="0"${bgAttr}>
      <root>
        <mxCell id="0"/>
        <mxCell id="1" parent="0"/>
        ${cells.join('\n        ')}
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>`;
writeFileSync(outPath, xml);
console.log(`wrote ${outPath}: ${NODE_LIST.length} nodes, ${EDGES.length} edges, ${GROUPS.length} groups${dark ? ' (dark-en)' : ''}`);
