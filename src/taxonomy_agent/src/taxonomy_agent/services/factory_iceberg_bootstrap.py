"""Idempotent operational bootstrap for the local Factory Polaris catalog and SeaweedFS bucket."""

import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError
import httpx

from taxonomy_agent.services.factory_iceberg_store import FactoryIcebergConfig


class FactoryLakeBootstrap:
    """Create or verify only the service-owned local catalog, grants and bucket."""

    def __init__(self, config: FactoryIcebergConfig, *, client: httpx.Client | None = None) -> None:
        self._config = config
        self._client = client or httpx.Client(timeout=30)
        rest = config.rest_uri.rstrip("/")
        if not rest.endswith("/api/catalog"):
            raise ValueError("factory_iceberg_config_invalid")
        self._management_url = f"{rest.removesuffix('/api/catalog')}/api/management/v1"
        self._headers: dict[str, str] = {}

    def _authenticate(self) -> None:
        client_id, separator, client_secret = self._config.credential.partition(":")
        if not separator or not client_id or not client_secret:
            raise ValueError("factory_iceberg_config_invalid")
        response = self._client.post(
            self._config.oauth2_server_uri,
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": "PRINCIPAL_ROLE:ALL",
            },
        )
        response.raise_for_status()
        self._headers = {"Authorization": f"Bearer {response.json()['access_token']}"}

    def _request(self, method: str, path: str, body: dict, *, conflict_ok: bool = False) -> httpx.Response:
        response = self._client.request(
            method,
            f"{self._management_url}/{path}",
            headers=self._headers,
            json=body,
        )
        if conflict_ok and response.status_code == 409:
            return response
        response.raise_for_status()
        return response

    def _catalog_payload(self) -> dict:
        config = self._config
        return {
            "catalog": {
                "name": config.warehouse,
                "type": "INTERNAL",
                "readOnly": False,
                "properties": {"default-base-location": config.warehouse_uri},
                "storageConfigInfo": {
                    "storageType": "S3",
                    "allowedLocations": [f"{config.warehouse_uri.rstrip('/')}/"],
                    "endpoint": config.s3_endpoint,
                    "endpointInternal": config.s3_endpoint,
                    "pathStyleAccess": True,
                    "stsUnavailable": True,
                    "region": config.s3_region,
                },
            },
        }

    def _validate_existing_catalog(self) -> None:
        expected = self._catalog_payload()["catalog"]
        response = self._request("GET", f"catalogs/{self._config.warehouse}", {})
        body = response.json()
        actual = body.get("catalog", body)
        if actual.get("name") != expected["name"] or actual.get("type") != expected["type"]:
            raise ValueError("factory_iceberg_config_invalid")
        if actual.get("properties", {}).get("default-base-location") != expected["properties"]["default-base-location"]:
            raise ValueError("factory_iceberg_config_invalid")
        expected_storage = expected["storageConfigInfo"]
        actual_storage = actual.get("storageConfigInfo", {})
        for key, value in expected_storage.items():
            if actual_storage.get(key) != value:
                raise ValueError("factory_iceberg_config_invalid")

    def _ensure_bucket(self) -> None:
        bucket = self._config.warehouse_uri.removeprefix("s3://").split("/")[0]
        client = boto3.client(
            "s3",
            endpoint_url=self._config.s3_endpoint,
            aws_access_key_id=self._config.s3_access_key_id,
            aws_secret_access_key=self._config.s3_secret_access_key,
            region_name=self._config.s3_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        try:
            client.create_bucket(Bucket=bucket)
        except ClientError:
            client.head_bucket(Bucket=bucket)

    def _wait_ready(self) -> None:
        """Tolerate only transient container-restart races, never configuration or authorization failures."""
        deadline = time.monotonic() + 180
        while True:
            try:
                self._ensure_bucket()
                self._authenticate()
                return
            except (
                EndpointConnectionError,
                ConnectTimeoutError,
                httpx.ConnectError,
                httpx.ConnectTimeout,
                httpx.ReadError,
                httpx.ReadTimeout,
            ):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1)

    def ensure(self) -> dict:
        """Complete idempotent setup or fail before Taxonomy becomes ready."""
        self._wait_ready()
        payload = self._catalog_payload()
        created = self._request("POST", "catalogs", payload, conflict_ok=True)
        if created.status_code == 409:
            self._validate_existing_catalog()
        self._request("POST", "principal-roles", {
            "principalRole": {"name": "factory_runtime_role", "properties": {}},
        }, conflict_ok=True)
        self._request("POST", f"catalogs/{self._config.warehouse}/catalog-roles", {
            "catalogRole": {"name": "factory_runtime_content", "properties": {}},
        }, conflict_ok=True)
        self._request("PUT", "principals/root/principal-roles", {
            "principalRole": {"name": "factory_runtime_role"},
        })
        self._request("PUT", f"principal-roles/factory_runtime_role/catalog-roles/{self._config.warehouse}", {
            "catalogRole": {"name": "factory_runtime_content"},
        })
        self._request("PUT", f"catalogs/{self._config.warehouse}/catalog-roles/factory_runtime_content/grants", {
            "type": "catalog",
            "privilege": "CATALOG_MANAGE_CONTENT",
        })
        return {
            "ok": True,
            "catalog": self._config.warehouse,
            "warehouse_uri": self._config.warehouse_uri,
            "principal_role": "factory_runtime_role",
            "catalog_role": "factory_runtime_content",
        }

    def close(self) -> None:
        self._client.close()
