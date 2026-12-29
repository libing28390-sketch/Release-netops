"""Nexora Python SDK — zero-dependency client for Open API v1 and Platform APIs."""
from .errors import NexoraAPIError
from .open_client import NexoraOpenClient
from .platform_client import NexoraClient
from .transport import APIResponse

__version__ = "1.0.0"

__all__ = [
    "APIResponse",
    "NexoraAPIError",
    "NexoraClient",
    "NexoraOpenClient",
    "__version__",
]
