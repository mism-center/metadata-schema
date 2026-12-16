# `mism_registry` — Library Usage Reference

Data-access layer for the MISM FAIR metadata registry. Pure-stdlib core;
Postgres is an optional extra. **It does not parse YAML, orchestrate execution,
serve HTTP, or authorize** — those are downstream concerns.

Compact reference for code (or agents) consuming `mism_registry`. Walkthrough:
[guide.md](guide.md). Field tiers, state diagrams, design notes:
[README](../README.md).

## Imports

```python
# Top-level exports
from mism_registry import (
    # entities + top-level value types
    Resource, Run, Author, Publication, IOSpec, IOSlot, RunEnvironment,
    ModelRunSummary, ModelRunDetail,
    # enums
    ResourceType, ExecutionType, ResourceVersionStatus,
    ResourceRegistrationStatus, EnvBuildStatus, ImageReviewStatus, RunStatus,
    # backend + protocol
    InMemoryRegistry, Registry,
    # operations
    register_dataset, register_model, create_new_version,
    set_registration_status, set_env_build_status,
    submit_container_image, set_image_review_status,
    prepare_run, start_run, complete_run, fail_run, cancel_run,
    find_resources, find_runs, get_lineage, get_dependents,
    get_model_run_details, get_latest_version, get_version_history,
    # search
    SearchQuery, SearchResult, FieldFilter, AggBucket,
    FILTERABLE_FIELDS, AGGREGATABLE_FIELDS,
    # errors
    MismRegistryError, ValidationError, ResourceNotFoundError, RunNotFoundError,
    DuplicateResourceError, IOSpecMismatchError, InvalidStateTransitionError,
)

# Other value types are NOT re-exported at top level
from mism_registry.types import (
    Contact, RelatedResource, Dependency, Container, Compute,
    EntryPoint, Argument, TestSpec,
    IODetail, Parameter, InitialCondition, DataInput, Output, ExperimentProtocol,
)

# Postgres (needs the [postgres] extra)
from mism_registry.backends import PostgresRegistry, create_registry, create_session_factory, Base
```

- `InMemoryRegistry()` — tests/scripts; deep-copies on read/write.
- `PostgresRegistry(session)` — production; calls `flush()`, never `commit()`.

## Four status axes on Resource (independent)

| Field | Enum values (default first) | Setter |
|---|---|---|
| `version_status` | `ACTIVE`, `SUPERSEDED`, `ARCHIVED` | `create_new_version` (→ `SUPERSEDED`) |
| `registration_status` | `DRAFT`, `ANNOTATING`, `ANNOTATION_FAILED`, `PENDING_REVIEW`, `REJECTED`, `APPROVED` | `set_registration_status` |
| `env_build_status` | `NOT_READY`, `READY_FOR_BUILD`, `BUILDING`, `BUILD_FAILED`, `RUNNABLE` | `set_env_build_status` |
| `image_review_status` | `NOT_APPLICABLE`, `PENDING_IMAGE_CHECK`, `IMAGE_APPROVED`, `IMAGE_REJECTED` | `submit_container_image`, `set_image_review_status` |

Transitions (setters raise `InvalidStateTransitionError` otherwise):

```
registration: draft → annotating → pending_review → approved (terminal)
              annotating → annotation_failed → annotating
              pending_review → rejected → annotating | pending_review
              pending_review → annotating
env_build:    not_ready → ready_for_build → building → runnable | build_failed
              build_failed → ready_for_build;  runnable → ready_for_build
image_review: not_applicable → pending_image_check → image_approved | image_rejected
              image_approved | image_rejected → pending_image_check
```

- `register_dataset` / `register_model` create resources as `DRAFT` /
  `NOT_READY` / `NOT_APPLICABLE`.
- `set_registration_status(registry, *, resource_id, target, reviewed_by="", reason="")`:
  `reviewed_by` sets `metadata_reviewed_by/at`; `reason` overwrites
  `metadata_rejection_reason`. Reaching `APPROVED` sets
  `env_build_status = READY_FOR_BUILD` (if `NOT_READY`).
- `set_env_build_status(registry, *, resource_id, target, error="")`: `error`
  kept only for `BUILD_FAILED`. No atomic claim — one build agent at a time.
- `submit_container_image(registry, *, resource_id, container)`: requires
  `APPROVED`; replaces `containers` with `[container]`; → `PENDING_IMAGE_CHECK`.
- `set_image_review_status(registry, *, resource_id, target, reviewed_by="", reason="")`.
- Direct `Resource(...)` construction and `registry.update_resource` bypass
  all state machines.

## Resource fields

Dataclass, `kw_only`, `slots`. `*` = required.

- **Identity:** `id` (auto UUID str), `name`*, `resource_type`*,
  `location_uri`*, `short_description`, `description`, `version`,
  `new_version_of`, `superseded_by`.
- **Workflow:** `version_status`, `registration_status`,
  `metadata_reviewed_by`, `metadata_reviewed_at`, `metadata_rejection_reason`,
  `env_build_status`, `env_build_error`, `image_review_status`,
  `image_reviewed_by`, `image_reviewed_at`, `image_rejection_reason`.
- **Attribution:** `authors: list[Author]`, `contacts: list[Contact]`,
  `organization`, `contact_email`, `publications: list[Publication]`,
  `related_resources: list[RelatedResource]`, `funding: list[str]`.
- **Scientific:** `organisms`, `model_scales`, `domains` (`list[str]`),
  `date_published: date | None`.
- **Model characterization:** `model_class`, `formalism` (`list[str]`),
  `determinism` / `time_dynamics` / `spatial` (str, default `"unknown"`),
  `multiscale: bool | None`.
- **Biology:** `infectious_agents`, `health_conditions`,
  `biological_processes`, `molecular_entities`, `proteins_genes` (`list[str]`).
- **Integrity:** `format_tags` (auto-normalized: lower/strip/dedupe/sort),
  `digest_sha256`, `size_bytes`, `external_ids: dict[str, str]`, `license`.
- **Source provenance:** `source_repository`, `source_identifier`,
  `source_url`, `source_revision`.
- **Execution:** `execution_type: ExecutionType | None` (`None` = not
  executable), `execution_ref`, `io_spec: IOSpec | None`,
  `entry_points: list[EntryPoint]`, `containers: list[Container]`,
  `execution_status`, `language_name`, `language_version`, `execution_notes`,
  `dependencies: list[Dependency]`, `compute: Compute | None`,
  `tests: TestSpec | None`.
- **I/O detail:** `io: IODetail | None`.
- **System:** `owner`, `metadata: dict`, `created_at`, `updated_at` (UTC).

## Run fields

`id`, `model_id`*, `status` (`REGISTERED` default), `model_version`,
`input_resource_ids`, `output_resource_ids`, `parameters: dict`,
`environment: RunEnvironment | None`, `entrypoint: EntryPoint | None`,
`container: Container | None`, `started_at`, `completed_at`, `error_message`,
`log_uri`, `triggered_by`, `notes`, `created_at`.

## Value types (frozen, `kw_only`)

- `Author(name, orcid, affiliation, role)` — `name` non-empty
- `Contact(name, role, email, affiliation)` — `name` non-empty
- `Publication(title, doi, pmid, url, citation)` — `title` non-empty
- `RelatedResource(qualifier, scheme, value)`
- `Dependency(name, version_constraint, kind="runtime", group)`
- `Container(kind, file, image_name, registry)`
- `Compute(cpu_cores, memory_gb, gpu_required, parallelism, typical_runtime, typical_runtime_unit)`
- `EntryPoint(command, purpose, arguments: tuple[Argument, ...])` — unique
  non-zero positions; `.to_cli(values)` renders a shell-quoted command
- `Argument(name, description, default, enums, data_type, position=0, user_can_override)`
  — `position > 0` = positional, `0` = option; `data_type="bool"` = presence flag
- `TestSpec(framework, invocation)`
- `IODetail(parameters, initial_conditions, data_inputs, outputs, experiment_protocol)`
  with `Parameter`, `InitialCondition`, `DataInput`, `Output`, `ExperimentProtocol`
- `IOSpec(inputs, outputs, parameters_schema)` — unique slot names;
  `IOSlot(name, tags, required=True, description)` — tags normalized
- `RunEnvironment(platform, container_uri, container_digest, conda_env, hardware_description, extra)`

All enums are `str` subclasses; `.value` is the lowercase string.
`ExecutionType`: `docker, conda, pip, python, r, binary, huggingface, notebook,
singularity, nextflow, snakemake, jupyter, native, other`.

## Operations (all take `registry` first; the rest keyword-only)

- **Register:** `register_dataset(name, location_uri, ...)`;
  `register_model(name, location_uri, execution_type, ..., entry_points, containers,
  source_repository, source_identifier, source_url, source_revision,
  resource_type=MODEL|TOOL)`. Warns when a model has no `io_spec`. Richer
  fields (contacts, characterization, biology, …): build a `Resource`
  directly and call `registry.register_resource`.
- **Version:** `create_new_version(original_id, location_uri, version, digest_sha256,
  size_bytes, description, format_tags, io_spec, metadata, owner)` — original
  must be `ACTIVE`; marks it `SUPERSEDED`. Does **not** carry forward
  `entry_points`, `containers`, source provenance, characterization/biology
  fields, or statuses (new version is `DRAFT` / `NOT_READY`).
  `get_latest_version(registry, id)`, `get_version_history(registry, id)`.
- **Runs:** `prepare_run(model_id, input_resource_ids, entrypoint_index=None,
  arguments=None, parameters=None, environment=None, triggered_by="", notes="")`
  → `start_run(run_id)` → `complete_run(run_id, output_resources)` /
  `fail_run(run_id, error_message, log_uri)` / `cancel_run(run_id)`.
- **Discover:** `find_resources(resource_type, tags, owner, name_contains, organisms, scales)`;
  `registry.find_resources(...)` also takes `domains`, `version_status`,
  `date_published_after/before`, `source_repository`, `source_identifiers`.
  `find_runs(model_id, input_resource_id, status, triggered_by)`,
  `get_lineage(registry, id)`, `get_dependents(registry, id)`,
  `get_model_run_details(model_id, status, triggered_by)` (newest first).
- **Delete:** `registry.delete_resource(id)` (hard delete; no wrapper).
- **Search (Postgres only):**
  `registry.search_resources(SearchQuery(text, filters=(FieldFilter(field, op, value), ...), agg_fields, sort_field, sort_order, limit, offset))`
  → `SearchResult(total, resources, scores, aggs)`. Validate fields/ops against
  `FILTERABLE_FIELDS` / `AGGREGATABLE_FIELDS` yourself — the backend skips
  unknown ones.

## `prepare_run` checks (`ValidationError` unless noted)

1. Model is `MODEL`/`TOOL`, `ACTIVE`, has non-null `execution_type`,
   `env_build_status == RUNNABLE`, `registration_status == APPROVED`.
2. Ships `containers` → needs `image_review_status == IMAGE_APPROVED`.
3. `entrypoint_index` in range; `arguments` keyed by declared names only,
   within `enums`, positionals resolved. `arguments` without an index fails.
4. Inputs exist and are `ACTIVE`.
5. IOSpec tag handshake → `IOSpecMismatchError`; no `io_spec` → `UserWarning`.

Run gets `parameters = {**parameters, **arguments}`, `entrypoint`, and
`container = model.containers[0]`.

## Backends

- `Registry` is a `runtime_checkable` Protocol; `search_resources` is not
  part of it.
- Migrations: `MISM_DAL_DATABASE_URL=... alembic upgrade head` (chain
  `001`–`010`).
- Postgres allows only one `APPROVED` row per non-empty
  `(source_repository, source_identifier)`; drafts may duplicate. Violation →
  SQLAlchemy `IntegrityError` on flush. In-memory does not check.
- `organisms` / `scales` / `domains` filters: Postgres = any match
  (case-sensitive), in-memory = all match (case-insensitive).

## Errors

All inherit `MismRegistryError`: `ValidationError`, `ResourceNotFoundError`
(`.resource_id`), `RunNotFoundError` (`.run_id`), `DuplicateResourceError`,
`IOSpecMismatchError`, `InvalidStateTransitionError` (runs and all three
resource workflows). Value objects raise `ValueError` on bad construction.

## Gotchas

1. **Values only.** Characterization/biology/execution/io fields mirror the
   biomodel-annotator annotation package but store label strings — not
   ontology IRIs, `source`, or `confidence`. Keep the raw package elsewhere
   (e.g. `metadata`) if you need provenance.
2. **Two I/O representations:** `io_spec` drives the `prepare_run` handshake;
   `io` is descriptive only.
3. **YAML → Resource is not in the library.** `scripts/align_annotation.py` is
   a non-packaged reference probe (needs `pyyaml`); real ingestion belongs to
   the discovery API.
4. `funding` is `list[str]`.
5. `search_resources` returns every status — filter on `registration_status`
   / `version_status` for public views.
6. Open bugs (backend filter mismatch, `create_new_version` field loss,
   unvalidated search filters, `user_can_override` ignored):
   [guide.md → Known Defects](guide.md#known-defects).
