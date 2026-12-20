"""Every job of the hub's worker, listed by hand: ``register`` puts them on the procrastinate App. A job missing here
never runs, so a new one is added to JOBS and to the names of ``evo_agents.hub.jobs``."""

from __future__ import annotations

from procrastinate import App

from evo_agents.hub.worker import curator, kg, plugins, runs, upkeep
from evo_agents.hub.worker.job import Job

JOBS: tuple[Job, ...] = (
    upkeep.Ping(),
    upkeep.CleanupUploads(),
    runs.ExpireSeats(),
    plugins.MarketRefresh(),
    plugins.MarketLicenses(),
    plugins.MarketSignals(),
    runs.ReapPoolNodes(),
    runs.HubTurn(),
    kg.KgBuild(),
    kg.KgPack(),
    kg.RecoverKgBuilds(),
    kg.PruneKgArtifacts(),
    runs.RecoverRuns(),
    runs.MachineNotices(),
    runs.InboxItems(),
    runs.CredentialExpiry(),
    runs.DeliverNotifications(),
    curator.FireSchedules(),
    curator.CuratorCollect(),
    curator.CuratorBrief(),
    curator.CuratorChanges(),
    curator.MergeQueue(),
    kg.ExtractUploads(),
    curator.CuratorOutcomes(),
    curator.FindingFixes(),
    plugins.PluginJobs(),
    plugins.PluginJob(),
    plugins.ValueCheck(),
    plugins.DeliverPluginEvents(),
    plugins.DeliverWebhooks(),
    curator.ReadNightly(),
    runs.ReleaseSchedules(),
    runs.CronJobs(),
    runs.LoopTicks(),
    runs.LoopNotices(),
    curator.OpportunityDeadlines(),
    curator.TodayDigest(),
    curator.ChannelDigests(),
    runs.LoopTick(),
    runs.SrsProofs(),
    upkeep.PruneRunEvents(),
    upkeep.PruneAudit(),
    upkeep.PruneDigests(),
    upkeep.PruneTranscripts(),
    curator.MemoryUpkeep(),
    curator.ContextAnswerReuse(),
    curator.RuleUpkeep(),
    upkeep.PruneSignals(),
    upkeep.PruneMachineSamples(),
    curator.ReplaySuite(),
    curator.AnalyzeFacets(),
    curator.IndexHistory(),
    runs.RecordSpend(),
    runs.LocalSpend(),
    upkeep.SecretScrubScan(),
    upkeep.PruneJobs(),
)


def register(app: App, listed: tuple[Job, ...] = JOBS) -> None:
    names = [job.name for job in listed]
    assert len(names) == len(set(names)), "two jobs of the hub's worker share a name"
    for job in listed:
        job.register(app)
