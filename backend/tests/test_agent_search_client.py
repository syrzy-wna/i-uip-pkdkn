"""Suite ujian pytest offline bagi pakej integrasi Google Cloud Agent Search (i-UIP-PKDKN).

Menggunakan `unittest.mock` sepenuhnya supaya semua ujian dapat dijalankan secara offline
di dalam VM tanpa memerlukan sambungan internet atau panggilan API GCP sebenar.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

PKG_ROOT = Path(__file__).resolve().parents[2]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from backend.rag.agent_search_client import (
    AgentSearchClient,
    AgentSearchConfig,
    is_deprecated_ppkht_source,
)
from scripts.benchmark_grounding_eval import run_benchmark
from scripts.ingest_and_export_layout import (
    collect_clean_documents,
    export_layout_to_local_archive,
    is_clean_ingestion_candidate,
    load_and_validate_manifest_jsonl,
)
from scripts.prewarm_qa_bank_agent_search import (
    DEFAULT_GOLDEN_EVAL_PATH,
    DEFAULT_MAKMAL_PATH,
    DEFAULT_MATRIX_PATH,
    has_ppkht_2004_citation,
    run_prewarm,
)
from scripts.prewarm_wave2_bkkm_and_field import (
    DEFAULT_EXISTING_BANK_PATH,
    DEFAULT_INVENTORY_PATH,
    merge_into_qa_bank,
    record_or_question_has_ppkht_2004,
    run_wave2_prewarm,
)


@dataclass
class FakeStatuteChunk:
    """Replika serasi 100% dengan `backend.rag.statutory_store.StatuteChunk`."""

    chunk_id: str
    akta_code: str
    akta_title: str
    section: str
    text: str
    source_file: str
    score: float = 0.0
    max_fine_hint: str = ""
    is_compoundable_hint: str = ""


def _sample_chunks() -> list[FakeStatuteChunk]:
    return [
        FakeStatuteChunk(
            chunk_id="ak852_s17",
            akta_code="Akta 852",
            akta_title="Akta Kawalan Produk Merokok Demi Kesihatan Awam 2024",
            section="Seksyen 17(1)",
            text="Larangan merokok bagi orang belum dewasa di bawah umur 18 tahun.",
            source_file="data/akta/AKTA_852.pdf",
            score=0.71,
        ),
        FakeStatuteChunk(
            chunk_id="ak852_s10",
            akta_code="Akta 852",
            akta_title="Akta Kawalan Produk Merokok Demi Kesihatan Awam 2024",
            section="Seksyen 10(1)",
            text="Larangan mempamerkan produk merokok secara terbuka di tempat jualan.",
            source_file="data/akta/AKTA_852.pdf",
            score=0.68,
        ),
    ]


# ---------------------------------------------------------------------------
# 1. Ujian Mod ENABLE_AGENT_SEARCH=false (Fallback Selamat)
# ---------------------------------------------------------------------------
def test_disabled_mode_safe_fallback() -> None:
    cfg = AgentSearchConfig(enabled=False, project_id="proj-iuip-test", location="global")
    mock_rank = MagicMock()
    mock_search = MagicMock()
    mock_grounding = MagicMock()

    client = AgentSearchClient(
        config=cfg,
        rank_client=mock_rank,
        search_client=mock_search,
        grounding_client=mock_grounding,
    )
    assert client.is_active is False

    # (a) Rerank fallback mengekalkan susunan asal tanpa panggil API
    chunks = _sample_chunks()
    reranked = client.rerank_candidates("pamer vape di kaunter", chunks, top_n=2)
    assert [c.chunk_id for c in reranked] == ["ak852_s17", "ak852_s10"]
    mock_rank.rank.assert_not_called()

    # (b) Carian BKKM/PUU pulangkan senarai kosong secara selamat
    hits = client.search_bkkm_and_puu("garis panduan premis makanan BKKM", include_sop_store=True)
    assert hits == []
    mock_search.search.assert_not_called()

    # (c) CheckGrounding pulangkan status DILANGKAU & passed=True (tidak menyekat aliran tempatan)
    g_res = client.check_grounding(
        answer_candidate="Seksyen 10(1) Akta 852 melarang pameran terbuka produk merokok.",
        facts=["Seksyen 10(1) Akta 852: Larangan pameran produk merokok."],
        threshold=0.80,
    )
    assert g_res.enabled is False
    assert g_res.fallback_used is True
    assert g_res.passed is True
    assert g_res.status == "DILANGKAU"
    assert g_res.support_score is None
    mock_grounding.check_grounding.assert_not_called()


# ---------------------------------------------------------------------------
# 2. Ujian Reranking (RankService semantic-ranker-default@latest)
# ---------------------------------------------------------------------------
def test_rerank_candidates_reorders_statute_chunks_and_updates_scores() -> None:
    cfg = AgentSearchConfig(
        enabled=True,
        project_id="proj-iuip-test",
        location="global",
        ranking_model="semantic-ranker-default@latest",
    )
    mock_rank = MagicMock()
    mock_rank.rank.return_value = SimpleNamespace(
        records=[
            SimpleNamespace(id="ak852_s10", score=0.94),
            SimpleNamespace(id="ak852_s17", score=0.41),
        ]
    )

    client = AgentSearchClient(config=cfg, rank_client=mock_rank)
    assert client.is_active is True

    chunks = _sample_chunks()
    reranked = client.rerank_candidates("kedai serbaneka pamer vape di kaunter", chunks, top_n=2)

    assert [c.chunk_id for c in reranked] == ["ak852_s10", "ak852_s17"]
    assert reranked[0].score == pytest.approx(0.94)
    assert reranked[1].score == pytest.approx(0.41)
    # Pastikan dataclass asal tidak dimutasi secara in-place
    assert chunks[0].score == pytest.approx(0.71)
    mock_rank.rank.assert_called_once()


def test_rerank_candidates_api_error_graceful_fallback() -> None:
    cfg = AgentSearchConfig(enabled=True, project_id="proj-iuip-test")
    mock_rank = MagicMock()
    mock_rank.rank.side_effect = RuntimeError("Simulated GCP 503 Unavailable")

    client = AgentSearchClient(config=cfg, rank_client=mock_rank)
    chunks = _sample_chunks()
    reranked = client.rerank_candidates("pamer vape", chunks, top_n=2)

    assert [c.chunk_id for c in reranked] == ["ak852_s17", "ak852_s10"]


# ---------------------------------------------------------------------------
# 3. Ujian Carian BKKM & PUU (dan opsyenal SOP SIP 2024) + authority_tier
# ---------------------------------------------------------------------------
def test_search_bkkm_and_puu_with_authority_tier_and_optional_sop_store() -> None:
    cfg = AgentSearchConfig(
        enabled=True,
        project_id="proj-iuip-test",
        location="global",
        engine_id="uip-agent-search-engine",
        bkkm_data_store_id="uip-rujukan-bkkm-v1",
        sop_data_store_id="uip-sop-sip-2024-v1",
    )

    bkkm_chunk_item = SimpleNamespace(
        chunk=SimpleNamespace(
            id="chunk_bkkm_01",
            name=(
                "projects/proj-iuip-test/locations/global/collections/default_collection"
                "/dataStores/uip-rujukan-bkkm-v1/branches/default_branch"
                "/documents/bkkm_gp_01/chunks/chunk_bkkm_01"
            ),
            content="Premis makanan wajib mematuhi PPKM 2009 dan pensijilan BeSS.",
            document_metadata=SimpleNamespace(
                uri="gs://iuip-bucket/03_rujukan_bkkm_puu/gp_premis_bkkm_2024.pdf",
                title="Garis Panduan Penggredan Premis Makanan BKKM 2024",
                struct_data={"authority_tier": 3},
            ),
        ),
        model_scores={"relevance_score": 0.91},
    )
    sop_chunk_item = SimpleNamespace(
        chunk=SimpleNamespace(
            id="chunk_sop_01",
            name=(
                "projects/proj-iuip-test/locations/global/collections/default_collection"
                "/dataStores/uip-sop-sip-2024-v1/branches/default_branch"
                "/documents/sop_umum_02_07/chunks/chunk_sop_01"
            ),
            content="Susunan Folio A hingga D Kertas Siasatan sebelum hantar TPR.",
            document_metadata=SimpleNamespace(
                uri="gs://iuip-bucket/02_sop_sip_2024/UIP-UMUM-02-07.md",
                title="UIP-UMUM-02-07 Penyediaan Kertas Siasatan (Pindaan 2024)",
                struct_data={"authority_tier": 2},
            ),
        ),
        model_scores={"relevance_score": 0.87},
    )

    mock_search = MagicMock()
    mock_search.search.side_effect = [
        SimpleNamespace(
            results=[bkkm_chunk_item],
            summary=SimpleNamespace(summary_text="Premis makanan tertakluk kepada PPKM 2009."),
        ),
        SimpleNamespace(
            results=[bkkm_chunk_item, sop_chunk_item],
            summary=SimpleNamespace(
                summary_text="Ringkasan BKKM & SOP: patuhi PPKM 2009 dan susun Folio A-D."
            ),
        ),
        SimpleNamespace(results=[bkkm_chunk_item], summary=SimpleNamespace(summary_text="")),
        SimpleNamespace(results=[bkkm_chunk_item, sop_chunk_item], summary=SimpleNamespace(summary_text="")),
    ]

    client = AgentSearchClient(config=cfg, search_client=mock_search)
    # 1. Lalai authority_tier=None memanggil servingConfig Engine dengan CHUNKS + SummarySpec
    default_hits = client.search_bkkm_and_puu(
        query="penggredan premis makanan",
        include_sop_store=False,
        page_size=3,
    )
    assert len(default_hits) == 1
    assert client.last_search_summary == "Premis makanan tertakluk kepada PPKM 2009."

    req_default = mock_search.search.call_args_list[0].kwargs["request"]
    if isinstance(req_default, dict):
        serving_cfg = req_default["serving_config"]
        filter_default = req_default["filter"]
        c_spec = req_default["content_search_spec"]
        assert c_spec["search_result_mode"] == "CHUNKS"
        assert "extractive_content_spec" not in c_spec
        assert c_spec["summary_spec"] == {
            "summary_result_count": 5,
            "include_citations": True,
            "language_code": "ms",
        }
    else:
        serving_cfg = req_default.serving_config
        filter_default = req_default.filter
        c_spec = req_default.content_search_spec
        assert "CHUNKS" in str(c_spec.search_result_mode)
        assert c_spec.summary_spec.summary_result_count == 5
        assert c_spec.summary_spec.include_citations is True
        assert c_spec.summary_spec.language_code == "ms"
        assert not getattr(c_spec, "extractive_content_spec", None)

    assert (
        serving_cfg
        == "projects/proj-iuip-test/locations/global/collections/default_collection/engines/uip-agent-search-engine/servingConfigs/default_search"
    )
    assert filter_default == ""

    # 2. Carian Engine bersama summary_text + penormalan alias string "TIER_3_BKKM_PUU" -> integer 3
    engine_resp = client.search_engine_with_summary(
        query="penggredan premis makanan dan susunan folio kertas siasatan",
        include_sop_store=True,
        authority_tier="TIER_3_BKKM_PUU",
        page_size=3,
    )
    hits = engine_resp.results
    assert engine_resp.summary_text == "Ringkasan BKKM & SOP: patuhi PPKM 2009 dan susun Folio A-D."
    assert len(hits) == 2
    assert hits[0].document_id == "bkkm_gp_01"
    assert hits[0].data_store_id == "uip-rujukan-bkkm-v1"
    assert hits[0].authority_tier == "3"
    assert "PPKM 2009" in hits[0].snippet
    assert hits[1].document_id == "sop_umum_02_07"
    assert hits[1].data_store_id == "uip-sop-sip-2024-v1"
    assert hits[1].authority_tier == "2"

    second_call_req = mock_search.search.call_args_list[1].kwargs["request"]
    filter_expr = second_call_req["filter"] if isinstance(second_call_req, dict) else second_call_req.filter
    assert filter_expr == "authority_tier = 3"

    # 3. Carian menggunakan integer eksplisit 3 & senarai [1, 2]
    client.search_bkkm_and_puu(query="rujukan puu", authority_tier=3, page_size=2)
    req_int = mock_search.search.call_args_list[2].kwargs["request"]
    assert (req_int["filter"] if isinstance(req_int, dict) else req_int.filter) == "authority_tier = 3"

    client.search_bkkm_and_puu(query="statut sop", authority_tier=[1, 2], page_size=2)
    req_multi = mock_search.search.call_args_list[3].kwargs["request"]
    assert (req_multi["filter"] if isinstance(req_multi, dict) else req_multi.filter) == "(authority_tier = 1 OR authority_tier = 2)"


# ---------------------------------------------------------------------------
# 4. Ujian CheckGrounding (< 0.80 vs >= 0.80)
# ---------------------------------------------------------------------------
def test_check_grounding_below_threshold_flags_warning() -> None:
    cfg = AgentSearchConfig(enabled=True, project_id="proj-iuip-test", grounding_threshold=0.80)
    mock_grounding = MagicMock()
    mock_grounding.check_grounding.return_value = SimpleNamespace(
        support_score=0.62,
        claims=[
            SimpleNamespace(
                claim_text="Borang Sitaan ialah Seksyen 38 Akta 852.",
                citation_indices=[],
                grounding_check_required=True,
                start_pos=0,
                end_pos=40,
            ),
            SimpleNamespace(
                claim_text="Seksyen 10(1) Akta 852 melarang pameran terbuka.",
                citation_indices=[0],
                grounding_check_required=True,
                start_pos=41,
                end_pos=90,
            ),
        ],
    )

    client = AgentSearchClient(config=cfg, grounding_client=mock_grounding)
    res = client.check_grounding(
        answer_candidate="Borang Sitaan ialah Seksyen 38 Akta 852. Seksyen 10(1) Akta 852 melarang pameran terbuka.",
        facts=["Seksyen 36 Akta 852 ialah Senarai Benda Disita; Seksyen 10(1) melarang pameran terbuka."],
        threshold=0.80,
        context_label="Audit Pra-TPR",
    )

    assert res.fallback_used is False
    assert res.support_score == pytest.approx(0.62)
    assert res.passed is False
    assert res.status == "AMARAN_SEMAK"
    assert res.unsupported_claims == ["Borang Sitaan ialah Seksyen 38 Akta 852."]
    assert res.context_label == "Audit Pra-TPR"


def test_check_grounding_at_or_above_threshold_passes() -> None:
    cfg = AgentSearchConfig(enabled=True, project_id="proj-iuip-test", grounding_threshold=0.80)
    mock_grounding = MagicMock()
    mock_grounding.check_grounding.return_value = SimpleNamespace(
        support_score=0.92,
        claims=[
            SimpleNamespace(
                claim_text="Senarai benda disita dikeluarkan di bawah Seksyen 36 Akta 852.",
                citation_indices=[0],
                grounding_check_required=True,
                start_pos=0,
                end_pos=62,
            )
        ],
    )

    client = AgentSearchClient(config=cfg, grounding_client=mock_grounding)
    res = client.check_grounding(
        answer_candidate="Senarai benda disita dikeluarkan di bawah Seksyen 36 Akta 852.",
        facts=["Seksyen 36 Akta 852: Senarai benda yang disita hendaklah disediakan."],
        threshold=0.80,
        context_label="Tanya Pakar UIP",
    )

    assert res.fallback_used is False
    assert res.support_score == pytest.approx(0.92)
    assert res.passed is True
    assert res.status == "LULUS"
    assert res.unsupported_claims == []


# ---------------------------------------------------------------------------
# 5. Ujian Penolakan Fail & Sumber PPKHT 2004 Mansuh
# ---------------------------------------------------------------------------
def test_rejects_deprecated_ppkht_2004_in_rerank_search_and_ingestion(tmp_path: Path) -> None:
    # (i) Pengesanan terus
    assert is_deprecated_ppkht_source("data/sop_kkm_2024/sops_arkib_deprecated/UIP-PPKHT-01-16.md") is True
    assert is_deprecated_ppkht_source("doc_ppkht", "Peraturan 11 PPKHT 2004 [P.U. (A) 324/2004]") is True
    assert is_deprecated_ppkht_source("data/sop_kkm_2024/sops_aktif/UIP-AKPMDKA-01-24.md") is False

    # (ii) Penolakan dalam rerank_candidates
    cfg = AgentSearchConfig(enabled=False)
    client = AgentSearchClient(config=cfg)
    mixed = [
        FakeStatuteChunk(
            chunk_id="ppkht_old",
            akta_code="PPKHT 2004",
            akta_title="Peraturan-Peraturan Kawalan Hasil Tembakau 2004",
            section="Peraturan 11(1)",
            text="Larangan merokok di bawah P.U. (A) 324/2004.",
            source_file="data/sop_kkm_2024/sops_arkib_deprecated/UIP-PPKHT-01-16.md",
            score=0.99,
        ),
        _sample_chunks()[1],
    ]
    cleaned = client.rerank_candidates("larangan merokok", mixed, top_n=5)
    assert [c.chunk_id for c in cleaned] == ["ak852_s10"]

    # (iii) Penolakan dalam search_bkkm_and_puu (format result.chunk)
    cfg_on = AgentSearchConfig(enabled=True, project_id="proj-iuip-test")
    deprecated_chunk_item = SimpleNamespace(
        chunk=SimpleNamespace(
            id="chunk_dep_01",
            name=(
                "projects/proj-iuip-test/locations/global/collections/default_collection"
                "/dataStores/uip-sop-sip-2024-v1/branches/default_branch"
                "/documents/uip_ppkht_02_16/chunks/chunk_dep_01"
            ),
            content="Rujuk Peraturan 13 PPKHT 2004.",
            document_metadata=SimpleNamespace(
                uri="gs://iuip-bucket/sops_arkib_deprecated/UIP-PPKHT-02-16.md",
                title="UIP-PPKHT-02-16 Penguatkuasaan PPKHT 2004",
                struct_data={"authority_tier": 2},
            ),
        )
    )
    active_chunk_item = SimpleNamespace(
        chunk=SimpleNamespace(
            id="chunk_act_01",
            name=(
                "projects/proj-iuip-test/locations/global/collections/default_collection"
                "/dataStores/uip-rujukan-bkkm-v1/branches/default_branch"
                "/documents/ak852_rujukan_01/chunks/chunk_act_01"
            ),
            content="Pelaksanaan Notis Seksyen 47 Akta 852.",
            document_metadata=SimpleNamespace(
                uri="gs://iuip-bucket/03_rujukan_bkkm_puu/akta852_2024.pdf",
                title="Rujukan Pelaksanaan Akta 852 (2024)",
                struct_data={"authority_tier": 3},
            ),
        )
    )
    mock_search = MagicMock()
    mock_search.search.return_value = SimpleNamespace(
        results=[deprecated_chunk_item, active_chunk_item],
        summary=SimpleNamespace(summary_text="Rujuk Seksyen 47 Akta 852."),
    )
    client_on = AgentSearchClient(config=cfg_on, search_client=mock_search)
    search_hits = client_on.search_bkkm_and_puu("larangan merokok")
    assert [h.document_id for h in search_hits] == ["ak852_rujukan_01"]

    # (iv) Penolakan dalam skrip ingest_and_export_layout.py + eksport arkib lokal
    akta_dir = tmp_path / "data" / "akta"
    aktif_dir = tmp_path / "data" / "sop_kkm_2024" / "sops_aktif"
    dep_dir = tmp_path / "data" / "sop_kkm_2024" / "sops_arkib_deprecated"
    akta_dir.mkdir(parents=True)
    aktif_dir.mkdir(parents=True)
    dep_dir.mkdir(parents=True)

    (akta_dir / "AKTA_852_RINGKAS.txt").write_text("Seksyen 10(1) Akta 852", encoding="utf-8")
    (aktif_dir / "UIP-AKPMDKA-01-24.md").write_text("# SOP Aktif\n| Kod | Status |\n| --- | --- |\n| S10 | Aktif |\n", encoding="utf-8")
    dep_file = dep_dir / "UIP-PPKHT-01-16.md"
    dep_file.write_text("# SOP Mansuh PPKHT 2004", encoding="utf-8")

    ok, reason = is_clean_ingestion_candidate(dep_file)
    assert ok is False
    assert "mansuh" in reason.lower() or "terlarang" in reason.lower()

    accepted, rejected = collect_clean_documents(tmp_path)
    accepted_rels = {r.relative_path for r in accepted}
    assert "data/akta/AKTA_852_RINGKAS.txt" in accepted_rels
    assert "data/sop_kkm_2024/sops_aktif/UIP-AKPMDKA-01-24.md" in accepted_rels
    assert all("UIP-PPKHT" not in r.relative_path for r in accepted)
    assert any("UIP-PPKHT-01-16.md" in item["path"] for item in rejected)

    export_dir = tmp_path / "exported_layout"
    manifest = export_layout_to_local_archive(accepted, export_dir)
    assert manifest["total_exported"] == 2
    assert manifest["post_2027_retention_ready"] is True
    assert (export_dir / "manifest.json").exists()


# ---------------------------------------------------------------------------
# 6. Ujian Penanda Aras Automatik (benchmark_grounding_eval.py)
# ---------------------------------------------------------------------------
def test_benchmark_grounding_eval_generates_json_and_csv(tmp_path: Path) -> None:
    matrix_file = tmp_path / "master_offences_matrix.json"
    matrix_file.write_text(
        json.dumps(
            [
                {
                    "offence_id": "AKTA_852_S10_1",
                    "statute_id": "AKTA_852",
                    "offence_section": "Seksyen 10(1)",
                    "read_together_with": ["P.U. (A) 260/2024"],
                    "offence_title": "Mempamerkan produk merokok secara terbuka di kaunter jualan",
                    "mandatory_elements": [
                        {
                            "element_no": 1,
                            "description": "Produk merokok dipamerkan secara terbuka.",
                            "must_prove": "Gambar foto dan Borang Seksyen 36 Akta 852.",
                        }
                    ],
                },
                {
                    "offence_id": "AKTA_154_S13_1",
                    "statute_id": "AKTA_154",
                    "offence_section": "Seksyen 13(1)",
                    "read_together_with": [],
                    "offence_title": "Membiakkan serangga pembawa penyakit",
                    "mandatory_elements": [],
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cfg = AgentSearchConfig(enabled=True, project_id="proj-iuip-test")
    mock_rank = MagicMock()
    mock_rank.rank.side_effect = [
        SimpleNamespace(records=[SimpleNamespace(id="AKTA_852_S10_1", score=0.95)]),
        SimpleNamespace(records=[SimpleNamespace(id="AKTA_154_S13_1", score=0.91)]),
    ]
    mock_grounding = MagicMock()
    mock_grounding.check_grounding.side_effect = [
        SimpleNamespace(support_score=0.90, claims=[]),
        SimpleNamespace(support_score=0.72, claims=[]),
    ]
    client = AgentSearchClient(
        config=cfg, rank_client=mock_rank, grounding_client=mock_grounding
    )

    out_json = tmp_path / "bench.json"
    out_csv = tmp_path / "bench.csv"
    report = run_benchmark(
        matrix_path=matrix_file,
        client=client,
        threshold=0.80,
        limit=2,
        output_json=out_json,
        output_csv=out_csv,
    )

    assert report["summary"]["total_cases"] == 2
    assert report["summary"]["top1_rank_hits"] == 2
    assert report["summary"]["grounding_passed_count"] == 1
    assert report["summary"]["average_grounding_score"] == pytest.approx(0.81)
    assert out_json.exists()
    assert out_csv.exists()
    csv_lines = out_csv.read_text(encoding="utf-8").strip().splitlines()
    assert len(csv_lines) == 3  # 1 header + 2 kes


# ---------------------------------------------------------------------------
# 7. Ujian Penapisan Fail Sokongan Case-Insensitive & Manifest JSONL
# ---------------------------------------------------------------------------
def test_ingest_case_insensitive_support_exclusions_and_manifest_jsonl(tmp_path: Path) -> None:
    akta_dir = tmp_path / "data" / "akta"
    aktif_dir = tmp_path / "data" / "sop_kkm_2024" / "sops_aktif"
    rujukan_dir = tmp_path / "data" / "rujukan"
    akta_dir.mkdir(parents=True)
    aktif_dir.mkdir(parents=True)
    rujukan_dir.mkdir(parents=True)

    (akta_dir / "AKTA_852.txt").write_text("Seksyen 10(1) Akta 852", encoding="utf-8")
    (akta_dir / "PANDUAN_MUAT_NAIK_WARTA_AGC.md").write_text("# Panduan dalaman", encoding="utf-8")
    (akta_dir / "SUMBER_WARTA_AGC.json").write_text("{}", encoding="utf-8")
    (akta_dir / "Sumber_Warta_AGC.JSON").write_text("{}", encoding="utf-8")
    (aktif_dir / "UIP-AKPMDKA-01-24.md").write_text("# SOP Aktif", encoding="utf-8")
    (rujukan_dir / "makmal_capability_lookup.json").write_text('{"senarai_makmal": []}', encoding="utf-8")
    (rujukan_dir / "drive_inventory_report.json").write_text("{}", encoding="utf-8")
    (rujukan_dir / "discovery_engine_manifest.jsonl").write_text("", encoding="utf-8")
    (rujukan_dir / "prewarmed_qa_bank.json").write_text("{}", encoding="utf-8")

    accepted, rejected = collect_clean_documents(tmp_path)
    accepted_rels = {r.relative_path for r in accepted}
    rejected_names = {Path(item["path"]).name.lower() for item in rejected}

    assert "data/akta/AKTA_852.txt" in accepted_rels
    assert "data/sop_kkm_2024/sops_aktif/UIP-AKPMDKA-01-24.md" in accepted_rels
    assert "data/rujukan/makmal_capability_lookup.json" in accepted_rels
    assert len(accepted) == 3

    for excluded_name in (
        "panduan_muat_naik_warta_agc.md",
        "sumber_warta_agc.json",
        "drive_inventory_report.json",
        "discovery_engine_manifest.jsonl",
        "prewarmed_qa_bank.json",
    ):
        assert excluded_name in rejected_names

    # Sahkan integer authority_tier
    tiers = {r.relative_path: r.authority_tier for r in accepted}
    assert tiers["data/akta/AKTA_852.txt"] == 1
    assert tiers["data/sop_kkm_2024/sops_aktif/UIP-AKPMDKA-01-24.md"] == 2
    assert tiers["data/rujukan/makmal_capability_lookup.json"] == 3

    # Ujian mod metadata JSONL + kuarantin PPKHT 2004
    manifest_path = tmp_path / "manifest.jsonl"
    manifest_rows = [
        {
            "id": "agc_AKTA_852",
            "dataStoreId": "uip-statut-agc-v1",
            "structData": {"title": "Akta 852", "authority_tier": 1, "repo_path": "data/akta/AKTA_852.pdf"},
        },
        {
            "id": "sop_UIP_PPKHT_01_16",
            "dataStoreId": "uip-sop-sip-2024-v1",
            "structData": {
                "title": "SOP PPKHT 2004 Mansuh",
                "authority_tier": 2,
                "repo_path": "data/sop_kkm_2024/sops_arkib_deprecated/UIP-PPKHT-01-16.md",
            },
        },
        {
            "id": "bkkm_makmal",
            "dataStoreId": "uip-rujukan-bkkm-v1",
            "structData": {"title": "Rujukan Makmal", "authority_tier": "TIER_3_BKKM_PUU"},
        },
    ]
    manifest_path.write_text("\n".join(json.dumps(r) for r in manifest_rows), encoding="utf-8")

    grouped, man_rejected = load_and_validate_manifest_jsonl(manifest_path)
    assert len(grouped["uip-statut-agc-v1"]) == 1
    assert len(grouped["uip-rujukan-bkkm-v1"]) == 1
    assert "uip-sop-sip-2024-v1" not in grouped
    assert grouped["uip-rujukan-bkkm-v1"][0]["structData"]["authority_tier"] == 3
    assert len(man_rejected) == 1
    assert man_rejected[0]["id"] == "sop_UIP_PPKHT_01_16"


# ---------------------------------------------------------------------------
# 8. Ujian Pengasingan use_ai=False, fast_mode & from_qa_collection
# ---------------------------------------------------------------------------
def test_advisor_and_auditor_skip_agent_search_on_offline_fast_and_qa_collection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend.core.database import UIPDatabase
    from backend.core.model_router import UIPModelRouter
    from backend.rag.agent_search_client import GroundingCheckResult
    from backend.services.ip_auditor import IPTechnicalAuditor
    from backend.services.uip_advisor import UIPAdvisorService

    fake_client = MagicMock()
    fake_client.is_active = True
    fake_client.rerank_candidates.side_effect = lambda query, candidates, top_n=5: list(candidates)[:top_n]
    fake_client.search_bkkm_and_puu.return_value = []
    fake_client.check_grounding.return_value = GroundingCheckResult(
        enabled=True,
        fallback_used=False,
        support_score=0.91,
        threshold=0.80,
        passed=True,
        status="LULUS",
        context_label="Ujian",
    )

    import backend.rag.agent_search_client as as_mod

    monkeypatch.setattr(as_mod, "get_agent_search_client", lambda reset=False: fake_client)

    router = UIPModelRouter()
    db = UIPDatabase(db_path=tmp_path / "qa_test.db")
    advisor = UIPAdvisorService(router=router, db=db)

    # (a) use_ai=False tidak boleh memanggil search_bkkm_and_puu atau check_grounding
    res_fast = advisor.consult(
        question="kedai serbaneka pamer vape secara terbuka di kaunter",
        akta_hint="Akta 852",
        use_ai=False,
    )
    assert res_fast["akta_disyorkan"] == "Akta 852"
    fake_client.search_bkkm_and_puu.assert_not_called()
    fake_client.check_grounding.assert_not_called()

    # (b) Laluan pulang awal from_qa_collection juga mesti langkau Agent Search
    monkeypatch.setattr(
        db,
        "find_similar_answered_question",
        lambda question, akta_hint="Semua", min_score=0.85: {
            "id": "qa-mock-1",
            "question": question,
            "akta_group": "Akta 852",
            "ask_count": 2,
            "is_ai_answered": False,
            "similarity_percent": 100,
            "answer": {
                **res_fast,
                "from_qa_collection": False,
            },
        },
    )
    res_qa = advisor.consult(
        question="kedai serbaneka pamer vape secara terbuka di kaunter",
        akta_hint="Akta 852",
        use_ai=False,
    )
    assert res_qa["from_qa_collection"] is True
    fake_client.search_bkkm_and_puu.assert_not_called()
    fake_client.check_grounding.assert_not_called()

    # (c) ip_auditor.py fast_mode=True melangkau check_grounding; fast_mode=False guna tpr_notes
    auditor = IPTechnicalAuditor(router=router)
    sample_ip = (
        "KESALAHAN: Pameran vape Seksyen 10(1) Akta 852 di Kuala Terengganu.\n"
        "Diari Siasatan (DS) Seksyen 119 KTJ dan rakaman percakapan Seksyen 112 KTJ lengkap.\n"
        "Senarai Benda Disita Seksyen 36 Akta 852 dan Sijil Seksyen 90A Akta Keterangan 1950 disertakan."
    )
    rep_fast = auditor.audit_ip(
        raw_text=sample_ip,
        akta_utama="Akta 852",
        use_ollama_redaction=False,
        fast_mode=True,
    )
    assert rep_fast.agent_search_grounding is None
    fake_client.check_grounding.assert_not_called()

    monkeypatch.setattr(router, "run_compliance_decision", lambda **kwargs: (None, "offline-mock"))
    rep_full = auditor.audit_ip(
        raw_text=sample_ip,
        akta_utama="Akta 852",
        use_ollama_redaction=False,
        fast_mode=False,
    )
    assert rep_full.agent_search_grounding is not None
    assert rep_full.agent_search_grounding["status"] == "LULUS"
    fake_client.check_grounding.assert_called_once()
    called_answer = fake_client.check_grounding.call_args.kwargs["answer_candidate"]
    assert called_answer == "\n".join(rep_full.tpr_summary_notes)


# ---------------------------------------------------------------------------
# 9. Ujian --dry-run & Gerbang Grounding/PPKHT Skrip Prewarm Bank Q&A
# ---------------------------------------------------------------------------
def test_prewarm_qa_bank_dry_run_and_grounding_ppkht_gate(tmp_path: Path) -> None:
    from backend.rag.agent_search_client import SearchCitationResult

    # (a) --dry-run secara selari (workers=4) pada data repositori sebenar (0 kebocoran PPKHT 2004)
    out_repo_dry = tmp_path / "repo_dry_run.json"
    repo_dry = run_prewarm(
        matrix_path=PKG_ROOT / DEFAULT_MATRIX_PATH,
        golden_eval_path=PKG_ROOT / DEFAULT_GOLDEN_EVAL_PATH,
        makmal_path=PKG_ROOT / DEFAULT_MAKMAL_PATH,
        output_path=out_repo_dry,
        limit_per_source=2,
        workers=4,
        dry_run=True,
    )
    assert repo_dry["dry_run"] is True
    assert repo_dry["workers"] == 4
    assert repo_dry["summary"]["total_scenarios_loaded"] == 6
    assert repo_dry["summary"]["ppkht_2004_leaks"] == 0
    assert out_repo_dry.exists()
    first_item = repo_dry["qa_collection"][0]
    assert first_item["statute_library_version"]
    assert first_item["cache_status"] == "ACTIVE"
    assert first_item["answer"]["statute_library_version"] == first_item["statute_library_version"]

    # (b) Mod langsung (mock): lulus >= 0.80 dieksport, < 0.80 ditolak, sitasi PPKHT 2004 ditolak
    matrix_file = tmp_path / "matrix.json"
    matrix_file.write_text(
        json.dumps(
            [
                {
                    "offence_id": "AKTA_852_S10_1",
                    "statute_id": "AKTA_852",
                    "offence_section": "Seksyen 10(1)",
                    "read_together_with": ["P.U. (A) 260/2024"],
                    "offence_title": "Mempamerkan produk merokok secara terbuka",
                    "mandatory_elements": [],
                    "penalty_section": "Seksyen 10(2)",
                    "penalty_first_offence": {"verbatim_penalty": "Denda tidak melebihi RM20,000"},
                    "compound_info": {"is_compoundable": False},
                },
                {
                    "offence_id": "AKTA_281_S11",
                    "statute_id": "AKTA_281",
                    "offence_section": "Seksyen 11",
                    "read_together_with": [],
                    "offence_title": "Gagal mematuhi perintah penutupan premis makanan tidak suci",
                    "mandatory_elements": [],
                    "penalty_section": "Seksyen 11",
                    "penalty_first_offence": {"verbatim_penalty": "Penjara tidak melebihi 5 tahun atau denda"},
                    "compound_info": {"is_compoundable": False},
                },
                {
                    "offence_id": "AKTA_154_S13_1",
                    "statute_id": "AKTA_154",
                    "offence_section": "Seksyen 13(1)",
                    "read_together_with": [],
                    "offence_title": "Membiakkan serangga pembawa penyakit",
                    "mandatory_elements": [],
                    "penalty_section": "Seksyen 23",
                    "penalty_first_offence": {"verbatim_penalty": "Denda tidak melebihi RM10,000"},
                    "compound_info": {"is_compoundable": True},
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    golden_file = tmp_path / "golden.json"
    golden_file.write_text(json.dumps({"scenarios": []}), encoding="utf-8")
    makmal_file = tmp_path / "makmal.json"
    makmal_file.write_text(json.dumps({"senarai_makmal": [], "ringkasan_kategori": [], "keupayaan_ujian": []}), encoding="utf-8")

    cfg = AgentSearchConfig(enabled=True, project_id="proj-iuip-test", grounding_threshold=0.80)
    mock_search = MagicMock()
    # Kes 1: bersih (chunk + summary_text BM); Kes 2: summary_text memetik PPKHT 2004; Kes 3: skor rendah < 0.80
    mock_search.search.side_effect = [
        SimpleNamespace(
            results=[
                SimpleNamespace(
                    chunk=SimpleNamespace(
                        id="c_852",
                        name="projects/p/locations/global/collections/default_collection/dataStores/uip-statut-agc-v1/branches/default_branch/documents/gp_852_ok/chunks/c_852",
                        content="Seksyen 10(1) Akta 852 melarang pameran terbuka produk merokok.",
                        document_metadata=SimpleNamespace(
                            uri="gs://bucket/data/akta/AKTA_852.pdf",
                            title="Panduan Akta 852",
                            struct_data={"authority_tier": 1},
                        ),
                    )
                )
            ],
            summary=SimpleNamespace(
                summary_text="Ringkasan Akta 852: Seksyen 10(1) melarang pameran terbuka di kaunter jualan."
            ),
        ),
        SimpleNamespace(
            results=[
                SimpleNamespace(
                    chunk=SimpleNamespace(
                        id="c_281",
                        name="projects/p/locations/global/collections/default_collection/dataStores/uip-statut-agc-v1/branches/default_branch/documents/doc_clean_281/chunks/c_281",
                        content="Perintah penutupan premis Seksyen 11 Akta Makanan 1983.",
                        document_metadata=SimpleNamespace(
                            uri="gs://bucket/data/akta/AKTA_281.pdf",
                            title="Akta 281",
                            struct_data={"authority_tier": 1},
                        ),
                    )
                )
            ],
            summary=SimpleNamespace(
                summary_text="Rujuk Peraturan 11 PPKHT 2004 [P.U. (A) 324/2004] secara salah."
            ),
        ),
        SimpleNamespace(results=[], summary=SimpleNamespace(summary_text="Ringkasan Akta 154.")),
    ]
    mock_grounding = MagicMock()
    mock_grounding.check_grounding.side_effect = [
        SimpleNamespace(support_score=0.88, claims=[]),  # Lulus >= 0.80 & bebas PPKHT
        SimpleNamespace(support_score=0.95, claims=[]),  # Ditolak sebab summary_text petik PPKHT 2004
        SimpleNamespace(support_score=0.72, claims=[]),  # Ditolak sebab < 0.80
    ]

    client = AgentSearchClient(config=cfg, search_client=mock_search, grounding_client=mock_grounding)

    out_live = tmp_path / "live_prewarm.json"
    live_res = run_prewarm(
        matrix_path=matrix_file,
        golden_eval_path=golden_file,
        makmal_path=makmal_file,
        output_path=out_live,
        client=client,
        threshold=0.80,
        workers=1,
        dry_run=False,
    )
    assert out_live.exists()
    assert live_res["summary"]["exported_count"] == 1
    assert live_res["summary"]["ppkht_2004_rejected_count"] == 1
    assert live_res["summary"]["rejected_grounding_count"] == 1
    assert live_res["summary"]["ppkht_2004_leaks"] == 0
    exported_rec = live_res["qa_collection"][0]
    assert exported_rec["answer"]["scenario_id"] == "MATRIX_AKTA_852_S10_1"
    assert (
        exported_rec["agent_search_summary"]
        == "Ringkasan Akta 852: Seksyen 10(1) melarang pameran terbuka di kaunter jualan."
    )
    assert exported_rec["answer"]["agent_search_summary"] == exported_rec["agent_search_summary"]
    assert has_ppkht_2004_citation({"akta_disyorkan": "PPKHT 2004"}) is True
    assert has_ppkht_2004_citation({"agent_search_summary": "Peraturan 11 PPKHT 2004"}) is True

    # (c) Seeder idempoten ke DB (muncul dalam Soalan Terdahulu & dipadankan oleh find_similar_answered_question)
    from backend.core.database import UIPDatabase

    seed_db = UIPDatabase(db_path=tmp_path / "seed_prewarm.db")
    seed_1 = seed_db.seed_prewarmed_qa_bank(out_live)
    assert seed_1 == {"loaded": 1, "inserted": 1, "skipped": 0}
    seed_2 = seed_db.seed_prewarmed_qa_bank(out_live)
    assert seed_2 == {"loaded": 1, "inserted": 0, "skipped": 1}

    listed = seed_db.list_advisor_answered_questions()
    assert listed["total_questions"] >= 1
    assert any(it["id"] == exported_rec["id"] for it in listed["items"])

    matched_sim = seed_db.find_similar_answered_question(
        exported_rec["question"], akta_hint="Akta 852"
    )
    assert matched_sim is not None
    assert matched_sim["id"] == exported_rec["id"]


# ---------------------------------------------------------------------------
# 10. Ujian Gelombang 2 (BKKM/PUU, Baki Matriks, Bahasa Pasar & Anti-429 Merge)
# ---------------------------------------------------------------------------
def test_prewarm_wave2_dry_run_sources_and_zero_ppkht_leaks(tmp_path: Path) -> None:
    existing_path = PKG_ROOT / DEFAULT_EXISTING_BANK_PATH
    before_bytes = existing_path.read_bytes() if existing_path.exists() else None

    # 1) Terhadap bank kosong terasing, kesemua >=95 kesalahan matriks & >=200 BKKM/PUU & 80-100 bahasa pasar mesti dijana
    empty_bank = tmp_path / "empty_bank.json"
    empty_bank.write_text('{"qa_collection": []}', encoding="utf-8")
    res_full = run_wave2_prewarm(
        matrix_path=PKG_ROOT / DEFAULT_MATRIX_PATH,
        existing_bank_path=empty_bank,
        inventory_path=PKG_ROOT / DEFAULT_INVENTORY_PATH,
        merge_into_path=existing_path,  # mesti diabaikan dalam mod --dry-run
        grounding_threshold=0.68,
        workers=2,
        dry_run=True,
    )
    assert res_full["dry_run"] is True
    assert res_full["grounding_threshold"] == pytest.approx(0.68)
    counts_full = res_full["summary"]["counts_by_source"]
    assert counts_full["master_offences_matrix"] >= 95
    assert counts_full["bkkm_puu_drive"] >= 200
    assert 80 <= counts_full["field_slang_ppkp"] <= 100
    assert res_full["summary"]["exported_count"] == res_full["summary"]["total_scenarios_loaded"]
    assert res_full["summary"]["ppkht_2004_leaks"] == 0

    # 2) Terhadap prewarmed_qa_bank.json sebenar (selepas gabungan Gelombang 2), penapisan baki berjalan bersih tanpa mengubah fail
    res = run_wave2_prewarm(
        matrix_path=PKG_ROOT / DEFAULT_MATRIX_PATH,
        existing_bank_path=existing_path,
        inventory_path=PKG_ROOT / DEFAULT_INVENTORY_PATH,
        merge_into_path=existing_path,
        grounding_threshold=0.68,
        workers=2,
        dry_run=True,
    )
    assert res["dry_run"] is True
    assert res["summary"]["ppkht_2004_leaks"] == 0
    if before_bytes is not None:
        assert existing_path.read_bytes() == before_bytes


def test_prewarm_wave2_threshold_override_429_retry_ppkht_block_and_atomic_merge(
    tmp_path: Path,
) -> None:
    from backend.core.database import UIPDatabase

    # Bank sedia ada: 2 rekod (1 rekod AKTA_852_S3_1 sudah wujud supaya ditapis daripada baki matriks)
    bank_file = tmp_path / "prewarmed_qa_bank.json"
    existing_records = [
        {
            "id": "qa-pw-existing-1",
            "question": "Apakah seksyen bagi kesalahan produk tembakau tidak berdaftar S.3(1)?",
            "akta_group": "Akta 852",
            "akta_disyorkan": "Akta 852",
            "tajuk_nasihat": "S.3(1) Akta 852",
            "keputusan_tindakan": "BUKA IP",
            "alasan_ringkas": "Seksyen 3(1) Akta 852.",
            "seksyen_utama": "Seksyen 3(1) Akta 852",
            "sesuai_buka_ip": True,
            "is_ai_answered": False,
            "is_scenario_click": False,
            "engine_used": "Prewarm Gelombang 1",
            "statute_library_version": "AGC-VERBATIM-2026-V1",
            "cache_status": "ACTIVE",
            "source_dataset": "master_offences_matrix",
            "answer": {
                "scenario_id": "MATRIX_AKTA_852_S3_1",
                "akta_disyorkan": "Akta 852",
                "keputusan_tindakan": "BUKA IP",
                "alasan_keputusan": "Seksyen 3(1) Akta 852.",
                "statute_library_version": "AGC-VERBATIM-2026-V1",
                "cache_status": "ACTIVE",
            },
        },
        {
            "id": "qa-pw-existing-2",
            "question": "Soalan sedia ada yang mesti dikekalkan 100 peratus utuh?",
            "akta_group": "Akta 281",
            "akta_disyorkan": "Akta 281",
            "tajuk_nasihat": "Seksyen 11 Akta 281",
            "keputusan_tindakan": "PERINTAH TUTUP",
            "alasan_ringkas": "Seksyen 11 Akta 281.",
            "seksyen_utama": "Seksyen 11 Akta 281",
            "sesuai_buka_ip": True,
            "is_ai_answered": False,
            "is_scenario_click": False,
            "engine_used": "Prewarm Gelombang 1",
            "statute_library_version": "AGC-VERBATIM-2026-V1",
            "cache_status": "ACTIVE",
            "source_dataset": "golden_eval_scenarios",
            "answer": {
                "scenario_id": "EVAL-99",
                "akta_disyorkan": "Akta 281",
                "keputusan_tindakan": "PERINTAH TUTUP",
                "alasan_keputusan": "Seksyen 11 Akta 281.",
                "statute_library_version": "AGC-VERBATIM-2026-V1",
                "cache_status": "ACTIVE",
            },
        },
    ]
    bank_file.write_text(
        json.dumps(
            {"schema_version": "qa_collection_prewarm_v1", "qa_collection": existing_records},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    matrix_file = tmp_path / "matrix.json"
    matrix_file.write_text(
        json.dumps(
            [
                {
                    "offence_id": "AKTA_852_S3_1",
                    "statute_id": "AKTA_852",
                    "offence_section": "Seksyen 3(1)",
                    "offence_title": "Produk tembakau tidak berdaftar",
                    "mandatory_elements": [],
                    "penalty_section": "Seksyen 3(2)",
                    "penalty_first_offence": {"verbatim_penalty": "Denda RM20,000"},
                    "compound_info": {"is_compoundable": False},
                },
                {
                    "offence_id": "AKTA_852_S10_1",
                    "statute_id": "AKTA_852",
                    "offence_section": "Seksyen 10(1)",
                    "offence_title": "Mempamerkan produk merokok secara terbuka",
                    "mandatory_elements": [],
                    "penalty_section": "Seksyen 10(2)",
                    "penalty_first_offence": {"verbatim_penalty": "Denda RM20,000"},
                    "compound_info": {"is_compoundable": False},
                },
                {
                    "offence_id": "AKTA_281_S13",
                    "statute_id": "AKTA_281",
                    "offence_section": "Seksyen 13",
                    "offence_title": "Menjual makanan beracun memudaratkan kesihatan",
                    "mandatory_elements": [],
                    "penalty_section": "Seksyen 13",
                    "penalty_first_offence": {"verbatim_penalty": "Denda RM100,000"},
                    "compound_info": {"is_compoundable": False},
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    inv_file = tmp_path / "drive_inv.json"
    inv_file.write_text(
        json.dumps(
            {
                "drive_files": [
                    {
                        "drive_id": "drv_puu_01",
                        "title": "Surat Penjelasan PUU KKM mengenai MJA.pdf",
                        "top_subfolder": "Pandangan PUU KKM",
                        "folder_path": "Rujukan/Pandangan PUU KKM",
                        "target_data_store": "uip-rujukan-bkkm-v1",
                        "index_in_manifest": True,
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Set config lalai kepada 0.80 untuk membuktikan --grounding-threshold=0.68 benar-benar menimpa lalai
    cfg = AgentSearchConfig(enabled=True, project_id="proj-iuip-test", grounding_threshold=0.80)
    mock_search = MagicMock()
    # Jumlah senario dengan limit_per_source=1:
    #   - 1 missing matrix (AKTA_852_S10_1) -> search sekali (lulus 0.71 >= 0.68)
    #   - 1 bkkm_puu_drive -> kena 429 sekali, retry & dapat chunk bersih -> grounding kena 429 sekali, retry & dapat 0.64 (< 0.68 ditolak)
    #   - 1 field_slang_ppkp -> summary_text memetik PPKHT 2004 -> ditolak walaupun skor 0.96
    mock_search.search.side_effect = [
        SimpleNamespace(
            results=[
                SimpleNamespace(
                    chunk=SimpleNamespace(
                        id="c_852_10",
                        name="projects/p/locations/global/collections/default_collection/dataStores/uip-statut-agc-v1/branches/default_branch/documents/ak852_s10/chunks/c_852_10",
                        content="Seksyen 10(1) Akta 852 melarang pameran produk merokok secara terbuka.",
                        document_metadata=SimpleNamespace(
                            uri="gs://b/data/akta/AKTA_852.pdf",
                            title="Akta 852",
                            struct_data={"authority_tier": 1},
                        ),
                    )
                )
            ],
            summary=SimpleNamespace(summary_text="Seksyen 10(1) Akta 852 melarang pameran terbuka produk merokok."),
        ),
        RuntimeError("429 RATE_LIMIT_EXCEEDED quota exhausted"),
        SimpleNamespace(
            results=[
                SimpleNamespace(
                    chunk=SimpleNamespace(
                        id="c_mja",
                        name="projects/p/locations/global/collections/default_collection/dataStores/uip-rujukan-bkkm-v1/branches/default_branch/documents/puu_mja/chunks/c_mja",
                        content="Penjelasan PUU KKM berhubung Mesin Jual Air (MJA) di bawah Peraturan 360C PPM 1985.",
                        document_metadata=SimpleNamespace(
                            uri="gs://b/03_rujukan_bkkm_puu/mja.pdf",
                            title="Surat Penjelasan PUU KKM mengenai MJA.pdf",
                            struct_data={"authority_tier": 3},
                        ),
                    )
                )
            ],
            summary=SimpleNamespace(summary_text="Tuntutan tidak lengkap terhadap dokumen MJA."),
        ),
        SimpleNamespace(
            results=[
                SimpleNamespace(
                    chunk=SimpleNamespace(
                        id="c_ppkht_bad",
                        name="projects/p/locations/global/collections/default_collection/dataStores/uip-statut-agc-v1/branches/default_branch/documents/ak342/chunks/c_ppkht_bad",
                        content="Tindakan di bawah Akta 342.",
                        document_metadata=SimpleNamespace(
                            uri="gs://b/data/akta/AKTA_342.pdf",
                            title="Akta 342",
                            struct_data={"authority_tier": 1},
                        ),
                    )
                )
            ],
            summary=SimpleNamespace(summary_text="Sila guna Peraturan 11 PPKHT 2004 [P.U. (A) 324/2004]."),
        ),
    ]
    mock_grounding = MagicMock()
    mock_grounding.check_grounding.side_effect = [
        SimpleNamespace(support_score=0.71, claims=[]),  # Lulus sebab 0.71 >= 0.68 (< 0.80)
        RuntimeError("429 RESOURCE_EXHAUSTED"),
        SimpleNamespace(support_score=0.64, claims=[]),  # Ditolak sebab 0.64 < 0.68
        SimpleNamespace(support_score=0.96, claims=[]),  # Ditolak sebab summary_text petik PPKHT 2004
    ]

    sleep_calls: list[float] = []
    client = AgentSearchClient(config=cfg, search_client=mock_search, grounding_client=mock_grounding)

    wave2_res = run_wave2_prewarm(
        matrix_path=matrix_file,
        existing_bank_path=bank_file,
        inventory_path=inv_file,
        merge_into_path=bank_file,
        client=client,
        grounding_threshold=0.68,
        workers=1,
        limit_per_source=1,
        dry_run=False,
        max_retries=3,
        retry_base_delay=0.5,
        sleep_fn=sleep_calls.append,
    )

    # Sahkan 0.68 menimpa 0.80 dalam panggilan CheckGrounding
    for call in mock_grounding.check_grounding.call_args_list:
        req = call.kwargs["request"]
        thresh = req["grounding_spec"]["citation_threshold"] if isinstance(req, dict) else req.grounding_spec.citation_threshold
        assert thresh == pytest.approx(0.68)

    assert len(sleep_calls) == 2
    assert wave2_res["summary"]["retries_429_count"] == 2
    assert wave2_res["summary"]["exported_count"] == 1
    assert wave2_res["summary"]["rejected_grounding_count"] == 1
    assert wave2_res["summary"]["ppkht_2004_rejected_count"] == 1
    assert wave2_res["summary"]["ppkht_2004_leaks"] == 0

    merge_sum = wave2_res["merge_summary"]
    assert merge_sum == {
        "target_path": str(bank_file),
        "initial_count": 2,
        "added_count": 1,
        "skipped_duplicates": 0,
        "skipped_ppkht": 0,
        "final_count": 3,
    }
    assert not bank_file.with_name("prewarmed_qa_bank.json.tmp").exists()

    # Panggil merge_into_qa_bank sekali lagi dengan rekod sama + rekod PPKHT untuk sahkan anti-duplikat & anti-PPKHT
    second_merge = merge_into_qa_bank(
        bank_file,
        wave2_res["qa_collection"]
        + [{"id": "bad_q", "question": "Soalan PPKHT 2004 [P.U. (A) 324/2004]?"}],
        grounding_threshold=0.68,
    )
    assert second_merge["added_count"] == 0
    assert second_merge["skipped_duplicates"] == 1
    assert second_merge["skipped_ppkht"] == 1
    assert second_merge["final_count"] == 3
    assert record_or_question_has_ppkht_2004({"question": "Guna Peraturan 11 PPKHT 2004?"}) is True

    # Sahkan seed_prewarmed_qa_bank memuatkan kesemua 3 rekod ke Soalan Terdahulu & find_similar_answered_question
    seed_db = UIPDatabase(db_path=tmp_path / "wave2_seed.db")
    seeded = seed_db.seed_prewarmed_qa_bank(bank_file)
    assert seeded == {"loaded": 3, "inserted": 3, "skipped": 0}
    listed = seed_db.list_advisor_answered_questions()
    assert listed["total_questions"] == 3
    matched = seed_db.find_similar_answered_question(
        wave2_res["qa_collection"][0]["question"], akta_hint="Akta 852"
    )
    assert matched is not None
    assert matched["id"] == wave2_res["qa_collection"][0]["id"]


# ---------------------------------------------------------------------------
# 11. Ujian Prestasi Cache Q&A (< 100ms), Status Count & Mod Pantas Luar Talian
# ---------------------------------------------------------------------------
def test_fast_mode_skips_all_remote_calls_even_for_nuanced_query(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Memastikan Semak Kes Ini (use_ai=False) TIDAK memanggil rerank/BKKM/check_grounding/Gemini."""
    from backend.core.database import UIPDatabase
    from backend.core.model_router import UIPModelRouter
    from backend.services.uip_advisor import UIPAdvisorService

    fake_client = MagicMock()
    fake_client.is_active = True

    import backend.rag.agent_search_client as as_mod

    monkeypatch.setattr(as_mod, "get_agent_search_client", lambda reset=False: fake_client)

    router = UIPModelRouter()
    monkeypatch.setattr(router, "_genai_client", object())
    gemini_mock = MagicMock()
    monkeypatch.setattr(router, "_call_gemini_structured_json", gemini_mock)

    db = UIPDatabase(db_path=tmp_path / "fast_offline.db")
    advisor = UIPAdvisorService(router=router, db=db)

    # Soalan panjang & bernuansa yang dahulu memicu auto_ai_needed — kini mesti kekal 100% tempatan & pantas
    res = advisor.consult(
        question=(
            "Pemilik premis mendakwa tanda larangan merokok sudah dipasang di kaunter pembayaran "
            "tetapi tidak dipasang di pintu masuk utama atas alasan tuan tanah belum luluskan."
        ),
        akta_hint="Semua",
        use_ai=False,
    )
    assert res["ai_attempted"] is False
    assert res["ai_succeeded"] is False
    fake_client.rerank_candidates.assert_not_called()
    fake_client.search_bkkm_and_puu.assert_not_called()
    fake_client.check_grounding.assert_not_called()
    gemini_mock.assert_not_called()


def test_qa_memory_cache_latency_invalidation_and_status_count(tmp_path: Path) -> None:
    """Mengesahkan cache in-memory Koleksi Q&A siap < 100ms untuk ~500 rekod, terbatal automatik, dan /api/status tepat."""
    import time
    from fastapi.testclient import TestClient
    from backend.core.database import UIPDatabase
    from backend.main import app, db_service

    bank_path = PKG_ROOT / DEFAULT_EXISTING_BANK_PATH
    assert bank_path.exists()

    cache_db = UIPDatabase(db_path=tmp_path / "qa_perf_cache.db")
    seed_stats = cache_db.seed_prewarmed_qa_bank(bank_path)
    assert seed_stats["inserted"] >= 450

    initial_count = cache_db.get_advisor_qa_count()
    assert initial_count >= 450

    # Uji padanan terhadap item di hujung senarai (sebelum ini terpotong oleh had limit=200!)
    all_list = cache_db.list_advisor_answered_questions(limit=1000)
    assert all_list["total_questions"] == initial_count
    assert len(all_list["items"]) == initial_count

    tail_item = next(
        (it for it in reversed(all_list["items"]) if not it.get("is_scenario_click") and it.get("question")),
        None,
    )
    assert tail_item is not None

    # Panaskan cache dahulu
    _ = cache_db.get_advisor_qa_count()

    t0 = time.perf_counter()
    hit = cache_db.find_similar_answered_question(tail_item["question"], akta_hint="Semua")
    t_hit_ms = (time.perf_counter() - t0) * 1000.0
    assert hit is not None
    assert hit["id"] == tail_item["id"]
    assert t_hit_ms < 100.0

    # Imbasan penuh kes tanpa padanan juga mesti siap < 100ms
    t1 = time.perf_counter()
    miss = cache_db.find_similar_answered_question(
        "Ujian kepantasan imbasan penuh zzqx999 yang tiada dalam bank koleksi",
        akta_hint="Semua",
    )
    t_miss_ms = (time.perf_counter() - t1) * 1000.0
    assert miss is None
    assert t_miss_ms < 100.0

    # Pembatalan automatik cache apabila rekod ADVISOR_QA baharu dimasukkan
    sample_ans = dict(tail_item["answer"])
    sample_ans["statute_library_version"] = all_list["statute_library_version"]
    sample_ans["cache_status"] = "ACTIVE"
    sample_ans["ai_succeeded"] = True
    sample_ans["from_qa_collection"] = False
    unique_q = f"Apakah tindakan sitaan vape di luar sekolah zon khas cachetest987?"
    cache_db.insert_dev_archive(
        {
            "category": "ADVISOR_QA",
            "action_type": "TANYA_PAKAR_UIP",
            "endpoint": "/api/advisor/consult",
            "akta_utama": "Akta 852",
            "title": unique_q,
            "redacted_input_text": unique_q,
            "redacted_response_text": "Tindakan sitaan di bawah Akta 852.",
            "request_json": json.dumps({"question": unique_q, "use_ai": True}),
            "redacted_analysis_json": json.dumps(sample_ans, ensure_ascii=False),
            "model_used": "Ujian Cache",
            "is_cloud_api": 1,
            "status_summary": "BUKA IP",
        }
    )
    assert cache_db.get_advisor_qa_count() == initial_count + 1

    # Pembatalan cache penuh menurunkan kiraan ke 0 serta-merta
    cache_db.invalidate_advisor_qa_cache()
    assert cache_db.get_advisor_qa_count() == 0

    # Sahkan GET /api/status mengembalikan medan integer qa_collection_count
    client = TestClient(app)
    resp = client.get("/api/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "qa_collection_count" in body
    assert isinstance(body["qa_collection_count"], int)
    assert body["qa_collection_count"] == db_service.get_advisor_qa_count()

