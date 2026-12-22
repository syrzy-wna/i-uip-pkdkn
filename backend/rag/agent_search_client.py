"""Klien Integrasi Google Cloud Agent Search (Discovery Engine) untuk i-UIP-PKDKN.

Menyediakan tiga keupayaan utama dengan import selamat (graceful fallback) apabila
`google-cloud-discoveryengine` belum dipasang atau `ENABLE_AGENT_SEARCH=false`:
  1. `rerank_candidates()` — Menaik taraf hasil hibrid ChromaDB + BM25 dalam
     `backend.rag.statutory_store` menggunakan `RankService` (`semantic-ranker-default@latest`).
  2. `search_bkkm_and_puu()` — Carian berstruktur melalui `SearchService` ke atas Data Store
     `uip-rujukan-bkkm-v1` (dan opsyenal `uip-sop-sip-2024-v1`) dengan sitasi rasmi serta
     penapis `authority_tier`.
  3. `check_grounding()` — Pengesahan fakta jawapan terhadap teks statut/SOP menggunakan
     `GroundedGenerationService.check_grounding` (ambang lalai 0.80) untuk Audit Pra-TPR
     dan Tanya Pakar UIP.

Larangan Keras Statut Mansuh:
  Semua dokumen/calon daripada `sops_arkib_deprecated/` atau yang merujuk PPKHT 2004
  (`P.U. (A) 324/2004`, `UIP-PPKHT-*`) ditapis keluar secara automatik.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field, is_dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Union

logger = logging.getLogger("uip.agent_search")

# Pemutus litar ringan GCP Discovery Engine (180s) supaya ralat billing/permission tidak melambatkan RAG tempatan
_AGENT_SEARCH_CIRCUIT_LOCK = threading.RLock()
_AGENT_SEARCH_CIRCUIT_OPEN_UNTIL: float = 0.0
_AGENT_SEARCH_CIRCUIT_REASON: str = ""
_AGENT_SEARCH_CIRCUIT_TTL_S: float = 180.0
_GCP_FATAL_ERR_TOKENS = (
    "402",
    "403",
    "permission_denied",
    "billing_disabled",
    "defaultcredentialserror",
    "credits are depleted",
    "prepayment",
    "unauthenticated",
)


def is_agent_search_circuit_open() -> bool:
    with _AGENT_SEARCH_CIRCUIT_LOCK:
        return time.monotonic() < _AGENT_SEARCH_CIRCUIT_OPEN_UNTIL


def trip_agent_search_circuit(reason: str, ttl_seconds: float = _AGENT_SEARCH_CIRCUIT_TTL_S) -> None:
    global _AGENT_SEARCH_CIRCUIT_OPEN_UNTIL, _AGENT_SEARCH_CIRCUIT_REASON
    with _AGENT_SEARCH_CIRCUIT_LOCK:
        _AGENT_SEARCH_CIRCUIT_OPEN_UNTIL = time.monotonic() + max(10.0, float(ttl_seconds))
        _AGENT_SEARCH_CIRCUIT_REASON = str(reason or "")[:180]
    logger.warning(
        "Pemutus litar Agent Search GCP dibuka selama %.0fs: %s",
        ttl_seconds,
        _AGENT_SEARCH_CIRCUIT_REASON,
    )


def reset_agent_search_circuit() -> None:
    global _AGENT_SEARCH_CIRCUIT_OPEN_UNTIL, _AGENT_SEARCH_CIRCUIT_REASON
    with _AGENT_SEARCH_CIRCUIT_LOCK:
        _AGENT_SEARCH_CIRCUIT_OPEN_UNTIL = 0.0
        _AGENT_SEARCH_CIRCUIT_REASON = ""


def _maybe_trip_gcp_circuit(exc: Exception) -> bool:
    if is_rate_limit_error(exc):
        return False
    cls_low = type(exc).__name__.lower()
    msg_low = f"{cls_low} {exc}".lower()
    if any(tok in msg_low for tok in _GCP_FATAL_ERR_TOKENS):
        trip_agent_search_circuit(f"{type(exc).__name__}: {str(exc)[:140]}")
        return True
    return False

try:
    from google.api_core.client_options import ClientOptions
    from google.cloud import discoveryengine_v1 as discoveryengine

    DISCOVERY_ENGINE_AVAILABLE = True
except Exception:  # pragma: no cover - persekitaran offline tanpa SDK
    ClientOptions = None  # type: ignore
    discoveryengine = None  # type: ignore
    DISCOVERY_ENGINE_AVAILABLE = False

# Corak pengesanan statut/SOP PPKHT 2004 yang dimansuhkan pada 1 Okt 2024 (diganti Akta 852)
DEPRECATED_PPKHT_PATH_PATTERNS = (
    re.compile(r"sops_arkib_deprecated", re.IGNORECASE),
    re.compile(r"uip-ppkht-\d{2}-\d{2}", re.IGNORECASE),
    re.compile(r"\bppkht[\s_-]*2004\b", re.IGNORECASE),
)

DEPRECATED_PPKHT_CONTENT_PATTERNS = (
    re.compile(r"\bp\.?\s*u\.?\s*\(a\)\s*324/2004\b", re.IGNORECASE),
    re.compile(r"\bperaturan-peraturan\s+kawalan\s+hasil\s+tembakau\s+2004\b", re.IGNORECASE),
    re.compile(r"\bperaturan\s+(?:8|8a|9|10|11|12|13|14)(?:\(\d+\))?\s+ppkht\b", re.IGNORECASE),
)


def is_rate_limit_error(exc: Exception) -> bool:
    """Mengesan sama ada pengecualian API berpunca daripada had kadar HTTP 429 / quota."""
    code = getattr(exc, "code", None)
    if callable(code):
        try:
            code = code()
        except Exception:
            code = None
    code_str = str(code or "").upper()
    msg_up = f"{type(exc).__name__} {exc} {code_str}".upper()
    return any(
        tok in msg_up
        for tok in (
            "429",
            "RATE_LIMIT_EXCEEDED",
            "RESOURCE_EXHAUSTED",
            "TOOMANYREQUESTS",
            "TOO MANY REQUESTS",
            "QUOTA EXCEEDED",
        )
    )


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _safe_setting(attr: str, env_name: str, default: str) -> str:
    try:
        from backend.core.config import settings as app_settings

        val = getattr(app_settings, attr, None)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    except Exception:
        pass
    return os.getenv(env_name, default).strip()


def _safe_bool_setting(attr: str, env_name: str, default: bool = False) -> bool:
    try:
        from backend.core.config import settings as app_settings

        val = getattr(app_settings, attr, None)
        if isinstance(val, bool):
            return val
    except Exception:
        pass
    return _env_bool(env_name, default=default)


def _safe_float_setting(attr: str, env_name: str, default: float) -> float:
    try:
        from backend.core.config import settings as app_settings

        val = getattr(app_settings, attr, None)
        if val is not None:
            return float(val)
    except Exception:
        pass
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def is_deprecated_ppkht_source(
    source_ref: str = "",
    title_or_section: str = "",
    text: str = "",
    check_text_strict: bool = False,
) -> bool:
    """Mengesan sama ada sumber/calon berasal daripada arkib PPKHT 2004 yang telah mansuh.

    Nota: Untuk teks kandungan umum, semakan lalai menumpukan pada laluan/ID/tajuk supaya
    nota pindaan sah Akta 852 yang sekadar menyebut sejarah pemansuhan PPKHT 2004 tidak
    tersalah sekat, kecuali apabila `check_text_strict=True` atau sumber jelas merujuk
    dokumen PPKHT 2004 / `sops_arkib_deprecated`.
    """
    combined_ref = f"{source_ref} {title_or_section}".strip()
    for pat in DEPRECATED_PPKHT_PATH_PATTERNS:
        if pat.search(combined_ref):
            return True
    for pat in DEPRECATED_PPKHT_CONTENT_PATTERNS:
        if pat.search(combined_ref):
            return True
    if check_text_strict and text:
        for pat in DEPRECATED_PPKHT_PATH_PATTERNS + DEPRECATED_PPKHT_CONTENT_PATTERNS:
            if pat.search(text):
                return True
    return False


@dataclass
class AgentSearchConfig:
    """Konfigurasi klien Google Cloud Agent Search (Discovery Engine)."""

    enabled: bool = field(
        default_factory=lambda: _safe_bool_setting(
            "enable_agent_search", "ENABLE_AGENT_SEARCH", False
        )
    )
    project_id: str = field(
        default_factory=lambda: _safe_setting("gcp_project_id", "GCP_PROJECT_ID", "")
    )
    location: str = field(
        default_factory=lambda: _safe_setting("gcp_location", "GCP_LOCATION", "global")
    )
    engine_id: str = field(
        default_factory=lambda: _safe_setting(
            "agent_search_engine_id",
            "AGENT_SEARCH_ENGINE_ID",
            "uip-agent-search-engine",
        )
    )
    bkkm_data_store_id: str = field(
        default_factory=lambda: _safe_setting(
            "agent_search_bkkm_data_store_id",
            "AGENT_SEARCH_BKKM_DATA_STORE_ID",
            "uip-rujukan-bkkm-v1",
        )
    )
    sop_data_store_id: str = field(
        default_factory=lambda: _safe_setting(
            "agent_search_sop_data_store_id",
            "AGENT_SEARCH_SOP_DATA_STORE_ID",
            "uip-sop-sip-2024-v1",
        )
    )
    statute_data_store_id: str = field(
        default_factory=lambda: _safe_setting(
            "agent_search_statute_data_store_id",
            "AGENT_SEARCH_STATUTE_DATA_STORE_ID",
            "uip-statut-agc-v1",
        )
    )
    ranking_model: str = field(
        default_factory=lambda: _safe_setting(
            "agent_search_ranking_model",
            "AGENT_SEARCH_RANKING_MODEL",
            "semantic-ranker-default@latest",
        )
    )
    grounding_threshold: float = field(
        default_factory=lambda: _safe_float_setting(
            "agent_search_grounding_threshold",
            "AGENT_SEARCH_GROUNDING_THRESHOLD",
            0.80,
        )
    )
    timeout_seconds: float = field(
        default_factory=lambda: _safe_float_setting(
            "agent_search_timeout_seconds",
            "AGENT_SEARCH_TIMEOUT_SECONDS",
            8.0,
        )
    )


@dataclass
class SearchCitationResult:
    """Hasil carian berstruktur dengan sitasi rasmi dan tahap autoriti."""

    document_id: str
    title: str
    uri: str
    snippet: str
    authority_tier: str
    data_store_id: str
    relevance_score: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "document_id": self.document_id,
            "title": self.title,
            "uri": self.uri,
            "snippet": self.snippet,
            "authority_tier": self.authority_tier,
            "data_store_id": self.data_store_id,
            "relevance_score": self.relevance_score,
            "metadata": dict(self.metadata),
        }


@dataclass
class SearchEngineResponse:
    """Hasil lengkap carian peringkat Engine (senarai chunk sitasi + ringkasan LLM)."""

    results: List[SearchCitationResult] = field(default_factory=list)
    summary_text: str = ""
    serving_config: str = ""


@dataclass
class ClaimGroundingDetail:
    """Perincian sokongan bagi satu tuntutan (claim) dalam teks jawapan."""

    claim_text: str
    supported: bool
    citation_indices: List[int] = field(default_factory=list)
    start_pos: Optional[int] = None
    end_pos: Optional[int] = None


@dataclass
class GroundingCheckResult:
    """Keputusan semakan `check_grounding` (ambang lalai 0.80)."""

    enabled: bool
    fallback_used: bool
    support_score: Optional[float]
    threshold: float
    passed: bool
    status: str  # "LULUS" | "AMARAN_SEMAK" | "DILANGKAU"
    claims: List[ClaimGroundingDetail] = field(default_factory=list)
    unsupported_claims: List[str] = field(default_factory=list)
    reason: str = ""
    context_label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "fallback_used": self.fallback_used,
            "support_score": self.support_score,
            "threshold": self.threshold,
            "passed": self.passed,
            "status": self.status,
            "claims": [
                {
                    "claim_text": c.claim_text,
                    "supported": c.supported,
                    "citation_indices": list(c.citation_indices),
                    "start_pos": c.start_pos,
                    "end_pos": c.end_pos,
                }
                for c in self.claims
            ],
            "unsupported_claims": list(self.unsupported_claims),
            "reason": self.reason,
            "context_label": self.context_label,
        }


def _extract_candidate_fields(candidate: Any, fallback_idx: int) -> Dict[str, str]:
    """Ekstrak medan seragam daripada `StatuteChunk` atau `dict`."""
    if isinstance(candidate, dict):
        cid = str(
            candidate.get("chunk_id")
            or candidate.get("doc_id")
            or candidate.get("id")
            or f"cand_{fallback_idx}"
        )
        akta = str(candidate.get("akta_code") or candidate.get("statute_id") or "")
        section = str(candidate.get("section") or candidate.get("title") or "")
        title = f"{akta} - {section}".strip(" -") or cid
        text = str(candidate.get("text") or candidate.get("content") or "")
        source_file = str(candidate.get("source_file") or candidate.get("uri") or "")
        return {
            "id": cid,
            "title": title,
            "content": text,
            "source_file": source_file,
        }

    cid = str(getattr(candidate, "chunk_id", f"cand_{fallback_idx}"))
    akta = str(getattr(candidate, "akta_code", ""))
    section = str(getattr(candidate, "section", ""))
    title = f"{akta} - {section}".strip(" -") or cid
    text = str(getattr(candidate, "text", ""))
    source_file = str(getattr(candidate, "source_file", ""))
    return {
        "id": cid,
        "title": title,
        "content": text,
        "source_file": source_file,
    }


def _clone_candidate_with_score(candidate: Any, new_score: float) -> Any:
    """Cipta salinan calon (`StatuteChunk` atau `dict`) dengan skor terbaharu."""
    rounded = round(float(new_score), 4)
    if isinstance(candidate, dict):
        copied = dict(candidate)
        copied["score"] = rounded
        copied["reranked_by"] = "google_agent_search_ranker"
        return copied
    if is_dataclass(candidate):
        return replace(candidate, score=rounded)
    if hasattr(candidate, "score"):
        setattr(candidate, "score", rounded)
    return candidate


_AUTHORITY_TIER_INT_MAP: Dict[str, int] = {
    "1": 1,
    "tier_1": 1,
    "tier 1": 1,
    "tier_1_statut_agc": 1,
    "statut agc": 1,
    "statut_agc": 1,
    "2": 2,
    "tier_2": 2,
    "tier 2": 2,
    "tier_2_sop_kkm_2024": 2,
    "tier_2_sop_sip_2024": 2,
    "sop sip 2024": 2,
    "sop_sip_2024": 2,
    "3": 3,
    "tier_3": 3,
    "tier 3": 3,
    "tier_3_bkkm_puu": 3,
    "rujukan bkkm/puu": 3,
    "rujukan_bkkm_puu": 3,
}


def normalize_authority_tier_value(value: Any) -> Optional[int]:
    """Menormalkan nilai `authority_tier` (int atau alias rentetan) kepada integer 1/2/3."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    raw = str(value).strip()
    if not raw:
        return None
    low = raw.lower()
    if low in _AUTHORITY_TIER_INT_MAP:
        return _AUTHORITY_TIER_INT_MAP[low]
    if low.isdigit():
        return int(low)
    return None


def _build_authority_filter(
    authority_tier: Optional[Union[int, str, Sequence[Union[int, str]]]]
) -> str:
    """Bina ungkapan penapis Discovery Engine untuk medan `authority_tier` (skema integer 1/2/3)."""
    if authority_tier is None:
        return ""
    if isinstance(authority_tier, int) and not isinstance(authority_tier, bool):
        return f"authority_tier = {authority_tier}"
    if isinstance(authority_tier, str):
        clean = authority_tier.strip()
        if not clean:
            return ""
        # Sokong ungkapan penapis sedia ada (cth. 'authority_tier = 3' atau 'authority_tier: ANY(...)')
        if ":" in clean or "=" in clean or "ANY(" in clean.upper():
            return clean
        tier_int = normalize_authority_tier_value(clean)
        if tier_int is not None:
            return f"authority_tier = {tier_int}"
        escaped = clean.replace('"', '\\"')
        return f'authority_tier: ANY("{escaped}")'

    items = list(authority_tier)
    if not items:
        return ""
    int_tiers: List[int] = []
    str_tiers: List[str] = []
    for item in items:
        if item is None:
            continue
        t_int = normalize_authority_tier_value(item)
        if t_int is not None:
            if t_int not in int_tiers:
                int_tiers.append(t_int)
        else:
            s_val = str(item).strip().replace('"', '\\"')
            if s_val and s_val not in str_tiers:
                str_tiers.append(s_val)

    if int_tiers and not str_tiers:
        if len(int_tiers) == 1:
            return f"authority_tier = {int_tiers[0]}"
        return "(" + " OR ".join(f"authority_tier = {t}" for t in int_tiers) + ")"

    if str_tiers and not int_tiers:
        quoted = ", ".join(f'"{t}"' for t in str_tiers)
        return f"authority_tier: ANY({quoted})"

    parts = [f"authority_tier = {t}" for t in int_tiers]
    if str_tiers:
        quoted = ", ".join(f'"{t}"' for t in str_tiers)
        parts.append(f"authority_tier: ANY({quoted})")
    return "(" + " OR ".join(parts) + ")" if len(parts) > 1 else (parts[0] if parts else "")


def _mapping_to_dict(obj: Any) -> Dict[str, Any]:
    """Tukar struct_data protobuf / Mapping kepada dict Python biasa."""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return dict(obj)
    try:
        return dict(obj.items())
    except Exception:
        return {}


class AgentSearchClient:
    """Klien pengeluaran Google Cloud Discovery Engine dengan graceful fallback."""

    def __init__(
        self,
        config: Optional[AgentSearchConfig] = None,
        *,
        rank_client: Optional[Any] = None,
        search_client: Optional[Any] = None,
        grounding_client: Optional[Any] = None,
    ) -> None:
        self.config = config or AgentSearchConfig()
        self._rank_client = rank_client
        self._search_client = search_client
        self._grounding_client = grounding_client
        self._thread_local = threading.local()
        self._lock = threading.RLock()

    @property
    def _last_search_summary(self) -> str:
        return str(getattr(self._thread_local, "last_search_summary", "") or "")

    @_last_search_summary.setter
    def _last_search_summary(self, value: str) -> None:
        self._thread_local.last_search_summary = str(value or "")

    @property
    def last_search_summary(self) -> str:
        """Teks ringkasan (`response.summary.summary_text`) daripada carian Engine terakhir (thread-safe)."""
        return self._last_search_summary

    @property
    def is_active(self) -> bool:
        """True jika ciri diaktifkan, GCP_PROJECT_ID ditetapkan, pemutus litar tidak terbuka, dan klien/SDK sedia."""
        if not self.config.enabled:
            return False
        if not self.config.project_id:
            return False
        if is_agent_search_circuit_open():
            return False
        has_injected = any(
            c is not None
            for c in (self._rank_client, self._search_client, self._grounding_client)
        )
        return DISCOVERY_ENGINE_AVAILABLE or has_injected

    def _client_options(self) -> Optional[Any]:
        if ClientOptions is None:
            return None
        loc = self.config.location.strip().lower()
        if loc and loc != "global":
            return ClientOptions(api_endpoint=f"{loc}-discoveryengine.googleapis.com")
        return None

    def _get_rank_client(self) -> Optional[Any]:
        if self._rank_client is not None:
            return self._rank_client
        if not DISCOVERY_ENGINE_AVAILABLE or discoveryengine is None:
            return None
        with self._lock:
            if self._rank_client is None:
                self._rank_client = discoveryengine.RankServiceClient(
                    client_options=self._client_options()
                )
        return self._rank_client

    def _get_search_client(self) -> Optional[Any]:
        if self._search_client is not None:
            return self._search_client
        if not DISCOVERY_ENGINE_AVAILABLE or discoveryengine is None:
            return None
        with self._lock:
            if self._search_client is None:
                self._search_client = discoveryengine.SearchServiceClient(
                    client_options=self._client_options()
                )
        return self._search_client

    def _get_grounding_client(self) -> Optional[Any]:
        if self._grounding_client is not None:
            return self._grounding_client
        if not DISCOVERY_ENGINE_AVAILABLE or discoveryengine is None:
            return None
        with self._lock:
            if self._grounding_client is None:
                self._grounding_client = discoveryengine.GroundedGenerationServiceClient(
                    client_options=self._client_options()
                )
        return self._grounding_client

    # ------------------------------------------------------------------
    # (a) Semantic Reranker untuk hasil ChromaDB + BM25 (statutory_store)
    # ------------------------------------------------------------------
    def rerank_candidates(
        self,
        query: str,
        candidates: Sequence[Any],
        top_n: Optional[int] = None,
        *,
        filter_deprecated: bool = True,
    ) -> List[Any]:
        """Menyusun semula calon `StatuteChunk` / `dict` menggunakan `RankService`.

        Jika `ENABLE_AGENT_SEARCH=false`, SDK tiada, atau panggilan API gagal, kaedah ini
        memulangkan senarai calon asal secara selamat (setelah menapis PPKHT 2004 mansuh).
        """
        raw_list = list(candidates or [])
        if not raw_list:
            return []

        clean_candidates: List[Any] = []
        extracted_meta: List[Dict[str, str]] = []
        for idx, cand in enumerate(raw_list):
            meta = _extract_candidate_fields(cand, idx)
            if filter_deprecated and is_deprecated_ppkht_source(
                source_ref=meta["source_file"] or meta["id"],
                title_or_section=meta["title"],
                text=meta["content"],
                check_text_strict=False,
            ):
                logger.warning(
                    "Menolak calon statut/SOP mansuh PPKHT 2004 daripada rerank: %s",
                    meta["id"],
                )
                continue
            clean_candidates.append(cand)
            extracted_meta.append(meta)

        if not clean_candidates:
            return []

        limit = top_n if (top_n is not None and top_n > 0) else len(clean_candidates)
        if not query or not query.strip() or not self.is_active:
            return clean_candidates[:limit]

        rank_client = self._get_rank_client()
        if rank_client is None:
            return clean_candidates[:limit]

        ranking_config = (
            f"projects/{self.config.project_id}/locations/{self.config.location}"
            "/rankingConfigs/default_ranking_config"
        )
        by_id: Dict[str, Any] = {}
        records_payload: List[Any] = []
        for idx, (cand, meta) in enumerate(zip(clean_candidates, extracted_meta)):
            rec_id = meta["id"]
            if rec_id in by_id:
                rec_id = f"{rec_id}__{idx}"
            by_id[rec_id] = cand
            content_trimmed = meta["content"][:4000]
            if discoveryengine is not None:
                records_payload.append(
                    discoveryengine.RankingRecord(
                        id=rec_id,
                        title=meta["title"][:256],
                        content=content_trimmed,
                    )
                )
            else:
                records_payload.append(
                    {
                        "id": rec_id,
                        "title": meta["title"][:256],
                        "content": content_trimmed,
                    }
                )

        try:
            if discoveryengine is not None:
                request = discoveryengine.RankRequest(
                    ranking_config=ranking_config,
                    model=self.config.ranking_model,
                    top_n=min(limit, len(records_payload)),
                    query=query.strip(),
                    records=records_payload,
                )
            else:
                request = {
                    "ranking_config": ranking_config,
                    "model": self.config.ranking_model,
                    "top_n": min(limit, len(records_payload)),
                    "query": query.strip(),
                    "records": records_payload,
                }
            response = rank_client.rank(request=request, timeout=self.config.timeout_seconds)
            ranked_records = list(getattr(response, "records", []) or [])
            if not ranked_records:
                return clean_candidates[:limit]

            reranked: List[Any] = []
            seen_ids: set[str] = set()
            for rec in ranked_records:
                rid = str(getattr(rec, "id", ""))
                score = float(getattr(rec, "score", 0.0))
                if rid in by_id and rid not in seen_ids:
                    seen_ids.add(rid)
                    reranked.append(_clone_candidate_with_score(by_id[rid], score))

            return reranked[:limit] if reranked else clean_candidates[:limit]
        except Exception as exc:
            _maybe_trip_gcp_circuit(exc)
            logger.warning(
                "RankService Agent Search gagal (%s); fallback ke susunan ChromaDB+BM25.",
                exc,
            )
            return clean_candidates[:limit]

    # ------------------------------------------------------------------
    # (b) Carian Peringkat Engine (`CHUNKS` + `SummarySpec` BM)
    # ------------------------------------------------------------------
    def _build_engine_serving_config(self) -> str:
        return (
            f"projects/{self.config.project_id}/locations/{self.config.location}"
            f"/collections/default_collection/engines/{self.config.engine_id}"
            "/servingConfigs/default_search"
        )

    @staticmethod
    def _extract_chunk_store_and_doc_id(
        chunk_name: str,
        struct_data: Dict[str, Any],
        default_store_id: str,
        fallback_chunk_id: str,
        rank_idx: int,
    ) -> tuple[str, str]:
        ds_match = re.search(r"/dataStores/([^/]+)/", chunk_name)
        doc_match = re.search(r"/documents/([^/]+)/", chunk_name)
        ds_id = (
            ds_match.group(1)
            if ds_match
            else str(struct_data.get("data_store") or default_store_id)
        )
        doc_id = (
            doc_match.group(1)
            if doc_match
            else str(struct_data.get("doc_id") or fallback_chunk_id or f"chunk_{rank_idx}")
        )
        return ds_id, doc_id

    def _search_engine(
        self,
        search_client: Any,
        query: str,
        authority_filter: str,
        page_size: int,
        filter_deprecated: bool,
    ) -> SearchEngineResponse:
        serving_config = self._build_engine_serving_config()
        if discoveryengine is not None:
            content_search_spec = discoveryengine.SearchRequest.ContentSearchSpec(
                search_result_mode=(
                    discoveryengine.SearchRequest.ContentSearchSpec.SearchResultMode.CHUNKS
                ),
                summary_spec=discoveryengine.SearchRequest.ContentSearchSpec.SummarySpec(
                    summary_result_count=5,
                    include_citations=True,
                    language_code="ms",
                ),
            )
            request = discoveryengine.SearchRequest(
                serving_config=serving_config,
                query=query.strip(),
                page_size=page_size,
                filter=authority_filter,
                content_search_spec=content_search_spec,
            )
        else:
            request = {
                "serving_config": serving_config,
                "query": query.strip(),
                "page_size": page_size,
                "filter": authority_filter,
                "content_search_spec": {
                    "search_result_mode": "CHUNKS",
                    "summary_spec": {
                        "summary_result_count": 5,
                        "include_citations": True,
                        "language_code": "ms",
                    },
                },
            }

        results_out: List[SearchCitationResult] = []
        try:
            response = search_client.search(request=request, timeout=self.config.timeout_seconds)
        except Exception as exc:
            # Jika salah satu data store belum menanda `authority_tier` sebagai filterable, cuba sekali tanpa filter
            if authority_filter and "invalid" in str(exc).lower() and "filter" in str(exc).lower():
                if isinstance(request, dict):
                    request["filter"] = ""
                elif hasattr(request, "filter"):
                    request.filter = ""
                response = search_client.search(request=request, timeout=self.config.timeout_seconds)
            else:
                raise

        raw_summary = getattr(response, "summary", None)
        if raw_summary is None and hasattr(response, "_response"):
            raw_summary = getattr(response._response, "summary", None)
        summary_text = (
            str(getattr(raw_summary, "summary_text", "") or "").strip()
            if raw_summary is not None
            else ""
        )

        raw_results = getattr(response, "results", None)
        if raw_results is None and hasattr(response, "_response"):
            raw_results = getattr(response._response, "results", None)
        if raw_results is None:
            raw_results = response if isinstance(response, (list, tuple)) else []

        for rank_idx, item in enumerate(raw_results or []):
            chunk = getattr(item, "chunk", None)
            doc_id = ""
            chunk_name = ""
            data_store_id = self.config.bkkm_data_store_id or self.config.engine_id
            title = ""
            uri = ""
            snippet_text = ""
            struct_data: Dict[str, Any] = {}
            tier = "UNSPECIFIED"

            if chunk is not None:
                chunk_name = str(getattr(chunk, "name", "") or "").strip()
                chunk_id = str(getattr(chunk, "id", "") or "").strip()
                snippet_text = str(getattr(chunk, "content", "") or "").strip()

                doc_meta = getattr(chunk, "document_metadata", None)
                if isinstance(doc_meta, dict):
                    struct_data = _mapping_to_dict(doc_meta.get("struct_data"))
                    uri = str(doc_meta.get("uri") or "")
                    title = str(doc_meta.get("title") or "")
                elif doc_meta is not None:
                    struct_data = _mapping_to_dict(getattr(doc_meta, "struct_data", None))
                    uri = str(getattr(doc_meta, "uri", "") or "")
                    title = str(getattr(doc_meta, "title", "") or "")

                data_store_id, doc_id = self._extract_chunk_store_and_doc_id(
                    chunk_name=chunk_name,
                    struct_data=struct_data,
                    default_store_id=data_store_id,
                    fallback_chunk_id=chunk_id,
                    rank_idx=rank_idx,
                )
                uri = str(uri or struct_data.get("uri") or struct_data.get("source_uri") or "")
                title = str(
                    title
                    or struct_data.get("title")
                    or struct_data.get("document_title")
                    or doc_id
                )
                raw_tier = struct_data.get("authority_tier")
                tier = (
                    str(raw_tier)
                    if raw_tier is not None and str(raw_tier).strip()
                    else "UNSPECIFIED"
                )
                if chunk_id:
                    struct_data.setdefault("chunk_id", chunk_id)
                if chunk_name:
                    struct_data.setdefault("chunk_name", chunk_name)
            else:
                # Fallback keserasian jika objek hasil hanya mengandungi `document`
                doc = getattr(item, "document", None)
                if doc is None:
                    continue
                doc_id = str(getattr(doc, "id", "") or getattr(doc, "name", f"doc_{rank_idx}"))
                struct_data = _mapping_to_dict(getattr(doc, "struct_data", None))
                derived_data = _mapping_to_dict(getattr(doc, "derived_struct_data", None))
                data_store_id = str(struct_data.get("data_store") or data_store_id)
                title = str(
                    struct_data.get("title")
                    or derived_data.get("title")
                    or struct_data.get("document_title")
                    or doc_id
                )
                uri = str(
                    struct_data.get("uri")
                    or struct_data.get("source_uri")
                    or derived_data.get("link")
                    or ""
                )
                raw_tier = struct_data.get("authority_tier")
                if raw_tier is None:
                    raw_tier = derived_data.get("authority_tier")
                tier = (
                    str(raw_tier)
                    if raw_tier is not None and str(raw_tier).strip()
                    else "UNSPECIFIED"
                )
                snippets = derived_data.get("snippets") or []
                if snippets and isinstance(snippets, list):
                    first_snip = snippets[0]
                    snippet_text = (
                        str(first_snip.get("snippet") or "")
                        if isinstance(first_snip, dict)
                        else str(getattr(first_snip, "snippet", first_snip))
                    )
                if not snippet_text:
                    snippet_text = str(struct_data.get("summary") or struct_data.get("text") or "")

            if filter_deprecated and is_deprecated_ppkht_source(
                source_ref=f"{doc_id} {chunk_name} {uri}",
                title_or_section=title,
                text=snippet_text,
                check_text_strict=False,
            ):
                logger.warning(
                    "Menapis hasil carian mansuh PPKHT 2004 dari %s: %s",
                    data_store_id,
                    doc_id,
                )
                continue

            # Skor relevans (atau susunan kedudukan menurun jika model_scores tiada)
            score_raw = getattr(item, "model_scores", None)
            score = round(max(0.1, 1.0 - (rank_idx * 0.05)), 4)
            rel_entry = None
            if isinstance(score_raw, dict):
                rel_entry = score_raw.get("relevance_score")
            elif score_raw is not None and hasattr(score_raw, "get"):
                try:
                    rel_entry = score_raw.get("relevance_score")
                except Exception:
                    rel_entry = None
            if rel_entry is not None:
                try:
                    values_attr = getattr(rel_entry, "values", None)
                    if values_attr is not None and len(values_attr) > 0:
                        score = round(float(values_attr[0]), 4)
                    else:
                        score = round(float(rel_entry), 4)
                except Exception:
                    pass
            elif chunk is not None:
                rel_meta = getattr(chunk, "relevance_score", None)
                if rel_meta is not None:
                    try:
                        score = round(float(rel_meta), 4)
                    except Exception:
                        pass

            results_out.append(
                SearchCitationResult(
                    document_id=doc_id,
                    title=title,
                    uri=uri,
                    snippet=snippet_text.strip(),
                    authority_tier=tier,
                    data_store_id=data_store_id,
                    relevance_score=score,
                    metadata=struct_data,
                )
            )

        return SearchEngineResponse(
            results=results_out,
            summary_text=summary_text,
            serving_config=serving_config,
        )

    def search_engine_with_summary(
        self,
        query: str,
        *,
        include_sop_store: bool = False,
        authority_tier: Optional[Union[int, str, Sequence[Union[int, str]]]] = None,
        page_size: int = 5,
        filter_deprecated: bool = True,
        raise_on_rate_limit: bool = False,
    ) -> SearchEngineResponse:
        """Menjalankan carian peringkat Engine (`CHUNKS` + `SummarySpec` Bahasa Melayu)."""
        self._last_search_summary = ""
        if not query or not query.strip() or not self.is_active:
            return SearchEngineResponse()

        search_client = self._get_search_client()
        if search_client is None:
            return SearchEngineResponse()

        authority_filter = _build_authority_filter(authority_tier)
        try:
            engine_resp = self._search_engine(
                search_client=search_client,
                query=query,
                authority_filter=authority_filter,
                page_size=page_size,
                filter_deprecated=filter_deprecated,
            )
            self._last_search_summary = engine_resp.summary_text
            return engine_resp
        except Exception as exc:
            _maybe_trip_gcp_circuit(exc)
            if raise_on_rate_limit and is_rate_limit_error(exc):
                raise
            logger.warning(
                "SearchService Engine %s gagal (%s); meneruskan secara selamat.",
                self.config.engine_id,
                exc,
            )
            return SearchEngineResponse()

    def search_bkkm_and_puu(
        self,
        query: str,
        *,
        include_sop_store: bool = False,
        authority_tier: Optional[Union[int, str, Sequence[Union[int, str]]]] = None,
        page_size: int = 5,
        filter_deprecated: bool = True,
    ) -> List[SearchCitationResult]:
        """Mencari garis panduan BKKM/PUU & korpus Engine (`CHUNKS` + `SummarySpec`)."""
        engine_resp = self.search_engine_with_summary(
            query=query,
            include_sop_store=include_sop_store,
            authority_tier=authority_tier,
            page_size=page_size,
            filter_deprecated=filter_deprecated,
        )
        return engine_resp.results[:page_size]

    # ------------------------------------------------------------------
    # (c) CheckGrounding (Ambang 0.80) untuk Audit Pra-TPR & Tanya Pakar UIP
    # ------------------------------------------------------------------
    def check_grounding(
        self,
        answer_candidate: str,
        facts: Sequence[Union[str, Dict[str, Any]]],
        *,
        threshold: Optional[float] = None,
        citation_threshold: Optional[float] = None,
        context_label: str = "Tanya Pakar UIP",
        raise_on_rate_limit: bool = False,
    ) -> GroundingCheckResult:
        """Menyemak sokongan fakta bagi jawapan menggunakan `GroundedGenerationService`.

        Ambang lalai ialah `0.80`. Jika `ENABLE_AGENT_SEARCH=false` atau SDK belum dipasang,
        kaedah memulangkan status `DILANGKAU` (`fallback_used=True`, `passed=True`) supaya
        perkhidmatan teras i-UIP-PKDKN kekal berfungsi tanpa gangguan.
        """
        eff_threshold = (
            float(threshold) if threshold is not None else float(self.config.grounding_threshold)
        )
        clean_answer = (answer_candidate or "").strip()
        if not clean_answer:
            return GroundingCheckResult(
                enabled=self.config.enabled,
                fallback_used=True,
                support_score=None,
                threshold=eff_threshold,
                passed=True,
                status="DILANGKAU",
                reason="Teks jawapan kosong; tiada semakan grounding dijalankan.",
                context_label=context_label,
            )

        normalized_facts: List[Dict[str, Any]] = []
        for idx, fact in enumerate(facts or []):
            if isinstance(fact, dict):
                ftext = str(fact.get("fact_text") or fact.get("text") or "").strip()
                attrs = {
                    str(k): str(v)
                    for k, v in (fact.get("attributes") or {}).items()
                    if v is not None
                }
                if "source" not in attrs and fact.get("section"):
                    attrs["source"] = str(fact["section"])
            else:
                ftext = str(fact).strip()
                attrs = {"source": f"fact_{idx + 1}"}
            if ftext:
                normalized_facts.append({"fact_text": ftext[:8000], "attributes": attrs})

        if not normalized_facts:
            return GroundingCheckResult(
                enabled=self.config.enabled,
                fallback_used=True,
                support_score=None,
                threshold=eff_threshold,
                passed=True,
                status="DILANGKAU",
                reason="Tiada fakta rujukan dibekalkan untuk semakan grounding.",
                context_label=context_label,
            )

        if not self.is_active:
            return GroundingCheckResult(
                enabled=self.config.enabled,
                fallback_used=True,
                support_score=None,
                threshold=eff_threshold,
                passed=True,
                status="DILANGKAU",
                reason="ENABLE_AGENT_SEARCH=false atau SDK Discovery Engine tidak aktif.",
                context_label=context_label,
            )

        grounding_client = self._get_grounding_client()
        if grounding_client is None:
            return GroundingCheckResult(
                enabled=self.config.enabled,
                fallback_used=True,
                support_score=None,
                threshold=eff_threshold,
                passed=True,
                status="DILANGKAU",
                reason="GroundedGenerationServiceClient tidak tersedia.",
                context_label=context_label,
            )

        grounding_config = (
            f"projects/{self.config.project_id}/locations/{self.config.location}"
            "/groundingConfigs/default_grounding_config"
        )

        try:
            spec_citation_threshold = (
                eff_threshold if citation_threshold is None else float(citation_threshold)
            )
            if discoveryengine is not None:
                fact_objs = [
                    discoveryengine.GroundingFact(
                        fact_text=f["fact_text"],
                        attributes=f["attributes"],
                    )
                    for f in normalized_facts
                ]
                request = discoveryengine.CheckGroundingRequest(
                    grounding_config=grounding_config,
                    answer_candidate=clean_answer,
                    facts=fact_objs,
                    grounding_spec=discoveryengine.CheckGroundingSpec(
                        citation_threshold=spec_citation_threshold
                    ),
                )
            else:
                request = {
                    "grounding_config": grounding_config,
                    "answer_candidate": clean_answer,
                    "facts": normalized_facts,
                    "grounding_spec": {"citation_threshold": spec_citation_threshold},
                }

            response = grounding_client.check_grounding(
                request=request, timeout=self.config.timeout_seconds
            )
            support_score = round(float(getattr(response, "support_score", 0.0)), 4)

            claims_out: List[ClaimGroundingDetail] = []
            unsupported: List[str] = []
            for raw_claim in getattr(response, "claims", []) or []:
                c_text = str(getattr(raw_claim, "claim_text", "")).strip()
                cit_idx = [int(i) for i in (getattr(raw_claim, "citation_indices", []) or [])]
                needs_check = getattr(raw_claim, "grounding_check_required", True)
                is_supported = (len(cit_idx) > 0) or (not needs_check)
                claims_out.append(
                    ClaimGroundingDetail(
                        claim_text=c_text,
                        supported=is_supported,
                        citation_indices=cit_idx,
                        start_pos=getattr(raw_claim, "start_pos", None),
                        end_pos=getattr(raw_claim, "end_pos", None),
                    )
                )
                if not is_supported and c_text:
                    unsupported.append(c_text)

            passed = support_score >= eff_threshold
            status = "LULUS" if passed else "AMARAN_SEMAK"
            reason = (
                f"Skor sokongan grounding {support_score:.2f} memenuhi ambang >= {eff_threshold:.2f}."
                if passed
                else (
                    f"Skor sokongan grounding {support_score:.2f} di bawah ambang "
                    f"{eff_threshold:.2f}; semak tuntutan tidak bersandar sebelum digunakan."
                )
            )
            return GroundingCheckResult(
                enabled=True,
                fallback_used=False,
                support_score=support_score,
                threshold=eff_threshold,
                passed=passed,
                status=status,
                claims=claims_out,
                unsupported_claims=unsupported,
                reason=reason,
                context_label=context_label,
            )
        except Exception as exc:
            _maybe_trip_gcp_circuit(exc)
            if raise_on_rate_limit and is_rate_limit_error(exc):
                raise
            logger.warning(
                "GroundedGenerationService.check_grounding gagal (%s); fallback selamat.",
                exc,
            )
            return GroundingCheckResult(
                enabled=self.config.enabled,
                fallback_used=True,
                support_score=None,
                threshold=eff_threshold,
                passed=True,
                status="DILANGKAU",
                reason=f"Fallback selamat kerana ralat API CheckGrounding: {exc}",
                context_label=context_label,
            )


_CLIENT_INSTANCE: Optional[AgentSearchClient] = None
_CLIENT_LOCK = threading.RLock()


def get_agent_search_client(reset: bool = False) -> AgentSearchClient:
    """Mendapatkan singleton thread-safe `AgentSearchClient`."""
    global _CLIENT_INSTANCE
    with _CLIENT_LOCK:
        if reset or _CLIENT_INSTANCE is None:
            _CLIENT_INSTANCE = AgentSearchClient()
        return _CLIENT_INSTANCE
