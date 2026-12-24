"""Fixture pytest terpusat: asingkan ujian unit daripada GEMINI_API_KEY sebenar & reset pemutus litar."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_live_gemini_and_circuit(monkeypatch: pytest.MonkeyPatch):
    """Elak ujian unit memanggil kunci .env sebenar (402) atau membocorkan keadaan pemutus litar."""
    from backend.core.config import settings
    from backend.core.model_router import reset_gemini_circuit

    reset_gemini_circuit()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("USE_VERTEX_AI", raising=False)
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "use_vertex_ai", False)

    # Kosongkan klien sebenar jika main.py / sop_brain sudah dimuatkan sebelum ujian bermula
    import sys

    main_mod = sys.modules.get("backend.main")
    if main_mod is not None:
        r_svc = getattr(main_mod, "router_service", None)
        if r_svc is not None:
            monkeypatch.setattr(r_svc, "_genai_client", None, raising=False)
            monkeypatch.setattr(r_svc, "_decision_client", None, raising=False)
            monkeypatch.setattr(r_svc, "_genai_provider", "none", raising=False)

    brain_mod = sys.modules.get("backend.services.sop_brain.uip_brain")
    if brain_mod is not None:
        singleton = getattr(brain_mod, "_SOP_BRAIN_SINGLETON", None)
        if singleton is not None:
            monkeypatch.setattr(singleton, "_client", None, raising=False)
            monkeypatch.setattr(singleton, "_client_key_used", None, raising=False)

    yield
    reset_gemini_circuit()
