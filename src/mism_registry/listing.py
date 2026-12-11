"""Value types for ``Registry.find_resources``: the visibility rule and a result page."""

from __future__ import annotations

import dataclasses

from .enums import ImageReviewStatus, ResourceRegistrationStatus
from .resource import Resource


@dataclasses.dataclass(frozen=True, slots=True)
class Visibility:
    """Which resources a caller may see.

    A resource is visible when it is APPROVED, or its owner equals ``owner``
    (an empty or None ``owner`` matches nobody), or its registration status is in
    ``registration_statuses``, or its image review status is in
    ``image_review_statuses``. ``Visibility()`` admits approved resources only.
    """

    owner: str | None = None
    registration_statuses: frozenset[ResourceRegistrationStatus] = frozenset()
    image_review_statuses: frozenset[ImageReviewStatus] = frozenset()


@dataclasses.dataclass(frozen=True, slots=True)
class ResourcePage:
    """One page of ``find_resources`` results.

    ``total`` counts every match when a ``limit`` was given; without one it is
    ``len(resources)``.
    """

    total: int
    resources: list[Resource]
