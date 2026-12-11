"""``Registry.find_resources`` behaviour every backend must share.

Subclass ``FindResourcesContract`` and provide a ``reg`` fixture that yields an
empty registry.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from mism_registry import (
    ImageReviewStatus,
    Resource,
    ResourcePage,
    ResourceRegistrationStatus,
    ResourceType,
    Term,
    Visibility,
)

_RS = ResourceRegistrationStatus
_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _names(page: ResourcePage) -> list[str]:
    return [r.name for r in page.resources]


class FindResourcesContract:
    def _add(self, reg, name: str, *, minutes: int = 0, **kwargs) -> Resource:
        kwargs.setdefault("resource_type", ResourceType.MODEL)
        return reg.register_resource(
            Resource(
                name=name,
                location_uri=f"s3://{name}",
                created_at=_T0 + timedelta(minutes=minutes),
                **kwargs,
            )
        )

    # ── Order and paging ─────────────────────────────────────────────

    def test_newest_first(self, reg):
        self._add(reg, "old", minutes=0)
        self._add(reg, "new", minutes=2)
        self._add(reg, "mid", minutes=1)
        page = reg.find_resources()
        assert isinstance(page, ResourcePage)
        assert _names(page) == ["new", "mid", "old"]
        assert page.total == 3

    def test_id_descending_breaks_created_at_ties(self, reg):
        self._add(reg, "a", id="00000000-0000-0000-0000-00000000000a")
        self._add(reg, "c", id="00000000-0000-0000-0000-00000000000c")
        self._add(reg, "b", id="00000000-0000-0000-0000-00000000000b")
        assert _names(reg.find_resources()) == ["c", "b", "a"]

    def test_limit_and_offset_page_through_the_order(self, reg):
        for i in range(5):
            self._add(reg, f"r{i}", minutes=i)
        first = reg.find_resources(limit=2)
        second = reg.find_resources(limit=2, offset=2)
        last = reg.find_resources(limit=2, offset=4)
        assert _names(first) == ["r4", "r3"]
        assert _names(second) == ["r2", "r1"]
        assert _names(last) == ["r0"]
        assert first.total == second.total == last.total == 5

    def test_offset_past_the_end_still_counts(self, reg):
        for i in range(3):
            self._add(reg, f"r{i}", minutes=i)
        page = reg.find_resources(limit=2, offset=10)
        assert page.resources == []
        assert page.total == 3

    def test_total_counts_only_matches(self, reg):
        self._add(reg, "a1", owner="alice", minutes=1)
        self._add(reg, "a2", owner="alice", minutes=2)
        self._add(reg, "b1", owner="bob", minutes=3)
        page = reg.find_resources(owner="alice", limit=1)
        assert _names(page) == ["a2"]
        assert page.total == 2

    def test_without_limit_total_is_the_page_length(self, reg):
        for i in range(3):
            self._add(reg, f"r{i}", minutes=i)
        page = reg.find_resources(offset=1)
        assert _names(page) == ["r1", "r0"]
        assert page.total == 2

    # ── Plain filters ────────────────────────────────────────────────

    def test_ids(self, reg):
        a = self._add(reg, "a", minutes=1)
        self._add(reg, "b", minutes=2)
        c = self._add(reg, "c", minutes=3)
        assert _names(reg.find_resources(ids=[a.id, c.id, "missing"])) == ["c", "a"]

    def test_empty_ids_match_nothing(self, reg):
        self._add(reg, "a")
        assert reg.find_resources(ids=[]).resources == []

    def test_registration_status(self, reg):
        self._add(reg, "draft")
        self._add(reg, "pending", registration_status=_RS.PENDING_REVIEW)
        assert _names(reg.find_resources(registration_status=_RS.PENDING_REVIEW)) == ["pending"]

    def test_image_review_status(self, reg):
        self._add(reg, "none")
        self._add(
            reg,
            "pending",
            registration_status=_RS.APPROVED,
            image_review_status=ImageReviewStatus.PENDING_IMAGE_CHECK,
        )
        page = reg.find_resources(image_review_status=ImageReviewStatus.PENDING_IMAGE_CHECK)
        assert _names(page) == ["pending"]

    # ── Visibility ───────────────────────────────────────────────────

    def _visibility_rows(self, reg) -> None:
        self._add(reg, "approved", owner="bob", registration_status=_RS.APPROVED, minutes=5)
        self._add(reg, "alice-draft", owner="alice", minutes=4)
        self._add(reg, "pending", owner="carol", registration_status=_RS.PENDING_REVIEW, minutes=3)
        self._add(
            reg,
            "image-pending",
            owner="dave",
            registration_status=_RS.ANNOTATING,
            image_review_status=ImageReviewStatus.PENDING_IMAGE_CHECK,
            minutes=2,
        )
        self._add(reg, "unowned-draft", owner="", minutes=1)

    @pytest.mark.parametrize(
        ("visible_to", "expected"),
        [
            (None, {"approved", "alice-draft", "pending", "image-pending", "unowned-draft"}),
            (Visibility(), {"approved"}),
            (Visibility(owner="alice"), {"approved", "alice-draft"}),
            (Visibility(owner=""), {"approved"}),
            (
                Visibility(registration_statuses=frozenset({_RS.PENDING_REVIEW})),
                {"approved", "pending"},
            ),
            (
                Visibility(
                    image_review_statuses=frozenset({ImageReviewStatus.PENDING_IMAGE_CHECK})
                ),
                {"approved", "image-pending"},
            ),
            (
                Visibility(
                    owner="alice",
                    registration_statuses=frozenset({_RS.PENDING_REVIEW}),
                    image_review_statuses=frozenset({ImageReviewStatus.PENDING_IMAGE_CHECK}),
                ),
                {"approved", "alice-draft", "pending", "image-pending"},
            ),
        ],
    )
    def test_visibility(self, reg, visible_to, expected):
        self._visibility_rows(reg)
        page = reg.find_resources(visible_to=visible_to, limit=10)
        assert set(_names(page)) == expected
        assert page.total == len(expected)

    def test_visibility_is_anded_with_filters(self, reg):
        self._visibility_rows(reg)
        page = reg.find_resources(owner="alice", visible_to=Visibility())
        assert page.resources == []

    # ── Source identifiers and aliases ───────────────────────────────

    def test_source_identifiers_match_primary_or_alternative(self, reg):
        self._add(
            reg,
            "aliased",
            source_repository="biomodels",
            source_identifier="MODEL2001010001",
            source_alternative_identifiers=["BIOMD0000000732"],
            minutes=2,
        )
        self._add(
            reg,
            "plain",
            source_repository="biomodels",
            source_identifier="BIOMD0000000001",
            minutes=1,
        )

        def found(*identifiers: str) -> list[str]:
            return _names(reg.find_resources(source_identifiers=list(identifiers)))

        assert found("BIOMD0000000732") == ["aliased"]
        assert found("MODEL2001010001") == ["aliased"]
        assert found("BIOMD0000000732", "BIOMD0000000001") == ["aliased", "plain"]
        assert found("biomd0000000732") == []
        assert found() == []

    # ── Term label filters ───────────────────────────────────────────

    def test_organisms_match_any_requested_label(self, reg):
        self._add(
            reg,
            "human-sars",
            organisms=[Term("Homo sapiens", "NCBITaxon:9606"), Term("SARS-CoV-2")],
            minutes=3,
        )
        self._add(reg, "mouse", organisms=[Term("Mus musculus")], minutes=2)
        self._add(reg, "none", minutes=1)
        page = reg.find_resources(organisms=["SARS-CoV-2", "Mus musculus"])
        assert _names(page) == ["human-sars", "mouse"]

    def test_label_filter_is_exact_and_ignores_curies(self, reg):
        self._add(reg, "human", organisms=[Term("Homo sapiens", "NCBITaxon:9606")])
        assert reg.find_resources(organisms=["homo sapiens"]).resources == []
        assert reg.find_resources(organisms=["NCBITaxon:9606"]).resources == []
        assert reg.find_resources(organisms=[]).resources == []

    def test_domains_match_any_requested_label(self, reg):
        self._add(reg, "viro", domains=[Term("virology"), Term("immunology")], minutes=2)
        self._add(reg, "onco", domains=[Term("oncology")], minutes=1)
        assert _names(reg.find_resources(domains=["immunology"])) == ["viro"]
        assert _names(reg.find_resources(domains=["oncology", "virology"])) == ["viro", "onco"]
