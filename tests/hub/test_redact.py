"""Secrets out of a session digest before it leaves the machine (``evo_agents.hub.redact``).

Each kind of secret the curator-agent plan names, step 2, is in the fixture: GitHub tokens, Anthropic keys, OpenAI
keys, AWS keys, PEM private keys, hub tokens (evh_), worker tokens (evw_) and the value of a lease as a session shows
it. Each fixture value is built from parts, so no file of the repository holds one whole. Every value is gone after
``redact``, and so is every value the caller names; the text around them stays readable, and ordinary text that only
looks a little like a secret (token counts, words with hyphens) is left alone."""

import json
import time
from collections import Counter

import pytest

from evo_agents.hub import log
from evo_agents.hub import redact as redaction
from evo_agents.hub.log import MASK, scrub
from evo_agents.hub.redact import redact, redact_data, secret_spans


@pytest.fixture(autouse=True)
def no_registered_secrets(monkeypatch):
    """``redact`` scrubs the secrets registered in the process too: another test on the same xdist worker may leave one
    (a gateway secret "short") that would mask the ordinary words these tests keep."""
    monkeypatch.setattr(log, "_secrets", Counter())


def _joined(*parts: str) -> str:
    return "".join(parts)


GITHUB_CLASSIC = _joined("gh", "p_", "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8")
GITHUB_APP = _joined("gh", "s_", "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2")  # an installation token, as a git lease holds
GITHUB_FINE = _joined("github", "_pat_", "11ABCDEFG0", "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOP")
ANTHROPIC_KEY = _joined("sk-", "ant-", "api03-", "k" * 40)
ANTHROPIC_OAUTH = _joined("sk-", "ant-", "oat01-", "t" * 40)  # CLAUDE_CODE_OAUTH_TOKEN, as an env lease holds
OPENAI_KEY = _joined("sk-", "proj-", "Ab3" * 16)
OPENAI_PLAIN = _joined("sk-", "Q" * 48)
AWS_KEY_ID = _joined("AK", "IA", "IOSFODNN7EXAMPLE")
AWS_SECRET = _joined("wJalrXUtnFEMI", "/K7MDENG/", "bPxRfiCYEXAMPLEKEY")
PEM_BODY = _joined("MIIEowIBAAKCAQEA", "x" * 64)
PEM = _joined("-----BEGIN ", "RSA PRIVATE KEY-----\n", PEM_BODY, "\n-----END RSA ", "PRIVATE KEY-----")
PEM_CUT = _joined("-----BEGIN ", "OPENSSH PRIVATE KEY-----\n", PEM_BODY)  # a key cut before its END line
HUB_TOKEN = _joined("ev", "h_", "H" * 43)
WORKER_TOKEN = _joined("ev", "w_", "W" * 43)
LEASE_ENV = _joined("lease-", "env-value-", "4f9c2e71")  # what `evo-agents worker env` prints for a lease of kind env
LEASE_GIT = _joined("lease-", "git-password-", "8d1a")  # what git's credential helper prints for a git lease

CASES = {
    "GitHub classic token": (f"git push https://x-access-token:{GITHUB_CLASSIC}@github.com/o/r.git", GITHUB_CLASSIC),
    "GitHub installation token": (f"export GH_TOKEN={GITHUB_APP}", GITHUB_APP),
    "GitHub fine-grained token": (f"gh auth login --with-token <<< {GITHUB_FINE}", GITHUB_FINE),
    "Anthropic API key": (f"ANTHROPIC_API_KEY={ANTHROPIC_KEY} claude -p hi", ANTHROPIC_KEY),
    "Anthropic OAuth token": (f"curl -H 'x-api-key: {ANTHROPIC_OAUTH}' https://api.anthropic.com", ANTHROPIC_OAUTH),
    "OpenAI project key": (f'{{"api_key": "{OPENAI_KEY}"}}', OPENAI_KEY),
    "OpenAI key": (f"Error: invalid key {OPENAI_PLAIN} (401)", OPENAI_PLAIN),
    "AWS access key id": (f"aws configure set aws_access_key_id {AWS_KEY_ID}", AWS_KEY_ID),
    "AWS secret key": (f"aws_secret_access_key = {AWS_SECRET}", AWS_SECRET),
    "AWS secret key in env": (f"AWS_SECRET_ACCESS_KEY={AWS_SECRET} aws s3 ls", AWS_SECRET),
    "PEM private key": (f"cat id_rsa\n{PEM}\ndone", PEM_BODY),
    "PEM private key cut": (f"head -c 120 key.pem\n{PEM_CUT}", PEM_BODY),
    "hub token": (f"Authorization: Bearer {HUB_TOKEN}", HUB_TOKEN),
    "hub token alone": (f"~/.evo/hub/token holds {HUB_TOKEN}", HUB_TOKEN),
    "worker token": (f"worker token {WORKER_TOKEN} written", WORKER_TOKEN),
    "lease of kind env": (f"export CLAUDE_CODE_OAUTH_TOKEN='{LEASE_ENV}'", LEASE_ENV),
    "lease of kind git": (f"protocol=https\nhost=github.com\nusername=x-access-token\npassword={LEASE_GIT}", LEASE_GIT),
}


@pytest.mark.parametrize("text, secret", CASES.values(), ids=CASES.keys())
def test_redact_replaces_each_kind_of_secret(text, secret):
    cleaned = redact(text)
    assert secret not in cleaned, cleaned
    assert MASK in cleaned


def test_redact_keeps_the_text_around_a_secret():
    assert redact(CASES["GitHub classic token"][0]) == "git push https://x-access-token:***@github.com/o/r.git"
    assert redact(CASES["AWS secret key in env"][0]) == "AWS_SECRET_ACCESS_KEY=*** aws s3 ls"
    assert redact(CASES["lease of kind env"][0]) == "export CLAUDE_CODE_OAUTH_TOKEN='***'"
    masked = _joined("-----BEGIN ", "RSA PRIVATE KEY-----***-----END RSA ", "PRIVATE KEY-----")
    assert redact(CASES["PEM private key"][0]) == f"cat id_rsa\n{masked}\ndone"
    assert redact(CASES["hub token"][0]) == "Authorization: Bearer evh_***"


def test_redact_replaces_the_values_it_is_given_in_every_form():
    value = "machine/token+value=1"
    for text in (f"echo {value}", "echo machine%2Ftoken%2Bvalue%3D1"):
        assert redact(text, [value]) == "echo ***"
    assert redact("short ab", ["ab"]) == "short ab", "values under 3 characters would mask ordinary words"


def test_redact_leaves_ordinary_text_alone():
    for text in (
        "max_tokens: 4096, input_tokens: 123456, MAX_TOKENS=4096",
        "risk-assessment-procedure-for-the-team and task-something-long-enough",
        "python -m pytest -q tests/hub -k 'digest or redact or tool_stats'",
        "the token was refused; see `evo-agents hub login`",
    ):
        assert redact(text) == text


def test_redact_data_cleans_every_string_and_key_of_a_digest():
    digest = {
        "user_turns": [f"my key is {ANTHROPIC_KEY}"],
        "commands": [f"export GITHUB_TOKEN={GITHUB_APP}"],
        "errors": [{"gen_ai.tool.name": "Bash", "text": PEM, "n": 1}],
        "models": [{"model": "claude-opus-5-5", "messages": 3}],
        "files_read": 2,
        "started_at": None,
        f"odd key {HUB_TOKEN}": True,
    }
    cleaned = redact_data(digest, [LEASE_ENV])
    text = json.dumps(cleaned)
    for secret in (ANTHROPIC_KEY, GITHUB_APP, PEM_BODY, HUB_TOKEN):
        assert secret not in text
    assert cleaned["files_read"] == 2 and cleaned["started_at"] is None
    assert cleaned["models"] == digest["models"]
    assert cleaned["errors"][0]["gen_ai.tool.name"] == "Bash"


def test_redact_patterns_are_compiled_once_and_cover_every_kind():
    sources = " ".join(pattern.pattern for pattern, _ in redaction.SECRET_PATTERNS)
    for word in ("sk-ant-", "AKIA", "xox", "AIza", "Basic", "TOKEN"):
        assert word in sources, word


def test_redact_shares_its_key_patterns_with_the_knowledge_graph():
    """The hub and the git connector of the knowledge graph read the same key formats from a module outside
    evo_agents.hub (evo_agents.secret_patterns), which a core install of the graph imports."""
    from evo_agents import secret_patterns
    from evo_agents.hub import log

    digest = {pattern for pattern, _ in redaction.SECRET_PATTERNS}
    logs = {pattern for pattern, _ in log._PATTERNS}
    graph = dict(secret_patterns.PROVIDER_KEYS)
    for kind in ("anthropic_key", "openai_key", "aws_key_id", "slack_token", "google_api_key"):
        assert graph[kind] in digest, kind
    for kind in ("github_token", "hub_token"):
        assert graph[kind] in logs, kind
    assert secret_patterns.URI_PASSWORD in logs


PROVIDER_TOKENS = {
    "stripe secret": _joined("sk_", "live_", "4eC39HqLyjWDarjtT1zdp7dc"),
    "stripe restricted": _joined("rk_", "live_", "51H8xQ2eZvKYlo2C0a1b2c3d"),
    "gitlab": _joined("gl", "pat-", "xY7kQ2mN9pR4sT1vW6zA"),
    "hugging face": _joined("hf_", "AbCdEfGhIjKlMnOpQrStUvWxYzAbCdEfGh"),
    "npm": _joined("npm_", "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"),
    "slack app": _joined("xa", "pp-", "1-A0123BCDE-4815162342-9f8e7d6c5b4a"),
    "google oauth": _joined("ya", "29.", "a0AfH6SMBx7Kq2Lm9Np4Rs8Tv1Wy3Zb5Cd"),
}


@pytest.mark.parametrize("secret", PROVIDER_TOKENS.values(), ids=PROVIDER_TOKENS.keys())
def test_redact_masks_the_tokens_of_more_providers_provider_format(secret):
    cleaned = redact(f"curl -H 'X: {secret}' and then {secret}.")
    assert secret not in cleaned and secret[-12:] not in cleaned, cleaned
    assert MASK in cleaned


KEY_LINES = [
    _joined("b3BlbnNzaC1rZXktdjEAAAAA", "BG5vbmUAAAAEbm9uZQAAAAAAAAAB"),
    _joined("AAAAMwAAAAtzc2gtZWQyNTUx", "OQAAACD7yQ2nZ0rXk4Lp9sTq"),
]
KEY_VALUE = (
    "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n" + "\n".join(KEY_LINES) + "\n-----END OPENSSH " + "PRIVATE KEY-----"
)


def test_redact_masks_each_line_of_a_multiline_secret_registered_for_the_log():
    """An agent that filters the environment by line prints a few lines of a key: none matches the whole value."""
    log.register_secret(KEY_VALUE)
    try:
        for line in KEY_LINES:
            assert redact(f"env | grep AAAA\nKEY={line}\n") == f"env | grep AAAA\nKEY={MASK}\n"
            assert log.scrub(f"seen {line}") == f"seen {MASK}"
        assert not any(line in redact(KEY_VALUE) for line in KEY_LINES), "the whole value is masked as before"
        assert log.scrub(KEY_VALUE) == MASK
        assert log.scrub("a short line, under sixteen") == "a short line, under sixteen"
    finally:
        log.unregister_secret(KEY_VALUE)
    assert log.scrub(KEY_LINES[0]) == KEY_LINES[0], "unregistering drops the lines too"


def test_multiline_secret_lines_stay_masked_while_another_registration_holds_them():
    log.register_secret(KEY_VALUE)
    log.register_secret(KEY_VALUE)
    log.unregister_secret(KEY_VALUE)
    assert log.scrub(KEY_LINES[1]) == MASK
    log.unregister_secret(KEY_VALUE)
    assert log.scrub(KEY_LINES[1]) == KEY_LINES[1]


def test_multiline_values_a_caller_names_do_not_mask_base64_it_does_not_hold():
    other = _joined("VGhpcyBpcyBzb21lIG90aGVy", "IGJhc2U2NCBkYXRhIHRoYXQ=")
    assert redact(f"data: {other}", [KEY_VALUE, *KEY_LINES]) == f"data: {other}"
    assert redact(f"data: {KEY_LINES[0]}", [KEY_VALUE, *KEY_LINES]) == f"data: {MASK}"


TELEGRAM = _joined("123456789", ":AAHdqTcvCH1vGW", "JxfSeofSAs0K5PALDsaw1")


def test_redact_masks_a_telegram_bot_token_and_keeps_a_look_alike():
    assert redact(f"bot {TELEGRAM}") == f"bot {MASK}"
    assert redact("time 12:30:45 and ratio 123456789:short") == "time 12:30:45 and ratio 123456789:short"


@pytest.mark.parametrize(
    "text",
    [
        "mật khẩu là Zq8xT27vPq",
        "mat khau: Zq8xT27vPq",
        "Mật khẩu = Zq8xT27vPq.",
        "mật khẩu mới là Zq8xT27vPq",
        "the password is Zq8xT27vPq, thanks",
        "PASSWORD: Zq8xT27vPq",
    ],
)
def test_redact_masks_a_password_written_in_a_sentence(text):
    cleaned = redact(text)
    assert "Zq8" not in cleaned and MASK in cleaned, cleaned


@pytest.mark.parametrize(
    "text",
    [
        "mật khẩu là gì",
        "the password is required",
        "password is incorrect",
        "mat khau is changeme123",
        "password is ${DB_PASSWORD}",
        "password is <your-password>",
        "password is 123456",
    ],
)
def test_redact_keeps_a_sentence_about_passwords_that_gives_none(text):
    assert redact(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "the password for northwind-demo is Zq8xT27vPq>",
        "Password of the northwind account is Zq8xT27vPq.",
        "mật khẩu của northwind là Zq8xT27vPq",
        "mat khau cua northwind la Zq8xT27vPq",
        "mật khẩu wifi: Zq8xT27vPq",
        "mat khau wifi = Zq8xT27vPq",
        "pass của tài khoản northwind là Zq8xT27vPq",
        "pass cua tai khoan northwind la Zq8xT27vPq",
    ],
)
def test_redact_masks_a_password_with_words_between_the_label_and_the_verb(text):
    cleaned = redact(text)
    assert "Zq8" not in cleaned and MASK in cleaned, cleaned
    spans = secret_spans(text)
    assert [text[start:end] for start, end in spans] == ["Zq8xT27vPq"]


@pytest.mark.parametrize(
    "text",
    [
        "the password for northwind is required",
        "password for the account is incorrect",
        "mật khẩu của northwind là gì",
        "please pass the salt, it is Zq8xT27vPq",
        "pass the ball, the score is Zq8xT27vPq",
        "the password for northwind. Then it is Zq8xT27vPq",
        "the password for northwind is <your-password>",
    ],
)
def test_redact_keeps_prose_about_a_password_for_something_that_gives_none(text):
    assert redact(text) == text
    assert secret_spans(text) == []


def test_redact_keeps_the_period_that_ends_a_sentence_outside_a_named_value():
    text = "Use NORTHWIND_PASSWORD=Zq8xT27vPq. Do not share it."
    assert redact(text) == f"Use NORTHWIND_PASSWORD={MASK}. Do not share it."
    assert [text[start:end] for start, end in secret_spans(text)] == ["Zq8xT27vPq"]
    text = 'config "token": Zq8xT27vPq!)'
    assert [text[start:end] for start, end in secret_spans(text)] == ["Zq8xT27vPq"]


URI_SECRET = _joined("Zq8x", "T27v", "Pq")


@pytest.mark.parametrize(
    "prefix",
    ["", "see ", "x.", "1.", "-", "_", "9-", "é"],
)
def test_redact_masks_the_password_of_a_uri_whatever_comes_before_its_scheme(prefix):
    text = f"{prefix}postgres://app:{URI_SECRET}@db:5432/app"
    assert redact(text) == f"{prefix}postgres://app:{MASK}@db:5432/app"
    assert scrub(text) == f"{prefix}postgres://app:{MASK}@db:5432/app"
    assert [text[start:end] for start, end in secret_spans(text)] == [URI_SECRET]


@pytest.mark.parametrize("text", ["x." * 20000, "a-" * 20000, "a.b-c+1" * 6000, "x." * 20000 + "postgres://app"])
def test_redact_leaves_a_long_run_of_scheme_characters_without_a_uri_password(text):
    assert redact(text) == text
    assert secret_spans(text) == []


@pytest.mark.wall_clock
def test_redact_reads_a_long_run_of_scheme_characters_once():
    """The scheme of URI_PASSWORD starts where a run of scheme characters starts: 200,000 characters of x.x.x took
    seconds when every letter could start one, and take milliseconds now."""
    text = "x." * 100000 + " " + "a-" * 100000
    started = time.perf_counter()
    assert scrub(redact(text)) == text
    assert time.perf_counter() - started < 1
