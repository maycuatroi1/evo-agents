"""The audit trail: one row per command that changes something, saying who did it (the user and the token they
used), the action, its target, the project it happened in and when. A target names things, such as a project, a
login, a host or a token id; it never holds content or a credential. Rows are inserted in the same transaction as
the change they describe, so a change that rolls back leaves no row, and never updated (schema 0001 rejects updates).
The hub's worker deletes the rows older than EVO_HUB_AUDIT_DAYS, 365 by default, once a day (hub.prune_audit).

The project (schema 0007) comes from the action and the target unless the caller names it: the first name of the
target for grant, project, plan, kg and blob actions, the project of ``skill:project/<project>/<name>``, and the
project of the memory a memory action names. Actions outside a project (signing in and out, tokens, global skills,
personal memories) have none.
"""

from __future__ import annotations

import re

from sqlalchemy import BigInteger, Insert, String, bindparam, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables

LOGIN = "auth.login"
LOGOUT = "auth.logout"
TOKEN_REVOKE = "token.revoke"
# A hub admin registered a first-party app that signs members in, or revoked it with its sessions
# (evo_agents.hub.server.identity.routes.app_sessions); the target is "app:<name>", never its secret. Its sign-ins are LOGIN rows of
# target "app:<name>".
AUTH_APP_CREATE = "auth_app.create"
AUTH_APP_REVOKE = "auth_app.revoke"
# A project's admin set its DLP policy (evo_agents.hub.server.hub_admin.routes.dlp_policy): "<project> mode=<m> kinds=<n> keywords=<n>",
# never a keyword.
DLP_POLICY = "dlp.policy"
# A project's admin added, changed or deleted an outbound webhook (evo_agents.hub.server.webhooks):
# "<project> webhook=<id>", never its URL's query or its secret.
WEBHOOK_CREATE = "webhook.create"
WEBHOOK_UPDATE = "webhook.update"
WEBHOOK_DELETE = "webhook.delete"
# A member's emails belong to no project; a target names the row and the member, "email:<id> user=<login>", never the
# address (evo_agents.hub.server.identity.routes.user_emails).
EMAIL_ADD = "user_email.add"
EMAIL_REMOVE = "user_email.remove"
GRANT_PUT = "grant.put"
# A hub admin made an account a hub admin, or took that back (evo_agents.hub.server.hub_admin.service.admin.set_admin);
# the target is "user:<login> admin=on|off".
USER_ADMIN = "user.admin"
GRANT_DELETE = "grant.delete"
PROJECT_REGISTER = "project.register"
PROJECT_UPDATE = "project.update"
# An admin of the project or a hub admin archived it or made it live again (evo_agents.hub.server.project_registry.routes.project_archive); the
# target is the project.
PROJECT_ARCHIVE = "project.archive"
PROJECT_UNARCHIVE = "project.unarchive"
# An invite link (evo_agents.hub.server.identity.routes.invites) was made, accepted or revoked; the target names the link and what it
# gives, "invite:<id> kind=<kind> [project=<p> role=<r> max_level=<l>] [for=<login>]", never its token. A join link's
# rows are in its project.
INVITE_CREATE = "invite.create"
INVITE_ACCEPT = "invite.accept"
INVITE_REVOKE = "invite.revoke"
BLOB_COMMIT = "blob.commit"  # the target is the project, never the hashes
KG_CONFIG = "kg.config"  # the knowledge config a project's graph is built with changed; the target is the project
KG_INGEST = "kg.ingest"  # a pushed run became part of the project's corpus; the target is the project, never the run
KG_BUILD = "kg.build"  # a member queued a build; the target is the project
KG_PRUNE = "kg.prune"  # the retention deleted artifacts of a project's older graphs; the target is "<project> keep=<n>"
# An admin deleted old graphs and source blobs of a project that hold a secret (evo_agents.hub.server.kg.repository.scrub); the
# target counts them, "<project> artifacts=<n> blobs=<n>", never a hash or a value.
KG_SCRUB = "kg.scrub"
# A hub admin read the log files of a service (evo_agents.hub.server.hub_admin.service.logs), in no project:
# "service=<service> since=<duration>[ grep=<the text searched for, JSON-quoted, masked>]", never a line.
LOGS_READ = "logs.read"
# A member took every run of a source off the hub (evo_agents.hub.server.kg): "<project> source=<id> runs=<n>".
KG_FORGET = "kg.forget"
# A writer dismissed an item of the review queue (evo_agents.hub.server.kg.routes.review): "<project> item=<fingerprint>".
KG_REVIEW = "kg.review"
# A writer took, accepted, rejected or undid a decision on the graph, or an agent proposed one
# (evo_agents.hub.server.kg_decisions): "<project> decision=<number> action=<action>".
KG_DECISION = "kg.decision"
# A writer or the agent of a run changed or undid a project's KG settings (evo_agents.hub.server.kg.routes.settings):
# "<project> change=<id> kind=<set|undo>".
KG_SETTINGS = "kg.settings"
# A writer put a new version of the project's retrieval question set (evo_agents.hub.server.kg.routes.eval_sets):
# "<project> set=<name> version=<n> questions=<n>".
KG_EVAL_SET = "kg.eval_set"
# A writer finished uploading an archive as a source (evo_agents.hub.server.kg.routes.uploads):
# "<project> source=<id> upload=<id> bytes=<n>", never a file name.
KG_UPLOAD = "kg.upload"
# A writer or the agent of a run created, changed or deleted a named graph of a project (evo_agents.hub.server.kg.routes.graphs):
# "<project> graph=<name> kind=<create|update|delete> sources=<n>".
KG_GRAPH = "kg.graph"
# A writer or the agent of a run created, changed, merged or dropped a draft branch of a project's graph
# (evo_agents.hub.server.kg.routes.branches): "<project> branch=<name> kind=<create|apply|merge|drop> ops=<n>".
KG_BRANCH = "kg.branch"
# An admin of a project set or deleted a network of it (evo_agents.hub.server.workers.routes.networks):
# "<project> network=<name> kind=<create|update|delete> targets=<n>", never a target.
PROJECT_NETWORK = "project.network"
# Workers belong to no project; a target names the pairing or the worker by id and name, never a code or a token.
WORKER_PAIR = "worker.pair"  # a member created a pairing code: "pairing:<id> name=<worker name>"
# A machine joined with a code or a pool's join token, as its owner with the new worker token:
# "worker:<id> name=<n> pairing:<id>", or "worker:<id> name=<n> pool:<id> join_token:<id>"
WORKER_JOIN = "worker.join"
WORKER_REGISTER = "worker.register"  # a machine registered itself with its machine token
WORKER_DRAIN = "worker.drain"
WORKER_UNDRAIN = "worker.undrain"
WORKER_REVOKE = "worker.revoke"  # the worker and its token are revoked, its runs released
# The owner set, on the web, who may hand the worker runs: "worker:<id> name=<n> owner=<login> dispatch_from=<any|web>"
WORKER_DISPATCH_FROM = "worker.dispatch_from"
# The owner changed the worker's settings; the target names each field that changed, "<field>=<was>-><is>", after
# "worker:<id> name=<n> owner=<login>": "slots=1->4 labels=[]->[gpu,mac] name=old->new", never a token.
WORKER_UPDATE = "worker.update"
# Worker pools (evo_agents.hub.server.workers.service.pools), "pool:<id> name=<n>" first: a member created one, changed its
# settings ("<field>=<was>-><is>" as WORKER_UPDATE), created a join token of it ("join_token:<id> hours=<h>
# max_uses=<n>") or revoked one ("join_token:<id>"), or deleted the pool; never the token.
WORKER_POOL_CREATE = "worker_pool.create"
WORKER_POOL_UPDATE = "worker_pool.update"
WORKER_POOL_TOKEN = "worker_pool.token"
WORKER_POOL_TOKEN_REVOKE = "worker_pool.token_revoke"
WORKER_POOL_DELETE = "worker_pool.delete"
# The owner of a pool added a worker of theirs to it, or took one out of it: "pool:<id> name=<n> worker:<id>
# name=<n>" (evo_agents.hub.server.workers.service.pools.add_node, remove_node)
WORKER_POOL_NODE_ADD = "worker_pool.node_add"
WORKER_POOL_NODE_REMOVE = "worker_pool.node_remove"
# A hub admin named the shared KG pool, "pool:<id> name=<n> owner=<login>", or cleared it, "pool:<id> name=<n>
# kg_shared=off"; the hub added a project to it, "pool:<id> name=<n> project=<name>" (evo_agents.hub.server.kg.repository.shared_pool)
WORKER_POOL_KG_SHARED = "worker_pool.kg_shared"
# The owner or a hub admin asked the worker's daemon to update itself to nightly now, or cancelled that request:
# "worker:<id> name=<n> owner=<login>" (evo_agents.hub.server.update_now)
WORKER_UPDATE_NOW = "worker.update_now"
WORKER_UPDATE_NOW_CANCEL = "worker.update_now_cancel"
# The owner or a hub admin asked the worker's daemon to install Chromium, or cancelled that request:
# "worker:<id> name=<n> owner=<login>" (evo_agents.hub.server.browser.service.install)
WORKER_BROWSER_INSTALL = "worker.browser_install"
WORKER_BROWSER_INSTALL_CANCEL = "worker.browser_install_cancel"
# The owner or a hub admin narrowed a shared worker to a unit of the org chart, or took the unit back
# (evo_agents.hub.server.workers.service.shares): "worker:<id> name=<n> owner=<login> unit=<slug> by=<owner|admin>", then
# " shared=false->true" when sharing turned the worker shared, " shared=true->false" when its last unit went.
WORKER_SHARE = "worker.share"
WORKER_UNSHARE = "worker.unshare"
# Runs happen in a project, which the caller names; a target is "<project>/<plan>#<step> run:<id>" ("<project>/<plan>
# run:<id>" for a plan run), never a prompt or evidence.
RUN_CAUSE = (
    "run.cause"  # a plugin classified the cause of a failed run, or a writer restored it: "<project> run:<id> ..."
)
RUN_PRIORITY = "run.priority"  # a writer changed a queued run's priority: "<project> run:<id> priority=<was>-><new>"
# a writer moved a queued run to another agent profile: "<project> run:<id> profile=@<was>:v<n>->@<new>:v<n>"
RUN_PROFILE = "run.profile"
# a writer set the state of a work item of the Loop: "<project> loop_item:<id> state=<was>-><new>"
LOOP_ITEM_STATE = "loop.item_state"
RUN_DISPATCH = "run.dispatch"  # a member queued a run of a ready step
RUN_DISPATCH_PLAN = "run.dispatch_plan"  # a member queued a plan run: "<project>/<plan> run:<id>", no step
# a member handed a plan to a system's entry agent (``plan_systems``): "<project>/<plan> run:<id> system:<slug>
# trace:<id>", the run its message woke and the trace that run opened
RUN_DISPATCH_SYSTEM = "run.dispatch_system"
RUN_DISPATCH_AUTHOR = "run.dispatch_author"  # a member queued an author run: "<project>/author run:<id>", no request
# a member handed a task with no Git (``member_tasks``): "<project>/task run:<id> assets=<n>", no task, input or URI
RUN_DISPATCH_TASK = "run.dispatch_task"
RUN_STEP_REPORT = "run.step_report"  # a plan run's worker wrote a step, as the dispatcher: "... run:<id> status=<s>"
RUN_CANCEL = "run.cancel"  # the owner cancelled a run, or asked its worker to stop it
RUN_APPROVE = "run.approve"  # the owner approved a run in review, and the step is done
RUN_TRIAGE_RERUN = "run.triage_rerun"  # the agent of a triage thread ran a failed run again for its owner
RUN_TRIAGE_INVITE = "run.triage_invite"  # ... or invited the agent of another project the error names into the thread
RUN_TRIAGE_PLAN_EDIT = "run.triage_plan_edit"  # ... or edited verify or what of a pending step, as the owner
RUN_TRIAGE_CANCEL = "run.triage_cancel"  # ... or asked the worker of a stale run to stop it, for its owner
ORCHESTRATOR_ANSWER = "orchestrator.answer"  # the Orchestrator of a system answered a thread the hub opened to it
ORCHESTRATOR_REASSIGN = "orchestrator.reassign"  # ... or gave its work to another agent of the system
ORCHESTRATOR_ASK_OWNER = "orchestrator.ask_owner"  # ... or asked the person at the origin of the work a decision
OPS_RERUN = "ops.rerun"  # the Orchestrator ran a failed run of its ops thread's batch again (ops_actions)
OPS_REDELIVER = "ops.redeliver"  # ... or handed it to a healthy worker
OPS_ANSWER_WAIT = "ops.answer_wait"  # ... or answered a stuck wait of the batch
OPS_ANSWER_DECISION = "ops.answer_decision"  # ... or answered a decision of reach in the owner's place
OPS_CURATOR_RESUME = "ops.curator_resume"  # ... or resumed the Curator its breaker paused
OPS_READ = "ops.read"  # ... or marked a notice of the project read
OPS_FINDING = "ops.finding"  # ... or wrote a finding for the Curator
OPS_PRIORITY = "ops.priority"  # ... or gave a queued run of the project another priority
OPS_PLAN_DISPATCH = "ops.plan_dispatch"  # ... or handed a stalled plan again to the default system's entry agent
WORK_SET = "work.set"  # the entry agent of a system set the title, goal or done-when of a trace's work (work_cards)
WORK_HANDLED = "work.handled"  # a member of a trace's work chat marked its work handled (work_cards, Mark as handled)
RUN_RERUN = "run.rerun"  # the owner queued the step again after a run that ended
RUN_MESSAGE = "run.message"  # the owner sent the run's agent a message; the target names the message, not its text
# The dispatcher of a run or an admin of its project deleted an output of it (evo_agents.hub.server.outputs): the
# run's target, then " output:<id>", never its name or its bytes.
RUN_OUTPUT_DELETE = "run.output_delete"
RUN_TAKEOVER = "run.takeover"  # the owner asked to drive the run's agent in a terminal
RUN_HANDBACK = "run.handback"  # the owner asked to let the run's agent go on headless
RUN_FINISH = "run.finish"  # the owner ended the chat of an author run: "<project>/author run:<id>"
# The worker of a chat run added a repo of the project to it, as its agent asked: "<project>/chat run:<id> repo=<name>"
RUN_OPEN_REPO = "run.open_repo"
# Decisions and notifications; a target names the decision or the notifications by id, and an answer's option, never
# the question, the answer's text or a notification's title.
DECISION_ANSWER = "decision.answer"  # the owner answered: "<project>/<plan>[#<step>] decision:<id> run:<id> option=<k>"
# The hub reminded the person asked of a decision open past decisions.escalate_after_hours, and asked the project's
# backup answerers: "decision:<id> run:<id> backups=<count>" (decisions.service.reminders).
DECISION_REMIND = "decision.remind"
# A person reversed the answer the hub gave in their place: "<project>/<plan>[#<step>] decision:<id> run:<id>
# option=<k> reverses=<via>:<option> sent=<inbox|resumed|follow_up> run:<id>" (decisions.service.reversals).
DECISION_REVERSE = "decision.reverse"
# A person kept their answer as a rule of the project, or dropped one: "<project> rule:<id> decision:<id>
# category=<c> option=<k>" and "<project> rule:<id>" (decisions.service.rules).
DECISION_RULE = "decision.rule"
DECISION_RULE_DROP = "decision.rule_drop"
NOTIFICATION_READ = "notification.read"  # a member marked notifications read: "notifications:<id>,<id>" or ":all"
NOTIFICATION_UNREAD = "notification.unread"  # a member marked notifications unread again: "notifications:<id>,<id>"
# A member turned kinds of notice on or off: "notifications:settings run_outputs=off" (server.outputs.service.notices).
NOTIFICATION_SETTINGS = "notification.settings"
# A member added a push device, or it went: removed by the member, or by the hub when its push service no longer knew
# it or its sign-in ended. "push_device:<id> kind=<kind> user=<login> by=<member|hub>", never its endpoint or token.
PUSH_DEVICE_ADD = "push_device.add"
PUSH_DEVICE_REMOVE = "push_device.remove"
# The web terminal of a run; the target names the run as above, and on close the bytes relayed each way and how it
# ended ("... to_worker=<n> to_browser=<n> end=<idle|timeout|browser|worker|protocol|shutdown>"), never the bytes.
TERMINAL_OPEN = "terminal.open"  # the owner opened the run's terminal in a browser
TERMINAL_CLOSE = "terminal.close"
# A member's secrets belong to no one project; the target is the secret's name, never its value.
SECRET_PUT = "secret.put"  # the owner created a secret or replaced it, value included
# The hub (by=hub, as K12 of the run's principal is auto) or the owner's answer (by=owner) bound the owner's secret to
# a run's project for its credential request: "secret:<id> run:<id> decision:<id> by=<hub|owner>", never its name.
SECRET_BIND = "secret.bind"
# The owner bound their secret to other workers or pools, or to any worker, its value untouched (PATCH
# /v1/secrets/{name}): "secret:<id> workers=<names>", "secret:<id> pools=<names>" or "secret:<id> anywhere".
SECRET_REBIND = "secret.rebind"
SECRET_DELETE = "secret.delete"  # the owner deleted it: its sealed value and bindings went, its leases were revoked
# A copy of the owner's secret between two hubs (evo-agents hub secret copy), one row on each hub, never its value or
# name. secret.copy_out on the hub it left, as it sealed the value to the other hub's key: "secret:<id> to=<hub url>
# transfer=<n>"; secret.copy_in on the hub it reached, as it opened and wrote it: "secret:<id> from=<hub url>
# transfer=<n>", where n is the id of the request in that hub's secret_transfers.
SECRET_COPY_OUT = "secret.copy_out"
SECRET_COPY_IN = "secret.copy_in"
# A project's admin scrubbed a leaked value from it (evo_agents.hub.server.credentials.service.scrubs): "<project>
# scrub=<id> sha256=<first 8 hex digits> <kind>=<rows> ... kg_build=<id or none>", never the value or more of its hash.
SECRET_SCRUB = "secret.scrub"
# A share of a secret or an account (evo_agents.hub.server.credentials.service.shares), in no project; the target names the share
# and the secret by id, never the secret's name: "share:<id> secret:<id> credential=<class> grantee=<kind>[:<login or
# slug>] projects=<names> level=<level> budget_usd=<n> usage_ceiling_pct=<n> max_running=<n> expires=<when>", each limit
# that is set. share.terms_ack follows share.create for a subscription token: "share:<id> secret:<id> warning=<the
# terms warning, word for word>". share.revoke: "share:<id> secret:<id> by=<owner|admin>".
SHARE_CREATE = "share.create"
SHARE_TERMS_ACK = "share.terms_ack"
SHARE_REVOKE = "share.revoke"
# A member's accounts (docs/credentials.md, section Accounts): an env secret's settings, by its id ("secret:<id>
# weight=<n> priority=<n> paused=<yes|no>"), and the member's policy for a project, in that project ("<project>
# strategy=<s> cooldown=<seconds> failover=<yes|no> max_failovers=<n>", or the project alone when it was dropped).
# the owner changed the weight or priority of an account, paused or resumed it, or renamed it (" renamed=yes")
ACCOUNT_SET = "account.set"
ACCOUNT_POLICY_PUT = "account.policy-put"  # the member set their policy for the project
ACCOUNT_POLICY_DELETE = "account.policy-delete"  # the member dropped it: the defaults hold again
# A provider account (evo_agents.hub.server.accounts.service.provider_accounts), a member's in no project and an agent's in its project:
# "secret:<id> provider=<catalog id> host=<host of its base URL>", after "<project>/@<handle> " for an agent's, with
# " fields=<names>" for a change; never its name, its key or the path of its base URL.
PROVIDER_ACCOUNT_PUT = "provider-account.put"  # created, or replaced whole with a new key
PROVIDER_ACCOUNT_SET = "provider-account.set"  # its key, endpoint, models, bindings, end, weight, priority or pause
PROVIDER_ACCOUNT_DELETE = "provider-account.delete"  # deleted: its sealed key and bindings went
# A run's account hit its usage limit and the run moved to another one, as its worker (the actor) reported it, in the
# run's project: "<run target> env=<variable> from=secret:<id> to=secret:<id>".
ACCOUNT_FAILOVER = "account.failover"
# A project's agent profiles (evo_agents.hub.server.agents.service.profiles), in the project; the target is
# "<project>/@<handle> v<version>", with " fields=<names>" for an edit, never a description, instructions or an image.
AGENT_CREATE = "agent.create"  # an admin of the project created an agent profile, at version 1
AGENT_UPDATE = "agent.update"  # an admin changed it, its avatar included: the version it made and the fields changed
AGENT_DELETE = "agent.delete"  # an admin soft-deleted it: it takes no new run
AGENT_PLACEMENT = "agent.placement"  # no longer written: an admin once moved an agent between legacy and its own pool
# A project's agent systems (evo_agents.hub.server.systems), in the project; the target is
# "<project> system=<slug> revision=<n>", never a description or a purpose.
SYSTEM_CREATE = "system.create"  # an admin of the project created an agent system, at revision 1
SYSTEM_UPDATE = "system.update"  # an admin stored a new revision of it
SYSTEM_DELETE = "system.delete"  # an admin deleted it with its revisions
SYSTEM_DEFAULT = "system.default"  # an admin made it the project's default system (plan hub-steward)
SYSTEM_OPS_PAUSE = "system.ops-pause"  # an admin paused its ops: closed batches open no thread
SYSTEM_OPS_RESUME = "system.ops-resume"  # an admin resumed them
# A project's cron jobs (evo_agents.hub.server.cron.service.jobs), in the project; the target is
# "<project> cron=<name> revision=<n>", never a prompt or a command line.
CRON_CREATE = "cron.create"  # a writer of the project made a cron job, at revision 1
CRON_UPDATE = "cron.update"  # its owner stored a new revision of it
CRON_DELETE = "cron.delete"  # its owner or an admin deleted it with its fires
CRON_PAUSE = "cron.pause"  # its owner or an admin paused it
CRON_RESUME = "cron.resume"  # its owner or an admin resumed it
CRON_RUN = "cron.run"  # its owner or an admin fired it now
CRON_OFFER = "cron.offer"  # an agent of a chat thread offered a cron job, for a writer to create
CRON_DISMISS = "cron.dismiss"  # a writer dismissed an agent's offer of a cron job
# Account pools (evo_agents.hub.server.accounts.service.pools), in the project; the target is "<project> account-pool:<id>", with
# " secret:<id>" for an account added or removed and " agent:@<handle>" for an agent attached, never a name of an
# account or a value.
ACCOUNT_POOL_CREATE = "account-pool.create"  # an admin made a named account pool
ACCOUNT_POOL_DELETE = "account-pool.delete"  # an admin deleted a pool no agent uses
ACCOUNT_POOL_ADD = "account-pool.add"  # an admin added an account to it
ACCOUNT_POOL_REMOVE = "account-pool.remove"  # an admin took an account out of it
ACCOUNT_POOL_ATTACH = "account-pool.attach"  # an admin attached it to an agent, or detached it (none)
ACCOUNT_POOL_POLICY = "account-pool.policy"  # an admin set its strategy and thresholds (" strategy=<s> ...")
# The lists of the core plugin guard (evo_agents.core_plugins.guard), in the project; the target is
# "<project> guard-term:<id>" or "<project> guard-target:<id>", never the term itself.
GUARD_TERM_ADD = "guard-term.add"  # an admin added a private name of the project
GUARD_TERM_REMOVE = "guard-term.remove"  # an admin removed one
GUARD_TARGET_ADD = "guard-target.add"  # an admin added a pattern of the repos the project publishes
GUARD_TARGET_REMOVE = "guard-target.remove"  # an admin removed one
GUARD_TARGET_SET = "guard-target.set"  # an admin set the language it declares (" language=<code>" or none)
# The accounts of an agent profile (evo_agents.hub.server.agent_accounts), in the project; the target is
# "<project>/@<handle> secret:<id>", with " fields=<names>" for a change, never a name of the account or a value.
AGENT_ACCOUNT_PUT = "agent-account.put"  # an admin gave the agent an account, or replaced the one of that name
AGENT_ACCOUNT_SET = "agent-account.set"  # an admin renewed it or changed its weight, priority, workers, end or pause
AGENT_ACCOUNT_DELETE = "agent-account.delete"  # an admin deleted it: value and bindings went, its leases were revoked
# Browser identities (evo_agents.hub.server.browser.service.identities, browser_profiles, browser_leases), in the project; the
# target is "<project> browser-identity:<id>", with " version=<n>" for a profile saved or handed out and " run:<id>"
# for a run's, never a domain, a cookie or a key. A run's are in the name of its dispatcher, with its worker's token.
BROWSER_IDENTITY_CREATE = "browser_identity.create"  # a member made one of their own, or an admin one of the project
BROWSER_IDENTITY_DELETE = "browser_identity.delete"  # its owner or an admin deleted it: its keys and blobs went
BROWSER_IDENTITY_SAVE = "browser_identity.save"  # a new version of its profile was sealed; the one before the last went
BROWSER_IDENTITY_LEASE = "browser_identity.lease"  # the worker of a run that holds it was handed its profile
BROWSER_IDENTITY_LOGIN = (
    "browser_identity.login"  # a login session of it was queued: "<project> browser-identity:<id> run:<id>"
)
BROWSER_IDENTITY_DISABLE = "browser_identity.disable"  # its member or an admin disabled it: no run attaches it
BROWSER_IDENTITY_ENABLE = "browser_identity.enable"  # it was enabled again
BROWSER_IDENTITY_DEFAULT = "browser_identity.default"  # an admin made it the identity its agent hands its runs
BROWSER_IDENTITY_NEEDS_LOGIN = "browser_identity.needs_login"  # its profile did not open: it waits for a new login
# The live view of a run's browser (evo_agents.hub.server.browser.service.view), in the run's project and the name of who
# dispatched it; the target names the run as above, then "start", or "end=<how>" with the screen frames and events
# relayed, never a key, a text, a URL or a frame.
BROWSER_VIEW = "browser.view"  # the dispatcher opened the run's browser in the live view, or the view ended
BROWSER_CONTROL = "browser.control"  # in a view, the dispatcher got the browser to drive (mode human), or gave it back
# Group chats (evo_agents.hub.server.chats.service.chats); the target is "chat:<id>", then "person:<login>",
# "agent:@<handle>" or "message:<id>", never a title or a message's text. Adding or removing an agent is in the agent's
# project.
CHAT_CREATE = "chat.create"  # a member created a chat, with the people and agents it started with
CHAT_ADD = "chat.add"  # a member added a person or an agent
CHAT_REMOVE = "chat.remove"  # a member removed one, or left
# A writer on a project shared its part of a chat's label with people of the chat who hold no grant that clears it, in
# the project: "chat:<id> shared:<login>,<login>" (evo_agents.hub.server.chats.service.access).
CHAT_SHARE = "chat.share"
CHAT_MESSAGE = "chat.message"  # a member sent a message, or the agent of a run did for its dispatcher
# A member set the image of a group chat or took it off: "chat:<id> image:<the first 16 of its SHA-256>|none".
CHAT_IMAGE = "chat.image"
# An admin of every project of a chat's agents set the level of its label, or took it off: "chat:<id> label:<level>" or
# "chat:<id> label:default" (evo_agents.hub.server.chats.service.labels).
CHAT_LABEL = "chat.label"
# A group chat was bridged to a group of a core plugin's channel, by the code of a chat admin's web session, or the
# bridge was taken off: "chat:<id> bridge:<id> kind:<kind>", an unlink followed by `` via=<web|cli|bot|admin>``
# (evo_agents.hub.server.chats.service.bridges).
CHAT_BRIDGE = "chat.bridge"
CHAT_UNBRIDGE = "chat.unbridge"
# a chat admin or a hub admin paused a bridge, made it active or set the bound on the turns of its bots: "chat:<id>
# bridge:<id> kind:<kind> state=<active|paused> bot_turns=<n>", each part only when it changed
CHAT_BRIDGE_SET = "chat.bridge_set"
# The hub's store of plugins (evo_agents.hub.server.plugins.service.store), outside any project; the target is
# "plugin:<name>@<version>", never a manifest, a bundle or a signature.
PLUGIN_PUBLISH = "plugin.publish"  # a hub admin published a signed version, which the hub now holds
PLUGIN_INSTALL = "plugin.install"  # a hub admin installed a version, or installed one again after the hub turned it off
PLUGIN_UPGRADE = "plugin.upgrade"  # a hub admin moved the installed version to a newer one
PLUGIN_REMOVE = "plugin.remove"  # a hub admin removed the installed version; the versions stay in the store
PLUGIN_DISABLE = "plugin.disable"  # the hub turned off an installed version that no longer runs on its release
# The plugin market (evo_agents.hub.server.market), outside any project: "publisher:<id> signer:<signer>" for a
# publisher a hub admin trusted or stopped trusting, "market:<OWNER/REPO>" for a market source added or removed.
PLUGIN_PUBLISHER_ADD = "plugin.publisher.add"
PLUGIN_PUBLISHER_REMOVE = "plugin.publisher.remove"
# A hub admin turned a project's self-managed state on or off (evo_agents.hub.server.project_registry.routes.project_admin), in the project:
# "<project> self_managed=true owners=<the trusted GitHub owners>" or "<project> self_managed=false"; the admins of such a
# project then install plugins (plugin.install|upgrade|remove with the project), give grants (grant.put, grant.delete)
# and make invite links (invite.create) themselves.
PROJECT_SELF_MANAGED = "project.self_managed"
MARKET_SOURCE_ADD = "market.source.add"
MARKET_SOURCE_REMOVE = "market.source.remove"
# A project admin asked the hub admins to install a plugin of a market, in that project:
# "<project>/market:<source id>/<plugin>".
MARKET_REQUEST = "market.request"
# Selling plugins (evo_agents.hub.server.seller and seller_api), outside any project; never a secret, a key or a licence
# token. "listing:<plugin>" with " usd=<price> state=<state>" for a listing; "listing:<plugin>@<version>" for a bundle;
# "order:<number> hub:<hub id>" with " plugin=<plugin> usd=<total>" for an order placed, " invoice=<invoice>" for one
# marked paid; "license:<id> order:<number> hub:<hub id> plugin=<plugin> until=<date>" for a licence issued;
# "payout:<YYYY-MM> publisher:<id> usd=<share>" for a publisher's share marked paid out.
MARKET_LISTING_ADD = "market.listing.add"  # a member listed a plugin for sale
MARKET_LISTING_CHANGE = "market.listing.change"  # its owner or a hub admin changed its price, signer or state
MARKET_BUNDLE_UPLOAD = "market.bundle.upload"  # its owner or a hub admin uploaded a signed version for sale
MARKET_ORDER_CREATE = "market.order.create"  # a buying hub ordered months of a plugin (no actor: a hub, not a member)
MARKET_ORDER_PAID = "market.order.paid"  # a hub admin marked an order paid, with its invoice number
MARKET_ORDER_CANCEL = "market.order.cancel"  # a hub admin cancelled an open order
MARKET_LICENSE_ISSUE = "market.license.issue"  # the seller signed the licence of a paid order
MARKET_PAYOUT = "market.payout"  # a hub admin marked a publisher's share of a month paid out
# Buying them (evo_agents.hub.server.market.service.licenses): "market:<source id>/<plugin> order:<number>" for an order a hub
# admin placed with a seller; "license:<id> plugin=<plugin> until=<date>" for a licence the hub received and checked,
# and for one that lapsed, which turned the plugin off.
MARKET_ORDER_PLACE = "market.order.place"
MARKET_LICENSE_RECEIVE = "market.license.receive"
MARKET_LICENSE_LAPSE = "market.license.lapse"
# Plugins in a project (evo_agents.hub.server.plugins.service.grants), in that project; the target is
# "<project>/plugin:<name>@<version>", then " permissions=<names>" for a grant.
PLUGIN_PROJECT_ENABLE = "plugin.project-enable"  # an admin of the project enabled an installed plugin for it
PLUGIN_GRANT = "plugin.grant"  # an admin granted the permissions the installed version asks for, enabling it or after
PLUGIN_PROJECT_DISABLE = "plugin.project-disable"  # an admin disabled it for the project: its grants went
# Agent types of plugins in a project (evo_agents.hub.server.agents.service.agent_types), in that project; the target is
# "<project>/plugin:<name> agent-type:<type>", then " @<handle> run-as=<login> workers=<names> daily-usd=<cap>" for an
# enable, or " run:<id>" for a task, whose actor is the member it runs as, with no token: the plugin's token handed it.
AGENT_TYPE_ENABLE = "agent-type.enable"  # an admin of the project enabled it, or changed how; its profile on the first
AGENT_TYPE_DISABLE = "agent-type.disable"  # an admin turned it off: the plugin's tasks are refused
PLUGIN_NOTIFY = (
    "plugin.notify"  # the plugin, granted notifications:send, sent members a notice: who and how many, no text
)
TASK_DISPATCH = "task.dispatch"  # the plugin, granted runs:dispatch, handed it a task: a run of kind task
# A new version of a stored layer of a plugin's config (evo_agents.hub.server.plugins.service.configs): "plugin:<name> config
# instance v<n>" outside any project, "<project>/plugin:<name> config project v<n>" or "<project>/@<handle>/plugin:
# <name> config agent v<n>" in the project, then " fields=<names>" or " rollback-to=v<n>"; never a value.
PLUGIN_CONFIG = "plugin.config"
# A new version of a layer of the hub's own settings (evo_agents.hub.server.hub_admin.service.settings): "branding v<n>" or
# "features v<n>" for the hub's, "<project>/features v<n>" in the project, then " fields=<names>" or
# " rollback-to=v<n>"; never a value.
SETTINGS_BRANDING = "settings.branding"
SETTINGS_FEATURES = "settings.features"
# An admin of a project switched the images taken out of tools' results on or off (evo_agents.hub.server.outputs):
# "<project>/outputs tool_images=on|off".
SETTINGS_OUTPUTS = "settings.outputs"
# A new revision of a project's autonomy policy (evo_agents.hub.server.autonomy.service.policies), in the project:
# "<project>/policy revision=<n> keys=<the dotted keys whose value changed>", then " proposal=<id>" when an admin
# approved or rolled back a proposal of @builder, and " copy-of=<n>" for a rollback; never a value.
POLICY_SET = "policy.set"
# A new revision of a goal of a project (evo_agents.hub.server.goals), in the project: "<project>/goal G-<n>
# revision=<n> fields=<the fields whose value changed>", then " proposal=<id>" when an admin approved or rolled back a
# proposal of @builder, " copy-of=<n>" for a rollback, and " charter=<revision>" with no actor when the hub made the
# goal from a goal of the Curator's charter; never a value.
GOAL_SET = "goal.set"
# A new revision of a problem of a project (evo_agents.hub.server.problems), in the project: "<project>/problem P-<n>
# revision=<n> fields=<the fields whose value changed>", then " proposal=<id>" when a writer approved or rolled back a
# proposal of @builder, and " copy-of=<n>" for a rollback; never a value.
PROBLEM_SET = "problem.set"
# Lines of evidence of a problem added or confirmed (evo_agents.hub.server.problem_evidence), in the project:
# "<project>/problem P-<n> evidence=E-<n>[,E-<n>...]" with " added" or " confirmed", then " proposal=<id>" when a writer
# approved a proposal of @builder that carried them, or " removed proposal=<id>" when a rollback took them away; never
# an excerpt.
PROBLEM_EVIDENCE = "problem.evidence"
# A revision of a rule (evo_agents.hub.server.rules): "<project>/rule R-<n> revision=<n> fields=<the fields whose value
# changed>" in the project of a rule of a project or a repo, "personal rule R-<n> ..." outside any project for a
# personal one. rule.set makes or writes it, rule.accept makes it active, rule.retire retires it; never a value.
RULE_SET = "rule.set"
RULE_ACCEPT = "rule.accept"
RULE_RETIRE = "rule.retire"
# A revision of an opportunity of a project written (evo_agents.hub.server.opportunities), in the project:
# "<project>/opportunity O-<n> revision=<n> fields=<the fields whose value changed>", then " proposal=<id>" when a writer
# approved or rolled back a proposal of @builder, and " copy-of=<n>" for a rollback; never a value.
OPPORTUNITY_SET = "opportunity.set"
# Lines of evidence of an opportunity added or confirmed (evo_agents.hub.server.opportunity_evidence), in the project:
# "<project>/opportunity O-<n> evidence=E-<n>[,E-<n>...]" with " added" or " confirmed", then " proposal=<id>" when a
# writer approved a proposal that carried them, or " removed proposal=<id>" for a rollback; never an excerpt.
OPPORTUNITY_EVIDENCE = "opportunity.evidence"
# An intake of a project started or its result put (evo_agents.hub.server.intake), in the project: "<project>/intake
# I-<n>" with " started sources=<count>", or " put candidates=<n> promises=<n> questions=<n> proposals=<ids>
# tasks=<count>"; never a source's name or an excerpt.
INTAKE_START = "intake.start"
INTAKE_PUT = "intake.put"
# The org chart belongs to no project (evo_agents.hub.server.orgs.repository.chart). A target names the unit by slug and the seat
# by id with its holder, then each field that changed as "<field>=<was>-><is>" and the unit's revision after it:
# "unit:<slug> parent=<slug> kind=<kind> revision=1", "seat:<id> unit=<slug> login=<l> role=<role> primary=true->false
# revision=<n>"; never a ceiling's note.
ORG_UNIT_CREATE = "org.unit_create"
ORG_UNIT_EDIT = "org.unit_edit"
ORG_UNIT_ARCHIVE = "org.unit_archive"
ORG_SEAT_ADD = "org.seat_add"
ORG_SEAT_EDIT = "org.seat_edit"
ORG_SEAT_END = "org.seat_end"
# Autonomy levels belong to no project (evo_agents.hub.server.autonomy.service.levels, .org_writes; plan autonomy-levels): a
# ceiling revision of a unit or seat, "ceiling unit:<slug> level=A5->A1[ K5=ask ...][ environments=<e,...>]
# [ workers=<w,...>] revision=<n>", and a revision of a person's own preference, "pref <login> level=A5->A2
# [ K6=deny ...][ reset] revision=<n>"; never a ceiling's note.
AUTONOMY_CEILING_SET = "autonomy.ceiling_set"
AUTONOMY_PREF_SET = "autonomy.pref_set"
# A gate of autonomy, in the run's project, with the run's principal as actor (evo_agents.hub.server.autonomy.service.gates,
# .lease, .guards): "run:<id> <class> <act> mode=<mode>" when it left an act undone (once for each
# act), "run:<id> <class> <act> decision:<id>" when it asked the principal, "run:<id> <class> <act>" when it acted and
# told the principal; a route refused to a run's credential is "<class> <route> mode=<mode> source=<source> run:<id>".
AUTONOMY_REFUSED = "autonomy.refused"
AUTONOMY_ASKED = "autonomy.asked"
AUTONOMY_NOTIFIED = "autonomy.notified"
# A backup the agent of a run made before deleting data (evo_agents.hub.server.autonomy.routes.worker, the floor S2), in the
# run's project, with the worker's owner as actor: "run:<id> <target> at=<location> made=<ISO time>".
AUTONOMY_BACKUP = "autonomy.backup"
# The ledger S1 of autonomy (evo_agents.hub.server.autonomy.service.ledger): every decision a gate of the hub made for a run,
# in the run's project, with the run's principal as actor, once for each distinct decision: "run:<id> principal=<login>
# agent=<handle> <class> mode=<mode> result=<acted|asked|refused|allowed|granted|withheld> <act>", "-" for a principal
# or an agent the run has none of.
AUTONOMY_DECIDED = "autonomy.decided"
# The stop S4 and its lift (evo_agents.hub.server.autonomy.service.stops), in no project, with who stopped or lifted as actor:
# "stop:<id> <login:<login>|unit:<slug>|all> runs=<n cancelled or asked to stop> leases=<n ended>" and "stop:<id>
# <login:<login>|unit:<slug>|all>"; never the reason.
AUTONOMY_STOP = "autonomy.stop"
AUTONOMY_STOP_LIFT = "autonomy.stop.lift"
# The hub's merge queue on GitLab (evo_agents.hub.server.merge.service.gate and .turn, evo_agents.hub.server.merge.service.judge), in the project, with
# no actor but the policy's admin for a judge run: "<project>/<repo> !<iid> source=<source>[ plan=<id>] run:<id>" when it
# opened the merge request of a run, "<project>/<repo> !<iid> run:<id> first|second model=<model>" when it queued a
# Judge, "<project>/<repo> !<iid> into=<branch> sha=<merged head> before=<the branch's head before>" when it merged one.
MERGE_OPEN = "merge.open"
MERGE_JUDGE = "merge.judge"
MERGE_MERGE = "merge.merge"
# The agent of a held merge check's thread (evo_agents.hub.server.merge.service.holds) judged it again or handed its failure
# back to the plan run, for the run's owner, in the project: "<repo> #<number> check:<id> rejudge|return
# chat_run:<id>"; never the reason.
MERGE_TRIAGE = "merge.triage"
# An admin passed the hold of a merge request at a gate that holds it for a person (evo_agents.hub.server.merge.service.passes),
# in the project: "<project>/<repo> !<iid> gate=<n> sha=<the head it holds> reason=<the admin's reason, cut>".
MERGE_PASS = "merge.pass"
# What follows a merge of the queue (evo_agents.hub.server.merge.service.post_merge), in the project: the hub ran the PROD deploy job,
# "<project>/<repo> !<iid> job=<name> sha=<commit>[ carries=<!iid,...>]", or the rollback job, "... job=<name>
# to=<commit>", or opened a revert, "<project>/<repo> !<iid> revert=!<iid> branch=<branch>"; an admin approved a PROD
# release, "<project>/<repo> !<iid> approved", asked for a revert, "<project>/<repo> !<iid> revert=asked", or answered
# an audit sample, "<project>/<repo> !<iid> sample=<id> result=<ok|faulty>". Never a note.
MERGE_DEPLOY = "merge.deploy"
MERGE_ROLLBACK = "merge.rollback"
MERGE_REVERT = "merge.revert"
MERGE_RELEASE = "merge.release"
MERGE_SAMPLE = "merge.sample"
# The breaker of a repo of the merge queue (evo_agents.hub.server.merge.service.breaker), in the project: it tripped,
# "<project>/<repo> cause=<cause> causes=<cause,...> paused=<!iid,...>", or an admin reset it, "<project>/<repo>
# resumed=<!iid,...>".
MERGE_BREAKER = "merge.breaker"
MERGE_RESUME = "merge.resume"
# The leases of a run, in the run's project; the target names the run as above, then the secrets by name, the GitHub
# App's accounts and the repos, never a value: "... run:<id> secrets=<names> github-app=<accounts> repos=<repos>".
CREDENTIAL_LEASE = "credential.lease"  # the worker holding the run asked for its leases
# Leases given back: "... run:<id> leases=<n> secrets=<names> github-app=<tokens> by=<worker|run-<state>|...>",
# by the worker (its actor), or by the hub itself when the run left the held states or its worker was revoked.
CREDENTIAL_REVOKE = "credential.revoke"
# A run that runs as its owner (evo_agents.hub.server.runs.service.access), in the run's project: its owner let it, "<run as
# above> by=dispatch" or "by=rerun of run:<id>" or "by=access", or stopped letting it, "<run as above> by=access
# tokens=<n>" or "by=token"; and each write made with its token, refused or not, "<run as above> <method> <path>
# <status>" (run_access_rules), the actor its owner and the token the run's. Never the token, a query string or a body.
RUN_ACCESS_GRANT = "run_access.grant"
RUN_ACCESS_REVOKE = "run_access.revoke"
RUN_ACCESS_WRITE = "run_access.write"
# A member changed the groups the tokens of their runs reach (run_access_rules.REACH_GROUPS), hub-wide:
# "reach <login> <before>-><after>", each a comma-separated list or none.
RUN_ACCESS_REACH = "run_access.reach"
# The signals of a project (evo_agents.hub.server.signals), in the project: "<project> key=<name>" for its registry,
# "<project> ingest:<id> name=<name>" for an ingest key; never a token.
SIGNAL_KEY_ADD = "signal.key-add"  # an admin added a key to the registry
SIGNAL_KEY_ARCHIVE = "signal.key-archive"  # an admin archived one: it takes no new signal
SIGNAL_INGEST_CREATE = "signal.ingest-create"  # an admin created an ingest key for a service
SIGNAL_INGEST_REVOKE = "signal.ingest-revoke"  # an admin revoked one

NAMED_FAMILIES = frozenset({"grant", "project", "plan", "kg", "blob"})  # targets that start with the project's name
_FIRST_NAME = re.compile(r"([a-z0-9][a-z0-9-]{0,99})(?:[/ @]|$)")
_PROJECT_SKILL = re.compile(r"skill:project/([a-z0-9][a-z0-9-]{0,99})/")
_MEMORY = re.compile(r"memory:([0-9]{1,18})")


def subject(action: str, target: str) -> tuple[str | None, int | None]:
    """The project an action happened in, as a project name or the id of the memory it changed; (None, None) for
    an action outside any project."""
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
    """An audit row of :audit_actor, :audit_token, :audit_action and :audit_target in the project ``project_id``
    gives. The parameters name no column of audit: an INSERT would take a parameter named after a column as the
    value of that column."""
    return insert(tables.audit).values(
        actor_id=bindparam("audit_actor", type_=BigInteger),
        token_id=bindparam("audit_token", type_=BigInteger),
        action=bindparam("audit_action", type_=String),
        target=bindparam("audit_target", type_=String),
        project_id=project_id,
    )


# Built once (docs/hub.md, Data access): the project given by id, by name, as the memory's, or none.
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
