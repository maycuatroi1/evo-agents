"""The shapes of the hub as the OAuth authorization server of /mcp (``evo_agents.hub.server.identity.routes.oauth``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, Field

PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER_PATH = "/.well-known/oauth-authorization-server"
AUTHORIZE_PATH = "/v1/oauth/authorize"
TOKEN_PATH = "/v1/oauth/token"
CONSENT_PAGE = "/oauth/consent"
SCOPES = ("mcp",)
OFFLINE_ACCESS = "offline_access"
CODE_TTL = timedelta(minutes=5)
ACCESS_TTL = timedelta(hours=1)
GRANT_TTL = timedelta(days=30)
CONSENT_WINDOW_SECONDS = 600
CONSENT_PURPOSE = "oauth-consent"
CODE_PREFIX = "evq_"
CODE, ACCESS, REFRESH = "code", "access", "refresh"
MAX_STATE = 256
MAX_URL = 256
MAX_SCOPE = 100
MAX_FORM_BYTES = 16 * 1024


@dataclass(frozen=True)
class ClientDocument:
    client_id: str
    host: str
    name: str
    redirect_uris: tuple[str, ...]


@dataclass(frozen=True)
class AuthorizeRequest:
    client_id: str
    redirect_uri: str
    code_challenge: str
    resource: str
    state: str | None
    scope: str | None


@dataclass(frozen=True)
class GrantRow:
    token_id: int
    user_id: int
    client_id: str
    client_name: str
    sink: str
    resource: str
    redirect_uri: str
    code_challenge: str
    revoked: bool
    secret_id: int
    spent: bool
    expired: bool


class OAuthError(Exception):
    def __init__(self, error: str, description: str, *, redirect_uri: str | None = None, state: str | None = None):
        super().__init__(description)
        self.error = error
        self.description = description
        self.redirect_uri = redirect_uri
        self.state = state


class ProtectedResource(BaseModel):
    resource: str = Field(description="the URL of /mcp as clients name it, EVO_HUB_PUBLIC_URL followed by /mcp")
    authorization_servers: list[str] = Field(description="the hub's issuer, first and only")
    bearer_methods_supported: list[str]
    scopes_supported: list[str]
    resource_name: str


class AuthorizationServer(BaseModel):
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    response_types_supported: list[str]
    grant_types_supported: list[str]
    token_endpoint_auth_methods_supported: list[str] = Field(
        description="none: a client identified by a Client ID Metadata Document is a public client that proves PKCE"
    )
    code_challenge_methods_supported: list[str]
    scopes_supported: list[str]
    client_id_metadata_document_supported: bool
    authorization_response_iss_parameter_supported: bool


class ConsentView(BaseModel):
    client_id: str = Field(description="the URL of the client's metadata document")
    client_host: str = Field(description="the host of client_id, which names the client: its document is self-asserted")
    client_name: str = Field(description="client_name of the document, as the client calls itself")
    redirect_uri: str
    redirect_host: str
    loopback_only: bool = Field(description="every redirect URI of the client is a loopback address of this device")
    login: str = Field(description="the member the grant acts as")
    sink: str = Field(description="the sink the client's sessions read with")
    resource: str


class ConsentDecision(BaseModel):
    request: str = Field(min_length=1, max_length=4096, description="the signed request the consent page was given")
    approve: bool


class ConsentAnswer(BaseModel):
    redirect_to: str = Field(description="where the browser goes next: the client's redirect URI with a code or error")


class TokenAnswer(BaseModel):
    access_token: str = Field(description="evc_..., shown once; the hub keeps only its SHA-256")
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int = Field(description="seconds the access token lives")
    refresh_token: str = Field(description="evn_..., good for one refresh: the next answer brings another")
    scope: str


class TokenErrorBody(BaseModel):
    error: str = Field(description="an RFC 6749 error code, such as invalid_grant")
    error_description: str
