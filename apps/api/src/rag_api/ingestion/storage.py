"""Private S3 adapter; callers must authorize content before reading."""
import boto3
from botocore.config import Config

from rag_api.settings import get_settings


def get_s3_client():
    settings = get_settings().object_store
    return boto3.client('s3', endpoint_url=settings.endpoint_url,
                        aws_access_key_id=settings.access_key,
                        aws_secret_access_key=settings.secret_key.get_secret_value(),
                        region_name=settings.region,
                        config=Config(connect_timeout=5, read_timeout=15, retries={'max_attempts': 2}))


def put_original(key: str, data: bytes, content_type='application/octet-stream'):
    get_s3_client().put_object(Bucket=get_settings().object_store.bucket,
                             Key=key, Body=data, ContentType=content_type)


def delete_version_objects(key: str):
    store = get_s3_client()
    bucket = get_settings().object_store.bucket
    pages = store.get_paginator('list_objects_v2')
    for page in pages.paginate(Bucket=bucket, Prefix=f'{key}.parsed.'):
        for artifact in page.get('Contents', []):
            store.delete_object(Bucket=bucket, Key=artifact['Key'])
    store.delete_object(Bucket=bucket, Key=key)


def read_original(key: str) -> bytes:
    response = get_s3_client().get_object(Bucket=get_settings().object_store.bucket, Key=key)
    try:
        limit = get_settings().upload_max_bytes
        data = response['Body'].read(limit + 1)
        if len(data) > limit:
            raise ValueError('document_too_large')
        return data
    finally:
        response['Body'].close()
