"""Tests for validation helpers."""

import pytest

from mism_registry import (
    EnvBuildStatus,
    ExecutionType,
    ImageReviewStatus,
    IOSlot,
    IOSpec,
    Resource,
    ResourceRegistrationStatus,
    ResourceType,
    ResourceVersionStatus,
    RunStatus,
)
from mism_registry.errors import (
    InvalidStateTransitionError,
    IOSpecMismatchError,
    ValidationError,
)
from mism_registry.types import Container
from mism_registry.validation import (
    check_iospec_handshake,
    check_runnable,
    is_runnable,
    normalize_tags,
    validate_execution_fields,
    validate_image_approved_if_shipped,
    validate_image_review_status_transition,
    validate_registration_approved,
    validate_registration_status_transition,
    validate_resource_is_active,
    validate_resource_is_executable,
    validate_resource_required_fields,
    validate_run_status_transition,
)

_RS = ResourceRegistrationStatus
_I = ImageReviewStatus


class TestValidateResourceRequiredFields:
    def test_valid_resource(self):
        r = Resource(name="test", resource_type=ResourceType.DATASET, location_uri="s3://x")
        validate_resource_required_fields(r)  # Should not raise

    def test_empty_name_raises(self):
        r = Resource(name="", resource_type=ResourceType.DATASET, location_uri="s3://x")
        with pytest.raises(ValidationError, match="name"):
            validate_resource_required_fields(r)

    def test_whitespace_name_raises(self):
        r = Resource(name="   ", resource_type=ResourceType.DATASET, location_uri="s3://x")
        with pytest.raises(ValidationError, match="name"):
            validate_resource_required_fields(r)

    def test_empty_location_uri_raises(self):
        r = Resource(name="test", resource_type=ResourceType.DATASET, location_uri="")
        with pytest.raises(ValidationError, match="location_uri"):
            validate_resource_required_fields(r)

    def test_whitespace_location_uri_raises(self):
        r = Resource(name="test", resource_type=ResourceType.DATASET, location_uri="   ")
        with pytest.raises(ValidationError, match="location_uri"):
            validate_resource_required_fields(r)


class TestValidateExecutionFields:
    def test_dataset_no_execution_type_ok(self):
        r = Resource(name="test", resource_type=ResourceType.DATASET, location_uri="s3://x")
        validate_execution_fields(r)  # Should not raise

    def test_model_without_execution_type_is_allowed(self):
        """Null execution_type marks a resource non-executable, or not yet determined."""
        r = Resource(name="test", resource_type=ResourceType.MODEL, location_uri="s3://x")
        with pytest.warns(UserWarning, match="no io_spec"):
            validate_execution_fields(r)

    def test_tool_without_execution_type_is_allowed(self):
        r = Resource(name="test", resource_type=ResourceType.TOOL, location_uri="s3://x")
        with pytest.warns(UserWarning, match="no io_spec"):
            validate_execution_fields(r)

    def test_model_without_iospec_warns(self):
        r = Resource(
            name="test",
            resource_type=ResourceType.MODEL,
            location_uri="s3://x",
            execution_type=ExecutionType.DOCKER,
        )
        with pytest.warns(UserWarning, match="no io_spec"):
            validate_execution_fields(r)

    def test_model_with_iospec_no_warning(self):
        r = Resource(
            name="test",
            resource_type=ResourceType.MODEL,
            location_uri="s3://x",
            execution_type=ExecutionType.DOCKER,
            io_spec=IOSpec(),
        )
        # Should not warn
        validate_execution_fields(r)


class TestValidateResourceIsExecutable:
    def test_model_with_execution_type_passes(self):
        r = Resource(
            name="test",
            resource_type=ResourceType.MODEL,
            location_uri="s3://x",
            execution_type=ExecutionType.DOCKER,
            env_build_status=EnvBuildStatus.RUNNABLE,
        )
        validate_resource_is_executable(r)

    @pytest.mark.parametrize(
        "status",
        [
            EnvBuildStatus.NOT_READY,
            EnvBuildStatus.READY_FOR_BUILD,
            EnvBuildStatus.BUILDING,
            EnvBuildStatus.BUILD_FAILED,
        ],
    )
    def test_env_not_runnable_raises(self, status):
        r = Resource(
            name="test",
            resource_type=ResourceType.MODEL,
            location_uri="s3://x",
            execution_type=ExecutionType.DOCKER,
            env_build_status=status,
        )
        with pytest.raises(ValidationError, match="runnable"):
            validate_resource_is_executable(r)

    def test_null_execution_type_raises(self):
        r = Resource(name="test", resource_type=ResourceType.MODEL, location_uri="s3://x")
        with pytest.raises(ValidationError, match="not executable"):
            validate_resource_is_executable(r)


def _runnable(**overrides) -> Resource:
    fields = {
        "name": "test",
        "resource_type": ResourceType.MODEL,
        "location_uri": "s3://x",
        "execution_type": ExecutionType.DOCKER,
        "env_build_status": EnvBuildStatus.RUNNABLE,
        "registration_status": _RS.APPROVED,
        "containers": [Container(kind="docker", file="Dockerfile")],
        "image_review_status": _I.IMAGE_APPROVED,
    }
    fields.update(overrides)
    return Resource(**fields)


class TestCheckRunnable:
    def test_runnable_model_passes(self):
        check_runnable(_runnable())
        assert is_runnable(_runnable())

    def test_tool_passes(self):
        assert is_runnable(_runnable(resource_type=ResourceType.TOOL))

    def test_no_container_needs_no_image_approval(self):
        assert is_runnable(_runnable(containers=[], image_review_status=_I.NOT_APPLICABLE))

    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"resource_type": ResourceType.DATASET}, "not a model or tool"),
            ({"version_status": ResourceVersionStatus.SUPERSEDED}, "expected 'active'"),
            ({"version_status": ResourceVersionStatus.ARCHIVED}, "expected 'active'"),
            ({"execution_type": None}, "no execution_type"),
            ({"env_build_status": EnvBuildStatus.BUILDING}, "expected 'runnable'"),
            ({"env_build_status": EnvBuildStatus.BUILD_FAILED}, "expected 'runnable'"),
            ({"registration_status": _RS.PENDING_REVIEW}, "expected 'approved'"),
            ({"registration_status": _RS.REJECTED}, "expected 'approved'"),
            ({"image_review_status": _I.PENDING_IMAGE_CHECK}, "expected 'image_approved'"),
            ({"image_review_status": _I.IMAGE_REJECTED}, "expected 'image_approved'"),
        ],
    )
    def test_each_gate_fails_alone(self, overrides, message):
        resource = _runnable(**overrides)
        with pytest.raises(ValidationError, match=message):
            check_runnable(resource)
        assert not is_runnable(resource)

    @pytest.mark.parametrize(
        ("earlier", "later", "message"),
        [
            (
                {"resource_type": ResourceType.DATASET},
                {"version_status": ResourceVersionStatus.ARCHIVED},
                "not a model or tool",
            ),
            (
                {"version_status": ResourceVersionStatus.ARCHIVED},
                {"execution_type": None},
                "expected 'active'",
            ),
            (
                {"execution_type": None},
                {"env_build_status": EnvBuildStatus.BUILDING},
                "no execution_type",
            ),
            (
                {"env_build_status": EnvBuildStatus.BUILDING},
                {"registration_status": _RS.PENDING_REVIEW},
                "expected 'runnable'",
            ),
            (
                {"registration_status": _RS.PENDING_REVIEW},
                {"image_review_status": _I.PENDING_IMAGE_CHECK},
                "expected 'approved'",
            ),
        ],
    )
    def test_first_failing_gate_wins(self, earlier, later, message):
        with pytest.raises(ValidationError, match=message):
            check_runnable(_runnable(**earlier, **later))


class TestValidateResourceIsActive:
    def test_active_resource_passes(self):
        r = Resource(name="test", resource_type=ResourceType.DATASET, location_uri="s3://x")
        validate_resource_is_active(r)  # Should not raise

    def test_superseded_resource_raises(self):
        r = Resource(
            name="test",
            resource_type=ResourceType.DATASET,
            location_uri="s3://x",
            version_status=ResourceVersionStatus.SUPERSEDED,
        )
        with pytest.raises(ValidationError, match="active"):
            validate_resource_is_active(r)

    def test_archived_resource_raises(self):
        r = Resource(
            name="test",
            resource_type=ResourceType.DATASET,
            location_uri="s3://x",
            version_status=ResourceVersionStatus.ARCHIVED,
        )
        with pytest.raises(ValidationError, match="active"):
            validate_resource_is_active(r)


class TestValidateRegistrationApproved:
    def _resource(self, reg_status):
        return Resource(
            name="test",
            resource_type=ResourceType.MODEL,
            location_uri="s3://x",
            registration_status=reg_status,
        )

    def test_approved_passes(self):
        validate_registration_approved(self._resource(ResourceRegistrationStatus.APPROVED))

    @pytest.mark.parametrize(
        "reg_status",
        [
            ResourceRegistrationStatus.DRAFT,
            ResourceRegistrationStatus.ANNOTATING,
            ResourceRegistrationStatus.ANNOTATION_FAILED,
            ResourceRegistrationStatus.PENDING_REVIEW,
            ResourceRegistrationStatus.REJECTED,
        ],
    )
    def test_non_approved_raises(self, reg_status):
        with pytest.raises(ValidationError, match="approved"):
            validate_registration_approved(self._resource(reg_status))


class TestRegistrationStatusTransition:
    @pytest.mark.parametrize(
        "current,target",
        [
            (_RS.DRAFT, _RS.ANNOTATING),
            (_RS.ANNOTATING, _RS.PENDING_REVIEW),
            (_RS.ANNOTATING, _RS.ANNOTATION_FAILED),
            (_RS.ANNOTATION_FAILED, _RS.ANNOTATING),
            (_RS.PENDING_REVIEW, _RS.APPROVED),
            (_RS.PENDING_REVIEW, _RS.REJECTED),
            (_RS.PENDING_REVIEW, _RS.ANNOTATING),  # re-annotation from review
            (_RS.REJECTED, _RS.ANNOTATING),
            (_RS.REJECTED, _RS.PENDING_REVIEW),
        ],
    )
    def test_legal_transitions(self, current, target):
        validate_registration_status_transition(current, target)  # no raise

    @pytest.mark.parametrize(
        "current,target",
        [
            (_RS.DRAFT, _RS.APPROVED),  # can't skip the workflow
            (_RS.APPROVED, _RS.DRAFT),  # terminal
            (_RS.APPROVED, _RS.PENDING_REVIEW),  # terminal
            (_RS.DRAFT, _RS.PENDING_REVIEW),  # must annotate first
        ],
    )
    def test_illegal_transitions(self, current, target):
        with pytest.raises(InvalidStateTransitionError):
            validate_registration_status_transition(current, target)


class TestValidateImageApprovedIfShipped:
    def test_no_container_passes_regardless_of_status(self):
        r = Resource(name="test", resource_type=ResourceType.MODEL, location_uri="s3://x")
        assert r.containers == []
        validate_image_approved_if_shipped(r)  # Should not raise

    def test_container_and_approved_passes(self):
        r = Resource(
            name="test",
            resource_type=ResourceType.MODEL,
            location_uri="s3://x",
            containers=[Container(kind="docker")],
            image_review_status=ImageReviewStatus.IMAGE_APPROVED,
        )
        validate_image_approved_if_shipped(r)  # Should not raise

    @pytest.mark.parametrize(
        "image_status",
        [
            ImageReviewStatus.NOT_APPLICABLE,
            ImageReviewStatus.PENDING_IMAGE_CHECK,
            ImageReviewStatus.IMAGE_REJECTED,
        ],
    )
    def test_container_and_not_approved_raises(self, image_status):
        r = Resource(
            name="test",
            resource_type=ResourceType.MODEL,
            location_uri="s3://x",
            containers=[Container(kind="docker")],
            image_review_status=image_status,
        )
        with pytest.raises(ValidationError, match="image_approved"):
            validate_image_approved_if_shipped(r)


class TestImageReviewStatusTransition:
    @pytest.mark.parametrize(
        "current,target",
        [
            (_I.NOT_APPLICABLE, _I.PENDING_IMAGE_CHECK),
            (_I.PENDING_IMAGE_CHECK, _I.IMAGE_APPROVED),
            (_I.PENDING_IMAGE_CHECK, _I.IMAGE_REJECTED),
            (_I.IMAGE_APPROVED, _I.PENDING_IMAGE_CHECK),  # resubmitting a replacement image
            (_I.IMAGE_REJECTED, _I.PENDING_IMAGE_CHECK),  # manual resubmission only
        ],
    )
    def test_legal_transitions(self, current, target):
        validate_image_review_status_transition(current, target)  # no raise

    @pytest.mark.parametrize(
        "current,target",
        [
            (_I.NOT_APPLICABLE, _I.IMAGE_APPROVED),  # can't skip submission + review
            (_I.NOT_APPLICABLE, _I.IMAGE_REJECTED),
            (_I.PENDING_IMAGE_CHECK, _I.NOT_APPLICABLE),
            (_I.IMAGE_APPROVED, _I.IMAGE_REJECTED),  # must go through PENDING_IMAGE_CHECK again
            (_I.IMAGE_REJECTED, _I.IMAGE_APPROVED),  # no auto bounceback — must resubmit first
        ],
    )
    def test_illegal_transitions(self, current, target):
        with pytest.raises(InvalidStateTransitionError):
            validate_image_review_status_transition(current, target)


class TestNormalizeTags:
    def test_lowercase(self):
        assert normalize_tags(["FASTA", "CSV"]) == ["csv", "fasta"]

    def test_deduplicate(self):
        assert normalize_tags(["csv", "csv", "CSV"]) == ["csv"]

    def test_sort(self):
        assert normalize_tags(["zebra", "alpha"]) == ["alpha", "zebra"]

    def test_strip_whitespace(self):
        assert normalize_tags([" csv ", " json "]) == ["csv", "json"]

    def test_empty_input(self):
        assert normalize_tags([]) == []

    def test_filter_empty_strings(self):
        assert normalize_tags(["csv", "", "  "]) == ["csv"]


class TestCheckIOSpecHandshake:
    def _make_resource(self, tags: list[str]) -> Resource:
        return Resource(
            name="data",
            resource_type=ResourceType.DATASET,
            location_uri="s3://x",
            format_tags=tags,
        )

    def test_matching_tags(self):
        spec = IOSpec(inputs=(IOSlot(name="in", tags=("csv", "timeseries")),))
        resources = [self._make_resource(["csv", "timeseries", "extra"])]
        check_iospec_handshake(spec, resources)  # Should not raise

    def test_exact_match(self):
        spec = IOSpec(inputs=(IOSlot(name="in", tags=("csv",)),))
        resources = [self._make_resource(["csv"])]
        check_iospec_handshake(spec, resources)

    def test_missing_tag_raises(self):
        spec = IOSpec(inputs=(IOSlot(name="in", tags=("csv", "timeseries")),))
        resources = [self._make_resource(["csv"])]
        with pytest.raises(IOSpecMismatchError, match="in"):
            check_iospec_handshake(spec, resources)

    def test_no_matching_resource_raises(self):
        spec = IOSpec(inputs=(IOSlot(name="in", tags=("fasta",)),))
        resources = [self._make_resource(["csv"])]
        with pytest.raises(IOSpecMismatchError):
            check_iospec_handshake(spec, resources)

    def test_optional_slot_skipped(self):
        spec = IOSpec(inputs=(IOSlot(name="optional_in", tags=("fasta",), required=False),))
        resources = [self._make_resource(["csv"])]
        check_iospec_handshake(spec, resources)  # Should not raise

    def test_slot_with_no_tags_skipped(self):
        spec = IOSpec(inputs=(IOSlot(name="any_data"),))
        resources = [self._make_resource(["csv"])]
        check_iospec_handshake(spec, resources)  # Should not raise

    def test_multiple_resources_one_matches(self):
        spec = IOSpec(inputs=(IOSlot(name="in", tags=("fasta", "viral")),))
        resources = [
            self._make_resource(["csv"]),
            self._make_resource(["fasta", "viral", "spike"]),
        ]
        check_iospec_handshake(spec, resources)

    def test_multiple_slots_all_satisfied(self):
        spec = IOSpec(
            inputs=(
                IOSlot(name="sequences", tags=("fasta",)),
                IOSlot(name="structure", tags=("pdb",)),
            )
        )
        resources = [
            self._make_resource(["fasta", "viral"]),
            self._make_resource(["pdb", "protein"]),
        ]
        check_iospec_handshake(spec, resources)

    def test_multiple_slots_one_unsatisfied(self):
        spec = IOSpec(
            inputs=(
                IOSlot(name="sequences", tags=("fasta",)),
                IOSlot(name="structure", tags=("pdb",)),
            )
        )
        resources = [self._make_resource(["fasta", "viral"])]
        with pytest.raises(IOSpecMismatchError, match="structure"):
            check_iospec_handshake(spec, resources)


class TestValidateRunStatusTransition:
    def test_registered_to_running(self):
        validate_run_status_transition(RunStatus.REGISTERED, RunStatus.RUNNING)

    def test_registered_to_cancelled(self):
        validate_run_status_transition(RunStatus.REGISTERED, RunStatus.CANCELLED)

    def test_running_to_completed(self):
        validate_run_status_transition(RunStatus.RUNNING, RunStatus.COMPLETED)

    def test_running_to_failed(self):
        validate_run_status_transition(RunStatus.RUNNING, RunStatus.FAILED)

    def test_running_to_cancelled(self):
        validate_run_status_transition(RunStatus.RUNNING, RunStatus.CANCELLED)

    def test_completed_to_running_raises(self):
        with pytest.raises(InvalidStateTransitionError):
            validate_run_status_transition(RunStatus.COMPLETED, RunStatus.RUNNING)

    def test_failed_to_running_raises(self):
        with pytest.raises(InvalidStateTransitionError):
            validate_run_status_transition(RunStatus.FAILED, RunStatus.RUNNING)

    def test_cancelled_to_running_raises(self):
        with pytest.raises(InvalidStateTransitionError):
            validate_run_status_transition(RunStatus.CANCELLED, RunStatus.RUNNING)

    def test_registered_to_completed_raises(self):
        with pytest.raises(InvalidStateTransitionError):
            validate_run_status_transition(RunStatus.REGISTERED, RunStatus.COMPLETED)

    def test_all_terminal_states_reject_transitions(self):
        terminal = [RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED]
        for current in terminal:
            for target in RunStatus:
                if target != current:
                    with pytest.raises(InvalidStateTransitionError):
                        validate_run_status_transition(current, target)
