"""One explicit private configuration shared by API, workers and migration CLI."""
import json
import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class MySQLSettings(BaseModel):
    host: str
    port: int = 3306
    database: str
    user: str
    password: SecretStr


class ObjectStoreSettings(BaseModel):
    endpoint_url: str
    bucket: str
    access_key: str
    secret_key: SecretStr
    region: str = 'us-east-1'


class RetrievalSettings(BaseModel):
    embedding_ollama: bool = False
    embedding_url: str
    embedding_api_key: SecretStr | None = None
    embedding_timeout_seconds: int = Field(default=25, ge=1, le=300)
    model: str
    model_revision: str
    dimensions: int = Field(gt=0)
    max_tokens: int = Field(default=4096, gt=0)
    qdrant_url: str
    qdrant_api_key: SecretStr | None = None
    collection: str = Field(pattern=r'^[a-zA-Z0-9_-]+$')


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mysql: MySQLSettings
    redis_url: str
    object_store: ObjectStoreSettings
    cookie_secure: bool = True
    allowed_origins: list[str] = Field(default_factory=list)
    upload_max_bytes: int = 50 * 1024 * 1024
    parsing_timeout_seconds: int = 60
    document_parser_command: list[str] | None = None
    structured_parser_memory_bytes: int = Field(default=2 * 1024**3, gt=0)
    retrieval: RetrievalSettings | None = None
    model_encryption_key: SecretStr | None = None
    document_retention_days: int = Field(default=30, ge=1, le=3650)
    customer_service_kb_ids: set[str] = Field(default_factory=set)


@lru_cache
def get_settings() -> Settings:
    path = Path(os.environ.get('RAG_CONFIG_FILE', '.local/app.json'))
    return Settings.model_validate(json.loads(path.read_text(encoding='utf-8-sig')))
