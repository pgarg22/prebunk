from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text

from .db import Base


def utcnow():
    return datetime.now(timezone.utc)


class Signal(Base):
    __tablename__ = "signals"

    id = Column(Integer, primary_key=True)
    source = Column(String(32), nullable=False)          # rss | telegram | reddit | youtube | gtrends | x | tip
    source_id = Column(String(512), nullable=False)      # dedup key within source
    title = Column(Text, default="")
    text = Column(Text, default="")
    url = Column(Text, default="")
    author = Column(String(256), default="")
    published_at = Column(DateTime, nullable=True)
    fetched_at = Column(DateTime, default=utcnow)
    cluster_id = Column(Integer, ForeignKey("clusters.id"), nullable=True)
    is_noise = Column(Boolean, default=False)            # marked not disinformation-relevant by analysis
    embedding = Column(Text, nullable=True)              # JSON vector, if embeddings configured


class Cluster(Base):
    __tablename__ = "clusters"

    id = Column(Integer, primary_key=True)
    title = Column(Text, nullable=False)
    summary = Column(Text, default="")
    status = Column(String(16), default="open")          # open | prebunked | dismissed
    prebunked_at = Column(DateTime, nullable=True)       # set when marked prebunked
    coordination_score = Column(Float, default=0.0)      # 0-10, statistical, no LLM
    coordination_evidence = Column(Text, default="[]")   # JSON list of evidence strings
    last_alert_at = Column(DateTime, nullable=True)
    watchlist_id = Column(Integer, ForeignKey("watchlist.id"), nullable=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=True)   # set on forecast clusters
    novel = Column(Boolean, default=False)               # unlike anything previously seen
    embedding = Column(Text, nullable=True)              # JSON vector of title+summary
    virality = Column(Float, default=0.0)                # 0-10
    harm = Column(Float, default=0.0)                    # 0-10
    technique_alignment = Column(Float, default=0.0)     # 0-10
    threat_score = Column(Float, default=0.0)            # weighted 0-10
    techniques = Column(Text, default="[]")              # JSON list of manipulation techniques
    rationale = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Brief(Base):
    __tablename__ = "briefs"

    id = Column(Integer, primary_key=True)
    cluster_id = Column(Integer, ForeignKey("clusters.id"), nullable=False)
    claim_summary = Column(Text, default="")
    why_false = Column(Text, default="")
    counter_facts = Column(Text, default="[]")           # JSON list
    editorial_angle = Column(Text, default="")
    recommended_format = Column(String(64), default="")
    full_markdown = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)


class Feedback(Base):
    __tablename__ = "feedback"

    id = Column(Integer, primary_key=True)
    cluster_id = Column(Integer, ForeignKey("clusters.id"), nullable=False)
    still_spreading = Column(Boolean, nullable=False)
    kind = Column(String(16), default="manual")          # manual | auto
    note = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)


class Watchlist(Base):
    __tablename__ = "watchlist"

    id = Column(Integer, primary_key=True)
    title = Column(Text, nullable=False)
    notes = Column(Text, default="")
    keywords = Column(Text, default="[]")                # JSON list, matched against new signals
    embedding = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True)
    title = Column(Text, nullable=False)
    date = Column(String(10), default="")                # YYYY-MM-DD
    event_type = Column(String(64), default="")
    why_risky = Column(Text, default="")
    dismissed = Column(Boolean, default=False)
    confirmed = Column(Boolean, default=False)  # required in "confirm" mode before forecasting
    created_at = Column(DateTime, default=utcnow)


class EmergentTerm(Base):
    __tablename__ = "emergent_terms"

    id = Column(Integer, primary_key=True)
    term = Column(Text, nullable=False)
    today_count = Column(Integer, default=0)
    baseline_avg = Column(Float, default=0.0)
    ratio = Column(Float, default=0.0)
    status = Column(String(16), default="new")           # new | monitored | dismissed
    auto_adopted = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)


class DailyRollup(Base):
    """Anonymous daily signal counts preserved after raw signals are purged."""
    __tablename__ = "daily_rollups"

    id = Column(Integer, primary_key=True)
    date = Column(String(10), nullable=False)            # YYYY-MM-DD
    cluster_id = Column(Integer, nullable=True)
    source = Column(String(32), default="")
    count = Column(Integer, default=0)
