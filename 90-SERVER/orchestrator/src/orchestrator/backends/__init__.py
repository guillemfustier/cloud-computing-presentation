from ..config import Settings
from .base import Backend


def make_backend(settings: Settings) -> Backend:
    if settings.backend == "mock":
        from .mock_backend import MockBackend

        return MockBackend(startup_s=settings.mock_startup_s)
    from .docker_backend import DockerBackend

    return DockerBackend(settings)
