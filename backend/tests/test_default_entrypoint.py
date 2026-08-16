from __future__ import annotations

from app.main import app


def test_default_entrypoint_is_forensics_only() -> None:
    paths = {route.path for route in app.routes}

    assert app.title == "Forensics API"
    assert "/api/v1/experiments" in paths
    assert "/api/v1/alerts" in paths
    assert "/api/v1/projects" not in paths
    assert "/api/v1/sessions" not in paths
    assert "/api/v1/assets" not in paths
