from fastapi import HTTPException
import pytest

from studio.pins import validate_pins


def test_empty_pins():
    with pytest.raises(HTTPException) as ei:
        validate_pins([])
    assert ei.value.status_code == 400
    assert ei.value.detail["error"] == "bad_request"
    assert ei.value.detail["message"] == "Pin a Knowledge folder first."


def test_public_sfc_rejected_private_sfc_ok():
    with pytest.raises(HTTPException):
        validate_pins([{"library": "public", "path": "sfc"}])
    assert validate_pins([{"library": "private", "path": "sfc/testing2"}])


def test_studio_segment_rejected():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "private", "path": "notes/studio/x"}])
    assert ei.value.detail["error"] == "bad_path"


def test_missing_or_non_list_pins():
    for pins in (None, {}, "notes"):
        with pytest.raises(HTTPException) as ei:
            validate_pins(pins)
        assert ei.value.detail["error"] == "bad_request"
        assert ei.value.detail["message"] == "Pin a Knowledge folder first."


def test_private_studio_root_rejected():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "private", "path": "studio"}])
    assert ei.value.status_code == 400
    assert ei.value.detail["error"] == "bad_path"
    assert ei.value.detail["message"] == "Studio artifacts cannot be used as sources."


def test_public_nested_sfc_rejected():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "public", "path": "guides/sfc/x"}])
    assert ei.value.detail["error"] == "bad_path"
    assert ei.value.detail["message"] == "Invalid path"


def test_dotdot_rejected():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "private", "path": "../x"}])
    assert ei.value.status_code == 400
    assert ei.value.detail["error"] == "bad_path"
    assert ei.value.detail["message"] == "Invalid path"


def test_backslash_and_dot_segment_rejected():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "private", "path": r"notes\secret"}])
    assert ei.value.detail["error"] == "bad_path"
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "private", "path": "notes/./x"}])
    assert ei.value.detail["error"] == "bad_path"


def test_path_too_long_rejected():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "private", "path": "a" * 501}])
    assert ei.value.detail["error"] == "bad_path"
    assert ei.value.detail["message"] == "Invalid path"


def test_bad_library():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "shared", "path": "notes"}])
    assert ei.value.status_code == 400
    assert ei.value.detail["error"] == "bad_request"
    assert ei.value.detail["message"] == "library must be private or public"


def test_empty_path():
    with pytest.raises(HTTPException) as ei:
        validate_pins([{"library": "private", "path": "  "}])
    assert ei.value.detail["error"] == "bad_request"
    assert ei.value.detail["message"] == "path is required"


def test_more_than_five_pins():
    pins = [{"library": "private", "path": f"n{n}"} for n in range(1, 7)]
    with pytest.raises(HTTPException) as ei:
        validate_pins(pins)
    assert ei.value.status_code == 400
    assert ei.value.detail["error"] == "bad_request"
    assert ei.value.detail["message"] == "You can pin up to 5 folders or files."


def test_five_pins_and_normalization_ok():
    pins = validate_pins(
        [
            {"library": "private", "path": "sfc/testing2"},
            {"library": "private", "path": "/notes/"},
            {"library": "public", "path": "guides"},
            {"library": "private", "path": "a"},
            {"library": "private", "path": "b"},
        ]
    )
    assert pins[1] == {"library": "private", "path": "notes"}
    assert len(pins) == 5
