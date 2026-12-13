"""AWS Lambda handler for event-driven image processing and metadata persistence."""

from __future__ import annotations

import io
import json
import logging
import os
import posixpath
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any

import boto3
from PIL import Image, ImageDraw, ImageFont, ImageOps

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_s3_client = None
_dynamodb_resource = None

DEFAULT_WATERMARK_TEXT = "Processed by AWS Serverless"
THUMBNAIL_SIZE = (200, 200)


def _get_s3_client():
    """Return a cached boto3 S3 client for connection reuse across warm invocations."""
    global _s3_client
    if _s3_client is None:
        _s3_client = boto3.client("s3")
    return _s3_client


def _get_dynamodb_table(table_name: str):
    """Return a DynamoDB Table handle using a cached boto3 resource."""
    global _dynamodb_resource
    if _dynamodb_resource is None:
        _dynamodb_resource = boto3.resource("dynamodb")
    return _dynamodb_resource.Table(table_name)


def _to_rgb(img: Image.Image) -> Image.Image:
    """Convert any image mode (including RGBA/LA/P) cleanly to opaque RGB."""
    if img.mode == "RGB":
        return img
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba_img = img.convert("RGBA")
        background = Image.new("RGB", rgba_img.size, (255, 255, 255))
        background.paste(rgba_img, mask=rgba_img.split()[3])
        return background
    return img.convert("RGB")


def _strip_exif_and_normalize(opened_img: Image.Image) -> Image.Image:
    """Apply EXIF orientation, normalize color mode, and strip all EXIF/GPS metadata."""
    transposed = ImageOps.exif_transpose(opened_img)
    if transposed.mode in ("RGBA", "LA") or (
        transposed.mode == "P" and "transparency" in transposed.info
    ):
        normalized = transposed.convert("RGBA")
    elif transposed.mode != "RGB":
        normalized = transposed.convert("RGB")
    else:
        normalized = transposed

    # Rebuilding from raw pixel bytes removes EXIF, GPS, XMP, and ICC metadata.
    return Image.frombytes(normalized.mode, normalized.size, normalized.tobytes())


def _apply_watermark(img: Image.Image, watermark_text: str) -> Image.Image:
    """Render a subtle semi-transparent watermark in the bottom-right corner."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), watermark_text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    pad = max(8, min(base.width, base.height) // 40)

    x = max(4, base.width - text_w - pad)
    y = max(4, base.height - text_h - pad)

    # Draw subtle dark drop-shadow for contrast on light backgrounds, then white text.
    draw.text((x + 1, y + 1), watermark_text, font=font, fill=(0, 0, 0, 128))
    draw.text((x, y), watermark_text, font=font, fill=(255, 255, 255, 180))

    watermarked = Image.alpha_composite(base, overlay)
    return watermarked if img.mode == "RGBA" else watermarked.convert("RGB")


def _process_image_bytes(
    raw_bytes: bytes,
    max_dimension: int,
    watermark_text: str = DEFAULT_WATERMARK_TEXT,
) -> tuple[bytes, bytes, dict[str, Any]]:
    """Decode, strip EXIF, watermark, and encode WebP + 200x200 JPEG thumbnail in memory."""
    with Image.open(io.BytesIO(raw_bytes)) as opened_img:
        opened_img.load()
        clean_img = _strip_exif_and_normalize(opened_img)
        original_width, original_height = clean_img.size

        # Variant 1: Resized WebP main image with corner watermark
        main_img = clean_img.copy()
        main_img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
        processed_width, processed_height = main_img.size
        main_img = _apply_watermark(main_img, watermark_text)

        webp_buffer = io.BytesIO()
        main_img.save(webp_buffer, format="WEBP", quality=85, method=4)
        webp_bytes = webp_buffer.getvalue()

        # Variant 2: Center-cropped 200x200 square JPEG thumbnail
        thumb_img = ImageOps.fit(
            clean_img,
            THUMBNAIL_SIZE,
            method=Image.Resampling.LANCZOS,
        )
        thumb_rgb = _to_rgb(thumb_img)
        thumb_buffer = io.BytesIO()
        thumb_rgb.save(thumb_buffer, format="JPEG", quality=85, optimize=True)
        thumb_bytes = thumb_buffer.getvalue()

    stats = {
        "originalSizeBytes": len(raw_bytes),
        "processedSizeBytes": len(webp_bytes),
        "thumbnailSizeBytes": len(thumb_bytes),
        "originalDimensions": f"{original_width}x{original_height}",
        "processedDimensions": f"{processed_width}x{processed_height}",
        "thumbnailDimensions": f"{THUMBNAIL_SIZE[0]}x{THUMBNAIL_SIZE[1]}",
        "format": "WEBP",
        "exifStripped": True,
        "watermarked": True,
    }
    return webp_bytes, thumb_bytes, stats


def _process_s3_record(
    s3_record: dict[str, Any],
    processed_bucket: str,
    dynamodb_table_name: str,
    max_dimension: int,
    watermark_text: str = DEFAULT_WATERMARK_TEXT,
) -> None:
    """Download a raw S3 object, generate WebP + thumbnail variants, and save metadata."""
    source_bucket = s3_record["s3"]["bucket"]["name"]
    raw_key = s3_record["s3"]["object"]["key"]
    source_key = urllib.parse.unquote_plus(raw_key)

    if source_key.endswith("/"):
        logger.info("Skipping folder placeholder key: s3://%s/%s", source_bucket, source_key)
        return

    filename = posixpath.basename(source_key)
    if not filename:
        raise ValueError(f"Unable to derive filename from S3 key: {source_key!r}")

    stem = posixpath.splitext(filename)[0] or filename
    processed_key = f"processed/{stem}.webp"
    thumbnail_key = f"thumbnails/{stem}.jpg"

    s3_client = _get_s3_client()
    logger.info("Downloading s3://%s/%s", source_bucket, source_key)
    response = s3_client.get_object(Bucket=source_bucket, Key=source_key)
    raw_bytes = response["Body"].read()

    webp_bytes, thumb_bytes, stats = _process_image_bytes(
        raw_bytes=raw_bytes,
        max_dimension=max_dimension,
        watermark_text=watermark_text,
    )

    logger.info(
        "Uploading WebP (%s, %d bytes) to s3://%s/%s and thumbnail (%s, %d bytes) to s3://%s/%s",
        stats["processedDimensions"],
        stats["processedSizeBytes"],
        processed_bucket,
        processed_key,
        stats["thumbnailDimensions"],
        stats["thumbnailSizeBytes"],
        processed_bucket,
        thumbnail_key,
    )
    s3_client.put_object(
        Bucket=processed_bucket,
        Key=processed_key,
        Body=webp_bytes,
        ContentType="image/webp",
    )
    s3_client.put_object(
        Bucket=processed_bucket,
        Key=thumbnail_key,
        Body=thumb_bytes,
        ContentType="image/jpeg",
    )

    image_id = str(uuid.uuid4())
    metadata_item = {
        "imageId": image_id,
        "sourceBucket": source_bucket,
        "sourceKey": source_key,
        "processedKey": processed_key,
        "thumbnailKey": thumbnail_key,
        "originalSizeBytes": stats["originalSizeBytes"],
        "processedSizeBytes": stats["processedSizeBytes"],
        "thumbnailSizeBytes": stats["thumbnailSizeBytes"],
        "originalDimensions": stats["originalDimensions"],
        "processedDimensions": stats["processedDimensions"],
        "thumbnailDimensions": stats["thumbnailDimensions"],
        "format": stats["format"],
        "exifStripped": stats["exifStripped"],
        "watermarked": stats["watermarked"],
        "status": "PROCESSED",
        "processedAt": datetime.now(timezone.utc).isoformat(),
    }

    table = _get_dynamodb_table(dynamodb_table_name)
    table.put_item(Item=metadata_item)
    logger.info("Saved metadata item %s to DynamoDB table %s", image_id, dynamodb_table_name)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, list[dict[str, str]]]:
    """Process an SQS batch of S3 event notifications with partial batch failure reporting."""
    processed_bucket = os.environ["PROCESSED_BUCKET"]
    dynamodb_table_name = os.environ["DYNAMODB_TABLE"]
    max_dimension = int(os.environ.get("MAX_DIMENSION", "800"))
    watermark_text = os.environ.get("WATERMARK_TEXT") or DEFAULT_WATERMARK_TEXT

    batch_item_failures: list[dict[str, str]] = []

    for record in event.get("Records", []):
        message_id = record.get("messageId", "unknown")
        try:
            body = json.loads(record["body"])

            if body.get("Event") == "s3:TestEvent":
                logger.info("Ignoring s3:TestEvent payload for messageId=%s", message_id)
                continue

            s3_records = body.get("Records", [])
            if not s3_records:
                logger.warning("No S3 records found in SQS messageId=%s; skipping", message_id)
                continue

            for s3_record in s3_records:
                _process_s3_record(
                    s3_record=s3_record,
                    processed_bucket=processed_bucket,
                    dynamodb_table_name=dynamodb_table_name,
                    max_dimension=max_dimension,
                    watermark_text=watermark_text,
                )
        except Exception:
            logger.exception("Failed to process SQS messageId=%s", message_id)
            batch_item_failures.append({"itemIdentifier": message_id})

    return {"batchItemFailures": batch_item_failures}
