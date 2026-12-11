"""MISM Registry: FAIR-ready metadata registry for the MISM ecosystem."""

from ._version import __version__
from .enums import (
    EnvBuildStatus,
    ExecutionType,
    ImageReviewStatus,
    ResourceRegistrationStatus,
    ResourceType,
    ResourceVersionStatus,
    RunStatus,
)
from .errors import (
    DuplicateResourceError,
    InvalidStateTransitionError,
    IOSpecMismatchError,
    MismRegistryError,
    ResourceNotFoundError,
    RunNotFoundError,
    ValidationError,
)
from .in_memory import InMemoryRegistry
from .listing import ResourcePage, Visibility
from .operations import (
    cancel_run,
    complete_run,
    create_new_version,
    fail_run,
    find_resources,
    find_runs,
    get_dependents,
    get_latest_version,
    get_lineage,
    get_model_run_details,
    get_version_history,
    prepare_run,
    register_dataset,
    register_model,
    set_env_build_status,
    set_image_review_status,
    set_registration_status,
    start_run,
    submit_container_image,
)
from .protocol import Registry
from .resource import Resource
from .run import Run
from .run_detail import ModelRunDetail, ModelRunSummary
from .types import Author, IOSlot, IOSpec, Publication, RunEnvironment, Term
from .validation import check_runnable, is_runnable

__all__ = [
    "__version__",
    # Enums
    "ResourceType",
    "ExecutionType",
    "ResourceVersionStatus",
    "ResourceRegistrationStatus",
    "RunStatus",
    "ImageReviewStatus",
    "EnvBuildStatus",
    # Data model
    "Term",
    "Author",
    "Publication",
    "IOSlot",
    "IOSpec",
    "RunEnvironment",
    "Resource",
    "Run",
    "ModelRunDetail",
    "ModelRunSummary",
    # Errors
    "MismRegistryError",
    "ResourceNotFoundError",
    "RunNotFoundError",
    "ValidationError",
    "DuplicateResourceError",
    "IOSpecMismatchError",
    "InvalidStateTransitionError",
    # Protocol & Implementation
    "Registry",
    "InMemoryRegistry",
    # Listing
    "Visibility",
    "ResourcePage",
    # Operations
    "register_dataset",
    "register_model",
    "create_new_version",
    "set_registration_status",
    "submit_container_image",
    "set_image_review_status",
    "set_env_build_status",
    "prepare_run",
    "start_run",
    "complete_run",
    "fail_run",
    "cancel_run",
    "find_resources",
    "find_runs",
    "get_lineage",
    "get_dependents",
    "get_latest_version",
    "get_version_history",
    "get_model_run_details",
    # Runnability
    "check_runnable",
    "is_runnable",
]
