import pytest
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull
from pydantic import AnyUrl

from application.mcp_oauth.connections import AuditContext
from application.mcp_oauth.state import MemoryStateStore
from knoria_mcp.oauth_client_cache import MetadataUnavailable
from knoria_mcp.oauth_clients import Clients as BaseClients


def Clients(*args, **kwargs):
    return BaseClients(
        *args, metadata_hosts={"agent.example"}, metadata_documents={CLIENT}, **kwargs
    )


ISSUER = "https://knoria.example"
CLIENT = "https://agent.example/oauth/client.json"


def metadata(**changes):
    return {
        "client_id": CLIENT,
        "client_name": "An external app",
        "redirect_uris": ["http://127.0.0.1/callback"],
        "token_endpoint_auth_method": "none",
        "application_type": "native",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        **changes,
    }


def test_cimd_is_an_app_registration_without_any_user_connection():
    store = MemoryStateStore()
    clients = Clients(store, lambda: 1000, ISSUER, lambda _: metadata())
    client = clients.get(CLIENT)
    assert client.client_id == CLIENT
    assert client.issuer == ISSUER
    assert client.scope == "mcp:access"
    assert client.client_secret is None


def test_only_the_port_may_vary_for_native_loopback():
    client = Clients(MemoryStateStore(), lambda: 1000, ISSUER, lambda _: metadata()).get(CLIENT)
    assert str(client.validate_redirect_uri(AnyUrl("http://127.0.0.1:59201/callback"))) == (
        "http://127.0.0.1:59201/callback"
    )
    for uri in [
        "http://127.0.0.1:59201/other",
        "http://127.0.0.2:59201/callback",
        "http://127.0.0.1:59201/callback?next=evil",
        "https://agent.example/callback",
    ]:
        with pytest.raises((InvalidRedirectUriError, ValueError)):
            client.validate_redirect_uri(AnyUrl(uri))


@pytest.mark.parametrize(
    "changes",
    [
        {"client_id": "https://different.example/client.json"},
        {"authorization_servers": ["https://another-issuer.example"]},
        {"scope": "mcp:access admin"},
        {"token_endpoint_auth_method": "client_secret_post"},
        {"grant_types": ["client_credentials"]},
        {"redirect_uris": ["javascript:alert(1)"]},
        {"redirect_uris": ["http://127.0.0.1/callback"], "application_type": "web"},
    ],
)
def test_cimd_cannot_change_issuer_id_scope_grants_or_redirect_rules(changes):
    clients = Clients(MemoryStateStore(), lambda: 1000, ISSUER, lambda _: metadata(**changes))
    with pytest.raises(MetadataUnavailable):
        clients.get(CLIENT)


def test_dynamic_registration_rejects_secrets_and_cannot_overwrite_a_client():
    from application.mcp_oauth.connections import ConcurrentState

    clients = Clients(MemoryStateStore(), lambda: 1000, ISSUER, lambda _: {})
    context = AuditContext(actor_type="anonymous", request_id="registration")
    info = OAuthClientInformationFull.model_validate(metadata(client_id="assigned-uuid"))
    clients.register(info, context)
    assert clients.get("assigned-uuid").client_name == info.client_name
    with pytest.raises(ConcurrentState):
        clients.register(info, context)
    with pytest.raises(ValueError):
        clients.register(info.model_copy(update={"client_secret": "must-not-store"}), context)


@pytest.mark.parametrize(
    "name",
    ["Knoria / Amazon Quick", "KNORIA", "\uff2b\uff4e\uff4f\uff52\uff49\uff41", "Amazon Quick"],
)
def test_external_registration_cannot_claim_a_reserved_first_party_name(name):
    clients = Clients(
        MemoryStateStore(), lambda: 1000, ISSUER, lambda _: metadata(client_name=name)
    )
    with pytest.raises(MetadataUnavailable):
        clients.get(CLIENT)
    with pytest.raises(ValueError, match="reserved"):
        clients.register(
            OAuthClientInformationFull.model_validate(
                metadata(client_id="assigned", client_name=name)
            ),
            AuditContext(actor_type="anonymous", request_id="registration"),
        )


def test_invalid_and_conflicting_registrations_do_not_consume_the_global_budget():
    from application.mcp_oauth.connections import ConcurrentState
    from application.mcp_oauth.rate_limits import Limit

    store = MemoryStateStore()
    clients = Clients(store, lambda: 1000, ISSUER, lambda _: {})
    context = AuditContext(actor_type="anonymous", request_id="registration")
    budget = Limit("register-global", "all", 1000, 86400, 100).key
    info = OAuthClientInformationFull.model_validate(metadata(client_id="assigned"))
    for _ in range(110):
        with pytest.raises(ValueError):
            clients.register(info.model_copy(update={"client_name": "Knoria"}), context)
    assert store.read(budget) is None
    clients.register(info, context)
    before = store.read(budget)
    with pytest.raises(ConcurrentState):
        clients.register(info, context)
    assert store.read(budget) == before


@pytest.mark.parametrize(
    "name",
    [
        "\u202ekciuQ nozamA",
        "Ama\u200bzon Quick",
        "App\u2066name",
        "Kn\u043eria",
        "Am\u03b1zon",
        "Kn0ria",
        "Amazon Ǫuick",
        "Amazon Ꝗuick",
        "Amazon Ɋuick",
        "ᴀᴍᴀᴢᴏɴ ǫᴜɪᴄᴋ",
        "KNORlA",
        "ᴋɴᴏʀɪᴀ",
        "\ua4d7\ua4e0\ua4f3\ua4e3\ua4f2\ua4ee",
        "Knor1a",
        "크노리아",
        "아마존 퀵",
        "クノリア",
        "アマゾンクイック",
        "\u3164",
        "\u115f",
        "\u1160",
        "\u2800",
    ],
)
def test_bidi_mixed_scripts_and_confusable_reserved_names_are_rejected(name):
    clients = Clients(MemoryStateStore(), lambda: 1000, ISSUER, lambda _: {})
    with pytest.raises(ValueError):
        clients.register(
            OAuthClientInformationFull.model_validate(
                metadata(client_id="assigned", client_name=name)
            ),
            AuditContext(actor_type="anonymous", request_id="name-check"),
        )


@pytest.mark.parametrize("name", ["My app", "외부 도우미", "外部アプリ", "Приложение"])
def test_legitimate_single_writing_system_names_are_supported(name):
    clients = Clients(MemoryStateStore(), lambda: 1000, ISSUER, lambda _: {})
    info = OAuthClientInformationFull.model_validate(
        metadata(client_id="assigned", client_name=name)
    )
    clients.register(info, AuditContext(actor_type="anonymous", request_id="name-check"))
    assert clients.get("assigned").client_name == name


def test_unauthenticated_dcr_lookups_cannot_extend_registration():
    now = [1000]
    clients = Clients(MemoryStateStore(), lambda: now[0], ISSUER, lambda _: {})
    clients.register(
        OAuthClientInformationFull.model_validate(metadata(client_id="assigned")),
        AuditContext(actor_type="anonymous", request_id="registration"),
    )
    for _ in range(29):
        now[0] += 86400
        assert clients.get("assigned")
    now[0] += 2 * 86400
    assert clients.get("assigned") is None


@pytest.mark.parametrize(
    "uri", ["https://knoria.example./callback", "https://client.example/callback#"]
)
def test_ambiguous_callback_hostname_and_empty_fragment_are_rejected(uri):
    clients = Clients(MemoryStateStore(), lambda: 1000, ISSUER, lambda _: {})
    info = OAuthClientInformationFull.model_validate(
        metadata(client_id="assigned", redirect_uris=[uri])
    )
    with pytest.raises(ValueError):
        clients.register(info, AuditContext(actor_type="anonymous", request_id="redirect"))


@pytest.mark.parametrize(
    "name",
    [
        "Amazon O" + mark + "uick"
        for mark in [
            "\u0322",
            "\u0323",
            "\u0324",
            "\u0325",
            "\u0326",
            "\u0327",
            "\u0328",
            "\u0329",
            "\u0339",
        ]
    ]
    + [
        "Amazon Ꝙuick",
        "Amazon ℺uick",
        "Amazon Ꝍuick",
        "Amazon ꝍuick",
        "\u1d00\u1d0d\u1d00\u1d22\u1d0f\u0274 \u1d0f\u0322\u1d1c\u026a\u1d04\u1d0b",
    ],
)
def test_q_like_below_marks_cannot_impersonate_reserved_brand(name):
    from knoria_mcp.oauth_names import ReservedName, validate_name

    with pytest.raises(ReservedName):
        validate_name(name)


@pytest.mark.parametrize("name", ["Amazon Ouick", "Order helper", "Ọrder helper"])
def test_ordinary_o_and_unrelated_diacritics_are_allowed(name):
    from knoria_mcp.oauth_names import validate_name

    validate_name(name)


@pytest.mark.parametrize(
    "name",
    ["Knọria", "Knǫria", "Amazọn Quick", "Amazọn Ọuick", "KnꝌria", "Amazọn Ꝍuick"]
    + [
        name
        for mark in [
            "\u0322",
            "\u0323",
            "\u0324",
            "\u0325",
            "\u0326",
            "\u0327",
            "\u0328",
            "\u0329",
            "\u0339",
        ]
        for name in [f"Kno{mark}ria", f"Amazo{mark}n Quick", f"Amazo{mark}n O{mark}uick"]
    ],
)
def test_brand_diacritics_and_q_tail_combinations_are_rejected(name):
    import unicodedata

    from knoria_mcp.oauth_names import ReservedName, validate_name

    for normalized in (
        name,
        unicodedata.normalize("NFD", name),
        unicodedata.normalize("NFC", name),
    ):
        with pytest.raises(ReservedName):
            validate_name(normalized)
