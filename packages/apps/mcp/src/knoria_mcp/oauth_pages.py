"""Small server-rendered consent pages: no third-party script, token storage or inline JS."""

import html
import secrets
from urllib.parse import urlsplit

from starlette.responses import HTMLResponse

from knoria_mcp.oauth_login import LoginFlow

TEXT = {
    "ko": {
        "unverified": "확인되지 않은 앱",
        "unverified_hint": "앱이 직접 등록한 이름입니다. Knoria가 제공자를 확인하지 않았습니다.",
        "cimd": "등록 출처: 외부 HTTPS 메타데이터",
        "dcr": "등록 출처: 동적 클라이언트 등록",
        "title": "Knoria에 연결",
        "scope": "프로젝트 접근 범위",
        "login": "이 앱에 연결하기 위해 로그인",
        "explain": "로그인한 뒤 이 앱에서 사용할 프로젝트를 선택합니다.",
        "account": "로그인한 계정",
        "callback": "돌아갈 주소",
        "current": "현재 프로젝트만",
        "selected": "여러 프로젝트 선택",
        "all": "전체 프로젝트",
        "all_hint": "현재와 앞으로 이 계정에 접근 권한이 있는 모든 프로젝트를 포함합니다.",
        "limited": "선택한 프로젝트만 사용할 수 있으며, 기존 계정 권한도 그대로 적용됩니다.",
        "choose": "프로젝트를 선택하세요",
        "allow": "허용하고 연결",
        "cancel": "취소",
        "manage": "내 연결 관리",
        "limit": "활성 연결은 계정당 50개까지 만들 수 있습니다. 사용하지 않는 연결을 철회하세요.",
        "failed": "연결을 완료하지 못했습니다. 외부 앱에서 다시 연결을 시작해 주세요.",
        "scope_failed": "접근할 수 있는 프로젝트를 선택해 주세요.",
        "restart": "Knoria로 돌아가기",
        "local": "이 기기의 앱으로 돌아갑니다. 앱 이름만으로 실행 파일이 확인된 것은 아닙니다.",
    },
    "en": {
        "unverified": "Unverified app",
        "unverified_hint": (
            "This name was supplied by the app. Knoria has not verified its publisher."
        ),
        "cimd": "Registration source: external HTTPS metadata",
        "dcr": "Registration source: dynamic client registration",
        "title": "Connect to Knoria",
        "scope": "Project access",
        "login": "Sign in to connect this app",
        "explain": "After signing in, choose the projects this app can use.",
        "account": "Signed-in account",
        "callback": "Return address",
        "current": "Current project only",
        "selected": "Choose several projects",
        "all": "All projects",
        "all_hint": "Includes every project this account can access now or gains access to later.",
        "limited": "Only selected projects are available. Existing permissions still apply.",
        "choose": "Choose a project",
        "allow": "Allow and connect",
        "cancel": "Cancel",
        "manage": "Manage my connections",
        "limit": "You can have up to 50 active connections. Revoke a connection you no longer use.",
        "failed": "The connection could not be completed. Start connecting again from your app.",
        "scope_failed": "Choose projects you have permission to access.",
        "restart": "Return to Knoria",
        "local": "Returns to a local app. The displayed name does not verify the executable.",
    },
    "ja": {
        "unverified": "未確認のアプリ",
        "unverified_hint": "この名前はアプリが登録したものです。Knoriaは提供元を確認していません。",
        "cimd": "登録元: 外部HTTPSメタデータ",
        "dcr": "登録元: 動的クライアント登録",
        "title": "Knoriaに接続",
        "scope": "プロジェクトのアクセス範囲",
        "login": "このアプリを接続するためにログイン",
        "explain": "ログイン後、このアプリで使用するプロジェクトを選択します。",
        "account": "ログイン中のアカウント",
        "callback": "戻り先",
        "current": "現在のプロジェクトのみ",
        "selected": "複数のプロジェクトを選択",
        "all": "すべてのプロジェクト",
        "all_hint": "現在と今後アクセスできるすべてのプロジェクトを含みます。",
        "limited": "選択したプロジェクトのみ使用できます。既存のアカウント権限も適用されます。",
        "choose": "プロジェクトを選択",
        "allow": "許可して接続",
        "cancel": "キャンセル",
        "manage": "接続を管理",
        "limit": "接続は50件までです。不要な接続を取り消してください。",
        "failed": "接続を完了できませんでした。アプリから接続をやり直してください。",
        "scope_failed": "アクセス権のあるプロジェクトを選択してください。",
        "restart": "Knoriaに戻る",
        "local": "このデバイスのアプリに戻ります。表示名は実行ファイルの確認を意味しません。",
    },
}

STYLE = """
:root{
color-scheme:dark;
font-family:system-ui,
sans-serif;
color:#dce8eb;
background:#101719}

*{
box-sizing:border-box}
body{
margin:0;
min-height:100svh;
display:grid;
place-items:center;
padding:20px;

background:radial-gradient(ellipse at 40% 20%,
#29454b66,
transparent 60%),
#101719}

main{
width:min(660px,
100%);
max-height:calc(100svh - 40px);
overflow:auto;
padding:28px;
border-radius:22px;

background:#263236aa;
border:1px solid #a8c1c33b;
box-shadow:0 18px 70px #0006;
backdrop-filter:blur(24px)}

h1{
font-size:1.4rem;
margin:6px 0 22px}
.brand{
letter-spacing:.12em;
color:#a6c7ce}

p,
small{
line-height:1.6;
color:#b7c8cc}
.app{
font-size:1.1rem;
color:#e4eeee}

code{
overflow-wrap:anywhere;
font-size:.85rem}
form{
display:grid;
gap:18px}

fieldset{
border:1px solid #a0bdc12d;
border-radius:12px;
padding:16px}

legend{
padding:0 6px}
label{
display:flex;
gap:10px;
align-items:center;
padding:8px 0;
cursor:pointer}

input{
accent-color:#a8cbd2}
select,
button{
font:inherit;
padding:11px;
border-radius:10px}

select{
width:100%;
background:#152024;
color:inherit;
border:1px solid #a0bdc150}

.projects{
max-height:200px;
overflow:auto;
margin-top:12px}
.actions{
display:flex;
gap:12px;
flex-wrap:wrap}

button{
border:1px solid #a0bdc155;
background:#324d56;
color:#edf6f7;
cursor:pointer}

button.primary{
background:#476b77;
flex:1}
button:hover{
filter:brightness(1.15)}

button:focus-visible,
a:focus-visible,
input:focus-visible,
select:focus-visible{
outline:2px solid #b4dae4;
outline-offset:3px}

a{
color:#b7d8e1}
.alert{
background:#55312c55;
border:1px solid #d5997a66;
padding:12px;
border-radius:10px}

.multiple-projects,
.all-hint{
display:none}

form:has(input[value=selected]:checked) .multiple-projects{
display:block}

form:has(input[value=all]:checked) .all-hint{
display:block}

form:has(input[value=selected]:checked) .current-project,
form:has(input[value=all]:checked) .current-project{
display:none}

@media(max-width:480px){
body{
padding:12px}
main{
padding:20px;
max-height:calc(100svh - 24px)}
}

"""


def escape(value: str) -> str:
    return html.escape(value, quote=True)


def document(
    body: str,
    origin: str,
    *,
    language: str = "en",
    destinations: tuple[str, ...] = (),
    status: int = 200,
) -> HTMLResponse:
    nonce = secrets.token_urlsafe(24)
    origins = []
    for destination in destinations:
        parsed = urlsplit(destination)
        origins.append(f"{parsed.scheme}://{parsed.netloc}")
    response = HTMLResponse(
        f'<!doctype html><html lang="{escape(language)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Knoria</title><style nonce="{nonce}">{STYLE}</style></head>'
        f'<body><main><div class="brand">KNORIA</div>{body}</main></body></html>',
        status_code=status,
    )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                f"style-src 'nonce-{nonce}'; form-action 'self' {' '.join(origins)}"
            ).rstrip(),
        }
    )
    return response


def consent_page(
    flow: LoginFlow,
    raw_flow: str,
    csrf: str,
    projects: list[tuple[str, str]],
    origin: str,
    cognito_domain: str,
    *,
    error: str | None = None,
    status: int = 200,
    start_nonce: str | None = None,
) -> HTMLResponse:
    t = TEXT[flow.language]
    callback = urlsplit(flow.redirect_uri)
    metadata_origin = urlsplit(flow.client_id).netloc
    body = (
        f'<h1>{t["title"]}</h1><p class="app"><bdi>{escape(flow.client_name)}</bdi></p>'
        + (f"<p>{escape(metadata_origin)}</p>" if metadata_origin else "")
        + f"<small>{t['callback']}: <code>{escape(flow.redirect_uri)}</code></small>"
    )
    if flow.client_source != "first_party":
        body += (
            f'<div class="alert"><strong>{t["unverified"]}</strong>'
            f"<p>{t['unverified_hint']}</p><small>{t[flow.client_source]}</small></div>"
        )
    if callback.hostname in {"127.0.0.1", "::1", "localhost"}:
        body += f"<p>{t['local']}</p>"
    if error:
        body += f'<p class="alert" role="alert">{t[error]}</p>'
    if flow.owner:
        body += f"<p>{t['account']}: <strong>{escape(flow.owner_label or flow.owner)}</strong></p>"
    body += (
        f'<form method="post" action="{escape(origin)}/oauth/mcp/consent">'
        f'<input type="hidden" name="flow" value="{escape(raw_flow)}">'
        f'<input type="hidden" name="csrf" value="{escape(csrf)}">'
    )
    if flow.stage == "start" and start_nonce:
        body += f'<input type="hidden" name="start_nonce" value="{escape(start_nonce)}">'
    if flow.stage in {"start", "login"}:
        body += (
            f'<p>{t["explain"]}</p><div class="actions">'
            f'<button class="primary" name="action" value="login">{t["login"]}</button>'
        )
    else:
        options = f'<option value="">{t["choose"]}</option>'
        choices = ""
        for identifier, name in projects:
            chosen = " selected" if identifier == flow.project_hint else ""
            options += f'<option value="{escape(identifier)}"{chosen}>{escape(name)}</option>'
            choices += (
                f'<label><input type="checkbox" name="project_ids" value="{escape(identifier)}">'
                f"<span>{escape(name)}</span></label>"
            )
        body += f"""
<fieldset><legend>{t["scope"]}</legend>
<label><input type="radio" name="mode" value="current" checked>{t["current"]}</label>
<div class="current-project">
<select name="current_project" aria-label="{t["choose"]}">{options}</select></div>
<label><input type="radio" name="mode" value="selected">{t["selected"]}</label>
<div class="multiple-projects projects">{choices}</div>
<label><input type="radio" name="mode" value="all">{t["all"]}</label>
<p class="all-hint">{t["all_hint"]}</p><p>{t["limited"]}</p>
</fieldset><a href="{escape(origin)}/connections" target="_blank" rel="noopener">{t["manage"]}</a>
<div class="actions"><button class="primary" name="action" value="approve">{t["allow"]}</button>
"""
    body += f'<button name="action" value="deny">{t["cancel"]}</button></div></form>'
    return document(
        body,
        origin,
        language=flow.language,
        destinations=(flow.redirect_uri, cognito_domain),
        status=status,
    )


def failure_page(origin: str, *, language: str = "en", status: int = 400) -> HTMLResponse:
    t = TEXT[language if language in TEXT else "en"]
    return document(
        f'<h1>{t["title"]}</h1><p role="alert">{t["failed"]}</p>'
        f'<a href="{escape(origin)}">{t["restart"]}</a>',
        origin,
        language=language,
        status=status,
    )
