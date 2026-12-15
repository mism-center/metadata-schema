# metadata-schema

Versioned, FAIR-ready metadata schema and validation library for the MISM
ecosystem (Python package `mism-registry`, import `mism_registry`). It provides
the data model, validation rules, workflow state machines, and storage
interface for registering biomedical models and datasets, tracking their
execution, and querying their lineage.

This is the **lowest layer** of the MISM platform. APIs, UIs, pipeline
orchestrators, and export tools build on top of it. It does **not** orchestrate
execution, serve HTTP, render UI, parse annotation YAML, or enforce
authorization — see [What this layer is not](#what-this-layer-is-not).

| Doc | Audience |
|---|---|
| This README | Overview, concepts, field reference, backends |
| [docs/guide.md](docs/guide.md) | Step-by-step walkthrough with runnable examples |
| [docs/library-usage.md](docs/library-usage.md) | Compact API reference for code/agents consuming the library |

## Installation

```bash
uv add mism-registry                 # core: stdlib only, Python 3.10+
uv add "mism-registry[postgres]"     # + SQLAlchemy 2, psycopg 3, Alembic
```

(`pip install mism-registry` / `pip install "mism-registry[postgres]"` also work.)

## Quick Start

A model must pass registration review and have a built environment before it
can run. The full path, using the in-memory backend:

```python
from mism_registry import (
    EnvBuildStatus, ExecutionType, InMemoryRegistry, IOSlot, IOSpec,
    Resource, ResourceRegistrationStatus as RS, ResourceType,
    complete_run, prepare_run, register_dataset, register_model,
    set_env_build_status, set_registration_status, start_run,
)

registry = InMemoryRegistry()   # swap for PostgresRegistry in production

dataset = register_dataset(
    registry,
    name="SARS-CoV-2 Spike Variants (Omicron)",
    location_uri="s3://mism-data/omicron_spike.fasta",
    format_tags=["fasta", "viral"],
    organisms=["SARS-CoV-2"],
)

model = register_model(
    registry,
    name="Viral Escape Predictor",
    location_uri="git+https://github.com/mism/escape-model@v2.0",
    execution_type=ExecutionType.PYTHON,
    version="2.0.0",
    io_spec=IOSpec(inputs=(IOSlot(name="sequences", tags=("fasta", "viral")),)),
)
# Both start as registration_status=DRAFT, env_build_status=NOT_READY.

# 1. Registration workflow (annotation agent + human reviewer).
for target in (RS.ANNOTATING, RS.PENDING_REVIEW):
    set_registration_status(registry, resource_id=model.id, target=target)
set_registration_status(
    registry, resource_id=model.id, target=RS.APPROVED, reviewed_by="reviewer@example.org"
)  # approval moves env_build_status to READY_FOR_BUILD

# 2. Environment build (build agent).
set_env_build_status(registry, resource_id=model.id, target=EnvBuildStatus.BUILDING)
set_env_build_status(registry, resource_id=model.id, target=EnvBuildStatus.RUNNABLE)

# 3. Run lifecycle.
run = prepare_run(
    registry,
    model_id=model.id,
    input_resource_ids=[dataset.id],
    parameters={"mutation_threshold": 0.03},
    triggered_by="researcher@example.org",
)
run = start_run(registry, run_id=run.id)
run = complete_run(
    registry,
    run_id=run.id,
    output_resources=[
        Resource(
            name="Omicron Escape Panel",
            resource_type=ResourceType.DATASET,
            location_uri=f"s3://mism-results/{run.id}/escape_panel.csv",
            format_tags=["csv", "escape-mutations"],
        )
    ],
)
```

See [docs/guide.md](docs/guide.md) for every operation in detail.

## Core Concepts

### Entities

| Entity | Description |
|---|---|
| **Resource** | Anything registered: dataset, model, or tool (`resource_type`). UUID-identified. Carries four status axes, attribution, scientific context, source provenance, version chain, and execution metadata. |
| **Run** | One execution of a model/tool: inputs, outputs, parameters, selected entry point, container, environment, status, timestamps, error, log URI, `triggered_by`. |
| **IOSpec / IOSlot** | Tag-based declaration of a model's inputs/outputs, plus a descriptive JSON-Schema `parameters_schema`. Drives the `prepare_run` compatibility check. |
| **IODetail** | Rich descriptive I/O (`parameters`, `initial_conditions`, `data_inputs`, `outputs`, `experiment_protocol`). Not used by `prepare_run`. |
| **EntryPoint / Argument** | An invocable command and its declared arguments. `prepare_run` selects one by index and validates argument values against it. |
| **Container** | Container recipe (`kind`, `file`, `image_name`, `registry`). Shipping one triggers the image-review gate. |
| **Dependency / Compute / TestSpec** | Runtime/system dependencies, compute needs, test harness. |
| **RunEnvironment** | Where a run executed: platform, container URI/digest, conda env, hardware, free-form `extra`. |
| **Author / Contact / Publication / RelatedResource** | Frozen attribution value objects. `Author` = who wrote it; `Contact` = who to reach now. |
| **ModelRunSummary / ModelRunDetail** | Return types of `get_model_run_details`: a model plus its runs with input/output Resources hydrated. |

"schema.md" below refers to the biomodel-annotator annotation schema that
Resource fields mirror (values only).

### Resource Field Reference

Required fields are the minimum for registration. Recommended fields
materially improve discoverability and FAIR compliance.

| Group | Field | Tier | Notes |
|---|---|---|---|
| Identity | `id` | auto | UUID string. |
| | `name` | required | Human-readable. |
| | `resource_type` | required | `DATASET`, `MODEL`, `TOOL`. |
| | `location_uri` | required | iRODS path, `s3://`, `git+https://`, HF slug, etc. |
| | `short_description` | recommended | One-line summary (schema.md `model.short_description`). |
| | `description` | recommended | Long description (schema.md `model.long_description`). |
| | `version` | recommended | Semver or free-form. |
| | `new_version_of`, `superseded_by` | auto | Version chain, set by `create_new_version`. |
| Workflow | `version_status` | auto | `ACTIVE` (default), `SUPERSEDED`, `ARCHIVED`. |
| | `registration_status` | auto | `DRAFT` (default) … `APPROVED`. |
| | `metadata_reviewed_by`, `metadata_reviewed_at`, `metadata_rejection_reason` | auto | Set by `set_registration_status`. |
| | `env_build_status`, `env_build_error` | auto | `NOT_READY` (default) … `RUNNABLE`. Set by `set_env_build_status`. |
| | `image_review_status`, `image_reviewed_by`, `image_reviewed_at`, `image_rejection_reason` | auto | `NOT_APPLICABLE` (default) … `IMAGE_APPROVED`. |
| Attribution | `authors` | recommended | `list[Author]`. |
| | `contacts` | optional | `list[Contact]`. |
| | `organization` | recommended | Lab / institution. |
| | `contact_email` | optional | |
| | `publications` | optional | `list[Publication]`. |
| | `related_resources` | optional | `list[RelatedResource]` (derived-from / version-of links). |
| | `funding` | recommended | `list[str]` of grant numbers / acknowledgments. |
| Scientific | `organisms` | recommended | Proper-case labels, e.g. `SARS-CoV-2` (schema.md `biology.species`). |
| | `model_scales` | recommended | `molecular`, `cellular`, `tissue`, `organ`, `organism`, `population`. |
| | `domains` | optional | e.g. `immunology` (schema.md `biology.topic_category`). |
| | `date_published` | optional | First external availability (distinct from `created_at`). |
| Model characterization | `model_class`, `formalism` | optional | `list[str]` of MAMO / KISAO labels. |
| | `determinism` | optional | `deterministic`, `stochastic`, `hybrid`, `unknown` (default). |
| | `time_dynamics` | optional | `continuous`, `discrete`, `event-driven`, `static`, `unknown` (default). |
| | `spatial` | optional | `non-spatial`, `well-mixed`, `1D`, `2D`, `3D`, `lattice`, `unknown` (default). |
| | `multiscale` | optional | `bool \| None`. |
| Biology | `infectious_agents`, `health_conditions`, `biological_processes`, `molecular_entities`, `proteins_genes` | optional | `list[str]` labels (pathogens, MONDO/HPO/DOID, GO, ChEBI, free-text genes). |
| Integrity | `format_tags` | recommended | Auto-normalized: lowercased, stripped, deduped, sorted. |
| | `digest_sha256`, `size_bytes` | optional | Passed explicitly. |
| | `external_ids` | optional | `{"doi": ..., "pdb": ...}`. |
| | `license` | recommended | SPDX identifier. |
| Source provenance | `source_repository`, `source_identifier`, `source_url`, `source_revision` | optional | Set once when imported from an upstream repo (e.g. `biomodels`, `BIOMD0000000732`). See [Source provenance](#source-provenance). |
| Execution (model/tool) | `execution_type` | required arg | `ExecutionType` or `None`. `None` = not executable. |
| | `execution_ref` | recommended | Image tag, pip spec, HF slug, etc. |
| | `io_spec` | recommended | `IOSpec`; `register_model` warns when absent. |
| | `entry_points` | optional | `list[EntryPoint]`. |
| | `containers` | optional | `list[Container]`. |
| | `execution_status` | optional | `characterized`, `partially_characterized`, `not_determined`. |
| | `language_name`, `language_version`, `execution_notes` | optional | |
| | `dependencies` | optional | `list[Dependency]`. |
| | `compute` | optional | `Compute`. |
| | `tests` | optional | `TestSpec`. |
| I/O detail | `io` | optional | `IODetail`. |
| System | `owner` | optional | Informational; real authz lives in the service layer. |
| | `metadata` | optional | JSON-serializable catch-all. |
| | `created_at`, `updated_at` | auto | UTC. |

`ExecutionType`: `DOCKER`, `CONDA`, `PIP`, `PYTHON`, `R`, `BINARY`,
`HUGGINGFACE`, `NOTEBOOK`, `SINGULARITY`, `NEXTFLOW`, `SNAKEMAKE`, `JUPYTER`,
`NATIVE`, `OTHER` (maps to schema.md `execution.environment_kind`).

### Status Axes

A Resource has four independent status fields. Each workflow has a setter that
enforces its transition table and raises `InvalidStateTransitionError` on an
illegal move. Constructing a `Resource` directly or calling
`registry.update_resource` bypasses these checks.

**`version_status`** (`ResourceVersionStatus`) — is this the current version?

| Status | Meaning |
|---|---|
| `ACTIVE` | Current (default). Required for models and inputs in new runs. |
| `SUPERSEDED` | Replaced; set by `create_new_version`. |
| `ARCHIVED` | Manually retired. |

**`registration_status`** (`ResourceRegistrationStatus`) — upload → annotate →
review → approve. Setter: `set_registration_status(registry, resource_id=,
target=, reviewed_by="", reason="")`.

```
DRAFT ──> ANNOTATING ──> PENDING_REVIEW ──> APPROVED (terminal)
            ▲    │          │    │
            │    ▼          │    ▼
   ANNOTATION_FAILED        │  REJECTED ──> ANNOTATING | PENDING_REVIEW
                            └──> ANNOTATING (regenerate)
```

| From | Allowed targets |
|---|---|
| `DRAFT` | `ANNOTATING` |
| `ANNOTATING` | `PENDING_REVIEW`, `ANNOTATION_FAILED` |
| `ANNOTATION_FAILED` | `ANNOTATING` |
| `PENDING_REVIEW` | `APPROVED`, `REJECTED`, `ANNOTATING` |
| `REJECTED` | `ANNOTATING`, `PENDING_REVIEW` |
| `APPROVED` | — |

`reviewed_by` (when given) sets `metadata_reviewed_by` / `metadata_reviewed_at`;
`reason` is written to `metadata_rejection_reason` on every call. Reaching
`APPROVED` moves `env_build_status` from `NOT_READY` to `READY_FOR_BUILD`.

**`env_build_status`** (`EnvBuildStatus`) — agent-built execution environment.
Setter: `set_env_build_status(registry, resource_id=, target=, error="")`.

| From | Allowed targets |
|---|---|
| `NOT_READY` | `READY_FOR_BUILD` |
| `READY_FOR_BUILD` | `BUILDING` |
| `BUILDING` | `RUNNABLE`, `BUILD_FAILED` |
| `BUILD_FAILED` | `READY_FOR_BUILD` (retry) |
| `RUNNABLE` | `READY_FOR_BUILD` (rebuild) |

`error` is stored in `env_build_error` only for `BUILD_FAILED`, cleared
otherwise. There is no atomic claim on `READY_FOR_BUILD → BUILDING`; run one
build agent at a time.

**`image_review_status`** (`ImageReviewStatus`) — Dockerfile/image vetting,
only relevant when a model ships `containers`.

| From | Allowed targets |
|---|---|
| `NOT_APPLICABLE` | `PENDING_IMAGE_CHECK` |
| `PENDING_IMAGE_CHECK` | `IMAGE_APPROVED`, `IMAGE_REJECTED` |
| `IMAGE_APPROVED` | `PENDING_IMAGE_CHECK` (replacement image) |
| `IMAGE_REJECTED` | `PENDING_IMAGE_CHECK` (resubmit) |

- `submit_container_image(registry, resource_id=, container=)` requires
  `registration_status == APPROVED`, replaces `containers` with `[container]`,
  and moves to `PENDING_IMAGE_CHECK`.
- `set_image_review_status(registry, resource_id=, target=, reviewed_by="", reason="")`
  records reviewer, reason, and timestamp.

### Run Gates

`prepare_run` raises `ValidationError` unless **all** hold:

1. `model_id` is a `MODEL` or `TOOL` with `version_status == ACTIVE`.
2. `execution_type` is not `None`.
3. `env_build_status == RUNNABLE`.
4. `registration_status == APPROVED`.
5. If the model ships `containers`: `image_review_status == IMAGE_APPROVED`.
6. If `entrypoint_index` is given: it is in range, and `arguments` only use
   declared names, satisfy `enums`, and give every positional argument a
   value. Passing `arguments` without `entrypoint_index` is an error.
7. Every input resource exists and is `ACTIVE` (inputs need no approval).

Then, if the model has an `io_spec`, the tag handshake runs
(`IOSpecMismatchError` on failure); with no `io_spec` and non-empty inputs it
emits a `UserWarning`. The new Run gets `model_version`, the selected
`entrypoint`, and `containers[0]` denormalized onto it; `parameters` is
`{**parameters, **arguments}`.

### Run Lifecycle

```
REGISTERED ──> RUNNING ──> COMPLETED
    │              ├─────> FAILED
    └──────────────┴─────> CANCELLED
```

`COMPLETED`, `FAILED`, `CANCELLED` are terminal. `complete_run` registers each
output `Resource` (new UUID) and records the IDs on the run.

### Tag-Based Matching

`Resource.format_tags` and `IOSlot.tags` are normalized (lowercase, strip,
dedupe, sort). For each **required** input slot with tags, at least one input
resource's `format_tags` must be a superset of the slot's tags. Optional slots
and tagless slots are skipped.

```
Slot requires:   ["fasta", "viral"]
Input has:       ["fasta", "sars-cov-2", "spike-protein", "viral"]
Result:          match
```

### Immutable Versioning

Data changes produce a new Resource with a new UUID via `create_new_version`;
the original becomes `SUPERSEDED`. In-place metadata corrections go through
`registry.update_resource`.

```
v1 (SUPERSEDED) ──superseded_by──> v2 (SUPERSEDED) ──superseded_by──> v3 (ACTIVE)
                <──new_version_of──                 <──new_version_of──
```

`create_new_version` carries forward name, type, description, version,
format tags, execution type/ref, `io_spec`, external IDs, license, owner,
metadata, authors, organization, contact email, publications, funding,
organisms, scales, domains, and `date_published` (each overridable where the
function takes an argument). Everything else — including `entry_points`,
`containers`, source provenance, characterization and biology fields, and all
workflow statuses — starts at its default. A new model version is therefore
`DRAFT` / `NOT_READY` and must be approved and built before it can run.

`get_version_history` returns the full chain (oldest first) from any member;
`get_latest_version` follows `superseded_by` forward.

### Source Provenance

Imported resources record `source_repository` + `source_identifier` (plus
`source_url`, `source_revision`). `register_model` accepts these;
`registry.find_resources(source_repository=..., source_identifiers=[...])`
looks them up (exact, case-sensitive).

The Postgres backend enforces a partial unique index on
`(source_repository, source_identifier)` among rows that are `APPROVED` and
have both values non-empty: any number of drafts of the same upstream model may
coexist, but only one may be approved. A second approval fails at flush with a
SQLAlchemy `IntegrityError`. `source_revision` is deliberately not part of the
key. `InMemoryRegistry` does not enforce this.

## Discovery and Search

- `find_resources(registry, resource_type=, tags=, owner=, name_contains=, organisms=, scales=)`
  — convenience wrapper.
- `registry.find_resources(...)` — the backend method additionally accepts
  `domains`, `version_status`, `date_published_after`, `date_published_before`,
  `source_repository`, `source_identifiers`.
- `find_runs(registry, model_id=, input_resource_id=, status=, triggered_by=)`.
- `get_lineage` (runs that produced a resource) / `get_dependents` (runs that
  consumed it).
- `get_model_run_details(registry, model_id=, status=, triggered_by=)` — model
  plus runs (newest first) with inputs/outputs hydrated. Pass `triggered_by`
  for single-user views so other users' runs are never loaded.

Filter semantics: `tags` must all match; `name_contains` is a
case-insensitive substring. For `organisms` / `scales` / `domains`, Postgres
matches **any** listed value (array overlap, case-sensitive) while
`InMemoryRegistry` requires **all** (case-insensitive).

### Full-Text Search (Postgres only)

```python
from mism_registry import FieldFilter, SearchQuery

result = registry.search_resources(SearchQuery(
    text="spike protein",
    filters=(
        FieldFilter(field="registration_status", op="eq", value="approved"),
        FieldFilter(field="organisms", op="overlap", value=["SARS-CoV-2"]),
        FieldFilter(field="created_at", op="gte", value="2025-01-01T00:00:00Z"),
    ),
    agg_fields=("organisms", "format_tags"),
    sort_field="_score",          # or any Resource column; default created_at
    sort_order="desc",
    limit=25,
    offset=0,
))
# result.total, result.resources, result.scores (None without text), result.aggs
```

- Text uses `plainto_tsquery('english', ...)` over name (weight A),
  description (B), organization, domains, organisms (C); ranked by `ts_rank_cd`.
- Search does **not** filter by status. Add `registration_status eq approved`
  (and usually `version_status eq active`) for public listings.
- `FILTERABLE_FIELDS` maps each field to its kind and allowed ops. The backend
  silently ignores unknown fields and ops and does not enforce the allowed-op
  sets, so validate requests against it in the service layer. Scalars: `eq`,
  `in` (`multiscale`: `eq` only). Arrays: `overlap` (any), `contains` (all).
  `created_at`, `updated_at`, `date_published`: `gte`, `lte` with ISO strings.
- `AGGREGATABLE_FIELDS` = every filterable field except the date/datetime ones.
- `InMemoryRegistry` has no `search_resources`; use `find_resources`.

## Postgres Backend

JSONB columns hold nested value objects (authors, contacts, publications,
related resources, IOSpec, dependencies, containers, compute, entry points,
tests, io, RunEnvironment, run entrypoint/container, metadata); text-array
columns hold list-of-label fields and run input/output IDs. Migrations live in
`src/mism_registry/backends/migrations/versions/` (`001`–`010`).

```bash
MISM_DAL_DATABASE_URL="postgresql+psycopg://user:pass@localhost/mism" \
  uv run alembic upgrade head
```

Scripts and notebooks:

```python
from mism_registry.backends import create_registry

registry, session = create_registry("postgresql+psycopg://user:pass@localhost/mism")
# ... operations ...
session.commit()
session.close()
```

Per-request (e.g. FastAPI dependency):

```python
from mism_registry.backends import PostgresRegistry, create_session_factory

SessionFactory = create_session_factory("postgresql+psycopg://user:pass@localhost/mism")

def get_registry():
    session = SessionFactory()
    try:
        yield PostgresRegistry(session)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
```

`PostgresRegistry` calls `flush()`, never `commit()`; the caller owns
transaction boundaries. All operation functions behave the same on both
backends except where noted above.

## Custom Storage Backends

`Registry` is a `runtime_checkable` `Protocol` (`src/mism_registry/protocol.py`).
Any object implementing these methods plugs in:

`register_resource`, `get_resource`, `delete_resource`, `find_resources`,
`update_resource`, `create_run`, `get_run`, `update_run`, `find_runs`,
`get_lineage`, `get_dependents`, `get_model_run_details`,
`get_latest_version`, `get_version_history`.

`search_resources` is not part of the protocol.

## Error Handling

All exceptions inherit from `MismRegistryError`:

| Exception | Raised when |
|---|---|
| `ValidationError` | Missing `name`/`location_uri`, wrong resource type, any run gate fails, bad entry-point arguments, image submitted before approval |
| `ResourceNotFoundError` | Unknown resource ID (`.resource_id`) |
| `RunNotFoundError` | Unknown run ID (`.run_id`) |
| `DuplicateResourceError` | Registering an existing ID |
| `IOSpecMismatchError` | Inputs don't satisfy a required IOSpec slot |
| `InvalidStateTransitionError` | Illegal run, registration, env-build, or image-review transition |

Value objects (`Author`, `IOSlot`, `EntryPoint`, …) raise plain `ValueError`
on invalid construction (empty name, duplicate slot names, duplicate argument
positions).

## Architecture Notes

- **FAIR-ready, not FAIR-bloated.** Most fields are optional; registration
  stays low-friction and richer metadata comes from the annotation agent and
  review.
- **One entity.** Datasets, models, and tools are all `Resource` with a
  `resource_type` discriminator. Domain-specific extras live in `metadata`
  until they earn a first-class field.
- **Execution agnostic.** The library records what ran, with what, and where.
  It does not submit or poll jobs.
- **Tags over ontologies (for now).** Free-form lowercase tags with superset
  matching. Ontology grounding can be added without schema changes.
- **Immutable resources.** Data changes create a new Resource; in-place edits
  are for metadata corrections only.
- **Authorization boundary.** No OpenFGA calls here. The service layer
  authorizes before calling operations; `owner` is informational.
- **Values only.** Annotation-derived fields store label strings, not ontology
  IRIs, `source`, or `confidence`. Parsing an annotation package into a
  `Resource` belongs to the discovery API; `scripts/align_annotation.py` is a
  non-packaged reference probe of that mapping (needs `pyyaml`).

### What this layer is not

| Concern | Owner |
|---|---|
| HTTP API | Discovery Gateway (`model-discovery/api`) |
| UI | Separate frontend project |
| Execution orchestration | HeLx integration layer |
| Data movement / replication | iRODS |
| Advanced search (fuzzy, faceted ranking) | Search service |
| Vocabulary governance | Community process |
| Authorization / OpenFGA tuples | Service layer |

### Known Gaps

Not implemented today:

- No persistent-identifier field or DOI minting; use `external_ids["doi"]`.
- No iRODS integration: no AVU projection, ACL sync, or automatic
  `digest_sha256` / `size_bytes`.
- No `search_resources` on `InMemoryRegistry`.
- `organisms`, `model_scales`, `domains`, and other label lists are stored
  as given (not normalized like `format_tags`).

Confirmed bugs awaiting fixes are tracked in
[docs/guide.md → Known Defects](docs/guide.md#known-defects).

## Development

Uses [uv](https://docs.astral.sh/uv/).

```bash
uv sync --group dev                                    # creates .venv
uv run pytest                                          # unit tests
uv run pytest --cov=mism_registry --cov-report=term-missing
uv run mypy src/mism_registry/
uv run ruff check src/ tests/
uv run ruff format src/ tests/
```

Postgres integration tests (`tests/test_postgres_backend.py`) are skipped
unless `MISM_TEST_DATABASE_URL` is set:

```bash
MISM_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/mism_test \
  uv run pytest tests/test_postgres_backend.py
```

CI (`.github/workflows/ci.yml`) runs ruff, mypy, and pytest (coverage ≥ 90%)
on Python 3.10–3.13, a format check, and the Postgres integration tests
against `postgres:16`.

## License

MIT
