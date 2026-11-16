"""Small server-rendered consent pages: no third-party script, token storage or inline JS."""

import html
import secrets
from urllib.parse import urlencode, urlsplit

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
        "step_signin": "로그인",
        "step_scope": "범위 선택",
        "step_done": "연결",
        "current_hint": "지금 작업 중인 프로젝트 하나만 사용합니다.",
        "selected_hint": "목록에서 이 앱이 사용할 프로젝트를 고릅니다.",
        "lang_label": "언어",
        "app_label": "연결을 요청한 앱",
        "secure_note": (
            "비밀번호는 이 앱에 전달되지 않습니다. 로그인은 Knoria 로그인 화면에서 진행됩니다."
        ),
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
        "step_signin": "Sign in",
        "step_scope": "Choose access",
        "step_done": "Connect",
        "current_hint": "Use only the project you are working in now.",
        "selected_hint": "Pick the projects this app can use from the list.",
        "lang_label": "Language",
        "app_label": "App requesting access",
        "secure_note": (
            "Your password is never shared with this app. You sign in on Knoria's own sign-in page."
        ),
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
        "step_signin": "ログイン",
        "step_scope": "範囲を選択",
        "step_done": "接続",
        "current_hint": "現在作業中のプロジェクトのみを使用します。",
        "selected_hint": "このアプリが使用するプロジェクトを一覧から選びます。",
        "lang_label": "言語",
        "app_label": "接続を求めているアプリ",
        "secure_note": (
            "パスワードがこのアプリに渡ることはありません。"
            "ログインはKnoriaのログイン画面で行います。"
        ),
    },
}

STYLE = """
:root{color-scheme:dark;--ink:#e6f1f2;--muted:#a9bdc1;--faint:#7f979c;--line:#b9d6da26;
--glass:#1b2a2ecc;--accent:#8fd3db;--accent-2:#5fb0bf;--warn:#f0b48a;
font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI","Apple SD Gothic Neo",
"Hiragino Sans","Noto Sans KR","Noto Sans JP",sans-serif;color:var(--ink);background:#0b1214}
*{box-sizing:border-box}
body{margin:0;min-height:100svh;display:grid;place-items:center;padding:24px;overflow-x:hidden;
background:#0b1214}
body::before,body::after{content:"";position:fixed;z-index:-1;border-radius:50%;filter:blur(70px);
opacity:.55;pointer-events:none}
body::before{width:46vmax;height:46vmax;left:-12vmax;top:-14vmax;
background:radial-gradient(circle at 40% 40%,#2f7480,#0b1214 70%);
animation:drift 26s ease-in-out infinite}
body::after{width:40vmax;height:40vmax;right:-12vmax;bottom:-16vmax;
background:radial-gradient(circle at 60% 60%,#3c5f8a,#0b1214 70%);
animation:drift 32s ease-in-out infinite reverse}
@keyframes drift{50%{transform:translate(4vmax,3vmax) scale(1.08)}}
@keyframes rise{from{opacity:0;transform:translateY(14px) scale(.985)}to{opacity:1;
transform:none}}
main{position:relative;width:min(640px,100%);max-height:calc(100svh - 48px);overflow:auto;
padding:26px 30px 22px;border-radius:26px;
background:linear-gradient(160deg,#25393ecc,var(--glass) 55%);
border:1px solid var(--line);box-shadow:inset 0 1px 0 #ffffff1f,0 30px 90px #0009;
backdrop-filter:blur(28px) saturate(1.4);animation:rise .5s cubic-bezier(.2,.8,.2,1) both}
main::before{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;
background:linear-gradient(120deg,#ffffff14,transparent 35%)}
main{scrollbar-width:thin;scrollbar-color:#8fd3db55 transparent}
main::-webkit-scrollbar{width:10px}
main::-webkit-scrollbar-track{background:transparent;margin:18px 0}
main::-webkit-scrollbar-thumb{border-radius:999px;border:3px solid transparent;
background:#8fd3db40 padding-box}
main::-webkit-scrollbar-thumb:hover{background:#8fd3db70 padding-box}
.projects{scrollbar-width:thin;scrollbar-color:#8fd3db40 transparent}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:18px}
.brand{display:flex;align-items:center;gap:9px;font-weight:600;letter-spacing:.18em;
font-size:.82rem;
color:#bfe3e8}
.langs{display:flex;padding:3px;border-radius:999px;background:#0e1a1d99;
border:1px solid var(--line)}
.langs a{padding:5px 11px;border-radius:999px;font-size:.78rem;color:var(--muted);
text-decoration:none;
transition:background .2s,color .2s}
.langs a:hover{color:var(--ink)}
.langs a[aria-current]{background:#8fd3db26;color:var(--ink);box-shadow:inset 0 0 0 1px #8fd3db55}
.steps{display:flex;gap:6px;list-style:none;padding:0;margin:0 0 18px;font-size:.76rem;
color:var(--faint)}
.steps li{flex:1;display:flex;flex-direction:column;gap:7px}
.steps li::before{content:"";height:3px;border-radius:3px;background:#ffffff14}
.steps .done::before{background:var(--accent-2)}
.steps .now{color:var(--ink)}
.steps .now::before{background:linear-gradient(90deg,var(--accent-2),var(--accent));
box-shadow:0 0 12px #8fd3db88}
h1{font-size:1.55rem;line-height:1.25;margin:0 0 16px;letter-spacing:-.01em}
p,small{line-height:1.6;color:var(--muted);margin:0}
.app-card{display:flex;gap:14px;align-items:flex-start;padding:14px 16px;border-radius:18px;
background:#0f1c1f99;border:1px solid var(--line)}
.avatar{flex:none;width:44px;height:44px;border-radius:14px;display:grid;place-items:center;
font-weight:700;font-size:1.15rem;color:#08292e;
background:linear-gradient(145deg,#b5ecf0,#5fb0bf)}
.app-card>div{min-width:0;display:grid;gap:3px}
.eyebrow{font-size:.74rem;letter-spacing:.06em;color:var(--faint)}
.app{font-size:1.08rem;font-weight:600;color:var(--ink);overflow-wrap:anywhere}
.callback{font-size:.8rem;color:var(--faint)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.8rem;color:#c9e3e7;
overflow-wrap:anywhere}
.badges{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.badge{font-size:.72rem;padding:3px 9px;border-radius:999px;border:1px solid var(--line);
color:var(--muted)}
.alert{margin-top:12px;padding:12px 14px;border-radius:14px;background:#3a2a2266;
border:1px solid #f0b48a40;display:grid;gap:4px}
.alert strong{color:var(--warn);font-size:.9rem}
.alert p,.alert small{font-size:.85rem}
.error{background:#4a242466;border-color:#f08a8a55;color:#ffd6d6}
.note{margin-top:12px;font-size:.85rem;display:flex;gap:8px}
.note::before{content:"";flex:none;width:6px;height:6px;margin-top:.55em;border-radius:50%;
background:var(--accent-2)}
.account{margin-top:14px;font-size:.88rem}
.account strong{color:var(--ink)}
form{display:grid;gap:16px;margin-top:18px}
.explain{font-size:.95rem;color:var(--ink)}
fieldset{border:0;padding:0;margin:0;display:grid;gap:10px}
legend{font-size:.82rem;letter-spacing:.06em;color:var(--faint);margin-bottom:10px}
.option{position:relative;padding:14px 16px;border-radius:16px;background:#0f1c1f80;
border:1px solid var(--line);transition:border-color .2s,background .2s,box-shadow .2s}
.option:hover{border-color:#8fd3db44}
.option:has(input[type=radio]:checked){background:#16343a99;border-color:#8fd3db88;
box-shadow:0 0 0 3px #8fd3db1a,inset 0 1px 0 #ffffff14}
.option label{display:flex;gap:11px;align-items:center;font-weight:600;cursor:pointer}
.option label::after{content:"";position:absolute;inset:0;border-radius:inherit}
.option input{position:relative;z-index:2}
.option .hint{margin:4px 0 0 29px;font-size:.84rem}
.current-project,.multiple-projects{position:relative;z-index:1;margin:12px 0 0 29px}
.option:not(:has(input[value=current]:checked)) .current-project{display:none}
.option:not(:has(input[value=selected]:checked)) .multiple-projects{display:none}
.projects{max-height:190px;overflow:auto;display:grid;gap:2px;padding:4px;border-radius:12px;
background:#0b1517aa;border:1px solid var(--line)}
.projects label{font-weight:400;padding:7px 9px;border-radius:9px}
.projects label::after{display:none}
.projects label:hover{background:#ffffff0a}
.limited{font-size:.8rem;color:var(--faint)}
input{accent-color:var(--accent);width:18px;height:18px;margin:0}
select,button{font:inherit}
select{width:100%;padding:10px 12px;border-radius:12px;background:#0b1517;color:var(--ink);
border:1px solid #b9d6da40}
.actions{display:flex;gap:10px;flex-wrap:wrap}
button{position:relative;overflow:hidden;padding:12px 18px;border-radius:14px;cursor:pointer;
color:var(--ink);background:#ffffff0d;border:1px solid var(--line);
transition:transform .15s,filter .2s}
button:hover{filter:brightness(1.15)}
button:active{transform:scale(.985)}
button.primary{flex:1;font-weight:600;color:#06262b;border-color:transparent;
background:linear-gradient(135deg,#b8eef2,#6cc0cd 60%,#4f9fb2);box-shadow:0 10px 30px #5fb0bf40}
button.primary::after{content:"";position:absolute;inset:0;transform:translateX(-120%);
background:linear-gradient(100deg,transparent 30%,#ffffff70 50%,transparent 70%);
transition:transform .7s}
button.primary:hover::after{transform:translateX(120%)}
a{color:#b7e0e6}
.manage{font-size:.84rem;justify-self:start}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{
outline:2px solid #c3edf2;outline-offset:3px}
.foot{margin-top:18px;padding-top:14px;border-top:1px solid #ffffff0f;font-size:.76rem;
color:var(--faint);
display:flex;gap:8px;align-items:flex-start}
.foot svg{flex:none;margin-top:2px}
@media(max-width:520px){body{padding:12px}main{padding:20px 18px 18px;
max-height:calc(100svh - 24px)}
h1{font-size:1.3rem}.top{flex-wrap:wrap}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;
transition:none!important}}
"""

LANGUAGE_NAMES = (("ko", "한국어"), ("en", "English"), ("ja", "日本語"))

MARK = (
    '<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M6 7 12 17 18 7Z" fill="none" stroke="#7fd1d8" stroke-width="1.4" '
    'stroke-linejoin="round" opacity=".75"/><circle cx="6" cy="7" r="2.7" fill="#a6e3e9"/>'
    '<circle cx="18" cy="7" r="2.7" fill="#6fb7c8"/><circle cx="12" cy="17" r="2.7" '
    'fill="#e2f6f7"/></svg>'
)

LOCK = (
    '<svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" '
    'width="14" height="9" rx="2" fill="none" stroke="#7f979c" stroke-width="2"/><path '
    'd="M8 11V8a4 4 0 0 1 8 0v3" fill="none" stroke="#7f979c" stroke-width="2"/></svg>'
)


def escape(value: str) -> str:
    return html.escape(value, quote=True)


def document(
    body: str,
    origin: str,
    *,
    language: str = "en",
    destinations: tuple[str, ...] = (),
    status: int = 200,
    switcher: str = "",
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
        f'<body><main><header class="top"><div class="brand">{MARK}<span>KNORIA</span></div>'
        f"{switcher}</header>{body}</main></body></html>",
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


def language_switcher(origin: str, raw_flow: str, current: str, label: str) -> str:
    """Links to the same consent page in another language; the flow is already in its URL."""
    links = "".join(
        f'<a href="{escape(origin)}/oauth/mcp/consent?'
        f'{escape(urlencode({"flow": raw_flow, "lang": code}))}"'
        f' hreflang="{code}" lang="{code}"'
        + (' aria-current="true"' if code == current else "")
        + f">{name}</a>"
        for code, name in LANGUAGE_NAMES
    )
    return f'<nav class="langs" aria-label="{escape(label)}">{links}</nav>'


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
    language: str | None = None,
) -> HTMLResponse:
    shown = language if language in TEXT else flow.language
    t = TEXT[shown]
    callback = urlsplit(flow.redirect_uri)
    metadata_origin = urlsplit(flow.client_id).netloc
    signing_in = flow.stage in {"start", "login"}
    steps = ("now", "", "") if signing_in else ("done", "now", "")
    body = (
        '<ol class="steps">'
        + "".join(
            f'<li class="{state}"'
            + (' aria-current="step"' if state == "now" else "")
            + f">{t[key]}</li>"
            for state, key in zip(steps, ("step_signin", "step_scope", "step_done"), strict=True)
        )
        + "</ol>"
    )
    initial = (flow.client_name.strip()[:1] or "?").upper()
    body += (
        f'<h1>{t["title"]}</h1><section class="app-card"><div class="avatar" aria-hidden="true">'
        f'{escape(initial)}</div><div><span class="eyebrow">{t["app_label"]}</span>'
        f'<p class="app"><bdi>{escape(flow.client_name)}</bdi></p>'
        + (f"<small>{escape(metadata_origin)}</small>" if metadata_origin else "")
        + f'<small class="callback">{t["callback"]}: '
        f"<code>{escape(flow.redirect_uri)}</code></small>" + "</div></section>"
    )
    if flow.client_source != "first_party":
        body += (
            f'<div class="alert"><strong>{t["unverified"]}</strong>'
            f"<p>{t['unverified_hint']}</p><small>{t[flow.client_source]}</small></div>"
        )
    if callback.hostname in {"127.0.0.1", "::1", "localhost"}:
        body += f'<p class="note">{t["local"]}</p>'
    if error:
        body += f'<p class="alert error" role="alert">{t[error]}</p>'
    if flow.owner:
        body += (
            f'<p class="account">{t["account"]}: '
            f"<strong>{escape(flow.owner_label or flow.owner)}</strong></p>"
        )
    body += (
        f'<form method="post" action="{escape(origin)}/oauth/mcp/consent">'
        f'<input type="hidden" name="flow" value="{escape(raw_flow)}">'
        f'<input type="hidden" name="csrf" value="{escape(csrf)}">'
        f'<input type="hidden" name="lang" value="{shown}">'
    )
    if flow.stage == "start" and start_nonce:
        body += f'<input type="hidden" name="start_nonce" value="{escape(start_nonce)}">'
    if signing_in:
        body += (
            f'<p class="explain">{t["explain"]}</p><div class="actions">'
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
<div class="option"><label><input type="radio" name="mode" value="current" checked
 aria-describedby="hint-current">{t["current"]}</label>
<p class="hint" id="hint-current">{t["current_hint"]}</p><div class="current-project">
<select name="current_project" aria-label="{t["choose"]}">{options}</select></div></div>
<div class="option"><label><input type="radio" name="mode" value="selected"
 aria-describedby="hint-selected">{t["selected"]}</label>
<p class="hint" id="hint-selected">{t["selected_hint"]}</p>
<div class="multiple-projects projects">{choices}</div></div>
<div class="option"><label><input type="radio" name="mode" value="all"
 aria-describedby="hint-all">{t["all"]}</label>
<p class="hint all-hint" id="hint-all">{t["all_hint"]}</p></div>
<p class="limited">{t["limited"]}</p></fieldset>
<a class="manage" href="{escape(origin)}/connections" target="_blank"
 rel="noopener">{t["manage"]}</a>
<div class="actions"><button class="primary" name="action" value="approve">{t["allow"]}</button>
"""
    body += (
        f'<button name="action" value="deny">{t["cancel"]}</button></div></form>'
        f'<footer class="foot">{LOCK}<span>{t["secure_note"]}</span></footer>'
    )
    return document(
        body,
        origin,
        language=shown,
        destinations=(flow.redirect_uri, cognito_domain),
        status=status,
        switcher=language_switcher(origin, raw_flow, shown, t["lang_label"]),
    )


def failure_page(origin: str, *, language: str = "en", status: int = 400) -> HTMLResponse:
    t = TEXT[language if language in TEXT else "en"]
    return document(
        f'<h1>{t["title"]}</h1><p class="alert error" role="alert">{t["failed"]}</p>'
        f'<p class="note"><a href="{escape(origin)}">{t["restart"]}</a></p>',
        origin,
        language=language,
        status=status,
    )
