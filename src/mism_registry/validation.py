"""Validation helpers: field checks, tag normalization, IOSpec handshake, state machine."""

from __future__ import annotations

import warnings

from .enums import (
    EnvBuildStatus,
    ImageReviewStatus,
    ResourceRegistrationStatus,
    ResourceType,
    ResourceVersionStatus,
    RunStatus,
)
from .errors import (
    InvalidStateTransitionError,
    IOSpecMismatchError,
    ValidationError,
)
from .resource import Resource
from .types import EntryPoint, IOSpec


def validate_resource_required_fields(resource: Resource) -> None:
    """Ensure name and location_uri are non-empty."""
    if not resource.name.strip():
        raise ValidationError("Resource name must be non-empty")
    if not resource.location_uri.strip():
        raise ValidationError("Resource location_uri must be non-empty")


def validate_execution_fields(resource: Resource) -> None:
    """For model/tool: warn if io_spec is absent.

    A null ``execution_type`` is how a non-executable resource is expressed —
    including one whose execution recipe has not been determined yet — so it is
    not a validation failure here. Callers that require a resource to be
    runnable must check for it themselves.
    """
    if resource.resource_type in (ResourceType.MODEL, ResourceType.TOOL) and (
        resource.io_spec is None
    ):
        warnings.warn(
            f"Resource '{resource.name}' is a {resource.resource_type.value} "
            f"but has no io_spec. Consider defining inputs/outputs.",
            UserWarning,
            stacklevel=3,
        )


def validate_resource_is_executable(resource: Resource) -> None:
    """Ensure a resource declares how it runs and its environment is built.

    A null ``execution_type`` marks a resource non-executable — either
    permanently, or because nothing has determined its run recipe yet.
    Otherwise the build agent must have marked the environment RUNNABLE.
    """
    if resource.execution_type is None:
        raise ValidationError(
            f"Resource '{resource.id}' has no execution_type and is not executable."
        )
    if resource.env_build_status != EnvBuildStatus.RUNNABLE:
        raise ValidationError(
            f"Resource '{resource.id}' has env_build_status "
            f"'{resource.env_build_status.value}', expected 'runnable'. "
            f"Wait for the environment build to finish before running."
        )


def validate_resource_is_active(resource: Resource) -> None:
    """Ensure a resource is in ACTIVE version status for operations that require it."""
    if resource.version_status != ResourceVersionStatus.ACTIVE:
        raise ValidationError(
            f"Resource '{resource.id}' has version_status "
            f"'{resource.version_status.value}', expected 'active'"
        )


def validate_registration_approved(resource: Resource) -> None:
    """Ensure a resource's registration workflow reached APPROVED before use."""
    if resource.registration_status != ResourceRegistrationStatus.APPROVED:
        raise ValidationError(
            f"Resource '{resource.id}' has registration_status "
            f"'{resource.registration_status.value}', expected 'approved'. "
            f"Complete metadata review and approval before running."
        )


def validate_image_approved_if_shipped(resource: Resource) -> None:
    """If a resource ships a Container recipe, its image must be approved before use."""
    if resource.containers and resource.image_review_status != ImageReviewStatus.IMAGE_APPROVED:
        raise ValidationError(
            f"Resource '{resource.id}' ships a container recipe but has image_review_status "
            f"'{resource.image_review_status.value}', expected 'image_approved'. "
            f"Complete Dockerfile/image review before running."
        )


def check_runnable(resource: Resource) -> None:
    """Raise ValidationError at the first gate that keeps ``resource`` from running."""
    if resource.resource_type not in (ResourceType.MODEL, ResourceType.TOOL):
        raise ValidationError(
            f"Resource '{resource.id}' is a {resource.resource_type.value}, not a model or tool"
        )
    validate_resource_is_active(resource)
    validate_resource_is_executable(resource)
    validate_registration_approved(resource)
    validate_image_approved_if_shipped(resource)


def is_runnable(resource: Resource) -> bool:
    """Whether ``resource`` passes every gate in :func:`check_runnable`."""
    try:
        check_runnable(resource)
    except ValidationError:
        return False
    return True


def validate_run_arguments(entry_point: EntryPoint, arguments: dict[str, object]) -> None:
    """Validate caller-supplied argument values against an entry point's
    declared Arguments. Injection defense: the caller supplies only VALUES
    keyed by declared arg names — never command/flag strings.

    Rejects unknown names, enforces enum membership, requires every
    positional argument to have a value (supplied or via a non-null default).
    """
    by_name = {a.name: a for a in entry_point.arguments}
    for name in arguments:
        if name not in by_name:
            raise ValidationError(
                f"Unknown argument '{name}' for entry point '{entry_point.command}'"
            )
    for arg in entry_point.arguments:
        supplied = arg.name in arguments
        value = arguments[arg.name] if supplied else arg.default
        if arg.enums is not None and value is not None and value not in arg.enums:
            raise ValidationError(
                f"Argument '{arg.name}'={value!r} not in allowed values {arg.enums}"
            )
        # Positional args (position > 0) must resolve to a value.
        if arg.position and value is None:
            raise ValidationError(f"Positional argument '{arg.name}' requires a value")


def normalize_tags(tags: list[str]) -> list[str]:
    """Lowercase, strip, deduplicate, sort."""
    return sorted(set(t.lower().strip() for t in tags if t.strip()))


def check_iospec_handshake(
    io_spec: IOSpec,
    input_resources: list[Resource],
) -> None:
    """Validate that input resources satisfy the IOSpec's required input slots.

    For each required input slot, at least one input resource must have
    format_tags that are a superset of the slot's tags.
    """
    for slot in io_spec.inputs:
        if not slot.required:
            continue
        slot_tags = set(slot.tags)
        if not slot_tags:
            continue
        matched = any(slot_tags.issubset(set(r.format_tags)) for r in input_resources)
        if not matched:
            raise IOSpecMismatchError(
                f"No input resource satisfies slot '{slot.name}' "
                f"(requires tags: {list(slot.tags)})"
            )


# Legal state transitions for RunStatus
_VALID_TRANSITIONS: dict[RunStatus, set[RunStatus]] = {
    RunStatus.REGISTERED: {RunStatus.RUNNING, RunStatus.CANCELLED},
    RunStatus.RUNNING: {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED},
    RunStatus.COMPLETED: set(),
    RunStatus.FAILED: set(),
    RunStatus.CANCELLED: set(),
}


def validate_run_status_transition(current: RunStatus, target: RunStatus) -> None:
    """Raise InvalidStateTransitionError if the transition is illegal."""
    if target not in _VALID_TRANSITIONS.get(current, set()):
        raise InvalidStateTransitionError(
            f"Cannot transition run from {current.value} to {target.value}"
        )


# Legal state transitions for the registration workflow.
_R = ResourceRegistrationStatus
_VALID_REGISTRATION_TRANSITIONS: dict[
    ResourceRegistrationStatus, set[ResourceRegistrationStatus]
] = {
    _R.DRAFT: {_R.ANNOTATING},
    _R.ANNOTATING: {_R.PENDING_REVIEW, _R.ANNOTATION_FAILED},
    _R.ANNOTATION_FAILED: {_R.ANNOTATING},  # retry the agent job
    _R.PENDING_REVIEW: {_R.APPROVED, _R.REJECTED, _R.ANNOTATING},
    _R.REJECTED: {_R.ANNOTATING, _R.PENDING_REVIEW},  # regenerate, or resubmit after manual fix
    _R.APPROVED: set(),  # terminal
}


def validate_registration_status_transition(
    current: ResourceRegistrationStatus,
    target: ResourceRegistrationStatus,
) -> None:
    """Raise InvalidStateTransitionError if the registration transition is illegal."""
    if target not in _VALID_REGISTRATION_TRANSITIONS.get(current, set()):
        raise InvalidStateTransitionError(
            f"Cannot transition registration from {current.value} to {target.value}"
        )


# Legal state transitions for the Dockerfile/image review workflow (MISM-291).
_I = ImageReviewStatus
_VALID_IMAGE_REVIEW_TRANSITIONS: dict[ImageReviewStatus, set[ImageReviewStatus]] = {
    _I.NOT_APPLICABLE: {_I.PENDING_IMAGE_CHECK},
    _I.PENDING_IMAGE_CHECK: {_I.IMAGE_APPROVED, _I.IMAGE_REJECTED},
    _I.IMAGE_APPROVED: {_I.PENDING_IMAGE_CHECK},  # resubmitting a replacement image
    _I.IMAGE_REJECTED: {_I.PENDING_IMAGE_CHECK},  # manual resubmission only — no auto bounceback
}


def validate_image_review_status_transition(
    current: ImageReviewStatus,
    target: ImageReviewStatus,
) -> None:
    """Raise InvalidStateTransitionError if the image-review transition is illegal."""
    if target not in _VALID_IMAGE_REVIEW_TRANSITIONS.get(current, set()):
        raise InvalidStateTransitionError(
            f"Cannot transition image_review_status from {current.value} to {target.value}"
        )


# Legal state transitions for the agent environment-build workflow.
_E = EnvBuildStatus
_VALID_ENV_BUILD_TRANSITIONS: dict[EnvBuildStatus, set[EnvBuildStatus]] = {
    _E.NOT_READY: {_E.READY_FOR_BUILD},
    _E.READY_FOR_BUILD: {_E.BUILDING},
    _E.BUILDING: {_E.RUNNABLE, _E.BUILD_FAILED},
    _E.BUILD_FAILED: {_E.READY_FOR_BUILD},  # retry
    _E.RUNNABLE: {_E.READY_FOR_BUILD},  # rebuild after the model changes
}


def validate_env_build_status_transition(
    current: EnvBuildStatus,
    target: EnvBuildStatus,
) -> None:
    """Raise InvalidStateTransitionError if the env-build transition is illegal."""
    if target not in _VALID_ENV_BUILD_TRANSITIONS.get(current, set()):
        raise InvalidStateTransitionError(
            f"Cannot transition env_build_status from {current.value} to {target.value}"
        )
