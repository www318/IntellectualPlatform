"""S3-compatible object storage adapter for RustFS.

Presigned URLs use the public endpoint so browsers can reach RustFS. API-side
object operations use the internal endpoint when running in Compose.
"""
from __future__ import annotations

import os
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def _client(endpoint: str):
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=os.getenv("IPX_S3_REGION", "us-east-1"),
        aws_access_key_id=os.getenv("RUSTFS_ACCESS_KEY", "ipx-local"),
        aws_secret_access_key=os.getenv("RUSTFS_SECRET_KEY", "local-development-only-change-me"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


@lru_cache(maxsize=1)
def internal_client():
    return _client(os.getenv("IPX_S3_INTERNAL_ENDPOINT", os.getenv("IPX_S3_ENDPOINT", "http://localhost:9000")))


@lru_cache(maxsize=1)
def public_client():
    return _client(os.getenv("IPX_S3_PUBLIC_ENDPOINT", "http://localhost:9000"))


def bucket_name() -> str:
    return os.getenv("IPX_S3_BUCKET", "ipx-documents")


def ensure_bucket() -> None:
    client = internal_client()
    bucket = bucket_name()
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", ""))
        if code not in {"404", "NoSuchBucket", "NotFound"}:
            raise
        try:
            client.create_bucket(Bucket=bucket)
        except ClientError as create_error:
            if str(create_error.response.get("Error", {}).get("Code", "")) not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                raise
def presign_put(key: str, media_type: str, checksum: str, expires: int = 900) -> str:
    return public_client().generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket_name(), "Key": key, "ContentType": media_type, "Metadata": {"sha256": checksum}},
        ExpiresIn=expires,
    )


def head_object(key: str):
    return internal_client().head_object(Bucket=bucket_name(), Key=key)


def read_object(key: str) -> bytes:
    return internal_client().get_object(Bucket=bucket_name(), Key=key)["Body"].read()


def delete_object(key: str) -> None:
    if key:
        internal_client().delete_object(Bucket=bucket_name(), Key=key)


def presign_get(key: str, filename: str, expires: int = 900, *, inline: bool = False) -> str:
    from urllib.parse import quote

    disposition = f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(filename)}"
    return public_client().generate_presigned_url(
        "get_object", Params={"Bucket": bucket_name(), "Key": key, "ResponseContentDisposition": disposition}, ExpiresIn=expires
    )
