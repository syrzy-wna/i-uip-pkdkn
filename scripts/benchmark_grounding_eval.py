#!/usr/bin/env python3
"""Penanda Aras Automatik Ranking + CheckGrounding — i-UIP-PKDKN.

Membaca `data/legal_library/master_offences_matrix.json`, membina kes ujian berstruktur
daripada setiap entri kesalahan, menjalankan semakan `AgentSearchClient.rerank_candidates()`
dan `AgentSearchClient.check_grounding(threshold=0.80)`, serta menjana laporan skor
dalam format JSON dan CSV.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_SCRIPT_ROOT = Path(__file__).resolve().parents[1]
if str(_SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_ROOT))

from backend.rag.agent_search_client import AgentSearchClient, get_agent_search_client


@dataclass
class BenchmarkCaseResult:
    """Keputusan satu kes penanda aras daripada `master_offences_matrix.json`."""

    offence_id: str
    statute_id: str
    offence_section: str
    query: str
    top_ranked_id: str
    expected_top_id: str
    top1_rank_hit: bool
    grounding_score: Optional[float]
    grounding_threshold: float
    grounding_status: str
    grounding_passed: bool
    fallback_used: bool
    latency_ms: float


def load_offences_matrix(matrix_path: Path) -> List[Dict[str, Any]]:
    """Memuatkan senarai entri daripada `master_offences_matrix.json`."""
    raw = json.loads(matrix_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for key in ("offences", "items", "records"):
            val = raw.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    raise ValueError(f"Format master_offences_matrix.json tidak dikenali: {matrix_path}")


def _build_case_payload(
    offence: Dict[str, Any],
    distractor: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Membina soalan ujian, calon ranking, fakta rujukan, dan draf jawapan bagi 1 entri."""
    offence_id = str(offence.get("offence_id") or "UNKNOWN_OFFENCE")
    statute_id = str(offence.get("statute_id") or "UNKNOWN_STATUTE")
    section = str(offence.get("offence_section") or "")
    title = str(offence.get("offence_title") or "")
    read_with = offence.get("read_together_with") or []
    read_with_str = ", ".join(str(x) for x in read_with) if isinstance(read_with, list) else str(read_with)

    elements = offence.get("mandatory_elements") or []
    elem_texts: List[str] = []
    for el in elements:
        if isinstance(el, dict):
            desc = str(el.get("description") or "").strip()
            prove = str(el.get("must_prove") or "").strip()
            if desc:
                elem_texts.append(f"{desc} (Pembuktian: {prove})" if prove else desc)

    fact_text = (
        f"{statute_id} {section}: {title}. "
        + (f"Dibaca bersama: {read_with_str}. " if read_with_str else "")
        + ("Elemen wajib: " + "; ".join(elem_texts) if elem_texts else "")
    ).strip()

    query = f"Apakah seksyen pertuduhan dan elemen wajib bagi kesalahan {title} di bawah {statute_id}?"
    answer_candidate = (
        f"Kesalahan {title} merupakan kesalahan di bawah {section} {statute_id}"
        + (f" dibaca bersama {read_with_str}" if read_with_str else "")
        + "."
    )

    candidates: List[Dict[str, Any]] = [
        {
            "chunk_id": offence_id,
            "akta_code": statute_id,
            "section": section,
            "text": fact_text,
            "source_file": f"data/akta/{statute_id}.pdf",
            "score": 0.72,
        }
    ]
    if distractor is not None:
        d_id = str(distractor.get("offence_id") or "DISTRACTOR")
        d_stat = str(distractor.get("statute_id") or "")
        d_sec = str(distractor.get("offence_section") or "")
        d_title = str(distractor.get("offence_title") or "")
        candidates.insert(
            0,
            {
                "chunk_id": d_id,
                "akta_code": d_stat,
                "section": d_sec,
                "text": f"{d_stat} {d_sec}: {d_title}.",
                "source_file": f"data/akta/{d_stat}.pdf",
                "score": 0.75,
            },
        )

    return {
        "offence_id": offence_id,
        "statute_id": statute_id,
        "offence_section": section,
        "query": query,
        "candidates": candidates,
        "facts": [{"fact_text": fact_text, "attributes": {"source": offence_id, "statute": statute_id}}],
        "answer_candidate": answer_candidate,
    }


def run_benchmark(
    matrix_path: Path,
    *,
    client: Optional[AgentSearchClient] = None,
    threshold: float = 0.80,
    limit: Optional[int] = None,
    output_json: Optional[Path] = None,
    output_csv: Optional[Path] = None,
) -> Dict[str, Any]:
    """Menjalankan penanda aras Ranking + CheckGrounding dan menulis laporan JSON/CSV."""
    offences = load_offences_matrix(matrix_path)
    if limit is not None and limit > 0:
        offences = offences[:limit]

    search_client = client or get_agent_search_client()
    results: List[BenchmarkCaseResult] = []

    total = len(offences)
    for idx, off in enumerate(offences):
        distractor = offences[(idx + 1) % total] if total > 1 else None
        payload = _build_case_payload(off, distractor=distractor)

        t0 = time.perf_counter()
        ranked = search_client.rerank_candidates(
            query=payload["query"],
            candidates=payload["candidates"],
            top_n=2,
        )
        grounding = search_client.check_grounding(
            answer_candidate=payload["answer_candidate"],
            facts=payload["facts"],
            threshold=threshold,
            context_label="Benchmark Penanda Aras Matriks Kesalahan",
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        top_id = str(ranked[0].get("chunk_id", "")) if ranked else ""
        results.append(
            BenchmarkCaseResult(
                offence_id=payload["offence_id"],
                statute_id=payload["statute_id"],
                offence_section=payload["offence_section"],
                query=payload["query"],
                top_ranked_id=top_id,
                expected_top_id=payload["offence_id"],
                top1_rank_hit=(top_id == payload["offence_id"]),
                grounding_score=grounding.support_score,
                grounding_threshold=grounding.threshold,
                grounding_status=grounding.status,
                grounding_passed=grounding.passed,
                fallback_used=grounding.fallback_used,
                latency_ms=elapsed_ms,
            )
        )

    scored_vals = [r.grounding_score for r in results if r.grounding_score is not None]
    avg_score = round(sum(scored_vals) / len(scored_vals), 4) if scored_vals else None
    passed_count = sum(1 for r in results if r.grounding_passed)
    top1_hits = sum(1 for r in results if r.top1_rank_hit)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "matrix_path": str(matrix_path),
        "agent_search_active": search_client.is_active,
        "threshold": threshold,
        "summary": {
            "total_cases": len(results),
            "top1_rank_hits": top1_hits,
            "top1_rank_accuracy": round(top1_hits / len(results), 4) if results else 0.0,
            "grounding_passed_count": passed_count,
            "grounding_pass_rate": round(passed_count / len(results), 4) if results else 0.0,
            "average_grounding_score": avg_score,
            "fallback_cases": sum(1 for r in results if r.fallback_used),
        },
        "cases": [asdict(r) for r in results],
    }

    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    if output_csv is not None:
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "offence_id",
            "statute_id",
            "offence_section",
            "top_ranked_id",
            "expected_top_id",
            "top1_rank_hit",
            "grounding_score",
            "grounding_threshold",
            "grounding_status",
            "grounding_passed",
            "fallback_used",
            "latency_ms",
        ]
        with output_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for r in results:
                row = asdict(r)
                row.pop("query", None)
                writer.writerow(row)

    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Penanda aras Ranking + CheckGrounding berasaskan master_offences_matrix.json."
    )
    parser.add_argument(
        "--matrix",
        type=Path,
        default=Path("data/legal_library/master_offences_matrix.json"),
        help="Laluan ke data/legal_library/master_offences_matrix.json",
    )
    parser.add_argument("--limit", type=int, default=20, help="Bilangan kes diuji (0 = semua)")
    parser.add_argument("--threshold", type=float, default=0.80, help="Ambang CheckGrounding")
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("benchmark_grounding_report.json"),
        help="Fail output laporan JSON",
    )
    parser.add_argument(
        "--output-csv",
        type=Path,
        default=Path("benchmark_grounding_report.csv"),
        help="Fail output laporan CSV",
    )
    args = parser.parse_args(argv)

    limit = None if args.limit <= 0 else args.limit
    report = run_benchmark(
        matrix_path=args.matrix,
        threshold=args.threshold,
        limit=limit,
        output_json=args.output_json,
        output_csv=args.output_csv,
    )
    print(json.dumps(report["summary"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
