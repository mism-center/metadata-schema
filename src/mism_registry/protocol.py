"""Registry protocol — storage-agnostic interface."""

from __future__ import annotations

from datetime import date
from typing import Protocol, runtime_checkable

from .enums import (
    ImageReviewStatus,
    ResourceRegistrationStatus,
    ResourceType,
    ResourceVersionStatus,
    RunStatus,
)
from .listing import ResourcePage, Visibility
from .resource import Resource
from .run import Run
from .run_detail import ModelRunSummary


@runtime_checkable
class Registry(Protocol):
    """Storage-agnostic interface for the MISM registry.

    Any backend (in-memory, PostgreSQL) can implement this protocol.
    """

    def register_resource(self, resource: Resource) -> Resource: ...

    def get_resource(self, resource_id: str) -> Resource: ...

    def delete_resource(self, resource_id: str) -> None: ...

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
        """Resources matching every given filter, newest first (``created_at``, then ``id``).

        ``organisms``/``domains`` match when any requested label equals a term's
        label. ``source_identifiers`` matches ``source_identifier`` or any of
        ``source_alternative_identifiers``. ``visible_to=None`` applies no
        visibility rule.
        """
        ...

    def update_resource(self, resource: Resource) -> Resource: ...

    def create_run(self, run: Run) -> Run: ...

    def get_run(self, run_id: str) -> Run: ...

    def update_run(self, run: Run) -> Run: ...

    def find_runs(
        self,
        *,
        model_id: str | None = None,
        input_resource_id: str | None = None,
        status: RunStatus | None = None,
        triggered_by: str | None = None,
    ) -> list[Run]: ...

    def get_lineage(self, resource_id: str) -> list[Run]: ...

    def get_dependents(self, resource_id: str) -> list[Run]: ...

    def get_model_run_details(
        self,
        model_id: str,
        *,
        status: RunStatus | None = None,
        triggered_by: str | None = None,
    ) -> ModelRunSummary: ...

    def get_latest_version(self, resource_id: str) -> Resource | None: ...

    def get_version_history(self, resource_id: str) -> list[Resource]: ...
