"""Limit browser access to the configured loopback frontend origins."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.middleware.cors import CORSMiddleware


def loopback_origins(port: int) -> set[str]:
    suffix = "" if port == 80 else f":{port}"
    return {f"http://localhost{suffix}", f"http://127.0.0.1{suffix}"}


class LocalFrontendCORS(CORSMiddleware):
    def __init__(self, app, *, marker: Path | None, **kwargs):
        super().__init__(app, **kwargs)
        self.marker = marker

    def is_allowed_origin(self, origin: str) -> bool:
        if super().is_allowed_origin(origin):
            return True
        if self.marker is None or not origin.startswith(("http://localhost", "http://127.0.0.1")):
            return False
        try:
            # The frontend may be relaunched on another port while this backend
            # stays alive. Both launchers publish its health URL in this marker.
            with self.marker.open(encoding="utf-8-sig") as stream:
                url = json.loads(stream.read(4096))["health_url"]
            if not isinstance(url, str):
                return False
            parsed = urlsplit(url)
            port = parsed.port or 80
            if url != f"http://127.0.0.1:{port}":
                return False
            return origin in loopback_origins(port)
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            return False
