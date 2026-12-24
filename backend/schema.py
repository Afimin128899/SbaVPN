from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    UniqueConstraint,
)

md = MetaData()


def c(name, t=String, default=None, **kw):
    return Column(name, t, nullable=False, default=default, **kw)


def fk(name, target="users", optional=False):
    return Column(
        name, Integer, ForeignKey(target + ".id"), nullable=optional, index=True
    )


def table(name, *args):
    return Table(
        name,
        md,
        Column("id", Integer, primary_key=True),
        c("created", BigInteger),
        *args,
    )


def flag(n, d=False):
    return c(n, Boolean, d)


def num(n, d=0):
    return c(n, BigInteger, d)


def field(n):
    return c(n, String, "")


def obj(n):
    return c(n, JSON, dict)


users = table(
    "users",
    c("tg", BigInteger, unique=True),
    field("name"),
    field("username"),
    c("invite", unique=True),
    flag("blocked"),
    flag("alerts", True),
    c("traffic_alerts", Boolean, True, server_default="true"),
    c("access_alerts", Boolean, True, server_default="true"),
    flag("marketing"),
    num("bonus"),
)
sessions = table(
    "user_sessions",
    fk("uid"),
    c("digest", unique=True),
    c("channel"),
    c("expires", BigInteger, index=True),
)
roles = table("admin_roles", c("role", unique=True))
admins = table(
    "admins",
    fk("uid"),
    fk("role_id", "admin_roles"),
    c("password"),
    c("otp"),
    num("last_step"),
    flag("enabled", True),
    UniqueConstraint("uid"),
)
tariffs = table(
    "tariffs",
    c("name"),
    field("description"),
    c("plan", unique=True),
    num("days"),
    num("devices"),
    num("traffic"),
    num("cost"),
    num("discount"),
    num("position"),
    flag("enabled"),
    flag("trial"),
    obj("prices"),
    CheckConstraint("discount between 0 and 100 and cost >= 0"),
)
subs = table(
    "subscriptions",
    fk("uid"),
    fk("tid", "tariffs"),
    c("remote", unique=True),
    c("renew_terms", JSON, dict, server_default="{}"),
    c("status", index=True),
    c("end", BigInteger, index=True),
    field("link"),
    num("used"),
    c("traffic_cap", BigInteger, 0, server_default="0"),
    num("devices"),
    num("synced"),
    flag("transition"),
)
devices = table(
    "subscription_devices",
    fk("sid", "subscriptions"),
    num("remote"),
    field("name"),
    UniqueConstraint("sid", "remote"),
)
providers = table("payment_providers", c("name", unique=True), flag("enabled"))
orders = table(
    "orders",
    fk("uid"),
    fk("tid", "tariffs", True),
    fk("renew", "subscriptions", True),
    fk("issued", "subscriptions", True),
    c("ref", unique=True),
    c("method"),
    num("amount"),
    c("currency"),
    num("cost"),
    c("status", index=True),
    num("expires"),
    field("url"),
    field("provider_id"),
    obj("snapshot"),
    CheckConstraint("amount >= 0"),
)
payments = table(
    "payments",
    fk("oid", "orders"),
    c("charge", unique=True),
    num("amount"),
    c("currency"),
    Column("fee", BigInteger),
    UniqueConstraint("oid"),
)
events = table("payment_events", fk("oid", "orders"), c("event"), field("detail"))
refs = table(
    "referrals",
    fk("uid"),
    fk("parent"),
    UniqueConstraint("uid"),
    CheckConstraint("uid <> parent"),
)
rewards = table(
    "referral_rewards",
    fk("uid"),
    fk("oid", "orders"),
    num("amount"),
    num("release"),
    flag("paid"),
    Column("rub_kopecks", BigInteger, nullable=False, default=0, server_default="0"),
    UniqueConstraint("oid"),
)
ledger = table("balance_transactions", fk("uid"), num("amount"), c("reason"))
promos = table(
    "promo_codes",
    c("code", unique=True),
    num("percent"),
    num("fixed"),
    field("currency"),
    num("extra"),
    num("quota", 1),
    num("expires"),
    fk("tid", "tariffs", True),
    fk("uid", "users", True),
    flag("enabled", True),
    flag("public"),
    CheckConstraint("percent between 0 and 100 and fixed >= 0"),
)
uses = table(
    "promo_activations",
    fk("pid", "promo_codes"),
    fk("uid"),
    fk("oid", "orders"),
    UniqueConstraint("pid", "uid"),
    UniqueConstraint("oid"),
)
tickets = table("support_tickets", fk("uid"), c("category"), flag("closed"))
payouts = table(
    "referral_payouts",
    fk("uid"),
    Column(
        "ticket", Integer, ForeignKey("support_tickets.id"), nullable=False, unique=True
    ),
    c("method"),
    num("amount"),
    c("status"),
    fk("reviewer", "users", True),
    num("reviewed"),
    CheckConstraint("method IN ('sbp', 'crypto')"),
    CheckConstraint("status IN ('pending', 'paid', 'rejected')"),
    CheckConstraint("amount >= 50000"),
)
Index(
    "one_open_payout",
    payouts.c.uid,
    unique=True,
    postgresql_where=payouts.c.status == "pending",
    sqlite_where=payouts.c.status == "pending",
)
messages = table(
    "support_messages",
    fk("ticket", "support_tickets"),
    fk("uid"),
    c("body"),
    Column("image", LargeBinary),
)
notes = table(
    "notifications", fk("uid"), c("key", unique=True), c("body"), flag("sent")
)
casts = table(
    "broadcasts",
    c("body"),
    c("segment"),
    num("send_at"),
    field("image"),
    field("button"),
    field("url"),
    flag("cancelled"),
    flag("queued"),
)
deliveries = table(
    "broadcast_deliveries",
    fk("bid", "broadcasts"),
    fk("uid"),
    c("status"),
    UniqueConstraint("bid", "uid"),
)
audit = table("audit_logs", fk("uid"), c("action"), field("target"))
logs = table("api_logs", c("action"), c("error"))
settings = table("settings", c("key", unique=True), obj("value"))
assets = table("assets", c("section", unique=True), c("file"))
jobs = table(
    "background_jobs",
    c("key", unique=True),
    c("kind"),
    num("target"),
    num("due"),
    num("attempts"),
    flag("done"),
    field("error"),
)
Index("ready", jobs.c.done, jobs.c.due)

Index("job_lookup", jobs.c.kind, jobs.c.target, jobs.c.created)
Index("provider_lookup", orders.c.method, orders.c.provider_id)
Index("owner_history", orders.c.uid, orders.c.created)

topups = table(
    "sbp_requests",
    c("method", default="sbp", server_default="sbp"),
    c("invoice", default="", server_default=""),
    fk("uid"),
    num("amount"),
    c("status", index=True),
    c("ref", unique=True),
    field("comment"),
    fk("reviewer", "users", True),
    num("reviewed"),
    Column("bank_ref", String, unique=True),
    CheckConstraint("amount > 0"),
)
wallet_entries = table(
    "wallet_entries",
    fk("uid"),
    num("amount"),
    c("ref", unique=True),
    CheckConstraint("amount <> 0"),
)

fund_rewards = table(
    "fund_rewards",
    fk("uid"),
    fk("source", "wallet_entries"),
    num("commission"),
    num("first_bonus"),
    num("release"),
    UniqueConstraint("source"),
)

visits = table(
    "visits",
    fk("uid"),
    c("channel"),
    num("day"),
    num("hits"),
    UniqueConstraint("uid", "channel", "day"),
    Index("ix_visits_created", "created"),
)

traffic_sales = table(
    "traffic_sales",
    fk("upgrade_tid", "tariffs", True),
    c("target_plan", default="", server_default=""),
    fk("uid"),
    fk("sid", "subscriptions"),
    c("ref", unique=True),
    c("remote"),
    num("gb"),
    num("amount"),
    num("cost"),
    flag("sandbox"),
    c("status"),
    num("settled"),
)

refund_receipts = table(
    "refund_receipts",
    fk("oid", "orders"),
    c("reference", unique=True),
    UniqueConstraint("oid"),
)

purchases_after_topup = table(
    "purchases_after_topup",
    fk("uid"),
    fk("oid", "orders", True),
    c("source", unique=True),
    c("consent", unique=True),
    obj("terms"),
    field("status"),
)


campaigns = table(
    "ad_campaigns",
    c("code", unique=True),
    c("name"),
    c("source"),
    flag("enabled", True),
    Column("budget_kopecks", BigInteger),
    CheckConstraint("budget_kopecks >= 0"),
)
campaign_starts = table(
    "ad_campaign_starts",
    fk("cid", "ad_campaigns"),
    fk("uid"),
    flag("attributed"),
    UniqueConstraint("cid", "uid"),
    Index("ix_ad_campaign_starts_created", "created"),
)
Index(
    "one_attributed_campaign",
    campaign_starts.c.uid,
    unique=True,
    postgresql_where=campaign_starts.c.attributed,
    sqlite_where=campaign_starts.c.attributed,
)
campaign_spend = table(
    "ad_campaign_spend",
    fk("cid", "ad_campaigns"),
    num("day"),
    num("kopecks"),
    CheckConstraint("kopecks >= 0"),
    UniqueConstraint("cid", "day"),
)
