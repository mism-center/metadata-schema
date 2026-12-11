"""Store vocabulary fields as terms, add source alternative identifiers, drop full-text search.

Revision ID: 011
Revises: 010
Create Date: 2026-12-10
"""

from collections.abc import Callable, Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR

revision: str = "011"
down_revision: str = "010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TERM_COLUMNS = (
    "organisms",
    "domains",
    "model_class",
    "formalism",
    "infectious_agents",
    "health_conditions",
    "biological_processes",
    "molecular_entities",
    "proteins_genes",
)
_LABEL_INDEXED_COLUMNS = ("organisms", "domains")

# A NULL column stays NULL and an empty array stays '[]': both make the subquery
# yield NULL, so coalesce falls back to the column itself.
_WRAP_LABELS = """\
coalesce(
  (SELECT jsonb_agg(jsonb_build_object('label', label, 'curie', NULL) ORDER BY i)
   FROM jsonb_array_elements_text({col}) WITH ORDINALITY AS e(label, i)),
  {col}
)"""

# ALTER COLUMN ... USING rejects subqueries, so the downgrade goes through a function.
_TERM_LABELS_FUNCTION = """\
CREATE FUNCTION pg_temp.term_labels(terms jsonb) RETURNS varchar[]
LANGUAGE sql IMMUTABLE STRICT AS $$
  SELECT coalesce(array_agg(term ->> 'label' ORDER BY i), '{}')
  FROM jsonb_array_elements(terms) WITH ORDINALITY AS e(term, i)
$$
"""

# Migration 003's full-text search objects, restored by the downgrade.
_FTS_FUNCTION = """\
CREATE OR REPLACE FUNCTION resources_search_vector_update() RETURNS trigger AS $$
BEGIN
  NEW.search_vector :=
    setweight(to_tsvector('english', coalesce(NEW.name, '')), 'A') ||
    setweight(to_tsvector('english', coalesce(NEW.description, '')), 'B') ||
    setweight(to_tsvector('english', coalesce(NEW.organization, '')), 'C') ||
    setweight(to_tsvector('english', coalesce(array_to_string(NEW.domains, ' '), '')), 'C') ||
    setweight(to_tsvector('english', coalesce(array_to_string(NEW.organisms, ' '), '')), 'C');
  RETURN NEW;
END
$$ LANGUAGE plpgsql;
"""

_FTS_TRIGGER = """\
CREATE TRIGGER trg_resources_search_vector
  BEFORE INSERT OR UPDATE ON resources
  FOR EACH ROW EXECUTE FUNCTION resources_search_vector_update();
"""

_FTS_BACKFILL = """\
UPDATE resources SET search_vector =
  setweight(to_tsvector('english', coalesce(name, '')), 'A') ||
  setweight(to_tsvector('english', coalesce(description, '')), 'B') ||
  setweight(to_tsvector('english', coalesce(organization, '')), 'C') ||
  setweight(to_tsvector('english', coalesce(array_to_string(domains, ' '), '')), 'C') ||
  setweight(to_tsvector('english', coalesce(array_to_string(organisms, ' '), '')), 'C');
"""


def _alter_term_columns(action: Callable[[str], str]) -> None:
    op.execute("ALTER TABLE resources " + ", ".join(action(col) for col in _TERM_COLUMNS))


def upgrade() -> None:
    # The trigger reads organisms/domains as arrays, so it goes before their type changes.
    op.execute("DROP TRIGGER trg_resources_search_vector ON resources")
    op.execute("DROP FUNCTION resources_search_vector_update()")
    op.drop_index("ix_resources_search_vector", table_name="resources")
    op.drop_column("resources", "search_vector")

    for col in _LABEL_INDEXED_COLUMNS:
        op.drop_index(f"ix_resources_{col}", table_name="resources")
    _alter_term_columns(lambda col: f"ALTER COLUMN {col} DROP DEFAULT")
    _alter_term_columns(lambda col: f"ALTER COLUMN {col} TYPE jsonb USING to_jsonb({col})")
    _alter_term_columns(lambda col: f"ALTER COLUMN {col} SET DEFAULT '[]'::jsonb")
    op.execute(
        "UPDATE resources SET "
        + ", ".join(f"{col} = {_WRAP_LABELS.format(col=col)}" for col in _TERM_COLUMNS)
    )
    for col in _LABEL_INDEXED_COLUMNS:
        op.create_index(
            f"ix_resources_{col}",
            "resources",
            [col],
            postgresql_using="gin",
            postgresql_ops={col: "jsonb_path_ops"},
        )

    op.add_column(
        "resources",
        sa.Column(
            "source_alternative_identifiers",
            ARRAY(sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )
    op.create_index(
        "ix_resources_source_alternative_identifiers",
        "resources",
        ["source_alternative_identifiers"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_resources_source_alternative_identifiers", table_name="resources")
    op.drop_column("resources", "source_alternative_identifiers")

    for col in _LABEL_INDEXED_COLUMNS:
        op.drop_index(f"ix_resources_{col}", table_name="resources")
    op.execute(_TERM_LABELS_FUNCTION)
    _alter_term_columns(lambda col: f"ALTER COLUMN {col} DROP DEFAULT")
    _alter_term_columns(
        lambda col: f"ALTER COLUMN {col} TYPE varchar[] USING pg_temp.term_labels({col})"
    )
    _alter_term_columns(lambda col: f"ALTER COLUMN {col} SET DEFAULT '{{}}'::varchar[]")
    op.execute("DROP FUNCTION pg_temp.term_labels(jsonb)")
    for col in _LABEL_INDEXED_COLUMNS:
        op.create_index(f"ix_resources_{col}", "resources", [col], postgresql_using="gin")

    op.add_column("resources", sa.Column("search_vector", TSVECTOR(), nullable=True))
    op.execute(_FTS_FUNCTION)
    op.execute(_FTS_TRIGGER)
    op.execute(_FTS_BACKFILL)
    op.create_index(
        "ix_resources_search_vector",
        "resources",
        ["search_vector"],
        postgresql_using="gin",
    )
