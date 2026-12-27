"""A fake GitHub for the hub tests: github.com and api.github.com in one local HTTP server, so the real GitHub is never
called."""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
APP_PERMISSIONS = {"contents": "write", "metadata": "read"}
APP_TOKEN_SECONDS = 3600
JWT_MAX_SECONDS = 600
JWT_LEEWAY_SECONDS = 60
_LEVELS = {"read": 1, "write": 2, "admin": 3}
NO_DRAFTS = "Draft pull requests are not supported in this repository."
LEGACY_PERMISSIONS = {"admin": "admin", "maintain": "write", "write": "write", "triage": "read", "read": "read"}


@dataclass(frozen=True)
class Account:
    login: str
    id: int


@dataclass
class AppInstallation:
    id: int
    account: str
    repos: set[str]
    permissions: dict
    suspended: bool = False
    app: str = "workers"


@dataclass
class FakeRepo:
    owner: str
    name: str
    default_branch: str = "main"
    heads: dict = field(default_factory=dict)
    rulesets: list = field(default_factory=list)
    files: dict = field(default_factory=dict)
    messages: dict = field(default_factory=dict)
    claimed_files: dict = field(default_factory=dict)
    drafts: bool = True
    history: list = field(default_factory=list)
    trees: dict = field(default_factory=dict)
    cut_trees: set = field(default_factory=set)
    contents: dict = field(default_factory=dict)
    merge_bases: dict = field(default_factory=dict)
    blobs: dict = field(default_factory=dict)
    modes: dict = field(default_factory=dict)
    refs: dict = field(default_factory=dict)
    contained: dict = field(default_factory=dict)


@dataclass
class FakePull:
    number: int
    owner: str
    name: str
    head: str
    head_sha: str
    base: str
    state: str = "open"
    merged: bool = False
    mergeable: bool | None = True
    merge_sha: str | None = None
    base_sha: str | None = None
    merged_at: str | None = None
    merged_by: str | None = None
    draft: bool = False
    title: str = ""
    created_at: str | None = None
    updated_at: str | None = None


@dataclass
class FakeWorkflowRun:
    id: int
    owner: str
    name: str
    workflow: str
    sha: str
    tag: str
    status: str
    conclusion: str | None
    started_at: str
    attempt: int = 1
    jobs: list = field(default_factory=list)
    updated_at: str | None = None
    event: str = "push"


@dataclass
class AppToken:
    installation: int
    repositories: tuple[str, ...]
    permissions: dict
    expires_at: float
    revoked: bool = False


@dataclass
class Recorded:
    method: str
    path: str
    query: dict
    headers: dict
    body: str


@dataclass
class _Device:
    account: Account
    steps: list[str]
    interval: int


@dataclass
class _Code:
    account: Account
    client_id: str
    redirect_uri: str
    challenge: str


@dataclass
class FakeGitHub:
    client_id: str = "Iv1.fake0client0id"
    client_secret: str = field(default_factory=lambda: "fake-client-secret-" + secrets.token_hex(16))
    device_account: Account | None = None
    device_steps: list[str] = field(default_factory=list)
    interval: int = 0
    browser_account: Account | None = None
    status: int | None = None
    limit: tuple[int, dict] | None = None
    delay: float = 0.0
    requests: list[Recorded] = field(default_factory=list)
    tokens: dict = field(default_factory=dict)
    codes: dict = field(default_factory=dict)
    device_codes: dict = field(default_factory=dict)
    issued_codes: list[str] = field(default_factory=list)
    app_id: str = "424242"
    app_public_key: str | None = None
    curator_app_id: str = "434343"
    curator_app_public_key: str | None = None
    repos: dict = field(default_factory=dict)
    pulls: dict = field(default_factory=dict)
    pull_refusals: list = field(default_factory=list)
    merge_refusals: list = field(default_factory=list)
    check_runs: dict = field(default_factory=dict)
    comments: list = field(default_factory=list)
    statuses: dict = field(default_factory=dict)
    merges: list = field(default_factory=list)
    deleted_branches: list = field(default_factory=list)
    made_refs: list = field(default_factory=list)
    installations: dict = field(default_factory=dict)
    app_tokens: dict = field(default_factory=dict)
    app_jwts: list[str] = field(default_factory=list)
    accounts: dict = field(default_factory=dict)
    collaborators: dict = field(default_factory=dict)
    workflow_runs: dict = field(default_factory=dict)
    job_logs: dict = field(default_factory=dict)
    reruns: list = field(default_factory=list)
    dispatches: list = field(default_factory=list)

    def __post_init__(self):
        self._lock = threading.Lock()
        self._job_ids = itertools.count(50_001)
        self._server = _QuietServer(("127.0.0.1", 0), _handler(self))
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> FakeGitHub:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def stop(self) -> None:
        if self._thread.is_alive():
            self._server.shutdown()
        self._server.server_close()

    def issue_token(self, account: Account, *, app: bool = True) -> str:
        token = "gho_" + secrets.token_hex(18)
        with self._lock:
            self.tokens[token] = (account, self.client_id if app else None)
            self.accounts[account.login.lower()] = account.id
        return token

    def collaborate(self, owner: str, repo: str, account: Account, role: str = "write") -> None:
        with self._lock:
            self.accounts[account.login.lower()] = account.id
            self.collaborators[(owner.lower(), repo.lower(), account.login.lower())] = role

    def install(self, account: str, *repos: str, permissions: dict | None = None, app: str = "workers") -> int:
        with self._lock:
            installation_id = 1001 + len(self.installations)
            granted = dict(APP_PERMISSIONS if permissions is None else permissions)
            self.installations[installation_id] = AppInstallation(
                installation_id, account, set(repos), granted, app=app
            )
        return installation_id

    def add_repo(
        self, owner: str, name: str, *, default_branch: str = "main", rulesets: list | None = None
    ) -> FakeRepo:
        repo = FakeRepo(owner, name, default_branch, {default_branch: "0" * 40}, list(rulesets or []))
        with self._lock:
            self.repos[(owner.lower(), name.lower())] = repo
        return repo

    def push(
        self, owner: str, name: str, branch: str, sha: str, files: list | None = None, message: str | None = None
    ) -> None:
        with self._lock:
            repo = self.repos[(owner.lower(), name.lower())]
            repo.heads[branch] = sha
            repo.merge_bases.setdefault(sha, repo.heads.get(repo.default_branch))
            if message is not None:
                repo.messages[sha] = message
            if files is not None:
                repo.files[branch] = files
                repo.files[sha] = files
            for found in self.pulls.values():
                if (found.owner, found.name, found.head) == (repo.owner, repo.name, branch) and found.state == "open":
                    found.head_sha = sha

    def commit(self, owner: str, name: str, sha: str, when: str, files: dict) -> None:
        with self._lock:
            repo = self.repos[(owner.lower(), name.lower())]
            repo.history.append((sha, when))
            repo.trees[sha] = dict(files)
            repo.heads[repo.default_branch] = sha

    def snapshot(self, owner: str, name: str, sha: str, files: dict) -> None:
        with self._lock:
            repo = self.repos[(owner.lower(), name.lower())]
            tree = {}
            for path, held in files.items():
                data, mode = held if isinstance(held, tuple) else (held, "100644")
                blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
                repo.blobs[blob] = data
                repo.modes[(sha, path)] = mode
                tree[path] = blob
            repo.trees[sha] = tree

    def set_ref(self, owner: str, name: str, ref: str, sha: str, peeled: str | None = None) -> None:
        with self._lock:
            self.repos[(owner.lower(), name.lower())].refs[ref] = (sha, peeled)

    def tag(self, owner: str, name: str, tag: str, sha: str, *, annotated: bool = False) -> None:
        if annotated:
            self.set_ref(owner, name, f"refs/tags/{tag}", hashlib.sha1(f"tag {tag}".encode()).hexdigest(), sha)
        else:
            self.set_ref(owner, name, f"refs/tags/{tag}", sha)

    def put_file(self, owner: str, name: str, sha: str, path: str, text: str | None) -> None:
        with self._lock:
            repo = self.repos[(owner.lower(), name.lower())]
            if text is None:
                repo.contents.pop((sha, path), None)
            else:
                repo.contents[(sha, path)] = text

    def ci(self, sha: str, runs: list | None = None, statuses: dict | None = None) -> None:
        with self._lock:
            self.check_runs[sha] = [dict(item) for item in runs or []]
            if statuses is not None:
                self.statuses[sha] = statuses

    def merge_by_hand(self, owner: str, name: str, branch: str, login: str, sha: str) -> FakePull:
        with self._lock:
            pull = self.pull_of(owner, name, branch)
            repo = self.repos[(owner.lower(), name.lower())]
            pull.state, pull.merged, pull.merge_sha, pull.merged_at, pull.merged_by = "closed", True, sha, _now(), login
            repo.heads[pull.base] = sha
            repo.contained.setdefault(pull.base, set()).add(pull.head_sha)
        return pull

    def hold(self, owner: str, name: str, branch: str, sha: str) -> None:
        with self._lock:
            self.repos[(owner.lower(), name.lower())].contained.setdefault(branch, set()).add(sha)

    def close_by_hand(self, owner: str, name: str, branch: str) -> FakePull:
        with self._lock:
            pull = self.pull_of(owner, name, branch)
            pull.state = "closed"
        return pull

    def _jobs(self, run_id: int, jobs) -> list[dict]:
        made = []
        for item in jobs:
            job_id = next(self._job_ids)
            if item.get("log") is not None:
                self.job_logs[job_id] = item["log"]
            made.append(
                {
                    "id": job_id,
                    "name": item["name"],
                    "status": item.get("status", "completed"),
                    "conclusion": item.get("conclusion", "success"),
                    "step": item.get("step"),
                }
            )
        return made

    def workflow_run(
        self,
        owner: str,
        name: str,
        *,
        workflow: str,
        sha: str,
        tag: str,
        status: str = "completed",
        conclusion: str | None = "success",
        jobs=(),
        started_at: str | None = None,
        updated_at: str | None = None,
        event: str = "push",
    ) -> FakeWorkflowRun:
        with self._lock:
            run_id = 7_000_000 + len(self.workflow_runs) + 1
            run = FakeWorkflowRun(
                run_id,
                owner,
                name,
                workflow,
                sha,
                tag,
                status,
                conclusion,
                started_at or _now(),
                1,
                [],
                updated_at,
                event,
            )
            run.jobs = self._jobs(run_id, jobs)
            self.workflow_runs[run_id] = run
        return run

    def attempt(self, run_id: int, *, status: str = "completed", conclusion: str | None = "success", jobs=()) -> None:
        with self._lock:
            run = self.workflow_runs[run_id]
            run.status, run.conclusion = status, conclusion
            run.jobs = self._jobs(run_id, jobs)

    def pull_of(self, owner: str, name: str, branch: str) -> FakePull | None:
        return next(
            (item for item in self.pulls.values() if (item.owner, item.name, item.head) == (owner, name, branch)),
            None,
        )

    def covers(self, token: str, owner: str, repo: str) -> bool:
        with self._lock:
            found = self.app_tokens.get(token)
            if found is None or found.revoked or found.expires_at <= time.time():
                return False
            installation = self.installations[found.installation]
        same = owner.lower() == installation.account.lower()
        return same and repo.lower() in {name.lower() for name in found.repositories}

    def secrets(self) -> set[str]:
        with self._lock:
            return {
                self.client_secret,
                *self.tokens,
                *self.issued_codes,
                *self.device_codes,
                *self.app_tokens,
                *self.app_jwts,
            }

    def calls(self, path: str) -> list[Recorded]:
        return [r for r in self.requests if r.path == path]

    def _device_code(self, form: dict):
        if form.get("client_id") != self.client_id:
            return 404, {"error": "Not Found"}
        if self.device_account is None:
            return 400, {"error": "device_flow_disabled"}
        code = "dc_" + secrets.token_hex(16)
        with self._lock:
            self.device_codes[code] = _Device(self.device_account, list(self.device_steps), self.interval)
        return 200, {
            "device_code": code,
            "user_code": "WDJB-MJHT",
            "verification_uri": f"{self.url}/login/device",
            "expires_in": 900,
            "interval": self.interval,
        }

    def _access_token(self, form: dict):
        if form.get("grant_type") == DEVICE_GRANT:
            device = self.device_codes.get(form.get("device_code", ""))
            if form.get("client_id") != self.client_id or device is None:
                return 200, {"error": "incorrect_device_code"}
            if device.steps:
                step = device.steps[0] if device.steps[0] in ("expired_token", "access_denied") else device.steps.pop(0)
                if step == "slow_down":
                    device.interval += 5
                    return 200, {"error": "slow_down", "interval": device.interval}
                return 200, {"error": step}
            return 200, {"access_token": self.issue_token(device.account), "token_type": "bearer", "scope": "read:user"}
        if form.get("client_id") != self.client_id or form.get("client_secret") != self.client_secret:
            return 200, {"error": "incorrect_client_credentials"}
        with self._lock:
            code = self.codes.pop(form.get("code", ""), None)
        if code is None:
            return 200, {"error": "bad_verification_code"}
        if form.get("redirect_uri") != code.redirect_uri:
            return 200, {"error": "redirect_uri_mismatch"}
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if challenge != code.challenge:
            return 200, {"error": "bad_verification_code"}
        return 200, {"access_token": self.issue_token(code.account), "token_type": "bearer", "scope": "read:user"}

    def _authorize(self, query: dict):
        if query.get("client_id") != self.client_id or query.get("code_challenge_method") != "S256":
            return 400, {"error": "bad request"}
        if self.browser_account is None:
            return 403, {"error": "nobody is signed in to the fake github.com"}
        code = secrets.token_hex(10)
        with self._lock:
            redirect_uri, challenge = query["redirect_uri"], query["code_challenge"]
            self.codes[code] = _Code(self.browser_account, self.client_id, redirect_uri, challenge)
            self.issued_codes.append(code)
        location = query["redirect_uri"] + "?" + urlencode({"code": code, "state": query.get("state", "")})
        return 302, None, {"Location": location}

    def _user(self, headers: dict):
        scheme, _, token = headers.get("authorization", "").partition(" ")
        found = self.tokens.get(token) if scheme.lower() in ("bearer", "token") else None
        if found is None:
            return 401, {"message": "Bad credentials"}
        account = found[0]
        return 200, {"login": account.login, "id": account.id, "type": "User"}

    def _check_token(self, client_id: str, headers: dict, body: str):
        scheme, _, encoded = headers.get("authorization", "").partition(" ")
        given = base64.b64decode(encoded).decode() if scheme.lower() == "basic" else ""
        if client_id != self.client_id or given != f"{self.client_id}:{self.client_secret}":
            return 401, {"message": "Bad credentials"}
        token = json.loads(body or "{}").get("access_token")
        found = self.tokens.get(token)
        if found is None or found[1] != client_id:
            return 404, {"message": "Not Found"}
        account = found[0]
        return 200, {"app": {"client_id": client_id}, "user": {"login": account.login, "id": account.id}}

    def _jwt_refusal(self, headers: dict) -> str | None:
        refusal, _ = self._jwt_app(headers)
        return refusal

    def _jwt_app(self, headers: dict) -> tuple[str | None, str | None]:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        scheme, _, jwt = headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or jwt.count(".") != 2:
            return "A JSON web token could not be decoded", None
        with self._lock:
            self.app_jwts.append(jwt)
        head, body, signature = jwt.split(".")
        try:
            claims = json.loads(_unb64(body))
        except ValueError:
            return "A JSON web token could not be decoded", None
        issuer = str(claims.get("iss")) if isinstance(claims, dict) else None
        curator = issuer == self.curator_app_id
        app, public = ("curator", self.curator_app_public_key) if curator else ("workers", self.app_public_key)
        if public is None:
            return "Integration not found", None
        try:
            header, claims = json.loads(_unb64(head)), json.loads(_unb64(body))
            key = serialization.load_pem_public_key(public.encode())
            key.verify(_unb64(signature), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        except (ValueError, InvalidSignature):
            return "A JSON web token could not be decoded", None
        if not isinstance(header, dict) or header.get("alg") != "RS256" or not isinstance(claims, dict):
            return "A JSON web token could not be decoded", None
        if str(claims.get("iss")) not in (self.app_id, self.curator_app_id):
            return "Integration not found", None
        now, issued, expires = time.time(), claims.get("iat"), claims.get("exp")
        if type(issued) is not int or issued > now + JWT_LEEWAY_SECONDS:
            refusal = "'Issued at' claim ('iat') must be an Integer representing the time that the assertion was issued"
            return refusal, None
        if type(expires) is not int or expires <= now:
            return "'Expiration time' claim ('exp') must be a numeric value representing the future time", None
        if expires > now + JWT_MAX_SECONDS:
            return "'Expiration time' claim ('exp') is too far in the future", None
        return None, app

    def _installation(self, owner: str, repo: str, headers: dict):
        refusal, app = self._jwt_app(headers)
        if refusal:
            return 401, {"message": refusal}
        with self._lock:
            for found in self.installations.values():
                names = {name.lower() for name in found.repos}
                if found.app == app and found.account.lower() == owner.lower() and repo.lower() in names:
                    return 200, {
                        "id": found.id,
                        "account": {"login": found.account, "type": "User"},
                        "repository_selection": "selected",
                        "permissions": dict(found.permissions),
                        "suspended_at": None,
                    }
        return 404, {"message": "Not Found"}

    def _access_tokens(self, installation_id: str, headers: dict, body: str):
        refusal, app = self._jwt_app(headers)
        if refusal:
            return 401, {"message": refusal}
        found = self.installations.get(int(installation_id)) if installation_id.isdigit() else None
        if found is None or found.app != app:
            return 404, {"message": "Not Found"}
        if found.suspended:
            return 403, {"message": "This installation has been suspended"}
        try:
            asked = json.loads(body or "{}")
        except ValueError:
            return 400, {"message": "Problems parsing JSON"}
        names = asked.get("repositories")
        names = sorted(found.repos) if names is None else names
        repos = {name.lower(): name for name in found.repos}
        if not names or any(name.lower() not in repos for name in names):
            return 422, {
                "message": "There is at least one repository that does not exist or is not accessible to the parent "
                "installation."
            }
        permissions = asked.get("permissions") or dict(found.permissions)
        for name, level in permissions.items():
            if _LEVELS.get(level, 99) > _LEVELS.get(found.permissions.get(name), 0):
                return 422, {"message": "The permissions requested are not granted to this installation."}
        token = "ghs_" + secrets.token_hex(18)
        expires = time.time() + APP_TOKEN_SECONDS
        covered = tuple(sorted(repos[name.lower()] for name in names))
        with self._lock:
            self.app_tokens[token] = AppToken(found.id, covered, dict(permissions), expires)
        return 201, {
            "token": token,
            "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expires)),
            "permissions": permissions,
            "repository_selection": "selected",
            "repositories": [{"name": name, "full_name": f"{found.account}/{name}"} for name in covered],
        }

    def _permission(self, owner: str, repo: str, login: str, headers: dict):
        scheme, _, token = headers.get("authorization", "").partition(" ")
        with self._lock:
            found = self.app_tokens.get(token) if scheme.lower() in ("bearer", "token") else None
            if found is None or found.revoked or found.expires_at <= time.time():
                return 401, {"message": "Bad credentials"}
            installation = self.installations[found.installation]
            opens = owner.lower() == installation.account.lower() and repo.lower() in {
                name.lower() for name in found.repositories
            }
            account_id = self.accounts.get(login.lower())
            role = self.collaborators.get((owner.lower(), repo.lower(), login.lower()))
        if not opens or account_id is None:
            return 404, {"message": "Not Found"}
        if login.lower() == owner.lower():
            role = "admin"
        role = role or "none"
        return 200, {
            "permission": LEGACY_PERMISSIONS.get(role, "none"),
            "role_name": role,
            "user": {"login": login, "id": account_id, "type": "User"},
        }

    def _revoke_token(self, headers: dict):
        scheme, _, token = headers.get("authorization", "").partition(" ")
        with self._lock:
            found = self.app_tokens.get(token) if scheme.lower() in ("bearer", "token") else None
            if found is None or found.revoked or found.expires_at <= time.time():
                return 401, {"message": "Bad credentials"}
            found.revoked = True
        return 204, None

    def _api_token(self, headers: dict, owner: str, name: str, permission: str, level: str):
        scheme, _, token = headers.get("authorization", "").partition(" ")
        with self._lock:
            found = self.app_tokens.get(token) if scheme.lower() in ("bearer", "token") else None
            if found is None or found.revoked or found.expires_at <= time.time():
                return None, None, (401, {"message": "Bad credentials"})
            installation = self.installations[found.installation]
        opens = owner.lower() == installation.account.lower() and name.lower() in {
            item.lower() for item in found.repositories
        }
        if not opens or (owner.lower(), name.lower()) not in self.repos:
            return None, None, (404, {"message": "Not Found"})
        if _LEVELS.get(found.permissions.get(permission), 0) < _LEVELS[level]:
            return None, None, (403, {"message": "Resource not accessible by integration"})
        return found, installation.app, None

    def _repo_answer(self, repo: FakeRepo) -> dict:
        return {"full_name": f"{repo.owner}/{repo.name}", "default_branch": repo.default_branch}

    def _pull_answer(self, pull: FakePull) -> dict:
        repo = self.repos[(pull.owner.lower(), pull.name.lower())]
        listed = len(repo.files.get(pull.head, []))
        return {
            "changed_files": repo.claimed_files.get(pull.head, listed),
            "number": pull.number,
            "state": pull.state,
            "merged": pull.merged,
            "mergeable": pull.mergeable,
            "html_url": f"https://github.com/{pull.owner}/{pull.name}/pull/{pull.number}",
            "draft": pull.draft,
            "title": pull.title,
            "head": {"ref": pull.head, "sha": pull.head_sha},
            "base": {"ref": pull.base, "sha": pull.base_sha},
            "merge_commit_sha": pull.merge_sha,
            "merged_at": pull.merged_at,
            "merged_by": {"login": pull.merged_by} if pull.merged_by else None,
            "created_at": pull.created_at or pull.merged_at or _now(),
            "updated_at": _updated(pull),
        }

    def _upload_pack(self, owner: str, name: str, headers: dict, body: str):
        scheme, _, encoded = headers.get("authorization", "").partition(" ")
        try:
            user, _, token = base64.b64decode(encoded).decode().partition(":")
        except ValueError:
            user, token = "", ""
        if scheme.lower() != "basic" or user != "x-access-token":
            return 401, {"message": "Authentication failed"}
        _, _, refused = self._api_token({"authorization": f"token {token}"}, owner, name, "contents", "read")
        if refused:
            return refused
        asked, at = [], 0
        while at < len(body):
            size = int(body[at : at + 4], 16)
            if size >= 4:
                asked.append(body[at + 4 : at + size].rstrip("\n"))
            at += max(size, 4)
        if "command=ls-refs" not in asked or headers.get("git-protocol") != "version=2":
            return 400, {"message": "only ls-refs of protocol version 2"}
        prefixes = [line.removeprefix("ref-prefix ") for line in asked if line.startswith("ref-prefix ")]
        peel = "peel" in asked
        with self._lock:
            refs = sorted(self.repos[(owner.lower(), name.lower())].refs.items())
        lines = []
        for ref, (sha, peeled) in refs:
            if prefixes and not any(ref.startswith(prefix) for prefix in prefixes):
                continue
            text = f"{sha} {ref}" + (f" peeled:{peeled}" if peel and peeled else "") + "\n"
            lines.append(f"{len(text) + 4:04x}{text}")
        return 200, ("".join(lines) + "0000").encode()

    def _blocks(self, repo: FakeRepo, branch: str, app: str | None) -> list[dict]:
        if branch != repo.default_branch:
            return []
        return [
            item
            for item in repo.rulesets
            if item.get("enforcement") == "active"
            and "update" in item.get("rules", ())
            and app not in item.get("bypass", ())
        ]

    def _run_answer(self, run: FakeWorkflowRun) -> dict:
        return {
            "id": run.id,
            "name": run.workflow.rsplit(".", 1)[0],
            "path": f".github/workflows/{run.workflow}",
            "head_branch": run.tag,
            "head_sha": run.sha,
            "event": run.event,
            "status": run.status,
            "conclusion": run.conclusion,
            "html_url": f"https://github.com/{run.owner}/{run.name}/actions/runs/{run.id}",
            "run_attempt": run.attempt,
            "run_started_at": run.started_at,
            "created_at": run.started_at,
            "updated_at": run.updated_at or run.started_at,
        }

    def _job_answer(self, run: FakeWorkflowRun, job: dict) -> dict:
        failed = job["conclusion"] in ("failure", "timed_out")
        steps = [{"number": 1, "name": "Set up job", "status": "completed", "conclusion": "success"}]
        if job.get("step"):
            steps.append({"number": 2, "name": job["step"], "status": "completed", "conclusion": job["conclusion"]})
        return {
            "id": job["id"],
            "run_id": run.id,
            "run_attempt": run.attempt,
            "name": job["name"],
            "status": job["status"],
            "conclusion": job["conclusion"],
            "html_url": f"https://github.com/{run.owner}/{run.name}/actions/runs/{run.id}/job/{job['id']}",
            "steps": steps if failed or job.get("step") else steps[:1],
        }

    def _actions_api(self, method: str, owner: str, name: str, rest: list[str], query: dict, need, body: str = ""):
        runs = [run for run in self.workflow_runs.values() if (run.owner, run.name) == (owner, name)]
        if method == "POST" and len(rest) == 4 and rest[1] == "workflows" and rest[3] == "dispatches":
            _, app, refused = need("actions", "write")
            if refused:
                return refused
            ref = json.loads(body or "{}").get("ref")
            with self._lock:
                self.dispatches.append((owner, name, rest[2], ref, app))
            return 204, None
        if method == "POST" and len(rest) == 4 and rest[1] == "runs" and rest[3] == "rerun-failed-jobs":
            _, app, refused = need("actions", "write")
            if refused:
                return refused
            run = next((item for item in runs if str(item.id) == rest[2]), None)
            if run is None:
                return 404, {"message": "Not Found"}
            with self._lock:
                run.status, run.conclusion, run.attempt = "queued", None, run.attempt + 1
                self.reruns.append((owner, name, run.id, app))
            return 201, {}
        _, _, refused = need("actions", "read")
        if refused:
            return refused
        if rest[1:2] == ["workflows"] and rest[3:] == ["runs"]:
            found = [
                self._run_answer(run)
                for run in runs
                if run.workflow == rest[2]
                and run.sha == query.get("head_sha", run.sha)
                and query.get("event", "push") == run.event
                and query.get("status") in (None, run.status, run.conclusion)
            ]
            return 200, {"total_count": len(found), "workflow_runs": found}
        run = next((item for item in runs if rest[1:2] == ["runs"] and str(item.id) == rest[2]), None)
        if run is not None and len(rest) == 3:
            return 200, self._run_answer(run)
        if run is not None and rest[3:] == ["jobs"]:
            jobs = [self._job_answer(run, job) for job in run.jobs]
            return 200, {"total_count": len(jobs), "jobs": jobs}
        if rest[1:2] == ["jobs"] and rest[3:] == ["logs"] and rest[2].isdigit() and int(rest[2]) in self.job_logs:
            return 302, None, {"Location": f"{self.url}/_logs/{rest[2]}"}
        return 404, {"message": "Not Found"}

    def _curator_api(self, method: str, parts: list[str], query: dict, headers: dict, body: str):
        owner, name, rest = parts[1], parts[2], parts[3:]
        repo = self.repos.get((owner.lower(), name.lower()))

        def need(permission: str, level: str):
            return self._api_token(headers, owner, name, permission, level)

        if rest[:1] == ["actions"] and len(rest) >= 3:
            return self._actions_api(method, repo.owner, repo.name, rest, query, need, body)

        if method == "GET" and not rest:
            _, _, refused = need("metadata", "read")
            return refused or (200, self._repo_answer(repo))
        if method == "GET" and rest[:1] == ["branches"] and len(rest) >= 2:
            _, _, refused = need("metadata", "read")
            if refused:
                return refused
            branch = "/".join(rest[1:])
            if branch not in repo.heads:
                return 404, {"message": "Branch not found"}
            sha = repo.heads[branch]
            when = dict(repo.history).get(sha)
            return 200, {"name": branch, "commit": {"sha": sha, "commit": {"committer": {"date": when}}}}
        if method == "GET" and rest[:2] == ["git", "trees"] and len(rest) == 3:
            _, _, refused = need("contents", "read")
            if refused:
                return refused
            files = repo.trees.get(rest[2])
            if files is None:
                return 404, {"message": "Not Found"}
            entries = [
                {
                    "path": path,
                    "mode": repo.modes.get((rest[2], path), "100644"),
                    "type": "commit" if repo.modes.get((rest[2], path)) == "160000" else "blob",
                    "sha": sha,
                    **({"size": len(repo.blobs[sha])} if sha in repo.blobs else {}),
                }
                for path, sha in sorted(files.items())
            ]
            return 200, {"sha": rest[2], "tree": entries, "truncated": rest[2] in repo.cut_trees}
        if method == "GET" and rest[:2] == ["git", "blobs"] and len(rest) == 3:
            _, _, refused = need("contents", "read")
            if refused:
                return refused
            if rest[2] not in repo.blobs:
                return 404, {"message": "Not Found"}
            data = repo.blobs[rest[2]]
            encoded = base64.b64encode(data).decode()
            return 200, {"sha": rest[2], "size": len(data), "encoding": "base64", "content": encoded}
        if method == "GET" and rest[:1] == ["compare"] and len(rest) == 2:
            _, _, refused = need("contents", "read")
            if refused:
                return refused
            base, _, head = (unquote(part) for part in rest[1].partition("..."))
            if base in repo.heads and repo.heads.get(head, head) in {repo.heads[base], *repo.contained.get(base, ())}:
                status = "identical" if repo.heads.get(head, head) == repo.heads[base] else "behind"
                return 200, {"status": status, "ahead_by": 0, "behind_by": 1, "commits": [], "files": []}
            shas = [sha for sha, _ in repo.history]
            named = head
            base = repo.heads.get(base, base) if base not in shas and base not in repo.merge_bases else base
            head = repo.heads.get(head, head) if head not in shas and head not in repo.merge_bases else head
            if head in repo.merge_bases and head not in shas:
                merge_base = {"sha": repo.merge_bases[head]}
                found = {
                    "status": "ahead",
                    "ahead_by": 1,
                    "behind_by": 0,
                    "commits": [],
                    "merge_base_commit": merge_base,
                }
                if named in repo.files:
                    found["files"] = list(repo.files[named])
                return 200, found
            if base not in shas or head not in shas:
                return 404, {"message": "Not Found"}
            low, high = shas.index(base), shas.index(head)
            ahead, behind = max(high - low, 0), max(low - high, 0)
            status = "identical" if low == high else ("ahead" if high > low else "behind")
            size, page = int(query.get("per_page", "250")), int(query.get("page", "1"))
            listed = repo.history[low + 1 : high + 1][(page - 1) * size : page * size]
            commits = [
                {"sha": sha, "commit": {"message": repo.messages.get(sha, ""), "committer": {"date": when}}}
                for sha, when in listed
            ]
            found = {"status": status, "ahead_by": ahead, "behind_by": behind, "commits": commits}
            found["total_commits"] = ahead
            base_commit = {"sha": base, "commit": {"committer": {"date": repo.history[low][1]}}}
            return 200, {**found, "merge_base_commit": {"sha": shas[min(low, high)]}, "base_commit": base_commit}
        if method == "GET" and rest[:1] == ["contents"] and len(rest) >= 2:
            _, _, refused = need("contents", "read")
            if refused:
                return refused
            text = repo.contents.get((query.get("ref"), "/".join(rest[1:])))
            if text is None:
                return 404, {"message": "Not Found"}
            encoded = base64.b64encode(text.encode()).decode()
            return 200, {"type": "file", "encoding": "base64", "path": "/".join(rest[1:]), "content": encoded}
        if method == "GET" and rest[:2] == ["rules", "branches"]:
            _, _, refused = need("metadata", "read")
            if refused:
                return refused
            branch = "/".join(rest[2:])
            rules = []
            for item in repo.rulesets if branch == repo.default_branch else []:
                if item.get("enforcement") in ("active", "evaluate"):
                    rules += [
                        {"type": rule, "ruleset_id": item["id"], "ruleset_source_type": "Repository"}
                        for rule in item.get("rules", ())
                    ]
                    if item.get("required_checks"):
                        checks = [
                            check if isinstance(check, dict) else {"context": check}
                            for check in item["required_checks"]
                        ]
                        rules.append(
                            {
                                "type": "required_status_checks",
                                "ruleset_id": item["id"],
                                "ruleset_source_type": "Repository",
                                "parameters": {
                                    "required_status_checks": checks,
                                    "strict_required_status_checks_policy": False,
                                },
                            }
                        )
            return 200, rules
        if method == "GET" and rest[:1] == ["rulesets"] and len(rest) == 2:
            _, app, refused = need("metadata", "read")
            if refused:
                return refused
            found = next((item for item in repo.rulesets if str(item["id"]) == rest[1]), None)
            if found is None:
                return 404, {"message": "Not Found"}
            answer = {
                "id": found["id"],
                "name": found.get("name", "default branch"),
                "enforcement": found.get("enforcement", "active"),
                "rules": [{"type": rule} for rule in found.get("rules", ())],
            }
            if not found.get("hide_bypass"):
                answer["current_user_can_bypass"] = "always" if app in found.get("bypass", ()) else "never"
            return 200, answer
        if rest == ["pulls"] and method == "POST":
            _, _, refused = need("pull_requests", "write")
            if refused:
                return refused
            asked = json.loads(body or "{}")
            branch, base = asked.get("head"), asked.get("base")
            with self._lock:
                queued = self.pull_refusals.pop(0) if self.pull_refusals else None
            if queued is not None:
                return queued
            if branch not in repo.heads:
                return 422, _invalid({"resource": "PullRequest", "field": "head", "code": "invalid"})
            if any(
                (item.owner, item.name, item.head, item.base, item.state)
                == (repo.owner, repo.name, branch, base, "open")
                for item in self.pulls.values()
            ):
                return 422, _invalid(
                    {"resource": "PullRequest", "code": "custom", "message": "A pull request already exists"}
                )
            if asked.get("draft") is True and not repo.drafts:
                return 422, _invalid({"resource": "PullRequest", "code": "custom", "message": NO_DRAFTS})
            number = 1 + sum(1 for key in self.pulls if key[:2] == (owner.lower(), name.lower()))
            pull = FakePull(
                number,
                repo.owner,
                repo.name,
                branch,
                repo.heads[branch],
                base,
                base_sha=repo.heads.get(base),
                draft=asked.get("draft") is True,
                title=str(asked.get("title") or ""),
            )
            with self._lock:
                self.pulls[(owner.lower(), name.lower(), number)] = pull
            return 201, self._pull_answer(pull)
        if rest == ["pulls"] and method == "GET":
            _, _, refused = need("pull_requests", "read")
            if refused:
                return refused
            if "head" not in query:
                held = [item for item in self.pulls.values() if (item.owner, item.name) == (repo.owner, repo.name)]
                key = (lambda item: _updated(item)) if query.get("sort") == "updated" else (lambda item: item.number)
                held.sort(key=key, reverse=query.get("direction", "desc") == "desc")
                held = [item for item in held if query.get("state", "open") in ("all", item.state)]
                size, page = int(query.get("per_page", 30)), int(query.get("page", 1))
                return 200, [self._pull_answer(item) for item in held[(page - 1) * size : page * size]]
            branch = (query.get("head") or "").partition(":")[2]
            found = [
                self._pull_answer(item)
                for item in sorted(self.pulls.values(), key=lambda item: item.number, reverse=True)
                if (item.owner, item.name, item.head) == (repo.owner, repo.name, branch)
                and query.get("state", "open") in ("all", item.state)
                and item.base == query.get("base", item.base)
            ]
            return 200, found
        if rest[:1] == ["pulls"] and len(rest) >= 2 and rest[1].isdigit():
            pull = self.pulls.get((owner.lower(), name.lower(), int(rest[1])))
            if pull is None:
                return 404, {"message": "Not Found"}
            if method == "GET" and len(rest) == 2:
                _, _, refused = need("pull_requests", "read")
                return refused or (200, self._pull_answer(pull))
            if method == "GET" and rest[2:] == ["commits"]:
                _, _, refused = need("pull_requests", "read")
                if refused:
                    return refused
                message = repo.messages.get(pull.head_sha, "the Builder's change")
                return 200, [{"sha": pull.head_sha, "commit": {"message": message}}]
            if method == "GET" and rest[2:] == ["files"]:
                _, _, refused = need("pull_requests", "read")
                if refused:
                    return refused
                page = int(query.get("page", "1"))
                files = repo.files.get(pull.head, [])
                return 200, files[(page - 1) * 100 : page * 100]
            if method == "PATCH" and len(rest) == 2:
                _, _, refused = need("pull_requests", "write")
                if refused:
                    return refused
                asked = json.loads(body or "{}")
                with self._lock:
                    if asked.get("state") == "closed":
                        pull.state = "closed"
                    if isinstance(asked.get("base"), str):
                        pull.base = asked["base"]
                return 200, self._pull_answer(pull)
            if method == "PUT" and rest[2:] == ["merge"]:
                _, app, refused = need("contents", "write")
                if refused:
                    return refused
                asked = json.loads(body or "{}")
                with self._lock:
                    queued = self.merge_refusals.pop(0) if self.merge_refusals else None
                if queued is not None:
                    return queued
                if pull.state != "open":
                    return 405, {"message": "Pull Request is not mergeable"}
                if asked.get("sha") != pull.head_sha:
                    return 409, {"message": "Head branch was modified. Review and try the merge again."}
                if self._blocks(repo, pull.base, app):
                    return 405, {"message": "Repository rule violations found"}
                merged = secrets.token_hex(20)
                with self._lock:
                    if pull.head_sha in repo.trees:
                        repo.trees[merged] = dict(repo.trees[pull.head_sha])
                        for (commit, path), mode in list(repo.modes.items()):
                            if commit == pull.head_sha:
                                repo.modes[(merged, path)] = mode
                    pull.state, pull.merged, pull.merge_sha = "closed", True, merged
                    pull.merged_at, pull.merged_by = _now(), f"evo-agents-{app}[bot]"
                    repo.heads[pull.base] = merged
                    repo.contained.setdefault(pull.base, set()).add(pull.head_sha)
                    self.merges.append((repo.owner, repo.name, pull.number, asked.get("sha"), app))
                return 200, {"sha": merged, "merged": True, "message": "Pull Request successfully merged"}
        if method == "GET" and rest[:1] == ["commits"] and len(rest) == 3 and rest[2] == "check-runs":
            _, _, refused = need("checks", "read")
            if refused:
                return refused
            found = self.check_runs.get(rest[1], [])
            return 200, {"total_count": len(found), "check_runs": found}
        if method == "GET" and rest[:1] == ["commits"] and len(rest) == 3 and rest[2] == "pulls":
            _, _, refused = need("pull_requests", "read")
            if refused:
                return refused
            held = [item for item in self.pulls.values() if (item.owner, item.name) == (repo.owner, repo.name)]
            return 200, [self._pull_answer(item) for item in held if item.head_sha == rest[1]]
        if method == "GET" and rest[:1] == ["commits"] and len(rest) == 3 and rest[2] == "status":
            _, _, refused = need("statuses", "read")
            if refused:
                return refused
            return 200, self.statuses.get(rest[1], {"state": "pending", "total_count": 0, "statuses": []})
        if method == "POST" and rest == ["git", "refs"]:
            _, app, refused = need("contents", "write")
            if refused:
                return refused
            asked = json.loads(body or "{}")
            ref, sha = asked.get("ref"), asked.get("sha")
            with self._lock:
                if ref in repo.refs:
                    return 422, {"message": "Reference already exists"}
                repo.refs[ref] = (sha, None)
                self.made_refs.append((repo.owner, repo.name, ref, sha, app))
            return 201, {"ref": ref, "object": {"sha": sha, "type": "commit"}}
        if method == "DELETE" and rest[:3] == ["git", "refs", "heads"] and len(rest) > 3:
            _, _, refused = need("contents", "write")
            if refused:
                return refused
            branch = "/".join(rest[3:])
            with self._lock:
                if branch == repo.default_branch or repo.heads.pop(branch, None) is None:
                    return 422, {"message": "Reference does not exist"}
                self.deleted_branches.append((repo.owner, repo.name, branch))
            return 204, None
        if method == "POST" and rest == ["check-runs"]:
            _, app, refused = need("checks", "write")
            if refused:
                return refused
            asked = json.loads(body or "{}")
            check_id = 9000 + sum(len(items) for items in self.check_runs.values())
            made = {**asked, "id": check_id, "app": {"slug": f"evo-agents-{app}"}}
            with self._lock:
                self.check_runs.setdefault(asked["head_sha"], []).append(made)
            return 201, made
        if method == "POST" and len(rest) == 3 and rest[0] == "issues" and rest[2] == "comments" and repo is not None:
            _, app, refused = need("pull_requests", "write")
            if refused:
                return refused
            asked = json.loads(body or "{}")
            with self._lock:
                comment_id = 7000 + len(self.comments)
                url = f"https://github.com/{repo.owner}/{repo.name}/pull/{rest[1]}#issuecomment-{comment_id}"
                made = {"repo": f"{repo.owner}/{repo.name}", "number": int(rest[1]), "body": asked["body"]}
                self.comments.append({**made, "id": comment_id, "app": app})
            return 201, {"id": comment_id, "html_url": url}
        return 404, {"message": "Not Found"}

    def answer(self, method: str, path: str, query: dict, headers: dict, body: str):
        self.requests.append(Recorded(method, path, query, headers, body))
        if self.delay:
            time.sleep(self.delay)
        if self.status is not None:
            return self.status, {"message": "unavailable"}
        if self.limit is not None:
            return self.limit[0], {"message": "API rate limit exceeded"}, self.limit[1]
        form = {k: v[0] for k, v in parse_qs(body).items()} if method == "POST" else {}
        if method == "POST" and path == "/login/device/code":
            return self._device_code(form)
        if method == "POST" and path == "/login/oauth/access_token":
            return self._access_token(form)
        if method == "GET" and path == "/login/oauth/authorize":
            return self._authorize(query)
        if method == "GET" and path == "/user":
            return self._user(headers)
        if method == "POST" and path.startswith("/applications/") and path.endswith("/token"):
            return self._check_token(path.split("/")[2], headers, body)
        parts = path.strip("/").split("/")
        if method == "GET" and parts[0] == "repos" and parts[3:] == ["installation"]:
            return self._installation(parts[1], parts[2], headers)
        permission = len(parts) == 6 and (parts[0], parts[3], parts[5]) == ("repos", "collaborators", "permission")
        if method == "GET" and permission:
            return self._permission(parts[1], parts[2], parts[4], headers)
        if method == "POST" and parts[:2] == ["app", "installations"] and parts[3:] == ["access_tokens"]:
            return self._access_tokens(parts[2], headers, body)
        if method == "DELETE" and path == "/installation/token":
            return self._revoke_token(headers)
        pack = len(parts) == 3 and parts[1].endswith(".git") and parts[2] == "git-upload-pack"
        if method == "POST" and pack and (parts[0].lower(), parts[1][:-4].lower()) in self.repos:
            return self._upload_pack(parts[0], parts[1][:-4], headers, body)
        if parts[0] == "repos" and len(parts) >= 3 and (parts[1].lower(), parts[2].lower()) in self.repos:
            return self._curator_api(method, parts, query, headers, body)
        if path == "/moved":
            return 302, None, {"Location": f"{self.url}/user"}
        if method == "GET" and path.startswith("/_logs/") and path[len("/_logs/") :].isdigit():
            text = self.job_logs.get(int(path[len("/_logs/") :]))
            return (404, {"message": "gone"}) if text is None else (200, text.encode())
        return 404, {"message": "Not Found"}


def _invalid(*errors: dict) -> dict:
    return {"message": "Validation Failed", "errors": list(errors)}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _updated(pull: FakePull) -> str:
    return pull.updated_at or pull.merged_at or pull.created_at or _now()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def _handler(fake: FakeGitHub):
    class Handler(BaseHTTPRequestHandler):
        def _serve(self, method: str) -> None:
            parts = urlsplit(self.path)
            length = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(length).decode() if length else ""
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            headers = {k.lower(): v for k, v in self.headers.items()}
            status, payload, *extra = fake.answer(method, parts.path, query, headers, body)
            raw = isinstance(payload, bytes)
            data = payload if raw else b"" if payload is None else json.dumps(payload).encode()
            self.send_response(status)
            for name, value in (extra[0] if extra else {}).items():
                self.send_header(name, value)
            self.send_header("Content-Type", "application/x-git-upload-pack-result" if raw else "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._serve("GET")

        def do_POST(self):
            self._serve("POST")

        def do_DELETE(self):
            self._serve("DELETE")

        def do_PUT(self):
            self._serve("PUT")

        def do_PATCH(self):
            self._serve("PATCH")

        def log_message(self, format, *args):
            pass

    return Handler
