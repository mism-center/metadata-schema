"""PostgresRegistry — SQLAlchemy/psycopg3 implementation of the Registry protocol.

Requires: pip install mism-registry[postgres]

Usage::

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from mism_registry.backends.postgres import Base, PostgresRegistry

    engine = create_engine("postgresql+psycopg://user:pass@localhost/mism")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        registry = PostgresRegistry(session)
        # use with any mism_registry operation function
        session.commit()
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    ColumnElement,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    create_engine,
    false,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    sessionmaker,
)

from mism_registry.enums import (
    EnvBuildStatus,
    ExecutionType,
    ImageReviewStatus,
    ResourceRegistrationStatus,
    ResourceType,
    ResourceVersionStatus,
    RunStatus,
)
from mism_registry.errors import (
    DuplicateResourceError,
    ResourceNotFoundError,
    RunNotFoundError,
)
from mism_registry.listing import ResourcePage, Visibility
from mism_registry.resource import Resource
from mism_registry.run import Run
from mism_registry.run_detail import ModelRunDetail, ModelRunSummary
from mism_registry.types import (
    Argument,
    Author,
    Compute,
    Contact,
    Container,
    DataInput,
    Dependency,
    EntryPoint,
    ExperimentProtocol,
    InitialCondition,
    IODetail,
    IOSlot,
    IOSpec,
    Output,
    Parameter,
    Publication,
    RelatedResource,
    RunEnvironment,
    Term,
    TestSpec,
)

# ── SQLAlchemy Base ──────────────────────────────────────────────────


def _enum_values(e: Any) -> list[str]:
    return [x.value for x in e]


class Base(DeclarativeBase):
    """Shared declarative base for all MISM registry models."""


# ── Table Models ─────────────────────────────────────────────────────


class ResourceModel(Base):
    """SQLAlchemy model for the ``resources`` table."""

    __tablename__ = "resources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(500))
    resource_type: Mapped[ResourceType] = mapped_column(
        Enum(ResourceType, values_callable=_enum_values, name="resourcetype", create_type=False),
    )
    location_uri: Mapped[str] = mapped_column(Text)
    short_description: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[str] = mapped_column(String(100), default="")
    version_status: Mapped[ResourceVersionStatus] = mapped_column(
        Enum(
            ResourceVersionStatus,
            values_callable=_enum_values,
            name="resourcestatus",
            create_type=False,
        ),
        default=ResourceVersionStatus.ACTIVE,
    )
    registration_status: Mapped[ResourceRegistrationStatus] = mapped_column(
        Enum(
            ResourceRegistrationStatus,
            values_callable=_enum_values,
            name="resourceregistrationstatus",
            create_type=False,
        ),
        default=ResourceRegistrationStatus.APPROVED,
    )
    new_version_of: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("resources.id"),
        nullable=True,
    )
    superseded_by: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("resources.id"),
        nullable=True,
    )
    metadata_reviewed_by: Mapped[str] = mapped_column(String(255), default="")
    metadata_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    metadata_rejection_reason: Mapped[str] = mapped_column(Text, default="")

    # Authorship & attribution
    authors: Mapped[Any] = mapped_column(JSONB, default=list)
    contacts: Mapped[Any] = mapped_column(JSONB, default=list)
    organization: Mapped[str] = mapped_column(String(500), default="")
    contact_email: Mapped[str] = mapped_column(String(255), default="")
    publications: Mapped[Any] = mapped_column(JSONB, default=list)
    related_resources: Mapped[Any] = mapped_column(JSONB, default=list)
    funding: Mapped[Any] = mapped_column(JSONB, default=list)

    # Scientific context
    model_scales: Mapped[list] = mapped_column(ARRAY(String), default=list)
    organisms: Mapped[Any] = mapped_column(JSONB, default=list)
    domains: Mapped[Any] = mapped_column(JSONB, default=list)
    date_published: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Model characterization (schema.md Section A)
    model_class: Mapped[Any] = mapped_column(JSONB, default=list)
    formalism: Mapped[Any] = mapped_column(JSONB, default=list)
    determinism: Mapped[str] = mapped_column(String(50), default="unknown")
    time_dynamics: Mapped[str] = mapped_column(String(50), default="unknown")
    spatial: Mapped[str] = mapped_column(String(50), default="unknown")
    multiscale: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # Biology (schema.md model.biology)
    infectious_agents: Mapped[Any] = mapped_column(JSONB, default=list)
    health_conditions: Mapped[Any] = mapped_column(JSONB, default=list)
    biological_processes: Mapped[Any] = mapped_column(JSONB, default=list)
    molecular_entities: Mapped[Any] = mapped_column(JSONB, default=list)
    proteins_genes: Mapped[Any] = mapped_column(JSONB, default=list)

    # Location & integrity
    format_tags: Mapped[list] = mapped_column(ARRAY(String), default=list)
    digest_sha256: Mapped[str] = mapped_column(String(64), default="")
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    external_ids: Mapped[Any] = mapped_column(JSONB, default=dict)
    license: Mapped[str] = mapped_column(String(100), default="")

    # Source provenance (upstream-imported resources)
    source_repository: Mapped[str] = mapped_column(String(100), default="")
    source_identifier: Mapped[str] = mapped_column(String(255), default="")
    source_url: Mapped[str] = mapped_column(Text, default="")
    source_revision: Mapped[str] = mapped_column(String(100), default="")
    source_alternative_identifiers: Mapped[list] = mapped_column(ARRAY(Text), default=list)

    # Execution (model/tool only)
    execution_type: Mapped[ExecutionType | None] = mapped_column(
        Enum(ExecutionType, values_callable=_enum_values, name="executiontype", create_type=False),
        nullable=True,
    )
    execution_ref: Mapped[str] = mapped_column(Text, default="")
    io_spec: Mapped[Any] = mapped_column(JSONB, nullable=True)

    # Execution characterization (schema.md Section B)
    execution_status: Mapped[str] = mapped_column(String(50), default="")
    language_name: Mapped[str] = mapped_column(String(100), default="")
    language_version: Mapped[str] = mapped_column(String(100), default="")
    execution_notes: Mapped[str] = mapped_column(Text, default="")
    dependencies: Mapped[Any] = mapped_column(JSONB, default=list)
    containers: Mapped[Any] = mapped_column(JSONB, default=list)
    compute: Mapped[Any] = mapped_column(JSONB, nullable=True)
    entry_points: Mapped[Any] = mapped_column(JSONB, default=list)
    tests: Mapped[Any] = mapped_column(JSONB, nullable=True)

    # Dockerfile/image review workflow (MISM-291)
    image_review_status: Mapped[ImageReviewStatus] = mapped_column(
        Enum(
            ImageReviewStatus,
            values_callable=_enum_values,
            name="imagereviewstatus",
            create_type=False,
        ),
        default=ImageReviewStatus.NOT_APPLICABLE,
    )
    image_reviewed_by: Mapped[str] = mapped_column(String(255), default="")
    image_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    image_rejection_reason: Mapped[str] = mapped_column(Text, default="")

    # Agent environment-build workflow
    env_build_status: Mapped[EnvBuildStatus] = mapped_column(
        Enum(
            EnvBuildStatus,
            values_callable=_enum_values,
            name="envbuildstatus",
            create_type=False,
        ),
        default=EnvBuildStatus.NOT_READY,
    )
    env_build_error: Mapped[str] = mapped_column(Text, default="")

    # Rich I/O characterization (schema.md Section C)
    io: Mapped[Any] = mapped_column(JSONB, nullable=True)

    # System
    owner: Mapped[str] = mapped_column(String(255), default="")
    metadata_: Mapped[Any] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        Index("ix_resources_resource_type", "resource_type"),
        Index("ix_resources_version_status", "version_status"),
        Index("ix_resources_registration_status", "registration_status"),
        Index("ix_resources_owner", "owner"),
        Index("ix_resources_image_review_status", "image_review_status"),
        Index("ix_resources_env_build_status", "env_build_status"),
        Index("ix_resources_format_tags", "format_tags", postgresql_using="gin"),
        Index(
            "ix_resources_organisms",
            "organisms",
            postgresql_using="gin",
            postgresql_ops={"organisms": "jsonb_path_ops"},
        ),
        Index("ix_resources_model_scales", "model_scales", postgresql_using="gin"),
        Index(
            "ix_resources_domains",
            "domains",
            postgresql_using="gin",
            postgresql_ops={"domains": "jsonb_path_ops"},
        ),
        Index(
            "ix_resources_source_alternative_identifiers",
            "source_alternative_identifiers",
            postgresql_using="gin",
        ),
        # One catalogued copy per upstream model. Unapproved rows are excluded:
        # they are per-user working state, so one user's abandoned draft must not
        # bar everyone else from importing that model. A collision between two
        # in-flight imports therefore surfaces when the second one is approved.
        # source_revision is deliberately absent: re-importing a model at a newer
        # revision must reconcile with the existing row rather than land beside
        # it as an unlinked duplicate.
        # The <> '' predicate confines the constraint to imported rows; uploads
        # leave these columns empty and would otherwise all collide on ('', '').
        Index(
            "uq_resources_source",
            "source_repository",
            "source_identifier",
            unique=True,
            postgresql_where=text(
                "source_repository <> '' AND source_identifier <> '' "
                "AND registration_status = 'approved'"
            ),
        ),
    )


class RunModel(Base):
    """SQLAlchemy model for the ``runs`` table."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(36), ForeignKey("resources.id"))
    model_version: Mapped[str] = mapped_column(String(100), default="")
    input_resource_ids: Mapped[list] = mapped_column(ARRAY(String), default=list)
    output_resource_ids: Mapped[list] = mapped_column(ARRAY(String), default=list)
    parameters: Mapped[Any] = mapped_column(JSONB, default=dict)
    environment: Mapped[Any] = mapped_column(JSONB, nullable=True)
    entrypoint: Mapped[Any] = mapped_column(JSONB, nullable=True)
    container: Mapped[Any] = mapped_column(JSONB, nullable=True)
    status: Mapped[RunStatus] = mapped_column(
        Enum(RunStatus, values_callable=_enum_values, name="runstatus", create_type=False),
        default=RunStatus.REGISTERED,
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    error_message: Mapped[str] = mapped_column(Text, default="")
    log_uri: Mapped[str] = mapped_column(Text, default="")
    triggered_by: Mapped[str] = mapped_column(String(255), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    __table_args__ = (
        Index("ix_runs_model_id", "model_id"),
        Index("ix_runs_status", "status"),
        Index("ix_runs_triggered_by", "triggered_by"),
        Index("ix_runs_input_resource_ids", "input_resource_ids", postgresql_using="gin"),
        Index("ix_runs_output_resource_ids", "output_resource_ids", postgresql_using="gin"),
    )


# ── Serialization Helpers ────────────────────────────────────────────


def _serialize_io_spec(spec: IOSpec | None) -> dict[str, Any] | None:
    if spec is None:
        return None
    return dataclasses.asdict(spec)


def _deserialize_io_spec(data: Any) -> IOSpec | None:
    if data is None:
        return None
    inputs = tuple(IOSlot(**s) for s in data.get("inputs", []))
    outputs = tuple(IOSlot(**s) for s in data.get("outputs", []))
    return IOSpec(
        inputs=inputs,
        outputs=outputs,
        parameters_schema=data.get("parameters_schema"),
    )


def _serialize_authors(authors: list[Author]) -> list[dict[str, Any]]:
    return [dataclasses.asdict(a) for a in authors]


def _deserialize_authors(data: Any) -> list[Author]:
    if not data:
        return []
    return [Author(**a) for a in data]


def _serialize_publications(pubs: list[Publication]) -> list[dict[str, Any]]:
    return [dataclasses.asdict(p) for p in pubs]


def _deserialize_publications(data: Any) -> list[Publication]:
    if not data:
        return []
    return [Publication(**p) for p in data]


def _serialize_environment(env: RunEnvironment | None) -> dict[str, Any] | None:
    if env is None:
        return None
    return dataclasses.asdict(env)


def _deserialize_environment(data: Any) -> RunEnvironment | None:
    if not data:
        return None
    return RunEnvironment(**data)


# -- Schema.md Section A/B/C typed fields (dataclasses.asdict handles nesting) --


def _ser_list(items: Any) -> list[dict[str, Any]]:
    return [dataclasses.asdict(i) for i in items]


def _ser_opt(obj: Any) -> dict[str, Any] | None:
    return dataclasses.asdict(obj) if obj is not None else None


def _deser_terms(data: Any) -> list[Term]:
    return [Term(**t) for t in data] if data else []


def _deser_contacts(data: Any) -> list[Contact]:
    return [Contact(**c) for c in data] if data else []


def _deser_related(data: Any) -> list[RelatedResource]:
    return [RelatedResource(**r) for r in data] if data else []


def _deser_dependencies(data: Any) -> list[Dependency]:
    return [Dependency(**d) for d in data] if data else []


def _deser_containers(data: Any) -> list[Container]:
    return [Container(**c) for c in data] if data else []


def _deser_argument(a: dict[str, Any]) -> Argument:
    # JSON stores enums as a list; the frozen dataclass wants a tuple.
    enums = a.get("enums")
    return Argument(**{**a, "enums": tuple(enums) if enums is not None else None})


def _deser_entry_points(data: Any) -> list[EntryPoint]:
    if not data:
        return []
    return [
        EntryPoint(
            command=e["command"],
            purpose=e.get("purpose", ""),
            arguments=tuple(_deser_argument(a) for a in e.get("arguments", [])),
        )
        for e in data
    ]


def _deser_compute(data: Any) -> Compute | None:
    return Compute(**data) if data else None


def _deser_tests(data: Any) -> TestSpec | None:
    return TestSpec(**data) if data else None


def _deser_io(data: Any) -> IODetail | None:
    if not data:
        return None
    ep = data.get("experiment_protocol")
    if ep is not None:
        ep = {**ep, "observables": tuple(ep.get("observables", []))}
        ep = ExperimentProtocol(**ep)
    return IODetail(
        parameters=tuple(Parameter(**p) for p in data.get("parameters", [])),
        initial_conditions=tuple(
            InitialCondition(**i) for i in data.get("initial_conditions", [])
        ),
        data_inputs=tuple(DataInput(**d) for d in data.get("data_inputs", [])),
        outputs=tuple(Output(**o) for o in data.get("outputs", [])),
        experiment_protocol=ep,
    )


# ── Domain ↔ Database Mapping ────────────────────────────────────────


def resource_to_db(resource: Resource) -> ResourceModel:
    """Convert a domain Resource to a SQLAlchemy ResourceModel."""
    return ResourceModel(
        id=resource.id,
        name=resource.name,
        resource_type=resource.resource_type,
        location_uri=resource.location_uri,
        short_description=resource.short_description,
        description=resource.description,
        version=resource.version,
        version_status=resource.version_status,
        registration_status=resource.registration_status,
        metadata_reviewed_by=resource.metadata_reviewed_by,
        metadata_reviewed_at=resource.metadata_reviewed_at,
        metadata_rejection_reason=resource.metadata_rejection_reason,
        new_version_of=resource.new_version_of or None,
        superseded_by=resource.superseded_by or None,
        authors=_serialize_authors(resource.authors),
        contacts=_ser_list(resource.contacts),
        organization=resource.organization,
        contact_email=resource.contact_email,
        publications=_serialize_publications(resource.publications),
        related_resources=_ser_list(resource.related_resources),
        funding=resource.funding,
        model_scales=resource.model_scales,
        organisms=_ser_list(resource.organisms),
        domains=_ser_list(resource.domains),
        date_published=resource.date_published,
        model_class=_ser_list(resource.model_class),
        formalism=_ser_list(resource.formalism),
        determinism=resource.determinism,
        time_dynamics=resource.time_dynamics,
        spatial=resource.spatial,
        multiscale=resource.multiscale,
        infectious_agents=_ser_list(resource.infectious_agents),
        health_conditions=_ser_list(resource.health_conditions),
        biological_processes=_ser_list(resource.biological_processes),
        molecular_entities=_ser_list(resource.molecular_entities),
        proteins_genes=_ser_list(resource.proteins_genes),
        format_tags=resource.format_tags,
        digest_sha256=resource.digest_sha256,
        size_bytes=resource.size_bytes,
        external_ids=resource.external_ids,
        license=resource.license,
        source_repository=resource.source_repository,
        source_identifier=resource.source_identifier,
        source_url=resource.source_url,
        source_revision=resource.source_revision,
        source_alternative_identifiers=resource.source_alternative_identifiers,
        execution_type=resource.execution_type,
        execution_ref=resource.execution_ref,
        io_spec=_serialize_io_spec(resource.io_spec),
        execution_status=resource.execution_status,
        language_name=resource.language_name,
        language_version=resource.language_version,
        execution_notes=resource.execution_notes,
        dependencies=_ser_list(resource.dependencies),
        containers=_ser_list(resource.containers),
        compute=_ser_opt(resource.compute),
        entry_points=_ser_list(resource.entry_points),
        tests=_ser_opt(resource.tests),
        io=_ser_opt(resource.io),
        image_review_status=resource.image_review_status,
        image_reviewed_by=resource.image_reviewed_by,
        image_reviewed_at=resource.image_reviewed_at,
        image_rejection_reason=resource.image_rejection_reason,
        env_build_status=resource.env_build_status,
        env_build_error=resource.env_build_error,
        owner=resource.owner,
        metadata_=resource.metadata,
        created_at=resource.created_at,
        updated_at=resource.updated_at,
    )


def resource_from_db(model: ResourceModel) -> Resource:
    """Convert a SQLAlchemy ResourceModel to a domain Resource."""
    return Resource(
        id=model.id,
        name=model.name,
        resource_type=model.resource_type,
        location_uri=model.location_uri,
        short_description=model.short_description,
        description=model.description,
        version=model.version,
        version_status=model.version_status,
        registration_status=model.registration_status,
        metadata_reviewed_by=model.metadata_reviewed_by,
        metadata_reviewed_at=model.metadata_reviewed_at,
        metadata_rejection_reason=model.metadata_rejection_reason,
        new_version_of=model.new_version_of or "",
        superseded_by=model.superseded_by or "",
        authors=_deserialize_authors(model.authors),
        contacts=_deser_contacts(model.contacts),
        organization=model.organization,
        contact_email=model.contact_email,
        publications=_deserialize_publications(model.publications),
        related_resources=_deser_related(model.related_resources),
        funding=model.funding or [],
        model_scales=model.model_scales or [],
        organisms=_deser_terms(model.organisms),
        domains=_deser_terms(model.domains),
        date_published=model.date_published,
        model_class=_deser_terms(model.model_class),
        formalism=_deser_terms(model.formalism),
        determinism=model.determinism,
        time_dynamics=model.time_dynamics,
        spatial=model.spatial,
        multiscale=model.multiscale,
        infectious_agents=_deser_terms(model.infectious_agents),
        health_conditions=_deser_terms(model.health_conditions),
        biological_processes=_deser_terms(model.biological_processes),
        molecular_entities=_deser_terms(model.molecular_entities),
        proteins_genes=_deser_terms(model.proteins_genes),
        format_tags=model.format_tags or [],
        digest_sha256=model.digest_sha256,
        size_bytes=model.size_bytes,
        external_ids=model.external_ids or {},
        license=model.license,
        source_repository=model.source_repository,
        source_identifier=model.source_identifier,
        source_url=model.source_url,
        source_revision=model.source_revision,
        source_alternative_identifiers=model.source_alternative_identifiers or [],
        execution_type=model.execution_type,
        execution_ref=model.execution_ref,
        io_spec=_deserialize_io_spec(model.io_spec),
        execution_status=model.execution_status,
        language_name=model.language_name,
        language_version=model.language_version,
        execution_notes=model.execution_notes,
        dependencies=_deser_dependencies(model.dependencies),
        containers=_deser_containers(model.containers),
        compute=_deser_compute(model.compute),
        entry_points=_deser_entry_points(model.entry_points),
        tests=_deser_tests(model.tests),
        io=_deser_io(model.io),
        image_review_status=model.image_review_status,
        image_reviewed_by=model.image_reviewed_by,
        image_reviewed_at=model.image_reviewed_at,
        image_rejection_reason=model.image_rejection_reason,
        env_build_status=model.env_build_status,
        env_build_error=model.env_build_error,
        owner=model.owner,
        metadata=model.metadata_ or {},
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def run_to_db(run: Run) -> RunModel:
    """Convert a domain Run to a SQLAlchemy RunModel."""
    return RunModel(
        id=run.id,
        model_id=run.model_id,
        model_version=run.model_version,
        input_resource_ids=run.input_resource_ids,
        output_resource_ids=run.output_resource_ids,
        parameters=run.parameters,
        environment=_serialize_environment(run.environment),
        entrypoint=dataclasses.asdict(run.entrypoint) if run.entrypoint else None,
        container=dataclasses.asdict(run.container) if run.container else None,
        status=run.status,
        started_at=run.started_at,
        completed_at=run.completed_at,
        error_message=run.error_message,
        log_uri=run.log_uri,
        triggered_by=run.triggered_by,
        notes=run.notes,
        created_at=run.created_at,
    )


def run_from_db(model: RunModel) -> Run:
    """Convert a SQLAlchemy RunModel to a domain Run."""
    return Run(
        id=model.id,
        model_id=model.model_id,
        model_version=model.model_version,
        input_resource_ids=model.input_resource_ids or [],
        output_resource_ids=model.output_resource_ids or [],
        parameters=model.parameters or {},
        environment=_deserialize_environment(model.environment),
        entrypoint=(_deser_entry_points([model.entrypoint])[0] if model.entrypoint else None),
        container=Container(**model.container) if model.container else None,
        status=model.status,
        started_at=model.started_at,
        completed_at=model.completed_at,
        error_message=model.error_message or "",
        log_uri=model.log_uri or "",
        triggered_by=model.triggered_by or "",
        notes=model.notes or "",
        created_at=model.created_at,
    )


# ── PostgresRegistry ─────────────────────────────────────────────────

_MAX_VERSION_DEPTH = 100


def _has_any_label(column: Any, labels: list[str]) -> ColumnElement[bool]:
    # false() keeps an empty label list matching nothing; a bare or_() matches everything.
    return or_(false(), *(column.contains([{"label": label}]) for label in labels))


def _visibility_condition(visible_to: Visibility) -> ColumnElement[bool]:
    conditions = [ResourceModel.registration_status == ResourceRegistrationStatus.APPROVED]
    if visible_to.owner:
        conditions.append(ResourceModel.owner == visible_to.owner)
    if visible_to.registration_statuses:
        conditions.append(
            ResourceModel.registration_status.in_(list(visible_to.registration_statuses))
        )
    if visible_to.image_review_statuses:
        conditions.append(
            ResourceModel.image_review_status.in_(list(visible_to.image_review_statuses))
        )
    return or_(*conditions)


class PostgresRegistry:
    """Postgres-backed Registry implementation.

    Requires a SQLAlchemy ``Session``. The caller manages session lifecycle
    (creation, commit, rollback, close). This keeps the registry testable
    and allows the API layer to control transaction boundaries.

    The registry calls ``flush()`` but never ``commit()`` — the caller
    decides when to commit.
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    # ── Resource CRUD ────────────────────────────────────────────────

    def register_resource(self, resource: Resource) -> Resource:
        existing = self._session.get(ResourceModel, resource.id)
        if existing is not None:
            raise DuplicateResourceError(resource.id)
        model = resource_to_db(resource)
        self._session.add(model)
        self._session.flush()
        return resource_from_db(model)

    def get_resource(self, resource_id: str) -> Resource:
        model = self._session.get(ResourceModel, resource_id)
        if model is None:
            raise ResourceNotFoundError(resource_id)
        return resource_from_db(model)

    def delete_resource(self, resource_id: str) -> None:
        model = self._session.get(ResourceModel, resource_id)
        if model is None:
            raise ResourceNotFoundError(resource_id)
        self._session.delete(model)

    def find_resources(
        self,
        *,
        ids: list[str] | None = None,
        resource_type: ResourceType | None = None,
        tags: list[str] | None = None,
        owner: str | None = None,
        name_contains: str | None = None,
        organisms: list[str] | None = None,
        scales: list[str] | None = None,
        domains: list[str] | None = None,
        version_status: ResourceVersionStatus | None = None,
        registration_status: ResourceRegistrationStatus | None = None,
        image_review_status: ImageReviewStatus | None = None,
        date_published_after: date | None = None,
        date_published_before: date | None = None,
        source_repository: str | None = None,
        source_identifiers: list[str] | None = None,
        visible_to: Visibility | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> ResourcePage:
        conditions: list[ColumnElement[bool]] = []
        if ids is not None:
            conditions.append(ResourceModel.id.in_(ids))
        if resource_type is not None:
            conditions.append(ResourceModel.resource_type == resource_type)
        if tags is not None:
            # Resource must contain ALL requested tags (@> operator)
            conditions.append(ResourceModel.format_tags.contains(tags))
        if owner is not None:
            conditions.append(ResourceModel.owner == owner)
        if name_contains is not None:
            conditions.append(ResourceModel.name.ilike(f"%{name_contains}%"))
        if organisms is not None:
            conditions.append(_has_any_label(ResourceModel.organisms, organisms))
        if scales is not None:
            conditions.append(ResourceModel.model_scales.overlap(scales))
        if domains is not None:
            conditions.append(_has_any_label(ResourceModel.domains, domains))
        if version_status is not None:
            conditions.append(ResourceModel.version_status == version_status)
        if registration_status is not None:
            conditions.append(ResourceModel.registration_status == registration_status)
        if image_review_status is not None:
            conditions.append(ResourceModel.image_review_status == image_review_status)
        if date_published_after is not None:
            conditions.append(ResourceModel.date_published >= date_published_after)
        if date_published_before is not None:
            conditions.append(ResourceModel.date_published <= date_published_before)
        if source_repository is not None:
            conditions.append(ResourceModel.source_repository == source_repository)
        if source_identifiers is not None:
            conditions.append(
                or_(
                    ResourceModel.source_identifier.in_(source_identifiers),
                    ResourceModel.source_alternative_identifiers.overlap(source_identifiers),
                )
            )
        if visible_to is not None:
            conditions.append(_visibility_condition(visible_to))

        stmt = (
            select(ResourceModel)
            .where(*conditions)
            .order_by(ResourceModel.created_at.desc(), ResourceModel.id.desc())
            .offset(offset)
            .limit(limit)
        )
        resources = [resource_from_db(m) for m in self._session.execute(stmt).scalars()]
        if limit is None:
            return ResourcePage(total=len(resources), resources=resources)
        count_stmt = select(func.count()).select_from(ResourceModel).where(*conditions)
        return ResourcePage(
            total=self._session.execute(count_stmt).scalar_one(), resources=resources
        )

    def update_resource(self, resource: Resource) -> Resource:
        model = self._session.get(ResourceModel, resource.id)
        if model is None:
            raise ResourceNotFoundError(resource.id)
        model.name = resource.name
        model.resource_type = resource.resource_type
        model.location_uri = resource.location_uri
        model.short_description = resource.short_description
        model.description = resource.description
        model.version = resource.version
        model.version_status = resource.version_status
        model.registration_status = resource.registration_status
        model.metadata_reviewed_by = resource.metadata_reviewed_by
        model.metadata_reviewed_at = resource.metadata_reviewed_at
        model.metadata_rejection_reason = resource.metadata_rejection_reason
        model.new_version_of = resource.new_version_of or None
        model.superseded_by = resource.superseded_by or None
        model.authors = _serialize_authors(resource.authors)
        model.contacts = _ser_list(resource.contacts)
        model.organization = resource.organization
        model.contact_email = resource.contact_email
        model.publications = _serialize_publications(resource.publications)
        model.related_resources = _ser_list(resource.related_resources)
        model.funding = resource.funding
        model.model_scales = resource.model_scales
        model.organisms = _ser_list(resource.organisms)
        model.domains = _ser_list(resource.domains)
        model.date_published = resource.date_published
        model.model_class = _ser_list(resource.model_class)
        model.formalism = _ser_list(resource.formalism)
        model.determinism = resource.determinism
        model.time_dynamics = resource.time_dynamics
        model.spatial = resource.spatial
        model.multiscale = resource.multiscale
        model.infectious_agents = _ser_list(resource.infectious_agents)
        model.health_conditions = _ser_list(resource.health_conditions)
        model.biological_processes = _ser_list(resource.biological_processes)
        model.molecular_entities = _ser_list(resource.molecular_entities)
        model.proteins_genes = _ser_list(resource.proteins_genes)
        model.format_tags = resource.format_tags
        model.digest_sha256 = resource.digest_sha256
        model.size_bytes = resource.size_bytes
        model.external_ids = resource.external_ids
        model.license = resource.license
        model.source_repository = resource.source_repository
        model.source_identifier = resource.source_identifier
        model.source_url = resource.source_url
        model.source_revision = resource.source_revision
        model.source_alternative_identifiers = resource.source_alternative_identifiers
        model.execution_type = resource.execution_type
        model.execution_ref = resource.execution_ref
        model.io_spec = _serialize_io_spec(resource.io_spec)
        model.execution_status = resource.execution_status
        model.language_name = resource.language_name
        model.language_version = resource.language_version
        model.execution_notes = resource.execution_notes
        model.dependencies = _ser_list(resource.dependencies)
        model.containers = _ser_list(resource.containers)
        model.compute = _ser_opt(resource.compute)
        model.entry_points = _ser_list(resource.entry_points)
        model.tests = _ser_opt(resource.tests)
        model.io = _ser_opt(resource.io)
        model.image_review_status = resource.image_review_status
        model.image_reviewed_by = resource.image_reviewed_by
        model.image_reviewed_at = resource.image_reviewed_at
        model.image_rejection_reason = resource.image_rejection_reason
        model.env_build_status = resource.env_build_status
        model.env_build_error = resource.env_build_error
        model.owner = resource.owner
        model.metadata_ = resource.metadata
        model.updated_at = resource.updated_at
        self._session.flush()
        return resource_from_db(model)

    # ── Run CRUD ─────────────────────────────────────────────────────

    def create_run(self, run: Run) -> Run:
        model = run_to_db(run)
        self._session.add(model)
        self._session.flush()
        return run_from_db(model)

    def get_run(self, run_id: str) -> Run:
        model = self._session.get(RunModel, run_id)
        if model is None:
            raise RunNotFoundError(run_id)
        return run_from_db(model)

    def update_run(self, run: Run) -> Run:
        model = self._session.get(RunModel, run.id)
        if model is None:
            raise RunNotFoundError(run.id)
        model.model_id = run.model_id
        model.model_version = run.model_version
        model.input_resource_ids = run.input_resource_ids
        model.output_resource_ids = run.output_resource_ids
        model.parameters = run.parameters
        model.environment = _serialize_environment(run.environment)
        model.entrypoint = dataclasses.asdict(run.entrypoint) if run.entrypoint else None
        model.container = dataclasses.asdict(run.container) if run.container else None
        model.status = run.status
        model.started_at = run.started_at
        model.completed_at = run.completed_at
        model.error_message = run.error_message
        model.log_uri = run.log_uri
        model.triggered_by = run.triggered_by
        model.notes = run.notes
        self._session.flush()
        return run_from_db(model)

    def find_runs(
        self,
        *,
        model_id: str | None = None,
        input_resource_id: str | None = None,
        status: RunStatus | None = None,
        triggered_by: str | None = None,
    ) -> list[Run]:
        stmt = select(RunModel)
        if model_id is not None:
            stmt = stmt.where(RunModel.model_id == model_id)
        if input_resource_id is not None:
            stmt = stmt.where(RunModel.input_resource_ids.contains([input_resource_id]))
        if status is not None:
            stmt = stmt.where(RunModel.status == status)
        if triggered_by is not None:
            stmt = stmt.where(RunModel.triggered_by == triggered_by)
        results = self._session.execute(stmt).scalars().all()
        return [run_from_db(m) for m in results]

    # ── Lineage ──────────────────────────────────────────────────────

    def get_lineage(self, resource_id: str) -> list[Run]:
        stmt = select(RunModel).where(RunModel.output_resource_ids.contains([resource_id]))
        results = self._session.execute(stmt).scalars().all()
        return [run_from_db(m) for m in results]

    def get_dependents(self, resource_id: str) -> list[Run]:
        stmt = select(RunModel).where(RunModel.input_resource_ids.contains([resource_id]))
        results = self._session.execute(stmt).scalars().all()
        return [run_from_db(m) for m in results]

    def get_model_run_details(
        self,
        model_id: str,
        *,
        status: RunStatus | None = None,
        triggered_by: str | None = None,
    ) -> ModelRunSummary:
        """Fetch runs for a model with hydrated input/output Resources.

        Optimized for Postgres: fetches the model in one query, all runs
        in a second, and all referenced resources in a single batch
        ``WHERE id IN (...)`` query instead of N+1 calls.

        ``triggered_by`` narrows to one user's runs in the query itself (hitting
        ``ix_runs_triggered_by``), so a per-user view never loads other users'
        runs — nor the resources they reference — into memory. Runs come back
        newest-first by ``created_at``.
        """
        # 1. Fetch the model resource
        model_row = self._session.get(ResourceModel, model_id)
        if model_row is None:
            raise ResourceNotFoundError(model_id)
        model = resource_from_db(model_row)

        # 2. Fetch the matching runs for this model
        run_stmt = select(RunModel).where(RunModel.model_id == model_id)
        if status is not None:
            run_stmt = run_stmt.where(RunModel.status == status)
        if triggered_by is not None:
            run_stmt = run_stmt.where(RunModel.triggered_by == triggered_by)
        run_stmt = run_stmt.order_by(RunModel.created_at.desc())
        run_rows = self._session.execute(run_stmt).scalars().all()
        runs = [run_from_db(r) for r in run_rows]

        # 3. Collect all unique resource IDs referenced by runs
        all_resource_ids: set[str] = set()
        for run in runs:
            all_resource_ids.update(run.input_resource_ids)
            all_resource_ids.update(run.output_resource_ids)

        # 4. Batch-fetch all resources in one query
        resource_cache: dict[str, Resource] = {}
        if all_resource_ids:
            res_stmt = select(ResourceModel).where(ResourceModel.id.in_(all_resource_ids))
            res_rows = self._session.execute(res_stmt).scalars().all()
            for row in res_rows:
                resource_cache[row.id] = resource_from_db(row)

        # 5. Assemble enriched run details
        details = [
            ModelRunDetail(
                run=run,
                input_resources=[resource_cache[rid] for rid in run.input_resource_ids],
                output_resources=[resource_cache[rid] for rid in run.output_resource_ids],
            )
            for run in runs
        ]
        return ModelRunSummary(model=model, runs=details)

    # ── Versioning ───────────────────────────────────────────────────

    def get_latest_version(self, resource_id: str) -> Resource | None:
        model = self._session.get(ResourceModel, resource_id)
        if model is None:
            return None
        current = model
        for _ in range(_MAX_VERSION_DEPTH):
            if not current.superseded_by:
                break
            next_model = self._session.get(ResourceModel, current.superseded_by)
            if next_model is None:
                break
            current = next_model
        return resource_from_db(current)

    def get_version_history(self, resource_id: str) -> list[Resource]:
        model = self._session.get(ResourceModel, resource_id)
        if model is None:
            return []
        # Walk backward to the oldest version
        current = model
        for _ in range(_MAX_VERSION_DEPTH):
            if not current.new_version_of:
                break
            prev_model = self._session.get(ResourceModel, current.new_version_of)
            if prev_model is None:
                break
            current = prev_model
        # Walk forward, collecting the full chain oldest-first
        chain: list[Resource] = [resource_from_db(current)]
        for _ in range(_MAX_VERSION_DEPTH):
            if not current.superseded_by:
                break
            next_model = self._session.get(ResourceModel, current.superseded_by)
            if next_model is None:
                break
            current = next_model
            chain.append(resource_from_db(current))
        return chain


# ── Session Factory Helpers ──────────────────────────────────────────


def create_session_factory(
    database_url: str,
    *,
    pool_pre_ping: bool = True,
    pool_recycle: int = 1800,
) -> sessionmaker[Session]:
    """Create a SQLAlchemy session factory bound to the given database URL."""
    engine = create_engine(database_url, pool_pre_ping=pool_pre_ping, pool_recycle=pool_recycle)
    return sessionmaker(bind=engine)


def create_registry(database_url: str) -> tuple[PostgresRegistry, Session]:
    """Convenience for simple scripts.

    Returns a ``(registry, session)`` tuple. The caller must call
    ``session.commit()`` to persist changes and ``session.close()``
    when done. For production use, manage sessions through your API
    layer's dependency injection.
    """
    factory = create_session_factory(database_url)
    session = factory()
    return PostgresRegistry(session), session
