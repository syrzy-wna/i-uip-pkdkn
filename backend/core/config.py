"""Konfigurasi berpusat bagi backend UIP-Command (menyokong kemas kini runtime dari UI)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]

load_dotenv(BASE_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env", override=False)


def _resolve_path(raw_path: str, default_rel: str) -> Path:
    candidate = Path(raw_path or default_rel)
    if candidate.is_absolute():
        return candidate
    if (BASE_DIR / candidate).exists():
        return (BASE_DIR / candidate).resolve()
    return (BASE_DIR / default_rel).resolve()


DEFAULT_GOOGLE_CLIENT_ID = (
    "290203327893-b7f42feigfscdd4rfo1eh1a3n5age7ev.apps.googleusercontent.com"
)
DEFAULT_DEV_ADMIN_EMAILS = "zero4eleven@gmail.com"
DEFAULT_DECISION_MODEL = "gemini-decision-1"
DEFAULT_MULTIMODAL_MODEL = "gemini-helium"
DEFAULT_REASONING_MODEL = "gemini-helium"

_LEGACY_MODEL_PREFIXES = (
    "gemini-2.5",
    "gemini-2.0",
    "gemini-1.5",
    "gemini-3.7-flash",
    "gemini-3.5-flash-preview",
    "gemini-3.1-pro-preview",
    "gemini-3-pro-preview",
    "gemini-3-flash-preview",
    "gemini-4-argon",
)


def sanitize_gemini_model_id(key: str, raw_val: str) -> str:
    """Menggantikan model Gemini lama yang telah ditamatkan kepada model Gemini 4 aktif."""
    val = str(raw_val or "").strip()
    if not val:
        if key in ("reasoning_model", "reasoning_model_alias", "sop_brain_answer_model"):
            return DEFAULT_REASONING_MODEL
        if key == "decision_model":
            return DEFAULT_DECISION_MODEL
        return DEFAULT_MULTIMODAL_MODEL
    low = val.lower()
    if any(low.startswith(pref) or pref in low for pref in _LEGACY_MODEL_PREFIXES):
        if "pro" in low or key in ("reasoning_model", "reasoning_model_alias", "sop_brain_answer_model"):
            return DEFAULT_REASONING_MODEL
        return DEFAULT_MULTIMODAL_MODEL
    return val


def _normalize_database_url(*env_names: str) -> str:
    """Membersihkan rentetan DATABASE_URL daripada awalan 'psql ' atau tanda petik luar."""
    for name in env_names:
        raw = os.getenv(name, "").strip()
        if not raw:
            continue
        if raw.lower().startswith("psql "):
            raw = raw[5:].strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
            raw = raw[1:-1].strip()
        if raw:
            return raw
    return ""


@dataclass
class Settings:
    """Tetapan persekitaran dan pemetaan model AI UIP-Command yang boleh dikemas kini secara runtime."""

    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    _env_gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_api_key_source: str = (
        "environment_var" if os.getenv("GEMINI_API_KEY", "").strip() else "none"
    )
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", DEFAULT_GOOGLE_CLIENT_ID).strip()
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "gemma3:12b").strip()
    ollama_timeout_seconds: float = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "12.0"))

    # Pemetaan model Gemini (menyokong model terkini & standard Google AI Studio)
    decision_model: str = os.getenv("DECISION_MODEL", DEFAULT_DECISION_MODEL).strip()
    multimodal_model: str = os.getenv("MULTIMODAL_MODEL", DEFAULT_MULTIMODAL_MODEL).strip()
    reasoning_model: str = os.getenv("REASONING_MODEL", DEFAULT_REASONING_MODEL).strip()
    reasoning_model_alias: str = os.getenv("REASONING_MODEL_ALIAS", DEFAULT_REASONING_MODEL).strip()
    standard_fallback_model: str = os.getenv("STANDARD_GEMINI_MODEL", DEFAULT_MULTIMODAL_MODEL).strip()

    # Direktori data, ChromaDB, SOP KKM 2024 & SQLite
    akta_dir: Path = _resolve_path(os.getenv("AKTA_DIR", "./data/akta"), "data/akta")
    sop_kkm_dir: Path = _resolve_path(
        os.getenv("SOP_KKM_DIR", "./data/sop_kkm_2024"), "data/sop_kkm_2024"
    )
    sop_brain_router_model: str = os.getenv("SOP_BRAIN_ROUTER_MODEL", DEFAULT_MULTIMODAL_MODEL).strip()
    sop_brain_answer_model: str = os.getenv("SOP_BRAIN_ANSWER_MODEL", DEFAULT_REASONING_MODEL).strip()
    sop_brain_use_context_cache: bool = (
        os.getenv("SOP_BRAIN_USE_CONTEXT_CACHE", "false").strip().lower() in ("1", "true", "yes")
    )
    chroma_persist_dir: Path = _resolve_path(
        os.getenv("CHROMA_PERSIST_DIR", "./data/chroma_db"), "data/chroma_db"
    )
    sqlite_db_path: Path = _resolve_path(
        os.getenv("SQLITE_DB_PATH", "./data/uip_command.db"), "data/uip_command.db"
    )
    database_url: str = _normalize_database_url(
        "DATABASE_URL",
        "NEON_DATABASE_URL",
        "POSTGRES_URL",
        "POSTGRESQL_URL",
    )

    # Arkib & Private Bucket Eksklusif Pembangun (zero4eleven@gmail.com sahaja)
    dev_archive_s3_endpoint: str = (
        os.getenv("DEV_ARCHIVE_S3_ENDPOINT") or os.getenv("AWS_ENDPOINT_URL_S3") or ""
    ).strip().rstrip("/")
    dev_archive_s3_access_key: str = (
        os.getenv("DEV_ARCHIVE_S3_ACCESS_KEY") or os.getenv("AWS_ACCESS_KEY_ID") or ""
    ).strip()
    dev_archive_s3_secret_key: str = (
        os.getenv("DEV_ARCHIVE_S3_SECRET_KEY") or os.getenv("AWS_SECRET_ACCESS_KEY") or ""
    ).strip()
    dev_archive_s3_region: str = (
        os.getenv("DEV_ARCHIVE_S3_REGION") or os.getenv("AWS_REGION") or "ap-southeast-1"
    ).strip()
    dev_archive_bucket: str = os.getenv("DEV_ARCHIVE_BUCKET", "dev-vault").strip()
    dev_archive_prefix: str = os.getenv("DEV_ARCHIVE_PREFIX", "dev-vault").strip().strip("/")
    dev_archive_db_max_bytes: int = int(os.getenv("DEV_ARCHIVE_DB_MAX_BYTES", "5242880"))
    dev_archive_max_upload_bytes: int = int(os.getenv("DEV_ARCHIVE_MAX_UPLOAD_BYTES", "20971520"))
    dev_archive_local_enabled: bool = (
        os.getenv("DEV_ARCHIVE_LOCAL_ENABLED", "true").strip().lower() not in ("0", "false", "no")
    )
    dev_archive_redact_only: bool = (
        os.getenv("DEV_ARCHIVE_REDACT_ONLY", "true" if os.getenv("K_SERVICE") else "false")
        .strip()
        .lower()
        in ("1", "true", "yes", "on")
    )
    allowed_email_domains_raw: str = os.getenv("ALLOWED_EMAIL_DOMAINS", "").strip()
    dev_archive_local_dir: Path = _resolve_path(
        os.getenv("DEV_ARCHIVE_LOCAL_DIR", "./data/dev_vault"), "data/dev_vault"
    )

    cors_origins_raw: str = os.getenv(
        "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    )
    dev_admin_emails_raw: str = os.getenv(
        "DEV_ADMIN_EMAILS", DEFAULT_DEV_ADMIN_EMAILS
    )

    # Google Cloud Agent Search (Discovery Engine) — lalai false (Fasa 1 / luar talian)
    enable_agent_search: bool = (
        os.getenv("ENABLE_AGENT_SEARCH", "false").strip().lower() in ("1", "true", "yes", "on")
    )
    gcp_project_id: str = os.getenv("GCP_PROJECT_ID", "").strip()
    gcp_location: str = os.getenv("GCP_LOCATION", "global").strip() or "global"
    agent_search_engine_id: str = (
        os.getenv("AGENT_SEARCH_ENGINE_ID", "uip-agent-search-engine").strip()
        or "uip-agent-search-engine"
    )
    agent_search_statute_data_store_id: str = (
        os.getenv("AGENT_SEARCH_STATUTE_DATA_STORE_ID")
        or os.getenv("AGENT_SEARCH_STATUTE_STORE_ID")
        or "uip-statut-agc-v1"
    ).strip()
    agent_search_sop_data_store_id: str = (
        os.getenv("AGENT_SEARCH_SOP_DATA_STORE_ID")
        or os.getenv("AGENT_SEARCH_SOP_STORE_ID")
        or "uip-sop-sip-2024-v1"
    ).strip()
    agent_search_bkkm_data_store_id: str = (
        os.getenv("AGENT_SEARCH_BKKM_DATA_STORE_ID")
        or os.getenv("AGENT_SEARCH_BKKM_STORE_ID")
        or "uip-rujukan-bkkm-v1"
    ).strip()
    agent_search_ranking_model: str = (
        os.getenv("AGENT_SEARCH_RANKING_MODEL", "semantic-ranker-default@latest").strip()
        or "semantic-ranker-default@latest"
    )
    agent_search_grounding_threshold: float = float(
        os.getenv("AGENT_SEARCH_GROUNDING_THRESHOLD", "0.80")
    )
    agent_search_timeout_seconds: float = float(
        os.getenv("AGENT_SEARCH_TIMEOUT_SECONDS", "8.0")
    )

    # Vertex AI (menggunakan kredit Google Cloud Billing melalui ADC Cloud Run tanpa dompet Prepay AI Studio)
    use_vertex_ai: bool = (
        os.getenv("USE_VERTEX_AI", "false").strip().lower() in ("1", "true", "yes", "on")
    )
    vertex_ai_location: str = (
        os.getenv("VERTEX_AI_LOCATION", os.getenv("GCP_LOCATION", "global")).strip() or "global"
    )
    vertex_ai_model: str = (
        os.getenv("VERTEX_AI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
    )
    vertex_ai_fallback_model: str = (
        os.getenv("VERTEX_AI_FALLBACK_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    )
    vertex_ai_lite_model: str = (
        os.getenv("VERTEX_AI_LITE_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
    )

    @property
    def dev_admin_emails(self) -> List[str]:
        return [
            item.strip().lower()
            for item in self.dev_admin_emails_raw.split(",")
            if item.strip()
        ]

    @property
    def allowed_email_domains(self) -> List[str]:
        return [
            item.strip().lower().lstrip("@")
            for item in self.allowed_email_domains_raw.split(",")
            if item.strip()
        ]

    @property
    def has_dev_archive_s3(self) -> bool:
        return bool(
            self.dev_archive_s3_endpoint
            and self.dev_archive_s3_access_key
            and self.dev_archive_s3_secret_key
            and self.dev_archive_bucket
        )

    @property
    def dev_archive_s3_host(self) -> str:
        raw = self.dev_archive_s3_endpoint
        if not raw:
            return ""
        without_scheme = raw.split("://", 1)[-1]
        if "@" in without_scheme:
            without_scheme = without_scheme.split("@", 1)[-1]
        return without_scheme.split("/", 1)[0]

    @property
    def has_vertex_ai_config(self) -> bool:
        return bool(self.use_vertex_ai and self.gcp_project_id.strip())

    @property
    def has_gemini_key(self) -> bool:
        key = self.gemini_api_key.strip()
        return bool(key) and key != "your_gemini_api_key_here"

    @property
    def has_ai_backend(self) -> bool:
        return bool(self.has_vertex_ai_config or self.has_gemini_key)

    @property
    def ai_provider_mode(self) -> str:
        if self.has_vertex_ai_config:
            return "vertex_ai"
        if self.has_gemini_key:
            return "ai_studio"
        return "none"

    def resolve_vertex_model(self, model_name: str, *, prefer_lite: bool = False) -> str:
        """Memetakan model yang disekat pada Vertex AI (cth. helium/carbon/neon) ke model GCP aktif."""
        val = str(model_name or "").strip()
        low = val.lower()
        restricted = (
            "gemini-helium",
            "gemini-4-carbon",
            "gemini-4-neon",
            "gemini-4-argon",
            "gemini-decision-1",
        )
        if not val or any(low.startswith(r) or r in low for r in restricted) or any(
            low.startswith(p) or p in low for p in _LEGACY_MODEL_PREFIXES
        ):
            return self.vertex_ai_lite_model if prefer_lite else self.vertex_ai_model
        if prefer_lite and low == self.vertex_ai_model.lower():
            return self.vertex_ai_lite_model
        return val

    @property
    def masked_gemini_key(self) -> str:
        if not self.has_gemini_key:
            return ""
        key = self.gemini_api_key.strip()
        if len(key) <= 8:
            return "*" * len(key)
        return f"{key[:4]}...{key[-4:]}"

    @property
    def cors_origins(self) -> List[str]:
        return [item.strip() for item in self.cors_origins_raw.split(",") if item.strip()]

    def __post_init__(self) -> None:
        self.decision_model = sanitize_gemini_model_id("decision_model", self.decision_model)
        self.multimodal_model = sanitize_gemini_model_id("multimodal_model", self.multimodal_model)
        self.reasoning_model = sanitize_gemini_model_id("reasoning_model", self.reasoning_model)
        self.reasoning_model_alias = sanitize_gemini_model_id("reasoning_model_alias", self.reasoning_model_alias)
        self.standard_fallback_model = sanitize_gemini_model_id("standard_fallback_model", self.standard_fallback_model)
        self.sop_brain_router_model = sanitize_gemini_model_id("sop_brain_router_model", self.sop_brain_router_model)
        self.sop_brain_answer_model = sanitize_gemini_model_id("sop_brain_answer_model", self.sop_brain_answer_model)

    def apply_overrides(self, overrides: Dict[str, str], *, allow_empty_secrets: bool = False) -> None:
        if "gemini_api_key" in overrides and overrides["gemini_api_key"] is not None:
            cand_gem = str(overrides["gemini_api_key"]).strip()
            if cand_gem or allow_empty_secrets:
                self.gemini_api_key = cand_gem
                if not cand_gem:
                    self.gemini_api_key_source = "none"
                elif self._env_gemini_api_key and cand_gem == self._env_gemini_api_key:
                    self.gemini_api_key_source = "environment_var"
                else:
                    self.gemini_api_key_source = "database_override"
        if "google_client_id" in overrides and overrides["google_client_id"] is not None:
            cand_gid = str(overrides["google_client_id"]).strip()
            if cand_gid or allow_empty_secrets:
                self.google_client_id = cand_gid
        if "ollama_base_url" in overrides and overrides["ollama_base_url"]:
            self.ollama_base_url = str(overrides["ollama_base_url"]).strip().rstrip("/")
        if "ollama_model" in overrides and overrides["ollama_model"]:
            self.ollama_model = str(overrides["ollama_model"]).strip()
        if "decision_model" in overrides and overrides["decision_model"]:
            self.decision_model = sanitize_gemini_model_id("decision_model", str(overrides["decision_model"]))
        if "multimodal_model" in overrides and overrides["multimodal_model"]:
            self.multimodal_model = sanitize_gemini_model_id("multimodal_model", str(overrides["multimodal_model"]))
            if not overrides.get("sop_brain_router_model"):
                self.sop_brain_router_model = self.multimodal_model
        if "reasoning_model" in overrides and overrides["reasoning_model"]:
            self.reasoning_model = sanitize_gemini_model_id("reasoning_model", str(overrides["reasoning_model"]))
            self.reasoning_model_alias = self.reasoning_model
            if not overrides.get("sop_brain_answer_model"):
                self.sop_brain_answer_model = self.reasoning_model
        if "standard_fallback_model" in overrides and overrides["standard_fallback_model"]:
            self.standard_fallback_model = sanitize_gemini_model_id("standard_fallback_model", str(overrides["standard_fallback_model"]))
        if "sop_brain_router_model" in overrides and overrides["sop_brain_router_model"]:
            self.sop_brain_router_model = sanitize_gemini_model_id("sop_brain_router_model", str(overrides["sop_brain_router_model"]))
        if "sop_brain_answer_model" in overrides and overrides["sop_brain_answer_model"]:
            self.sop_brain_answer_model = sanitize_gemini_model_id("sop_brain_answer_model", str(overrides["sop_brain_answer_model"]))

    def restore_env_gemini_key(self) -> None:
        """Memulihkan GEMINI_API_KEY kepada nilai asal pemboleh ubah persekitaran (env Cloud Run)."""
        self.gemini_api_key = self._env_gemini_api_key
        self.gemini_api_key_source = "environment_var" if self._env_gemini_api_key else "none"


settings = Settings()
