"""Environment settings, independent of Collector and Langfuse credentials."""

import math
import os
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    collector_endpoint: str = "http://bridge:4318/v1/traces"
    collector_health_url: str = "http://bridge:13133/"
    max_request_bytes: int = 1024 * 1024
    max_in_flight: int = 16
    request_timeout: float = 30.0
    cloud_auth_service: str = ""
    cloud_auth_path: str = "/apiextension/api/agentdata/data/auth"
    cloud_auth_timeout: float = 3.0
    nacos_enabled: bool = False
    nacos_address: str = ""
    nacos_namespace: str = "test"
    nacos_group: str = "DEFAULT_GROUP"
    nacos_service_name: str = "langfuse-otlp-bridge"
    nacos_ip: str = ""
    nacos_port: int = 8443

    def __post_init__(self) -> None:
        for value in (self.collector_endpoint, self.collector_health_url):
            url = urlsplit(value)
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
            ):
                raise ValueError("Collector URLs must be HTTP(S) URLs without credentials or query")
        if urlsplit(self.collector_endpoint).path != "/v1/traces":
            raise ValueError("Collector endpoint must use /v1/traces")
        if self.max_request_bytes <= 0 or self.max_in_flight <= 0:
            raise ValueError("Request size and concurrency limits must be positive")
        if not math.isfinite(self.request_timeout) or self.request_timeout <= 0:
            raise ValueError("Request timeout must be finite and positive")
        if not math.isfinite(self.cloud_auth_timeout) or self.cloud_auth_timeout <= 0:
            raise ValueError("Cloud auth timeout must be finite and positive")
        if self.cloud_auth_service and (
            not self.nacos_address.strip()
            or not self.cloud_auth_path.startswith("/")
            or "?" in self.cloud_auth_path
            or "#" in self.cloud_auth_path
        ):
            raise ValueError("Cloud auth needs a Nacos address and an absolute HTTP path")
        if self.nacos_enabled and (
            not all(
                value.strip()
                for value in (
                    self.nacos_address,
                    self.nacos_namespace,
                    self.nacos_group,
                    self.nacos_service_name,
                    self.nacos_ip,
                )
            )
            or not 1 <= self.nacos_port <= 65535
        ):
            raise ValueError(
                "Enabled Nacos registration needs address, namespace, group, name, IP, port"
            )

    @classmethod
    def from_env(cls) -> "Settings":
        enabled = os.getenv("NACOS_REGISTER_ENABLED", "false").lower()
        if enabled not in {"true", "false"}:
            raise ValueError("NACOS_REGISTER_ENABLED must be true or false")
        return cls(
            collector_endpoint=os.getenv("BRIDGE_COLLECTOR_ENDPOINT", cls.collector_endpoint),
            collector_health_url=os.getenv("BRIDGE_COLLECTOR_HEALTH_URL", cls.collector_health_url),
            max_request_bytes=int(
                os.getenv("BRIDGE_MAX_REQUEST_BYTES", str(cls.max_request_bytes))
            ),
            max_in_flight=int(os.getenv("BRIDGE_MAX_IN_FLIGHT", str(cls.max_in_flight))),
            request_timeout=float(os.getenv("BRIDGE_REQUEST_TIMEOUT", str(cls.request_timeout))),
            cloud_auth_service=os.getenv("BRIDGE_CLOUD_AUTH_SERVICE", ""),
            cloud_auth_path=os.getenv("BRIDGE_CLOUD_AUTH_PATH", cls.cloud_auth_path),
            cloud_auth_timeout=float(
                os.getenv("BRIDGE_CLOUD_AUTH_TIMEOUT", str(cls.cloud_auth_timeout))
            ),
            nacos_enabled=enabled == "true",
            nacos_address=os.getenv("NACOS_ADDRESS", ""),
            nacos_namespace=os.getenv("NACOS_NAMESPACE", cls.nacos_namespace),
            nacos_group=os.getenv("NACOS_GROUP", cls.nacos_group),
            nacos_service_name=os.getenv("NACOS_SERVICE_NAME", cls.nacos_service_name),
            nacos_ip=os.getenv("NACOS_IP", ""),
            nacos_port=int(os.getenv("NACOS_PORT", str(cls.nacos_port))),
        )
