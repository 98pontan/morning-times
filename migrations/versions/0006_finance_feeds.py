"""finance feeds: add EFN and Yahoo Finance (news per watched stock) to economy sections

An empty database is left alone: seeding (after migrations) adds the sources from seed.yaml.
Sources that are already there (same URL) are not added again; remove unwanted ones in the app.

Revision ID: 0006
Revises: 0005
Create Date: 2027-01-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0006'
down_revision: Union[str, None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

sections = sa.table("sections", sa.column("id", sa.Integer), sa.column("kind", sa.String))
sources = sa.table(
    "sources",
    sa.column("id", sa.Integer), sa.column("section_id", sa.Integer), sa.column("name", sa.String),
    sa.column("url", sa.String), sa.column("kind", sa.String), sa.column("enabled", sa.Boolean),
)

FEEDS = [
    ("EFN", "https://efn.se/rss", "rss"),
    # {symbol} is filled in per watched stock (src/sources YahooFinanceFetcher)
    ("Yahoo Finance", "https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US", "yahoo"),
]


def upgrade() -> None:
    conn = op.get_bind()
    for section_id in conn.scalars(sa.select(sections.c.id).where(sections.c.kind == "economy")).all():
        for name, url, kind in FEEDS:
            exists = conn.scalar(sa.select(sources.c.id).where(sources.c.section_id == section_id, sources.c.url == url))
            if not exists:
                conn.execute(sources.insert().values(section_id=section_id, name=name, url=url, kind=kind, enabled=True))


def downgrade() -> None:
    pass  # data only
