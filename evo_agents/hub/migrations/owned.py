"""The tables the hub's migrations made that a core plugin's own chain now keeps, left out of the hub's autogenerate.

A copy of names, never an import of the plugins' tables."""

PLUGIN_OWNED_TABLES = frozenset(
    {
        "pm_sends",
        "crm_contacts",
        "crm_touchpoints",
        "crm_stage_history",
        "crm_cursors",
        "crm_deletions",
        "crm_invites_sent",
        "marketing_budget",
        "marketing_channels",
        "marketing_denylist",
        "marketing_metrics",
        "marketing_posts",
        "marketing_replies",
        "marketing_state",
    }
)
