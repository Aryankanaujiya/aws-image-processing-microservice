"""Unit tests for the event-driven image processing Lambda handler."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image, ImageChops

# Ensure src/ is importable regardless of test runner working directory.
SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import handler  # noqa: E402


def _make_jpeg_with_exif(width: int = 1600, height: int = 1200) -> bytes:
    """Create a sample JPEG image embedding EXIF camera & GPS-like tags."""
    img = Image.new("RGB", (width, height), color=(32, 110, 180))
    exif = Image.Exif()
    exif[0x010F] = "Canon"  # Make
    exif[0x0110] = "EOS R5"  # Model
    exif[0x0131] = "TestCameraSoftware"  # Software

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95, exif=exif.tobytes())
    return buf.getvalue()


def _make_sqs_event(message_id: str, body: dict) -> dict:
    """Build a minimal SQS Lambda event payload."""
    return {
        "Records": [
            {
                "messageId": message_id,
                "body": json.dumps(body),
            }
        ]
    }


@pytest.fixture(autouse=True)
def _lambda_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure required Lambda environment variables and reset cached clients."""
    monkeypatch.setenv("PROCESSED_BUCKET", "test-processed-bucket")
    monkeypatch.setenv("DYNAMODB_TABLE", "ImageMetadata")
    monkeypatch.setenv("MAX_DIMENSION", "800")
    monkeypatch.setenv("WATERMARK_TEXT", "Processed by AWS Serverless")
    handler._s3_client = None
    handler._dynamodb_resource = None


def test_valid_image_produces_webp_thumbnail_strips_exif_and_watermarks() -> None:
    """Valid upload generates resized WebP + 200x200 thumbnail, strips EXIF, and applies watermark."""
    raw_bytes = _make_jpeg_with_exif(1600, 1200)
    with Image.open(io.BytesIO(raw_bytes)) as src_img:
        assert len(src_img.getexif()) > 0

    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(raw_bytes)}

    mock_table = MagicMock()
    mock_ddb = MagicMock()
    mock_ddb.Table.return_value = mock_table

    event = _make_sqs_event(
        "msg-valid-1",
        {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "test-raw-bucket"},
                        "object": {"key": "uploads/landscape-photo.jpg"},
                    }
                }
            ]
        },
    )

    with (
        patch.object(handler, "_get_s3_client", return_value=mock_s3),
        patch.object(handler, "_get_dynamodb_table", return_value=mock_table),
    ):
        result = handler.lambda_handler(event, None)

    assert result == {"batchItemFailures": []}
    mock_s3.get_object.assert_called_once_with(
        Bucket="test-raw-bucket",
        Key="uploads/landscape-photo.jpg",
    )
    assert mock_s3.put_object.call_count == 2

    uploads = {
        call.kwargs["Key"]: call.kwargs for call in mock_s3.put_object.call_args_list
    }
    assert "processed/landscape-photo.webp" in uploads
    assert "thumbnails/landscape-photo.jpg" in uploads

    webp_call = uploads["processed/landscape-photo.webp"]
    assert webp_call["Bucket"] == "test-processed-bucket"
    assert webp_call["ContentType"] == "image/webp"

    with Image.open(io.BytesIO(webp_call["Body"])) as webp_img:
        assert webp_img.format == "WEBP"
        assert webp_img.size == (800, 600)
        assert len(webp_img.getexif()) == 0
        assert "exif" not in webp_img.info

        # Confirm bottom-right corner contains watermark pixels differing from solid base color.
        unwatermarked = Image.new("RGB", (800, 600), color=(32, 110, 180))
        corner_box = (550, 550, 800, 600)
        diff = ImageChops.difference(
            webp_img.convert("RGB").crop(corner_box),
            unwatermarked.crop(corner_box),
        )
        assert diff.getbbox() is not None

    thumb_call = uploads["thumbnails/landscape-photo.jpg"]
    assert thumb_call["Bucket"] == "test-processed-bucket"
    assert thumb_call["ContentType"] == "image/jpeg"

    with Image.open(io.BytesIO(thumb_call["Body"])) as thumb_img:
        assert thumb_img.format == "JPEG"
        assert thumb_img.size == (200, 200)
        assert len(thumb_img.getexif()) == 0

    mock_table.put_item.assert_called_once()
    item = mock_table.put_item.call_args.kwargs["Item"]
    assert item["sourceBucket"] == "test-raw-bucket"
    assert item["sourceKey"] == "uploads/landscape-photo.jpg"
    assert item["processedKey"] == "processed/landscape-photo.webp"
    assert item["thumbnailKey"] == "thumbnails/landscape-photo.jpg"
    assert item["processedSizeBytes"] == len(webp_call["Body"])
    assert item["thumbnailSizeBytes"] == len(thumb_call["Body"])
    assert item["originalDimensions"] == "1600x1200"
    assert item["processedDimensions"] == "800x600"
    assert item["thumbnailDimensions"] == "200x200"
    assert item["format"] == "WEBP"
    assert item["exifStripped"] is True
    assert item["watermarked"] is True
    assert item["status"] == "PROCESSED"


def test_corrupted_image_returns_batch_item_failure() -> None:
    """Corrupted or non-image payloads log an error and return messageId in batchItemFailures."""
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(b"not an image")}
    mock_table = MagicMock()

    event = _make_sqs_event(
        "msg-corrupt-42",
        {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "test-raw-bucket"},
                        "object": {"key": "uploads/corrupt.jpg"},
                    }
                }
            ]
        },
    )

    with (
        patch.object(handler, "_get_s3_client", return_value=mock_s3),
        patch.object(handler, "_get_dynamodb_table", return_value=mock_table),
    ):
        result = handler.lambda_handler(event, None)

    assert result == {"batchItemFailures": [{"itemIdentifier": "msg-corrupt-42"}]}
    mock_s3.put_object.assert_not_called()
    mock_table.put_item.assert_not_called()


def test_s3_test_event_is_safely_ignored() -> None:
    """S3 notification setup s3:TestEvent payloads are ignored with zero failures."""
    mock_s3 = MagicMock()
    mock_table = MagicMock()

    event = _make_sqs_event(
        "msg-test-event",
        {
            "Service": "Amazon S3",
            "Event": "s3:TestEvent",
            "Time": "2026-01-01T00:00:00.000Z",
            "Bucket": "test-raw-bucket",
        },
    )

    with (
        patch.object(handler, "_get_s3_client", return_value=mock_s3),
        patch.object(handler, "_get_dynamodb_table", return_value=mock_table),
    ):
        result = handler.lambda_handler(event, None)

    assert result == {"batchItemFailures": []}
    mock_s3.get_object.assert_not_called()
    mock_s3.put_object.assert_not_called()
    mock_table.put_item.assert_not_called()


def test_url_encoded_s3_keys_are_properly_decoded() -> None:
    """URL-encoded S3 object keys (e.g. '+' and '%20') are decoded before S3 fetch and persistence."""
    raw_bytes = _make_jpeg_with_exif(1000, 1000)

    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(raw_bytes)}
    mock_table = MagicMock()

    event = _make_sqs_event(
        "msg-encoded-key",
        {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "test-raw-bucket"},
                        "object": {"key": "uploads/my+test+photo%201.jpg"},
                    }
                }
            ]
        },
    )

    with (
        patch.object(handler, "_get_s3_client", return_value=mock_s3),
        patch.object(handler, "_get_dynamodb_table", return_value=mock_table),
    ):
        result = handler.lambda_handler(event, None)

    assert result == {"batchItemFailures": []}
    mock_s3.get_object.assert_called_once_with(
        Bucket="test-raw-bucket",
        Key="uploads/my test photo 1.jpg",
    )

    uploads = {
        call.kwargs["Key"] for call in mock_s3.put_object.call_args_list
    }
    assert uploads == {
        "processed/my test photo 1.webp",
        "thumbnails/my test photo 1.jpg",
    }

    item = mock_table.put_item.call_args.kwargs["Item"]
    assert item["sourceKey"] == "uploads/my test photo 1.jpg"
    assert item["processedKey"] == "processed/my test photo 1.webp"
    assert item["thumbnailKey"] == "thumbnails/my test photo 1.jpg"
