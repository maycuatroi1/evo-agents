"""The audit trail: one row per command that changes something, written in the transaction of the change.

The actions and their targets are listed in docs/hub.md, section The audit trail."""

from __future__ import annotations

import re

from sqlalchemy import BigInteger, Insert, String, bindparam, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables

LOGIN = "auth.login"
LOGOUT = "auth.logout"
TOKEN_REVOKE = "token.revoke"
OAUTH_GRANT = "oauth.grant"
OAUTH_CODE_REUSE = "oauth.code_reuse"
OAUTH_REFRESH_REUSE = "oauth.refresh_reuse"
AUTH_APP_CREATE = "auth_app.create"
AUTH_APP_REVOKE = "auth_app.revoke"
DLP_POLICY = "dlp.policy"
WEBHOOK_CREATE = "webhook.create"
WEBHOOK_UPDATE = "webhook.update"
WEBHOOK_DELETE = "webhook.delete"
WEBHOOK_REDELIVER = "webhook.redeliver"
EMAIL_ADD = "user_email.add"
EMAIL_REMOVE = "user_email.remove"
GRANT_PUT = "grant.put"
USER_ADMIN = "user.admin"
GRANT_DELETE = "grant.delete"
PROJECT_REGISTER = "project.register"
PROJECT_UPDATE = "project.update"
PROJECT_ARCHIVE = "project.archive"
PROJECT_UNARCHIVE = "project.unarchive"
SANDBOX_SET = "sandbox.set"
SANDBOX_CLEAR = "sandbox.clear"
DOCS_ARCHIVE = "docs.archive"
DOCS_UNARCHIVE = "docs.unarchive"
INVITE_CREATE = "invite.create"
INVITE_ACCEPT = "invite.accept"
INVITE_REVOKE = "invite.revoke"
BLOB_COMMIT = "blob.commit"
KG_CONFIG = "kg.config"
KG_INGEST = "kg.ingest"
KG_BUILD = "kg.build"
KG_PRUNE = "kg.prune"
KG_SCRUB = "kg.scrub"
LOGS_READ = "logs.read"
KG_FORGET = "kg.forget"
KG_REVIEW = "kg.review"
KG_DECISION = "kg.decision"
KG_SETTINGS = "kg.settings"
KG_EVAL_SET = "kg.eval_set"
KG_UPLOAD = "kg.upload"
KG_GRAPH = "kg.graph"
KG_BRANCH = "kg.branch"
PROJECT_NETWORK = "project.network"
WORKER_PAIR = "worker.pair"
WORKER_JOIN = "worker.join"
WORKER_REGISTER = "worker.register"
WORKER_DRAIN = "worker.drain"
WORKER_UNDRAIN = "worker.undrain"
WORKER_REVOKE = "worker.revoke"
WORKER_DISPATCH_FROM = "worker.dispatch_from"
WORKER_UPDATE = "worker.update"
WORKER_POOL_CREATE = "worker_pool.create"
WORKER_POOL_UPDATE = "worker_pool.update"
WORKER_POOL_TOKEN = "worker_pool.token"
WORKER_POOL_TOKEN_REVOKE = "worker_pool.token_revoke"
WORKER_POOL_DELETE = "worker_pool.delete"
WORKER_POOL_NODE_ADD = "worker_pool.node_add"
WORKER_POOL_NODE_REMOVE = "worker_pool.node_remove"
WORKER_POOL_KG_SHARED = "worker_pool.kg_shared"
WORKER_UPDATE_NOW = "worker.update_now"
WORKER_UPDATE_NOW_CANCEL = "worker.update_now_cancel"
WORKER_BROWSER_INSTALL = "worker.browser_install"
WORKER_BROWSER_INSTALL_CANCEL = "worker.browser_install_cancel"
WORKER_SHARE = "worker.share"
WORKER_UNSHARE = "worker.unshare"
RUN_CAUSE = "run.cause"
RUN_PRIORITY = "run.priority"
RUN_PROFILE = "run.profile"
LOOP_ITEM_STATE = "loop.item_state"
RUN_DISPATCH = "run.dispatch"
RUN_DISPATCH_PLAN = "run.dispatch_plan"
RUN_DISPATCH_SYSTEM = "run.dispatch_system"
RUN_DISPATCH_AUTHOR = "run.dispatch_author"
RUN_DISPATCH_TASK = "run.dispatch_task"
RUN_STEP_REPORT = "run.step_report"
RUN_CANCEL = "run.cancel"
RUN_APPROVE = "run.approve"
RUN_TRIAGE_RERUN = "run.triage_rerun"
RUN_TRIAGE_INVITE = "run.triage_invite"
RUN_TRIAGE_PLAN_EDIT = "run.triage_plan_edit"
RUN_TRIAGE_CANCEL = "run.triage_cancel"
ORCHESTRATOR_ANSWER = "orchestrator.answer"
ORCHESTRATOR_REASSIGN = "orchestrator.reassign"
ORCHESTRATOR_ASK_OWNER = "orchestrator.ask_owner"
OPS_RERUN = "ops.rerun"
OPS_REDELIVER = "ops.redeliver"
OPS_ANSWER_WAIT = "ops.answer_wait"
OPS_ANSWER_DECISION = "ops.answer_decision"
OPS_CURATOR_RESUME = "ops.curator_resume"
OPS_READ = "ops.read"
OPS_FINDING = "ops.finding"
OPS_PRIORITY = "ops.priority"
OPS_PLAN_DISPATCH = "ops.plan_dispatch"
WORK_SET = "work.set"
WORK_HANDLED = "work.handled"
RUN_RERUN = "run.rerun"
RUN_MESSAGE = "run.message"
RUN_OUTPUT_DELETE = "run.output_delete"
RUN_TAKEOVER = "run.takeover"
RUN_HANDBACK = "run.handback"
RUN_FINISH = "run.finish"
RUN_OPEN_REPO = "run.open_repo"
DECISION_ANSWER = "decision.answer"
DECISION_FORWARD = "decision.forward"
DECISION_REMIND = "decision.remind"
DECISION_REVERSE = "decision.reverse"
DECISION_RULE = "decision.rule"
DECISION_RULE_DROP = "decision.rule_drop"
NOTIFICATION_READ = "notification.read"
NOTIFICATION_UNREAD = "notification.unread"
NOTIFICATION_SETTINGS = "notification.settings"
PUSH_DEVICE_ADD = "push_device.add"
PUSH_DEVICE_REMOVE = "push_device.remove"
TERMINAL_OPEN = "terminal.open"
TERMINAL_CLOSE = "terminal.close"
SECRET_PUT = "secret.put"
SECRET_BIND = "secret.bind"
SECRET_REBIND = "secret.rebind"
SECRET_DELETE = "secret.delete"
SECRET_COPY_OUT = "secret.copy_out"
SECRET_COPY_IN = "secret.copy_in"
SECRET_SCRUB = "secret.scrub"
CREDENTIAL_ADMIN_LIST = "credential.admin_list"
SHARE_CREATE = "share.create"
SHARE_TERMS_ACK = "share.terms_ack"
SHARE_REVOKE = "share.revoke"
SHARE_EXTEND = "share.extend"
ACCOUNT_SET = "account.set"
ACCOUNT_POLICY_PUT = "account.policy-put"
ACCOUNT_POLICY_DELETE = "account.policy-delete"
PROVIDER_ACCOUNT_PUT = "provider-account.put"
PROVIDER_ACCOUNT_SET = "provider-account.set"
PROVIDER_ACCOUNT_DELETE = "provider-account.delete"
ACCOUNT_FAILOVER = "account.failover"
AGENT_CREATE = "agent.create"
AGENT_UPDATE = "agent.update"
AGENT_DELETE = "agent.delete"
AGENT_PLACEMENT = "agent.placement"
SYSTEM_CREATE = "system.create"
SYSTEM_UPDATE = "system.update"
SYSTEM_DELETE = "system.delete"
SYSTEM_DEFAULT = "system.default"
SYSTEM_OPS_PAUSE = "system.ops-pause"
SYSTEM_OPS_RESUME = "system.ops-resume"
CRON_CREATE = "cron.create"
CRON_UPDATE = "cron.update"
CRON_DELETE = "cron.delete"
CRON_PAUSE = "cron.pause"
CRON_RESUME = "cron.resume"
CRON_RUN = "cron.run"
CRON_OFFER = "cron.offer"
CRON_DISMISS = "cron.dismiss"
CRON_HOOK_ON = "cron.hook-on"
CRON_HOOK_ROTATE = "cron.hook-rotate"
CRON_HOOK_OFF = "cron.hook-off"
CRON_HOOK_FIRE = "cron.hook-fire"
ACCOUNT_POOL_CREATE = "account-pool.create"
ACCOUNT_POOL_DELETE = "account-pool.delete"
ACCOUNT_POOL_ADD = "account-pool.add"
ACCOUNT_POOL_REMOVE = "account-pool.remove"
ACCOUNT_POOL_ATTACH = "account-pool.attach"
ACCOUNT_POOL_POLICY = "account-pool.policy"
GUARD_TERM_ADD = "guard-term.add"
GUARD_TERM_REMOVE = "guard-term.remove"
GUARD_TARGET_ADD = "guard-target.add"
GUARD_TARGET_REMOVE = "guard-target.remove"
GUARD_TARGET_SET = "guard-target.set"
AGENT_ACCOUNT_PUT = "agent-account.put"
AGENT_ACCOUNT_SET = "agent-account.set"
AGENT_ACCOUNT_DELETE = "agent-account.delete"
BROWSER_IDENTITY_CREATE = "browser_identity.create"
BROWSER_IDENTITY_DELETE = "browser_identity.delete"
BROWSER_IDENTITY_SAVE = "browser_identity.save"
BROWSER_IDENTITY_LEASE = "browser_identity.lease"
BROWSER_IDENTITY_LOGIN = "browser_identity.login"
BROWSER_IDENTITY_DISABLE = "browser_identity.disable"
BROWSER_IDENTITY_ENABLE = "browser_identity.enable"
BROWSER_IDENTITY_EDIT = "browser_identity.edit"
BROWSER_IDENTITY_DEFAULT = "browser_identity.default"
BROWSER_IDENTITY_NEEDS_LOGIN = "browser_identity.needs_login"
BROWSER_VIEW = "browser.view"
BROWSER_CONTROL = "browser.control"
CHAT_CREATE = "chat.create"
CHAT_ADD = "chat.add"
CHAT_REMOVE = "chat.remove"
CHAT_SHARE = "chat.share"
CHAT_MESSAGE = "chat.message"
CHAT_IMAGE = "chat.image"
CHAT_LABEL = "chat.label"
CHAT_BRIDGE = "chat.bridge"
CHAT_UNBRIDGE = "chat.unbridge"
CHAT_BRIDGE_SET = "chat.bridge_set"
PLUGIN_PUBLISH = "plugin.publish"
PLUGIN_INSTALL = "plugin.install"
PLUGIN_UPGRADE = "plugin.upgrade"
PLUGIN_REMOVE = "plugin.remove"
PLUGIN_DISABLE = "plugin.disable"
PLUGIN_LIMIT = "plugin.limit"
PLUGIN_PUBLISHER_ADD = "plugin.publisher.add"
PLUGIN_PUBLISHER_REMOVE = "plugin.publisher.remove"
PROJECT_SELF_MANAGED = "project.self_managed"
MARKET_SOURCE_ADD = "market.source.add"
MARKET_SOURCE_REMOVE = "market.source.remove"
MARKET_REQUEST = "market.request"
MARKET_LISTING_ADD = "market.listing.add"
MARKET_LISTING_CHANGE = "market.listing.change"
MARKET_BUNDLE_UPLOAD = "market.bundle.upload"
MARKET_ORDER_CREATE = "market.order.create"
MARKET_ORDER_PAID = "market.order.paid"
MARKET_ORDER_CANCEL = "market.order.cancel"
MARKET_LICENSE_ISSUE = "market.license.issue"
MARKET_PAYOUT = "market.payout"
MARKET_ORDER_PLACE = "market.order.place"
MARKET_LICENSE_RECEIVE = "market.license.receive"
MARKET_LICENSE_LAPSE = "market.license.lapse"
PLUGIN_PROJECT_ENABLE = "plugin.project-enable"
PLUGIN_GRANT = "plugin.grant"
PLUGIN_PROJECT_DISABLE = "plugin.project-disable"
PLUGIN_MENU = "plugin.menu"
AGENT_TYPE_ENABLE = "agent-type.enable"
AGENT_TYPE_DISABLE = "agent-type.disable"
PLUGIN_NOTIFY = "plugin.notify"
TASK_DISPATCH = "task.dispatch"
PLUGIN_CONFIG = "plugin.config"
SETTINGS_BRANDING = "settings.branding"
SETTINGS_FEATURES = "settings.features"
SETTINGS_OUTPUTS = "settings.outputs"
POLICY_SET = "policy.set"
GOAL_SET = "goal.set"
PROBLEM_SET = "problem.set"
PROBLEM_EVIDENCE = "problem.evidence"
RULE_SET = "rule.set"
RULE_ACCEPT = "rule.accept"
RULE_RETIRE = "rule.retire"
OPPORTUNITY_SET = "opportunity.set"
OPPORTUNITY_EVIDENCE = "opportunity.evidence"
INTAKE_START = "intake.start"
INTAKE_PUT = "intake.put"
ORG_UNIT_CREATE = "org.unit_create"
ORG_UNIT_EDIT = "org.unit_edit"
ORG_UNIT_ARCHIVE = "org.unit_archive"
ORG_SEAT_ADD = "org.seat_add"
ORG_SEAT_EDIT = "org.seat_edit"
ORG_SEAT_END = "org.seat_end"
AUTONOMY_CEILING_SET = "autonomy.ceiling_set"
AUTONOMY_PREF_SET = "autonomy.pref_set"
AUTONOMY_REFUSED = "autonomy.refused"
AUTONOMY_ASKED = "autonomy.asked"
AUTONOMY_NOTIFIED = "autonomy.notified"
AUTONOMY_BACKUP = "autonomy.backup"
AUTONOMY_DECIDED = "autonomy.decided"
AUTONOMY_STOP = "autonomy.stop"
AUTONOMY_STOP_LIFT = "autonomy.stop.lift"
MERGE_OPEN = "merge.open"
MERGE_JUDGE = "merge.judge"
MERGE_MERGE = "merge.merge"
MERGE_TRIAGE = "merge.triage"
MERGE_PASS = "merge.pass"
MERGE_DEPLOY = "merge.deploy"
MERGE_ROLLBACK = "merge.rollback"
MERGE_REVERT = "merge.revert"
MERGE_RELEASE = "merge.release"
MERGE_SAMPLE = "merge.sample"
MERGE_BREAKER = "merge.breaker"
MERGE_RESUME = "merge.resume"
CREDENTIAL_LEASE = "credential.lease"
CREDENTIAL_REVOKE = "credential.revoke"
RUN_ACCESS_GRANT = "run_access.grant"
RUN_ACCESS_REVOKE = "run_access.revoke"
RUN_ACCESS_WRITE = "run_access.write"
RUN_ACCESS_REACH = "run_access.reach"
SIGNAL_KEY_ADD = "signal.key-add"
SIGNAL_KEY_ARCHIVE = "signal.key-archive"
SIGNAL_INGEST_CREATE = "signal.ingest-create"
SIGNAL_INGEST_REVOKE = "signal.ingest-revoke"

NAMED_FAMILIES = frozenset({"grant", "project", "plan", "kg", "blob"})
_FIRST_NAME = re.compile(r"([a-z0-9][a-z0-9-]{0,99})(?:[/ @]|$)")
_PROJECT_SKILL = re.compile(r"skill:project/([a-z0-9][a-z0-9-]{0,99})/")
_MEMORY = re.compile(r"memory:([0-9]{1,18})")


def subject(action: str, target: str) -> tuple[str | None, int | None]:
    family = action.partition(".")[0]
    if family == "memory":
        found = _MEMORY.fullmatch(target)
        return None, int(found[1]) if found else None
    if family == "skill":
        found = _PROJECT_SKILL.match(target)
        return (found[1] if found else None), None
    if family in NAMED_FAMILIES:
        found = _FIRST_NAME.match(target)
        return (found[1] if found else None), None
    return None, None


def _insert(project_id) -> Insert:
    return insert(tables.audit).values(
        actor_id=bindparam("audit_actor", type_=BigInteger),
        token_id=bindparam("audit_token", type_=BigInteger),
        action=bindparam("audit_action", type_=String),
        target=bindparam("audit_target", type_=String),
        project_id=project_id,
    )


_IN_PROJECT = _insert(bindparam("audit_project_id", type_=BigInteger))
_IN_NAMED = _insert(
    select(tables.projects.c.id).where(tables.projects.c.name == bindparam("audit_project")).scalar_subquery()
)
_OF_MEMORY = _insert(
    select(tables.memories.c.project_id).where(tables.memories.c.id == bindparam("audit_memory")).scalar_subquery()
)


async def record(
    conn: AsyncConnection,
    *,
    actor_id: int | None,
    token_id: int | None,
    action: str,
    target: str,
    project_id: int | None = None,
) -> None:
    row = {"audit_actor": actor_id, "audit_token": token_id, "audit_action": action, "audit_target": target}
    statement = _IN_PROJECT
    if project_id is None:
        project, memory_id = subject(action, target)
        if project is not None:
            statement, row["audit_project"] = _IN_NAMED, project
        elif memory_id is not None:
            statement, row["audit_memory"] = _OF_MEMORY, memory_id
    row["audit_project_id"] = project_id
    await conn.execute(statement, row)


def token_target(token_id: int) -> str:
    return f"token:{token_id}"
