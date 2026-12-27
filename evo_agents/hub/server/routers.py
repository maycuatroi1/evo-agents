"""The hub's routers in the order ``app.create_app`` includes them; Starlette matches the first route that fits."""

from __future__ import annotations

from fastapi import APIRouter

from evo_agents.hub.server.blob_store.routes import blobs
from evo_agents.hub.server.hub_admin.routes import admin, health
from evo_agents.hub.server.identity.routes import app_sessions, auth, invites, oauth, tokens, user_emails, web_auth
from evo_agents.hub.server.loop import routes as loop_routes
from evo_agents.hub.server.memories.routes import restore_router as restore_routes
from evo_agents.hub.server.notifications import routes as notifications
from evo_agents.hub.server.project_registry.routes import projects
from evo_agents.hub.server.systems.routes import traces as system_trace_views

Routers = tuple[APIRouter, ...]


def accounts() -> Routers:
    from evo_agents.hub.server.memories import routes as memory_routes
    from evo_agents.hub.server.plans import routes as plans
    from evo_agents.hub.server.skill_bundles.routes import skills

    return (
        health.router,
        auth.router,
        web_auth.router,
        oauth.well_known,
        oauth.router,
        app_sessions.router,
        app_sessions.admin_router,
        tokens.router,
        user_emails.router,
        admin.router,
        notifications.admin_router,
        invites.router,
        invites.accept_router,
        projects.router,
        blobs.router,
        restore_routes,
        plans.router,
        memory_routes.router,
        skills.router,
        skills.worker_router,
    )


def kg() -> Routers:
    from evo_agents.hub.server.hub_admin.routes import admin_console
    from evo_agents.hub.server.kg.routes import answers as kg_answers
    from evo_agents.hub.server.kg.routes import branches as kg_branches
    from evo_agents.hub.server.kg.routes import config as kg_config
    from evo_agents.hub.server.kg.routes import entities as kg_entities
    from evo_agents.hub.server.kg.routes import entities_setup as kg_entities_setup
    from evo_agents.hub.server.kg.routes import entity_map as kg_entity_map
    from evo_agents.hub.server.kg.routes import entity_map_run as kg_entity_map_run
    from evo_agents.hub.server.kg.routes import eval_sets as kg_eval_sets
    from evo_agents.hub.server.kg.routes import graphs as kg_graphs
    from evo_agents.hub.server.kg.routes import grep as kg_grep
    from evo_agents.hub.server.kg.routes import init as kg_init
    from evo_agents.hub.server.kg.routes import map as kg_map
    from evo_agents.hub.server.kg.routes import optimize as kg_optimize
    from evo_agents.hub.server.kg.routes import pipeline as kg_pipeline
    from evo_agents.hub.server.kg.routes import push as kg_routes
    from evo_agents.hub.server.kg.routes import questions as kg_questions
    from evo_agents.hub.server.kg.routes import review as kg_review
    from evo_agents.hub.server.kg.routes import settings as kg_settings
    from evo_agents.hub.server.kg.routes import upload_relay as kg_upload_relay
    from evo_agents.hub.server.kg.routes import uploads as kg_uploads
    from evo_agents.hub.server.kg.routes import web as kg_web
    from evo_agents.hub.server.kg_decisions import routes as kg_decisions
    from evo_agents.hub.server.runs.routes import run_cause

    return (
        kg_routes.router,
        kg_config.router,
        kg_grep.router,
        kg_web.router,
        kg_map.router,
        kg_review.router,
        kg_settings.router,
        kg_graphs.router,
        kg_branches.router,
        kg_entities_setup.router,
        kg_optimize.router,
        kg_init.router,
        kg_init.admin_router,
        kg_questions.router,
        kg_uploads.router,
        kg_pipeline.router,
        kg_answers.router,
        kg_upload_relay.router,
        kg_eval_sets.router,
        kg_decisions.router,
        kg_entities.router,
        kg_entity_map.router,
        kg_entity_map_run.router,
        run_cause.router,
        admin_console.router,
    )


def runs() -> Routers:
    from evo_agents.hub.server.chats.routes import author as author_chat
    from evo_agents.hub.server.runs import routes as run_routes
    from evo_agents.hub.server.runs.routes import run_events, tool_stats
    from evo_agents.hub.server.workers.routes import join as worker_join
    from evo_agents.hub.server.workers.routes import machines, networks, workers
    from evo_agents.hub.server.workers.routes import pools as worker_pools

    return (
        workers.router,
        machines.router,
        worker_pools.router,
        networks.router,
        worker_join.worker_router,
        run_routes.router,
        run_routes.worker_router,
        run_events.router,
        run_events.stream_router,
        run_events.worker_router,
        author_chat.router,
        author_chat.worker_router,
        tool_stats.router,
    )


def run_reads() -> Routers:
    from evo_agents.hub.server.attachments import routes as attachments
    from evo_agents.hub.server.curator.routes import charter as curator_routes
    from evo_agents.hub.server.decisions import routes as decisions
    from evo_agents.hub.server.doc_versions import routes as doc_versions
    from evo_agents.hub.server.hub_admin.routes import dlp_policy, gateway_calls
    from evo_agents.hub.server.kg.routes import worker as kg_worker
    from evo_agents.hub.server.member_tasks import routes as member_tasks
    from evo_agents.hub.server.outputs import routes as outputs
    from evo_agents.hub.server.proposals.routes import reads as proposal_reads
    from evo_agents.hub.server.proposals.routes import record as proposals
    from evo_agents.hub.server.push import routes as push
    from evo_agents.hub.server.releases.routes import claims as release_claims
    from evo_agents.hub.server.releases.routes import releases
    from evo_agents.hub.server.runs.routes import local as local_runs
    from evo_agents.hub.server.runs.routes import overview, today
    from evo_agents.hub.server.webhooks import routes as webhooks

    return (
        kg_worker.worker_router,
        decisions.router,
        decisions.worker_router,
        local_runs.router,
        local_runs.batch_router,
        notifications.router,
        notifications.worker_router,
        outputs.notice_router,
        notifications.project_router,
        push.router,
        push.config_router,
        overview.router,
        today.router,
        curator_routes.router,
        proposals.router,
        proposals.worker_router,
        proposal_reads.router,
        releases.router,
        release_claims.worker_router,
        outputs.router,
        outputs.worker_router,
        outputs.content_router,
        outputs.chat_router,
        attachments.router,
        attachments.chat_router,
        attachments.worker_router,
        doc_versions.chat_router,
        doc_versions.router,
        member_tasks.router,
        webhooks.router,
        dlp_policy.router,
        gateway_calls.router,
    )


def curator() -> Routers:
    from evo_agents.hub.server.autonomy.routes import levels as autonomy_routes
    from evo_agents.hub.server.autonomy.routes import page as autonomy_page
    from evo_agents.hub.server.autonomy.routes import stops as autonomy_stops
    from evo_agents.hub.server.changes import routes as change_routes
    from evo_agents.hub.server.curator.routes import ledger
    from evo_agents.hub.server.digests import routes as digests
    from evo_agents.hub.server.evolve import routes as evolve
    from evo_agents.hub.server.forge.routes import protection
    from evo_agents.hub.server.history import routes as history_routes
    from evo_agents.hub.server.kg.routes import health as kg_health
    from evo_agents.hub.server.merge.routes import merged_work
    from evo_agents.hub.server.orgs.routes import org
    from evo_agents.hub.server.playbook import routes as playbook_routes
    from evo_agents.hub.server.probes.routes import probes as probe_routes
    from evo_agents.hub.server.probes.routes import report as probe_report
    from evo_agents.hub.server.probes.routes import runs as probe_runs
    from evo_agents.hub.server.proposal_plans import routes as proposal_plans
    from evo_agents.hub.server.replays import routes as replay_routes
    from evo_agents.hub.server.runs.routes import build_now, earlier, transcripts
    from evo_agents.hub.server.workers.routes import doctor as worker_doctor
    from evo_agents.hub.server.workers.routes import shares as worker_shares

    return (
        change_routes.router,
        build_now.router,
        protection.router,
        proposal_plans.router,
        change_routes.worker_router,
        ledger.router,
        digests.router,
        transcripts.router,
        kg_health.router,
        replay_routes.router,
        replay_routes.worker_router,
        history_routes.router,
        history_routes.worker_router,
        history_routes.search_router,
        earlier.router,
        playbook_routes.router,
        playbook_routes.worker_router,
        probe_routes.router,
        probe_routes.worker_router,
        probe_runs.worker_router,
        probe_report.router,
        evolve.router,
        evolve.worker_router,
        org.router,
        autonomy_routes.router,
        autonomy_stops.router,
        autonomy_page.router,
        worker_shares.router,
        worker_doctor.worker_router,
        merged_work.worker_router,
    )


def websockets() -> Routers:
    from evo_agents.hub.server.browser.routes import view as browser_view
    from evo_agents.hub.server.runs.routes import terminal

    return (terminal.router, terminal.worker_router, browser_view.router, browser_view.worker_router)


def members() -> Routers:
    from evo_agents.hub.server import sandbox
    from evo_agents.hub.server.accounts.routes import accounts as account_routes
    from evo_agents.hub.server.accounts.routes import capacity as account_capacity
    from evo_agents.hub.server.accounts.routes import pools as account_pools
    from evo_agents.hub.server.accounts.routes import views as account_views
    from evo_agents.hub.server.agent_accounts.routes import accounts as agent_accounts
    from evo_agents.hub.server.agent_accounts.routes import provider_accounts as agent_provider_accounts
    from evo_agents.hub.server.agent_accounts.routes import views as agent_account_views
    from evo_agents.hub.server.agents.routes import agent_types
    from evo_agents.hub.server.agents.routes import asks as agent_asks
    from evo_agents.hub.server.agents.routes import crew as agent_crew
    from evo_agents.hub.server.agents.routes import packs as agent_packs
    from evo_agents.hub.server.agents.routes import profiles as agent_profiles
    from evo_agents.hub.server.agents.routes import reads as agent_reads
    from evo_agents.hub.server.autonomy.routes import worker as worker_autonomy
    from evo_agents.hub.server.browser.routes import asks as browser_asks
    from evo_agents.hub.server.browser.routes import identities as browser_identities
    from evo_agents.hub.server.browser.routes import leases as browser_leases
    from evo_agents.hub.server.browser.routes import local as browser_local
    from evo_agents.hub.server.browser.routes import logins as browser_logins
    from evo_agents.hub.server.chats.routes import agents as chat_agents
    from evo_agents.hub.server.chats.routes import bridges as chat_bridges
    from evo_agents.hub.server.chats.routes import chats
    from evo_agents.hub.server.chats.routes import direct as chat_direct
    from evo_agents.hub.server.chats.routes import events as chat_events
    from evo_agents.hub.server.chats.routes import home as chat_home
    from evo_agents.hub.server.chats.routes import images as chat_images
    from evo_agents.hub.server.chats.routes import labels as chat_labels
    from evo_agents.hub.server.chats.routes import members as chat_members
    from evo_agents.hub.server.chats.routes import people as chat_people
    from evo_agents.hub.server.chats.routes import read as chat_read
    from evo_agents.hub.server.credentials.routes import access_check as credential_access_check
    from evo_agents.hub.server.credentials.routes import claude_sign_in
    from evo_agents.hub.server.credentials.routes import inventory as credential_inventory
    from evo_agents.hub.server.credentials.routes import leases as credential_leases
    from evo_agents.hub.server.credentials.routes import repo_access as credential_repo_access
    from evo_agents.hub.server.credentials.routes import scrubs as secret_scrubs
    from evo_agents.hub.server.credentials.routes import secrets as secret_routes
    from evo_agents.hub.server.credentials.routes import shares as credential_shares
    from evo_agents.hub.server.credentials.routes import transfers as secret_transfers
    from evo_agents.hub.server.cron import routes as cron_jobs
    from evo_agents.hub.server.curator.routes import threads as curator_thread_routes
    from evo_agents.hub.server.ops import routes as ops_routes
    from evo_agents.hub.server.orchestrator import routes as orchestrator_routes
    from evo_agents.hub.server.plan_run_choice import routes as plan_run_choice
    from evo_agents.hub.server.plan_systems import routes as plan_systems
    from evo_agents.hub.server.runs.routes import plan_pulls, rate_limits, run_leases, run_waits, task_dispatch

    plugin_api = _plugin_api()
    from evo_agents.hub.server.plugins.routes import notify as plugin_notify
    from evo_agents.hub.server.systems.routes import ops as system_ops
    from evo_agents.hub.server.systems.routes import systems as agent_systems
    from evo_agents.hub.server.triage import routes as triage_routes
    from evo_agents.hub.server.work_cards import routes as work_cards

    return (
        secret_routes.router,
        credential_inventory.router,
        credential_access_check.router,
        credential_repo_access.router,
        secret_scrubs.router,
        credential_shares.router,
        secret_transfers.router,
        secret_transfers.key_router,
        run_leases.router,
        credential_leases.worker_router,
        claude_sign_in.router,  # before accounts.router: /v1/accounts/claude-sign-in is no account's name
        account_routes.router,
        account_views.router,
        account_capacity.router,
        rate_limits.worker_router,
        worker_autonomy.worker_router,
        agent_profiles.router,
        system_trace_views.stream_router,  # before its router, whose /traces/{id} would take /traces/stream
        system_trace_views.router,
        agent_systems.router,
        system_ops.router,
        cron_jobs.router,
        cron_jobs.hooks_router,
        agent_accounts.router,
        account_pools.router,
        agent_provider_accounts.router,
        agent_account_views.router,
        agent_packs.router,
        agent_crew.router,
        agent_types.router,
        browser_identities.router,
        browser_logins.router,
        browser_asks.worker_router,
        run_waits.worker_router,
        plan_pulls.worker_router,
        browser_leases.worker_router,
        browser_leases.upload_router,
        browser_local.router,
        browser_local.upload_router,
        task_dispatch.router,
        plugin_notify.router,
        *plugin_api,
        task_dispatch.worker_router,
        chat_people.router,  # before chats.routes.chats.router, whose GET /{chat_id} would take /people
        chats.router,
        chat_direct.router,
        plan_systems.router,
        plan_run_choice.router,
        chat_home.router,
        sandbox.router,
        chat_members.router,
        chat_images.router,
        chat_labels.router,
        chat_bridges.router,
        work_cards.router,
        cron_jobs.chats_router,
        chat_events.router,
        chat_events.stream_router,
        chat_agents.worker_router,
        agent_asks.worker_router,
        agent_reads.worker_router,
        chat_read.worker_router,
        triage_routes.worker_router,
        orchestrator_routes.worker_router,
        ops_routes.worker_router,
        work_cards.worker_router,
        cron_jobs.worker_router,
        curator_thread_routes.worker_router,
    )


def _plugin_api() -> Routers:
    from evo_agents.hub.server.plugin_api.routes import chats as plugin_chats_api
    from evo_agents.hub.server.plugin_api.routes import docs as plugin_docs_api
    from evo_agents.hub.server.plugin_api.routes import records as plugin_records_api
    from evo_agents.hub.server.plugin_api.routes import runs as plugin_runs_api
    from evo_agents.hub.server.plugin_api.routes import srs as plugin_srs_api
    from evo_agents.hub.server.plugin_api.routes import tasks as plugin_tasks_api

    return (
        plugin_records_api.backend,
        plugin_records_api.members,
        plugin_tasks_api.router,
        plugin_docs_api.router,
        plugin_runs_api.router,
        plugin_srs_api.router,
        plugin_chats_api.router,
    )


def store() -> Routers:
    from evo_agents.hub.server.accounts.routes import provider_accounts
    from evo_agents.hub.server.autonomy.routes import policies as autonomy_policies
    from evo_agents.hub.server.gateway.routes import proxy as gateway_proxy
    from evo_agents.hub.server.goals import routes as goals
    from evo_agents.hub.server.hub_admin.routes import branding, features, model_catalog
    from evo_agents.hub.server.intake import routes as intake
    from evo_agents.hub.server.kg.routes import context_answer_reuse
    from evo_agents.hub.server.kg.routes import shared_pool_api as kg_shared_pool_api
    from evo_agents.hub.server.market.routes import install as market_install
    from evo_agents.hub.server.market.routes import licenses as market_licenses
    from evo_agents.hub.server.market.routes import market
    from evo_agents.hub.server.merge.routes import check as merge_check
    from evo_agents.hub.server.merge.routes import judge as merge_judge
    from evo_agents.hub.server.merge.routes import view as merge_view
    from evo_agents.hub.server.opportunities import routes as opportunities
    from evo_agents.hub.server.opportunity_evidence import routes as opportunity_evidence
    from evo_agents.hub.server.plugins.routes import commands as plugin_command_list
    from evo_agents.hub.server.plugins.routes import host as plugin_host
    from evo_agents.hub.server.plugins.routes import projects as project_plugins
    from evo_agents.hub.server.plugins.routes import publishers as plugin_publishers
    from evo_agents.hub.server.plugins.routes import store as plugins
    from evo_agents.hub.server.plugins.routes import ui as plugin_ui
    from evo_agents.hub.server.problem_evidence import routes as problem_evidence
    from evo_agents.hub.server.problems import routes as problems
    from evo_agents.hub.server.project_registry.routes import project_admin, project_archive, project_setup
    from evo_agents.hub.server.rules import routes as rules
    from evo_agents.hub.server.runs.routes import runnable_models
    from evo_agents.hub.server.seller.routes import api as seller_api
    from evo_agents.hub.server.seller.routes import seller
    from evo_agents.hub.server.signals import routes as signals

    return (
        market_install.github_router,  # before plugins.router, whose routes take /v1/plugins/{name}
        plugins.router,
        plugin_publishers.router,
        market.sources_router,  # before market.router, whose /{source}/{plugin} would take /sources/{id}
        market_licenses.router,  # before market.router, whose /{source} would take /hub and /licenses
        market_install.router,
        market.router,
        seller.router,
        seller_api.router,
        project_admin.admin_router,
        project_admin.router,
        project_archive.router,
        project_setup.router,
        project_plugins.router,
        plugin_ui.router,
        plugin_command_list.router,
        plugin_host.router,
        branding.router,
        branding.admin_router,
        features.router,
        features.admin_router,
        kg_shared_pool_api.router,
        model_catalog.router,
        provider_accounts.router,
        runnable_models.router,
        gateway_proxy.router,
        signals.push_router,
        signals.router,
        context_answer_reuse.router,
        signals.keys_router,
        autonomy_policies.router,
        goals.router,
        problems.router,
        problem_evidence.router,
        rules.router,
        rules.worker_router,
        opportunities.router,
        opportunity_evidence.router,
        intake.router,
        loop_routes.router,
        merge_view.router,
        merge_judge.worker_router,
        merge_check.worker_router,
    )


EARLY = (accounts, kg, runs, run_reads, curator)
LATE = (websockets, members, store)
