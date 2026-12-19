"""Gunicorn worker configuration for Orbit's reverse-proxy prefix."""
import os

from uvicorn_worker import UvicornWorker


class OrbitWorker(UvicornWorker):
    CONFIG_KWARGS = {
        **UvicornWorker.CONFIG_KWARGS,
        "root_path": os.getenv("ORBIT_ROOT_PATH", ""),
    }
