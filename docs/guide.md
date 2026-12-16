# Developer Guide

A hands-on walkthrough of `mism-registry`. The Python snippets run in order
in one session against `InMemoryRegistry` (except the Postgres section); later
snippets reuse variables from earlier ones.

For a compact API reference see [library-usage.md](library-usage.md); for the
field reference and state diagrams see the [README](../README.md).

---

## Table of Contents

- [Installation](#installation)
- [Overview](#overview)
- [Registering Resources](#registering-resources)
- [Approval and Environment Build](#approval-and-environment-build)
- [Running Models](#running-models)
- [Discovering Resources and Runs](#discovering-resources-and-runs)
- [Tracing Lineage](#tracing-lineage)
- [Versioning Resources](#versioning-resources)
- [Error Handling](#error-handling)
- [Using the Postgres Backend](#using-the-postgres-backend)
- [Testing with the Registry](#testing-with-the-registry)
- [Quick Reference](#quick-reference)
- [Known Defects](#known-defects)

---

## Installation

```bash
uv add mism-registry                 # core, stdlib only, Python 3.10+
uv add "mism-registry[postgres]"     # + Postgres backend
```

---

## Overview

The registry tracks:

1. **Resources** — datasets, models, and tools.
2. **Runs** — executions of a model: what went in, what came out.
3. **Lineage** — the graph linking resources through runs.
4. **Workflow state** — each resource's registration review, environment
   build, and (if it ships a container) image review.

Everything is a plain function that takes a `registry` (the storage backend)
as its first argument.

```python
from mism_registry import InMemoryRegistry

registry = InMemoryRegistry()
```

---

## Registering Resources

### Datasets

Minimum: `name` and `location_uri`.

```python
from mism_registry import register_dataset

dataset = register_dataset(
    registry,
    name="SARS-CoV-2 Spike Variants (Omicron)",
    location_uri="s3://mism-data/omicron_spike.fasta",
)
print(dataset.id)                   # auto-generated UUID
print(dataset.version_status)       # ResourceVersionStatus.ACTIVE
print(dataset.registration_status)  # ResourceRegistrationStatus.DRAFT
```

Add context so others can find and trust the data:

```python
from datetime import date
from mism_registry import Author, Publication

dataset = register_dataset(
    registry,
    name="SARS-CoV-2 Spike Variants (Omicron)",
    location_uri="s3://mism-data/omicron_spike.fasta",
    format_tags=["fasta", "viral", "spike-protein"],  # discoverability + IOSpec matching
    authors=[
        Author(name="Alice Smith", orcid="0000-0001-2345-6789", affiliation="NIAID VRC"),
        Author(name="Bob Jones", role="data-curator"),
    ],
    organization="NIAID VRC",
    contact_email="alice@example.org",
    publications=[Publication(title="Omicron Spike Analysis", doi="10.1234/omicron")],
    funding=["NIAID U19 AI123456"],
    organisms=["SARS-CoV-2"],
    model_scales=["molecular"],
    domains=["structural-biology", "immunology"],
    version="1.0",
    digest_sha256="a1b2c3d4e5f6...",
    size_bytes=14_200_000,
    external_ids={"genbank": "MN908947"},
    license="CC-BY-4.0",
    owner="team-alpha@example.org",
    date_published=date(2026, 1, 15),
)
```

Datasets do not need approval to be used as run inputs; they only need
`version_status == ACTIVE`.

### Models

Models take an `execution_type`. An `io_spec` is optional but enables input
checks at run time (`register_model` warns without one). `entry_points`
declare the commands a run may invoke.

```python
from mism_registry import ExecutionType, IOSlot, IOSpec, register_model
from mism_registry.types import Argument, EntryPoint

model = register_model(
    registry,
    name="Viral Escape Predictor",
    location_uri="git+https://github.com/mism/escape-model@v2.0",
    execution_type=ExecutionType.PYTHON,
    execution_ref="escape_model==2.0",
    version="2.0.0",
    io_spec=IOSpec(
        inputs=(IOSlot(name="sequences", tags=("fasta", "viral")),),
        outputs=(IOSlot(name="escape_panel", tags=("csv", "escape-mutations")),),
        parameters_schema={  # JSON Schema, descriptive only
            "type": "object",
            "properties": {"mutation_threshold": {"type": "number"}},
        },
    ),
    entry_points=[
        EntryPoint(
            command="python predict.py <input>",
            purpose="Predict escape mutations",
            arguments=(
                Argument(name="input", position=1, data_type="path"),
                Argument(name="--threshold", data_type="float", default=0.05),
                Argument(name="--mode", enums=("fast", "full"), default="fast"),
            ),
        )
    ],
    organisms=["SARS-CoV-2", "Homo sapiens"],
)
```

**IOSpec matching:** for each required input slot, at least one input
resource's `format_tags` must be a superset of the slot's tags.

```
Slot requires:    ["fasta", "viral"]
Resource has:     ["fasta", "spike-protein", "viral"]
Result:           match
```

**Execution types:** `DOCKER`, `CONDA`, `PIP`, `PYTHON`, `R`, `BINARY`,
`HUGGINGFACE`, `NOTEBOOK`, `SINGULARITY`, `NEXTFLOW`, `SNAKEMAKE`, `JUPYTER`,
`NATIVE`, `OTHER`.

**Non-executable models:** pass `execution_type=None` to register a model that
is described but cannot be run (or whose run recipe is not known yet).
`prepare_run` rejects it.

```python
reference_model = register_model(
    registry,
    name="Published ODE model (description only)",
    location_uri="https://example.org/model.xml",
    execution_type=None,
)
```

**Imported models:** set `source_repository`, `source_identifier`,
`source_url`, `source_revision` on `register_model` to record the upstream
origin. On Postgres only one `APPROVED` resource may exist per
`(source_repository, source_identifier)`; drafts may duplicate.

### Tools

Tools use `register_model` with `resource_type=ResourceType.TOOL`. This one
ships a container recipe, which adds an image-review step before it can run.

```python
from mism_registry import ResourceType
from mism_registry.types import Container

tool = register_model(
    registry,
    name="FASTA Quality Checker",
    location_uri="git+https://github.com/mism/qa-tools@v1",
    execution_type=ExecutionType.DOCKER,
    resource_type=ResourceType.TOOL,
    containers=[Container(kind="docker", file="Dockerfile")],
    io_spec=IOSpec(
        inputs=(IOSlot(name="raw_data", tags=("fasta",)),),
        outputs=(IOSlot(name="report", tags=("json", "quality-report")),),
    ),
)
```

---

## Approval and Environment Build

A model or tool can run only after:

1. its registration is `APPROVED`,
2. its environment is `RUNNABLE`, and
3. if it ships `containers`, its image is `IMAGE_APPROVED`.

### Registration review

```python
from mism_registry import ResourceRegistrationStatus as RS, set_registration_status

set_registration_status(registry, resource_id=model.id, target=RS.ANNOTATING)      # agent job starts
set_registration_status(registry, resource_id=model.id, target=RS.PENDING_REVIEW)  # package ready
model = set_registration_status(
    registry,
    resource_id=model.id,
    target=RS.APPROVED,
    reviewed_by="reviewer@example.org",
)
print(model.env_build_status)  # EnvBuildStatus.READY_FOR_BUILD
```

Other branches: `ANNOTATING → ANNOTATION_FAILED → ANNOTATING` (retry);
`PENDING_REVIEW → REJECTED` (pass `reason=`), then `REJECTED → ANNOTATING` or
`→ PENDING_REVIEW`; `PENDING_REVIEW → ANNOTATING` (regenerate). `APPROVED` is
terminal. Any other move raises `InvalidStateTransitionError`.

### Environment build

Driven by the build agent after approval:

```python
from mism_registry import EnvBuildStatus, set_env_build_status

set_env_build_status(registry, resource_id=model.id, target=EnvBuildStatus.BUILDING)
model = set_env_build_status(registry, resource_id=model.id, target=EnvBuildStatus.RUNNABLE)
```

On failure, `target=EnvBuildStatus.BUILD_FAILED, error="..."` stores the
message in `env_build_error`; retry with `READY_FOR_BUILD`. A `RUNNABLE`
model can go back to `READY_FOR_BUILD` to rebuild.

### Image review (container-shipping models)

```python
from mism_registry import ImageReviewStatus, set_image_review_status, submit_container_image

for target in (RS.ANNOTATING, RS.PENDING_REVIEW, RS.APPROVED):
    set_registration_status(registry, resource_id=tool.id, target=target)
for target in (EnvBuildStatus.BUILDING, EnvBuildStatus.RUNNABLE):
    set_env_build_status(registry, resource_id=tool.id, target=target)

# Requires registration APPROVED; replaces tool.containers with this one.
submit_container_image(
    registry,
    resource_id=tool.id,
    container=Container(
        kind="docker", file="Dockerfile", image_name="qa-tools:1.0", registry="ghcr.io/mism-center"
    ),
)
tool = set_image_review_status(
    registry,
    resource_id=tool.id,
    target=ImageReviewStatus.IMAGE_APPROVED,  # or IMAGE_REJECTED with reason=
    reviewed_by="reviewer@example.org",
)
```

A rejected or approved image returns to `PENDING_IMAGE_CHECK` on resubmission.

---

## Running Models

```
REGISTERED ──> RUNNING ──> COMPLETED
    │              ├─────> FAILED
    └──────────────┴─────> CANCELLED
```

### 1. Prepare a run

`prepare_run` creates a `REGISTERED` run after checking the model is an
active, approved, runnable `MODEL`/`TOOL` (image approved if it ships a
container), that inputs exist and are active, and that input tags satisfy the
IOSpec.

Select an entry point by **index** and pass argument **values** keyed by the
declared argument names. Unknown names, values outside `enums`, and missing
positional values raise `ValidationError`.

```python
from mism_registry import RunEnvironment, prepare_run

run = prepare_run(
    registry,
    model_id=model.id,
    input_resource_ids=[dataset.id],
    entrypoint_index=0,
    arguments={"input": "omicron_spike.fasta", "--threshold": 0.03},
    parameters={"seed": 42},
    environment=RunEnvironment(
        platform="helx",
        container_uri="ghcr.io/mism/escape-model:v2.0",
        hardware_description="4x A100 GPU",
    ),
    triggered_by="researcher@example.org",
    notes="Q1 2026 variant surveillance",
)

print(run.status)         # RunStatus.REGISTERED
print(run.model_version)  # "2.0.0" (denormalized from the model)
print(run.parameters)     # {'seed': 42, 'input': 'omicron_spike.fasta', '--threshold': 0.03}
print(run.entrypoint.to_cli(run.parameters))
# python predict.py omicron_spike.fasta --threshold 0.03 --mode fast
```

`run.container` is set to the model's first `Container`, if any.

### 2. Start a run

```python
from mism_registry import start_run

run = start_run(registry, run_id=run.id)
print(run.started_at)
```

### 3. Complete a run

Register outputs and mark the run complete in one call. Each output becomes a
first-class resource with its own UUID.

```python
from mism_registry import Resource, complete_run

output = Resource(
    name="Omicron Escape Panel (predicted)",
    resource_type=ResourceType.DATASET,
    location_uri=f"s3://mism-results/{run.id}/escape_panel.csv",
    format_tags=["csv", "escape-mutations", "sars-cov-2"],
)
run = complete_run(registry, run_id=run.id, output_resources=[output])
print(run.output_resource_ids)  # [<UUID of the registered output>]
```

Multiple outputs:

```python
run2 = start_run(
    registry,
    run_id=prepare_run(registry, model_id=model.id, input_resource_ids=[dataset.id]).id,
)
run2 = complete_run(
    registry,
    run_id=run2.id,
    output_resources=[
        Resource(name="Run Summary", resource_type=ResourceType.DATASET,
                 location_uri=f"s3://mism-results/{run2.id}/summary.json"),
        Resource(name="Per-Residue Scores", resource_type=ResourceType.DATASET,
                 location_uri=f"s3://mism-results/{run2.id}/per_residue.csv"),
    ],
)
print(len(run2.output_resource_ids))  # 2
```

### Failing a run

```python
from mism_registry import fail_run

run3 = start_run(
    registry,
    run_id=prepare_run(registry, model_id=model.id, input_resource_ids=[dataset.id]).id,
)
run3 = fail_run(
    registry,
    run_id=run3.id,
    error_message="OOM killed on node gpu-03",
    log_uri="s3://mism-logs/runs/abc123/stderr.log",
)
```

### Cancelling a run

Allowed from `REGISTERED` or `RUNNING`:

```python
from mism_registry import cancel_run

run4 = prepare_run(registry, model_id=model.id, input_resource_ids=[dataset.id])
run4 = cancel_run(registry, run_id=run4.id)
```

`COMPLETED`, `FAILED`, and `CANCELLED` are terminal.

---

## Discovering Resources and Runs

### Resources

Filters combine with **AND**.

```python
from mism_registry import find_resources

all_resources = find_resources(registry)
datasets = find_resources(registry, resource_type=ResourceType.DATASET)
fasta = find_resources(registry, tags=["fasta", "viral"])  # must have ALL tags
sars = find_resources(registry, organisms=["SARS-CoV-2"])
molecular = find_resources(registry, scales=["molecular"])
spike = find_resources(registry, name_contains="spike")    # case-insensitive substring
team = find_resources(registry, owner="team-alpha@example.org")
```

`organisms` and `scales` differ by backend: Postgres matches resources with
**any** listed value (case-sensitive); `InMemoryRegistry` requires **all**
(case-insensitive). See [Known Defects](#known-defects) #1.

The backend method takes more filters:

```python
from mism_registry import ResourceVersionStatus

recent_immunology = registry.find_resources(
    domains=["immunology"],
    version_status=ResourceVersionStatus.ACTIVE,
    date_published_after=date(2026, 1, 1),
)
imported = registry.find_resources(
    source_repository="biomodels",
    source_identifiers=["BIOMD0000000732"],
)
```

On Postgres, `registry.search_resources(SearchQuery(...))` adds full-text
search, structured filters, and aggregations — see the README.

### Runs

```python
from mism_registry import RunStatus, find_runs, get_model_run_details

model_runs = find_runs(registry, model_id=model.id)
using_dataset = find_runs(registry, input_resource_id=dataset.id)
failed = find_runs(registry, model_id=model.id, status=RunStatus.FAILED)
mine = find_runs(registry, triggered_by="researcher@example.org")

# Model + runs (newest first) with input/output Resources hydrated.
summary = get_model_run_details(registry, model_id=model.id, triggered_by="researcher@example.org")
for detail in summary.runs:
    print(detail.run.status, [r.name for r in detail.output_resources])
```

---

## Tracing Lineage

```python
from mism_registry import get_dependents, get_lineage

output_resource_id = run.output_resource_ids[0]

for r in get_lineage(registry, output_resource_id):  # runs that PRODUCED it
    print(f"Produced by model {r.model_id}, run {r.id}, inputs {r.input_resource_ids}")

for r in get_dependents(registry, dataset.id):  # runs that CONSUMED it
    print(f"Consumed by model {r.model_id}, run {r.id}")
```

Walk a multi-step pipeline (`D1 -> M1 -> D2 -> M2 -> D3`) backward:

```python
def trace_full_lineage(registry, resource_id, depth=0):
    """Recursively print what produced a resource."""
    for r in get_lineage(registry, resource_id):
        producer = registry.get_resource(r.model_id)
        print(f"{'  ' * depth}Produced by: {producer.name} (run {r.id[:8]}...)")
        for input_id in r.input_resource_ids:
            print(f"{'  ' * (depth + 1)}Input: {registry.get_resource(input_id).name}")
            trace_full_lineage(registry, input_id, depth + 2)


trace_full_lineage(registry, output_resource_id)
```

---

## Versioning Resources

Resources are immutable: changed data means a new Resource with a new UUID.
The original must be `ACTIVE` and becomes `SUPERSEDED`.

```python
from mism_registry import create_new_version

v2 = create_new_version(
    registry,
    original_id=dataset.id,
    location_uri="s3://mism-data/omicron_spike_v2.fasta",
    version="2.0",
    digest_sha256="f6e5d4c3b2a1...",
    size_bytes=15_800_000,
)
v3 = create_new_version(
    registry,
    original_id=v2.id,
    location_uri="s3://mism-data/omicron_spike_v3.fasta",
    version="3.0",
    description="Added XBB.1.5 sublineage sequences",
    format_tags=["fasta", "viral", "spike-protein", "xbb"],
)
```

**Carried forward:** name, type, description, version, format tags,
execution type/ref, `io_spec`, external IDs, license, owner, metadata,
authors, organization, contact email, publications, funding, organisms,
scales, domains, `date_published`. The function's arguments override
`version`, `description`, `format_tags`, `io_spec`, `metadata`, `owner`.

**Not carried forward:** `entry_points`, `containers`, contacts, related
resources, source provenance, characterization/biology fields, and all
workflow statuses. A new **model** version starts `DRAFT` / `NOT_READY` and
must be approved and built again before it can run; re-add entry points and
containers with `registry.update_resource` if needed. See
[Known Defects](#known-defects) #2.

```python
from mism_registry import get_latest_version, get_version_history

print(get_latest_version(registry, dataset.id).version)  # "3.0"
for r in get_version_history(registry, v2.id):           # works from any member
    print(r.version, r.version_status.value)
# 1.0 superseded
# 2.0 superseded
# 3.0 active
```

| Change | Use |
|---|---|
| Fix a description typo, contact email, or tags | `registry.update_resource(resource)` |
| New data, retrained model, code fix | `create_new_version(...)` |
| Remove a resource entirely | `registry.delete_resource(resource_id)` |

`update_resource` writes whatever you pass, including status fields, without
running the workflow checks; use the `set_*_status` functions for workflow
changes.

---

## Error Handling

All exceptions inherit from `MismRegistryError`.

```python
from mism_registry import (
    InvalidStateTransitionError,
    IOSpecMismatchError,
    MismRegistryError,
    ResourceNotFoundError,
    ValidationError,
)

try:
    registry.get_resource("nonexistent-id")
except ResourceNotFoundError as e:
    print(f"No resource with ID: {e.resource_id}")

csv_data = register_dataset(registry, name="CSV", location_uri="s3://x.csv", format_tags=["csv"])
try:
    prepare_run(registry, model_id=model.id, input_resource_ids=[csv_data.id])
except IOSpecMismatchError as e:
    print(f"Input tags don't match: {e}")

try:
    prepare_run(registry, model_id=reference_model.id, input_resource_ids=[])
except ValidationError as e:
    print(f"Not runnable: {e}")  # no execution_type

try:
    cancel_run(registry, run_id=run.id)  # already completed
except InvalidStateTransitionError as e:
    print(e)

try:
    set_registration_status(registry, resource_id=reference_model.id, target=RS.APPROVED)
except MismRegistryError as e:  # catch-all
    print(e)  # Cannot transition registration from draft to approved
```

| Exception | When |
|---|---|
| `ValidationError` | Empty `name`/`location_uri`; wrong resource type; model not active / approved / runnable / image-approved; null `execution_type`; bad entry-point index or arguments; inactive input |
| `ResourceNotFoundError` | Unknown resource ID |
| `RunNotFoundError` | Unknown run ID |
| `DuplicateResourceError` | Registering an existing ID |
| `IOSpecMismatchError` | Inputs don't satisfy a required IOSpec slot |
| `InvalidStateTransitionError` | Illegal run, registration, env-build, or image-review transition |

---

## Using the Postgres Backend

### Setup

```bash
docker run -d --name mism-pg \
  -e POSTGRES_DB=mism -e POSTGRES_USER=mism -e POSTGRES_PASSWORD=mism \
  -p 5432:5432 postgres:16

MISM_DAL_DATABASE_URL="postgresql+psycopg://mism:mism@localhost/mism" \
  uv run alembic upgrade head
```

### Scripts and notebooks

```python
from mism_registry.backends import create_registry

registry, session = create_registry("postgresql+psycopg://mism:mism@localhost/mism")
dataset = register_dataset(registry, name="My Dataset", location_uri="s3://bucket/data.csv")
session.commit()
session.close()
```

### Web apps (per-request session)

```python
from mism_registry.backends import PostgresRegistry, create_session_factory

SessionFactory = create_session_factory("postgresql+psycopg://mism:mism@localhost/mism")

def get_registry():  # e.g. a FastAPI dependency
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

`PostgresRegistry` calls `flush()` but never `commit()`.

---

## Testing with the Registry

`InMemoryRegistry` needs no database. Models must be approved and runnable
before `prepare_run`, so tests usually need a helper:

```python
import pytest

from mism_registry import (
    EnvBuildStatus,
    ExecutionType,
    InMemoryRegistry,
    IOSlot,
    IOSpec,
    Resource,
    ResourceRegistrationStatus,
    ResourceType,
    RunStatus,
    complete_run,
    prepare_run,
    register_dataset,
    register_model,
    set_env_build_status,
    set_registration_status,
    start_run,
)


def make_runnable(registry, resource_id):
    """Push a freshly registered model through approval and env build."""
    for target in (
        ResourceRegistrationStatus.ANNOTATING,
        ResourceRegistrationStatus.PENDING_REVIEW,
        ResourceRegistrationStatus.APPROVED,
    ):
        set_registration_status(registry, resource_id=resource_id, target=target)
    for target in (EnvBuildStatus.BUILDING, EnvBuildStatus.RUNNABLE):
        set_env_build_status(registry, resource_id=resource_id, target=target)


@pytest.fixture()
def registry():
    return InMemoryRegistry()


@pytest.fixture()
def sample_dataset(registry):
    return register_dataset(
        registry, name="Test Data", location_uri="s3://test/data.csv", format_tags=["csv"]
    )


@pytest.fixture()
def sample_model(registry):
    model = register_model(
        registry,
        name="Test Model",
        location_uri="git+https://example.org/model",
        execution_type=ExecutionType.PYTHON,
        io_spec=IOSpec(inputs=(IOSlot(name="input_data", tags=("csv",)),)),
    )
    make_runnable(registry, model.id)
    return model


def test_run_lifecycle(registry, sample_dataset, sample_model):
    run = prepare_run(registry, model_id=sample_model.id, input_resource_ids=[sample_dataset.id])
    run = start_run(registry, run_id=run.id)
    output = Resource(
        name="Predictions",
        resource_type=ResourceType.DATASET,
        location_uri="s3://test/predictions.json",
    )
    run = complete_run(registry, run_id=run.id, output_resources=[output])

    assert run.status == RunStatus.COMPLETED
    assert len(run.output_resource_ids) == 1
```

To test a model with `containers`, also call `submit_container_image` and
`set_image_review_status(..., target=ImageReviewStatus.IMAGE_APPROVED)`.

---

## Quick Reference

### Operations

| Function | Description |
|---|---|
| `register_dataset(registry, *, name, location_uri, ...)` | Register a dataset (`DRAFT`) |
| `register_model(registry, *, name, location_uri, execution_type, ...)` | Register a model or tool (`DRAFT`) |
| `create_new_version(registry, *, original_id, location_uri, ...)` | New version; supersedes original |
| `set_registration_status(registry, *, resource_id, target, reviewed_by, reason)` | Advance registration review |
| `set_env_build_status(registry, *, resource_id, target, error)` | Advance environment build |
| `submit_container_image(registry, *, resource_id, container)` | Submit image for review (needs `APPROVED`) |
| `set_image_review_status(registry, *, resource_id, target, reviewed_by, reason)` | Approve/reject image |
| `prepare_run(registry, *, model_id, input_resource_ids, entrypoint_index, arguments, ...)` | Check gates, create run |
| `start_run(registry, *, run_id)` | `REGISTERED` → `RUNNING` |
| `complete_run(registry, *, run_id, output_resources)` | Register outputs, → `COMPLETED` |
| `fail_run(registry, *, run_id, error_message, log_uri)` | → `FAILED` |
| `cancel_run(registry, *, run_id)` | → `CANCELLED` |
| `find_resources(registry, *, resource_type, tags, owner, name_contains, organisms, scales)` | Filter resources |
| `find_runs(registry, *, model_id, input_resource_id, status, triggered_by)` | Filter runs |
| `get_model_run_details(registry, *, model_id, status, triggered_by)` | Model + hydrated runs |
| `get_lineage(registry, resource_id)` | Runs that produced a resource |
| `get_dependents(registry, resource_id)` | Runs that consumed a resource |
| `get_latest_version(registry, resource_id)` | Current version |
| `get_version_history(registry, resource_id)` | Full chain, oldest first |
| `registry.update_resource(resource)` / `registry.delete_resource(id)` | In-place edit / hard delete |

### Enums

| Enum | Values |
|---|---|
| `ResourceType` | `DATASET`, `MODEL`, `TOOL` |
| `ExecutionType` | `DOCKER`, `CONDA`, `PIP`, `PYTHON`, `R`, `BINARY`, `HUGGINGFACE`, `NOTEBOOK`, `SINGULARITY`, `NEXTFLOW`, `SNAKEMAKE`, `JUPYTER`, `NATIVE`, `OTHER` |
| `ResourceVersionStatus` | `ACTIVE`, `SUPERSEDED`, `ARCHIVED` |
| `ResourceRegistrationStatus` | `DRAFT`, `ANNOTATING`, `ANNOTATION_FAILED`, `PENDING_REVIEW`, `REJECTED`, `APPROVED` |
| `EnvBuildStatus` | `NOT_READY`, `READY_FOR_BUILD`, `BUILDING`, `BUILD_FAILED`, `RUNNABLE` |
| `ImageReviewStatus` | `NOT_APPLICABLE`, `PENDING_IMAGE_CHECK`, `IMAGE_APPROVED`, `IMAGE_REJECTED` |
| `RunStatus` | `REGISTERED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED` |

---

## Known Defects

Confirmed bugs in the current code, scheduled to be fixed. Remove an entry
when its fix ships.

| # | Defect | Impact | Workaround |
|---|---|---|---|
| 1 | Backends disagree on `organisms` / `scales` / `domains` filters in `find_resources`. Postgres (`PostgresRegistry.find_resources`) matches **any** value, case-sensitive; `InMemoryRegistry.find_resources` requires **all**, case-insensitive. | Tests on the in-memory backend can pass while production returns different results. | Pass one value per filter, in the exact stored case. |
| 2 | `create_new_version` (`operations.py`) does not carry forward `entry_points`, `containers`, `contacts`, `related_resources`, source provenance, or characterization/biology fields, and the new version starts `DRAFT` / `NOT_READY`. | A new model version loses its run setup and cannot run until it is re-approved, rebuilt, and its entry points/containers restored. | Copy the missing fields onto the new version with `registry.update_resource`, then run it through approval and env build. |
| 3 | `PostgresRegistry.search_resources` (`_build_filter_conditions`) silently skips filters whose field is not in `FILTERABLE_FIELDS` or whose op is unknown, and does not enforce each field's allowed ops. | A typo or unsupported filter widens results instead of raising an error. | Validate every `FieldFilter` against `FILTERABLE_FIELDS` before calling search. |
| 4 | `Argument.user_can_override` is stored but `validate_run_arguments` (`validation.py`) ignores it. | Callers can override arguments marked `user_can_override=False`. | Check the flag in the service layer before calling `prepare_run`. |
