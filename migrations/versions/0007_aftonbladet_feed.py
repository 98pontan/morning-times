"""aftonbladet feed: www.aftonbladet.se/rss.xml is gone (404); use Aftonbladet's "senaste nytt" feed

Sources are shared by all users of a section, so this changes it for everyone, in every environment.

Revision ID: 0007
Revises: 0006
Create Date: 2027-01-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0007'
down_revision: Union[str, None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "https://www.aftonbladet.se/rss.xml"
NEW = "https://rss.aftonbladet.se/rss2/small/pages/sections/senastenytt/"

sources = sa.table("sources", sa.column("url", sa.String), sa.column("last_error", sa.Text))


def upgrade() -> None:
    op.get_bind().execute(sources.update().where(sources.c.url == OLD).values(url=NEW, last_error=None))


def downgrade() -> None:
    op.get_bind().execute(sources.update().where(sources.c.url == NEW).values(url=OLD))
