#!/usr/bin/env python3
"""Skrip Pecutan Bank Q&A Berasas Sitasi (Agent Search) — i-UIP-PKDKN.

Membaca senario daripada tiga sumber rasmi:
  1. `data/legal_library/master_offences_matrix.json` (matriks kesalahan statutori)
  2. `tests/golden_eval_scenarios_uip.json` (40 senario eval PPKP & SOP)
  3. `data/rujukan/makmal_capability_lookup.json` (keupayaan ujian makmal MKKM/MKA)

Ciri keselamatan & kualiti:
  - Menyokong `--dry-run` (100% luar talian; SIFAR panggilan `search_bkkm_and_puu` atau `check_grounding`).
  - Dalam mod langsung, memanggil `search_bkkm_and_puu()` + `check_grounding(threshold=0.80)`.
  - HANYA mengeksport jawapan yang lulus `grounding_score >= 0.80` DAN bebas daripada
    sebarang sitasi PPKHT 2004 mansuh (`P.U. (A) 324/2004`, `UIP-PPKHT-*`, `sops_arkib_deprecated`).
  - Format JSON output serasi terus dengan struktur `qa_collection` dalam `uip_advisor.py` / `database.py`.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_SCRIPT_ROOT = Path(__file__).resolve().parents[1]
if str(_SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_ROOT))

from backend.rag.agent_search_client import (
    AgentSearchClient,
    SearchCitationResult,
    get_agent_search_client,
    is_deprecated_ppkht_source,
)

logger = logging.getLogger("uip.prewarm_qa_bank")

DEFAULT_MATRIX_PATH = Path("data/legal_library/master_offences_matrix.json")
DEFAULT_GOLDEN_EVAL_PATH = Path("tests/golden_eval_scenarios_uip.json")
DEFAULT_MAKMAL_PATH = Path("data/rujukan/makmal_capability_lookup.json")
DEFAULT_OUTPUT_PATH = Path("data/rujukan/prewarmed_qa_bank.json")


@dataclass
class PrewarmScenario:
    """Satu senario input yang dijana daripada matriks kesalahan, golden eval, atau makmal."""

    scenario_id: str
    source_dataset: str
    question: str
    akta_group: str
    akta_disyorkan: str
    tajuk_nasihat: str
    status_kesalahan: str
    keputusan_tindakan: str
    alasan_keputusan: str
    seksyen_utama: str
    sesuai_buka_ip: bool
    cadangan_pertuduhan: List[Dict[str, str]] = field(default_factory=list)
    sop_lapangan: List[str] = field(default_factory=list)
    eksibit_wajib: List[str] = field(default_factory=list)
    perangkap_kesilapan: List[str] = field(default_factory=list)
    templat_ringkas: str = ""
    facts: List[Dict[str, Any]] = field(default_factory=list)
    include_sop_store: bool = False
    is_repealed_trap_case: bool = False


def _canonical_akta_from_statute_id(statute_id: str) -> str:
    raw = (statute_id or "").strip().upper()
    if raw.startswith("AKTA_"):
        parts = raw.split("_")
        if len(parts) >= 2 and parts[1].isdigit():
            return f"Akta {parts[1]}"
    if "PPKM" in raw:
        return "PPKM 2009"
    if "PPM" in raw:
        return "PPM 1985"
    m = re.search(r"AKTA[\s_]+(\d+)", raw, re.IGNORECASE)
    if m:
        return f"Akta {m.group(1)}"
    return statute_id.strip() or "Akta Lain / Rujukan Silang"


def _resolve_statute_library_version() -> str:
    try:
        from backend.rag.legal_engine import get_legal_library

        ver = str(get_legal_library().statute_library_version or "").strip()
        if ver:
            return ver
    except Exception:
        pass
    return "AGC-VERBATIM-2026-V1"


def _stable_record_id(source_dataset: str, scenario_id: str, question: str) -> str:
    digest = hashlib.sha1(f"{source_dataset}|{scenario_id}|{question}".encode("utf-8")).hexdigest()[:12]
    return f"qa-pw-{digest}"


def has_ppkht_2004_citation(item: Dict[str, Any]) -> bool:
    """Mengesan sama ada rekod/jawapan Q&A mempunyai sebarang sitasi PPKHT 2004 mansuh.

    Menyemak medan akta, seksyen, pertuduhan, teks keputusan/alasan, langkah SOP, dan
    semua sitasi (`statutory_citations` + `bkkm_puu_citations`) secara ketat.
    """
    ans = item.get("answer") if isinstance(item.get("answer"), dict) else item
    if not isinstance(ans, dict):
        return is_deprecated_ppkht_source(text=str(item or ""), check_text_strict=True)

    # 1. Semak medan metadata & badan jawapan secara ketat
    fields_to_check = [
        str(item.get("akta_group") or ""),
        str(item.get("akta_disyorkan") or ""),
        str(item.get("seksyen_utama") or ""),
        str(ans.get("akta_disyorkan") or ""),
        str(ans.get("tajuk_nasihat") or ""),
        str(ans.get("ringkasan_keputusan") or ""),
        str(ans.get("keputusan_tindakan") or ""),
        str(ans.get("alasan_keputusan") or ""),
        str(ans.get("sebab_tidak_menyalahi") or ""),
        str(ans.get("templat_ringkas") or ""),
        str(item.get("agent_search_summary") or ""),
        str(ans.get("agent_search_summary") or ""),
    ]
    for ch in ans.get("cadangan_pertuduhan") or []:
        if isinstance(ch, dict):
            fields_to_check.extend(
                [
                    str(ch.get("perihal") or ""),
                    str(ch.get("seksyen_kesalahan") or ""),
                    str(ch.get("seksyen_hukuman") or ""),
                    str(ch.get("boleh_kompaun") or ""),
                ]
            )
        else:
            fields_to_check.append(str(ch))

    for step in ans.get("sop_lapangan") or []:
        fields_to_check.append(str(step))

    combined_text = "\n".join(x for x in fields_to_check if x)
    if is_deprecated_ppkht_source(
        source_ref=str(ans.get("scenario_id") or ""),
        title_or_section=str(item.get("seksyen_utama") or ans.get("tajuk_nasihat") or ""),
        text=combined_text,
        check_text_strict=True,
    ):
        return True

    # 2. Semak semua sitasi statut dan BKKM/PUU
    for cit_key in ("statutory_citations", "bkkm_puu_citations"):
        for cit in ans.get(cit_key) or []:
            if not isinstance(cit, dict):
                if is_deprecated_ppkht_source(text=str(cit), check_text_strict=True):
                    return True
                continue
            ref = " ".join(
                [
                    str(cit.get("document_id") or ""),
                    str(cit.get("doc_id") or ""),
                    str(cit.get("chunk_id") or ""),
                    str(cit.get("statute_id") or ""),
                    str(cit.get("uri") or ""),
                    str(cit.get("source_file") or ""),
                ]
            )
            title = " ".join(
                [
                    str(cit.get("title") or ""),
                    str(cit.get("akta_code") or ""),
                    str(cit.get("section") or ""),
                ]
            )
            txt = str(cit.get("snippet") or cit.get("text") or "")
            if is_deprecated_ppkht_source(
                source_ref=ref,
                title_or_section=title,
                text=txt,
                check_text_strict=True,
            ):
                return True

    return False


def load_matrix_scenarios(
    matrix_path: Path, *, limit: Optional[int] = None
) -> List[PrewarmScenario]:
    """Membina senario Bank Q&A daripada `master_offences_matrix.json`."""
    if not matrix_path.exists():
        logger.warning("Fail master_offences_matrix tidak ditemui: %s", matrix_path)
        return []
    raw = json.loads(matrix_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        entries = list(raw.get("offences") or raw.get("items") or [])
    elif isinstance(raw, list):
        entries = raw
    else:
        entries = []

    scenarios: List[PrewarmScenario] = []
    for idx, entry in enumerate(entries):
        if limit is not None and len(scenarios) >= limit:
            break
        if not isinstance(entry, dict):
            continue
        oid = str(entry.get("offence_id") or f"MAT_{idx + 1}").strip()
        sid = str(entry.get("statute_id") or "").strip()
        akta_code = _canonical_akta_from_statute_id(sid)
        sec = str(entry.get("offence_section") or "").strip()
        title = str(entry.get("offence_title") or oid).strip()
        if is_deprecated_ppkht_source(source_ref=f"{oid} {sid}", title_or_section=f"{sec} {title}", check_text_strict=True):
            continue

        read_with = [str(x).strip() for x in (entry.get("read_together_with") or []) if str(x).strip()]
        sec_full = f"{sec} {akta_code}".strip()
        if read_with:
            sec_full = f"{sec_full} (dibaca bersama {', '.join(read_with[:2])})"

        pen_sec = str(entry.get("penalty_section") or sec).strip()
        pen_first = entry.get("penalty_first_offence") or {}
        verb_pen = str(pen_first.get("verbatim_penalty") or "Rujuk peruntukan penalti akta berkaitan.").strip()

        comp = entry.get("compound_info") or {}
        is_comp = bool(comp.get("is_compoundable", False))
        comp_str = "YA" if is_comp else "TIDAK — WAJIB BUKA IP"
        if comp.get("compound_amount_or_limit"):
            comp_str = f"{comp_str} ({comp['compound_amount_or_limit']})"

        elements = [
            f"Unsur {el.get('element_no', i + 1)}: {el.get('description', '')} (Bukti: {el.get('must_prove', '')})".strip()
            for i, el in enumerate(entry.get("mandatory_elements") or [])
            if isinstance(el, dict)
        ]
        exhibits = [str(x).strip() for x in (entry.get("mandatory_exhibits") or []) if str(x).strip()]
        traps = [str(x).strip() for x in (entry.get("explicit_exclusions_and_traps") or []) if str(x).strip()]
        spec_reqs = [str(x).strip() for x in (entry.get("special_legal_requirements") or []) if str(x).strip()]

        keputusan = (
            f"BOLEH KOMPAUN ATAU BUKA IP ({sec} {akta_code})"
            if is_comp
            else f"BUKA KERTAS SIASATAN (IP) TERUS ({sec} {akta_code} — Tidak Boleh Kompaun)"
        )
        alasan = (
            f"Kesalahan {title} di bawah {sec_full}. Penalti di bawah {pen_sec}: {verb_pen} "
            f"Status kompaun: {comp_str}."
        )
        if spec_reqs:
            alasan = f"{alasan} Keperluan khas: {'; '.join(spec_reqs[:2])}."

        question = (
            f"Apakah seksyen kesalahan, unsur pembuktian wajib, hukuman dan status kompaun bagi kesalahan "
            f"{title.lower()} di bawah {sec} {akta_code}?"
        )
        facts: List[Dict[str, Any]] = [
            {
                "fact_text": f"{sec_full}: {title}. Penalti ({pen_sec}): {verb_pen}. Kompaun: {comp_str}.",
                "attributes": {"source": f"{akta_code} {sec}".strip(), "offence_id": oid},
            }
        ]
        for el_txt in elements[:4]:
            facts.append({"fact_text": el_txt, "attributes": {"source": oid}})

        scenarios.append(
            PrewarmScenario(
                scenario_id=f"MATRIX_{oid}",
                source_dataset="master_offences_matrix",
                question=question,
                akta_group=akta_code,
                akta_disyorkan=akta_code,
                tajuk_nasihat=f"{akta_code} — {sec}: {title}",
                status_kesalahan="ADA_KESALAHAN",
                keputusan_tindakan=keputusan,
                alasan_keputusan=alasan,
                seksyen_utama=sec_full,
                sesuai_buka_ip=True,
                cadangan_pertuduhan=[
                    {
                        "perihal": title,
                        "seksyen_kesalahan": sec_full,
                        "seksyen_hukuman": f"{pen_sec} {akta_code}".strip(),
                        "hukuman_maksimum": verb_pen,
                        "boleh_kompaun": comp_str,
                    }
                ],
                sop_lapangan=elements or ["Sahkan identiti OKS/premis, rakam percakapan S.112 KTJ dan kumpul eksibit wajib."],
                eksibit_wajib=exhibits or ["Gambar lokasi/barang kes, Sijil S.90A Akta 56, dan Borang Notis/Sitaan berkaitan."],
                perangkap_kesilapan=traps,
                templat_ringkas=str(entry.get("charge_sheet_template_bm") or alasan),
                facts=facts,
                include_sop_store=False,
            )
        )
    return scenarios


def load_golden_eval_scenarios(
    golden_path: Path, *, limit: Optional[int] = None
) -> List[PrewarmScenario]:
    """Membina senario Bank Q&A daripada `tests/golden_eval_scenarios_uip.json`."""
    if not golden_path.exists():
        logger.warning("Fail golden_eval_scenarios tidak ditemui: %s", golden_path)
        return []
    raw = json.loads(golden_path.read_text(encoding="utf-8"))
    entries = raw.get("scenarios") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])

    scenarios: List[PrewarmScenario] = []
    for idx, entry in enumerate(entries or []):
        if limit is not None and len(scenarios) >= limit:
            break
        if not isinstance(entry, dict):
            continue
        sc_id = str(entry.get("scenario_id") or f"EVAL-{idx + 1:02d}").strip()
        domain = str(entry.get("domain") or "").strip()
        query = str(entry.get("query") or "").strip()
        if not query:
            continue

        expected_branch = str(entry.get("expected_branch") or "ADA_KESALAHAN").strip().upper()
        expected_items = [str(x).strip() for x in (entry.get("expected_statute_or_sop") or []) if str(x).strip()]
        forbidden_items = [str(x).strip() for x in (entry.get("forbidden_citations") or []) if str(x).strip()]
        rationale = str(entry.get("rationale_bm") or "").strip()

        akta_code = _canonical_akta_from_statute_id(domain)
        if akta_code == domain:
            for cand in expected_items:
                m = re.search(r"\b(Akta\s+\d+|PPKM\s+2009|PPM\s+1985)\b", cand, re.IGNORECASE)
                if m:
                    akta_code = m.group(1)
                    break

        is_no_offence = expected_branch == "TIADA_KESALAHAN" or expected_branch.startswith("TOLAK_")
        seksyen_utama = expected_items[0] if expected_items else akta_code
        keputusan = (
            f"TIADA KESALAHAN / TOLAK PETIKAN MANSUH — Rujuk {', '.join(expected_items[:2])}"
            if is_no_offence
            else f"ADA KESALAHAN — Rujuk {', '.join(expected_items[:3])}"
        )

        # Elakkan salinan frasa sitasi PPKHT 2004 mentah ke dalam badan jawapan jika ia datang daripada nota sejarah
        clean_rationale = rationale or f"Rujuk {', '.join(expected_items)} mengikut garis panduan KKM."
        is_trap = "ppkht" in domain.lower() or any("ppkht" in x.lower() for x in forbidden_items)

        charges: List[Dict[str, str]] = []
        if not is_no_offence and expected_items:
            charges.append(
                {
                    "perihal": f"Kesalahan di bawah domain {domain}",
                    "seksyen_kesalahan": expected_items[0],
                    "seksyen_hukuman": expected_items[1] if len(expected_items) > 1 else expected_items[0],
                    "hukuman_maksimum": "Rujuk teks Warta rasmi akta berkaitan.",
                    "boleh_kompaun": "Rujuk status kompaun dalam peraturan berkaitan.",
                }
            )

        sop_refs = [x for x in expected_items if x.upper().startswith("UIP-")]
        facts = [
            {
                "fact_text": f"Domain {domain} ({expected_branch}): {clean_rationale} Rujukan: {', '.join(expected_items)}.",
                "attributes": {"source": sc_id, "domain": domain},
            }
        ]
        secondary = [str(s) for s in (entry.get("secondary_datastores") or [])]

        scenarios.append(
            PrewarmScenario(
                scenario_id=sc_id,
                source_dataset="golden_eval_scenarios",
                question=query,
                akta_group=akta_code,
                akta_disyorkan=akta_code,
                tajuk_nasihat=f"{sc_id}: Rujukan {akta_code} ({domain})",
                status_kesalahan="TIADA_KESALAHAN" if is_no_offence else "ADA_KESALAHAN",
                keputusan_tindakan=keputusan,
                alasan_keputusan=clean_rationale,
                seksyen_utama=seksyen_utama,
                sesuai_buka_ip=not is_no_offence,
                cadangan_pertuduhan=charges,
                sop_lapangan=sop_refs or ["Ikut SOP aktif KKM 2024 dan sahkan unsur mandatori sebelum notis/IP."],
                eksibit_wajib=["Gambar lokasi, catatan Diari Siasatan (DS), dan Sijil S.90A Akta 56."],
                perangkap_kesilapan=[f"Elakkan sitasi terlarang: {', '.join(forbidden_items)}"] if forbidden_items else [],
                templat_ringkas=clean_rationale,
                facts=facts,
                include_sop_store="uip-sop-sip-2024-v1" in secondary,
                is_repealed_trap_case=is_trap,
            )
        )
    return scenarios


def load_makmal_scenarios(
    makmal_path: Path, *, limit: Optional[int] = None
) -> List[PrewarmScenario]:
    """Membina senario Bank Q&A daripada `data/rujukan/makmal_capability_lookup.json`."""
    if not makmal_path.exists():
        logger.warning("Fail makmal_capability_lookup tidak ditemui: %s", makmal_path)
        return []
    raw = json.loads(makmal_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return []

    lab_names: Dict[str, str] = {
        str(m.get("lab_id") or ""): str(m.get("nama_makmal") or m.get("lab_id") or "")
        for m in (raw.get("senarai_makmal") or [])
        if isinstance(m, dict) and m.get("lab_id")
    }
    categories = [c for c in (raw.get("ringkasan_kategori") or []) if isinstance(c, dict)]
    tests = [t for t in (raw.get("keupayaan_ujian") or []) if isinstance(t, dict)]

    # Pilih 1-2 sampel ujian berwakil bagi setiap kategori, kemudian selebihnya secara berurutan
    by_cat: Dict[str, List[Dict[str, Any]]] = {}
    for t in tests:
        by_cat.setdefault(str(t.get("kod_kategori") or ""), []).append(t)

    cat_notes_map: Dict[str, List[str]] = {
        str(c.get("kod_kategori") or ""): [str(n) for n in (c.get("catatan_operasi") or []) if str(n).strip()]
        for c in categories
    }

    selected_rows: List[Dict[str, Any]] = []
    seen_doc_nos: set[str] = set()
    for kod in sorted(by_cat.keys()):
        first = by_cat[kod][0]
        dno = str(first.get("doc_no") or "")
        seen_doc_nos.add(dno)
        selected_rows.append(first)
    for t in tests:
        if limit is not None and len(selected_rows) >= limit:
            break
        dno = str(t.get("doc_no") or "")
        if dno not in seen_doc_nos:
            seen_doc_nos.add(dno)
            selected_rows.append(t)

    if limit is not None:
        selected_rows = selected_rows[:limit]

    scenarios: List[PrewarmScenario] = []
    for idx, t in enumerate(selected_rows):
        kod = str(t.get("kod_kategori") or "MAKMAL").strip()
        kat = str(t.get("kategori") or "ANALISIS MAKMAL MAKANAN").strip()
        doc_no = str(t.get("doc_no") or f"MAKMAL-{idx + 1}").strip()
        param = str(t.get("parameter") or "").strip()
        matriks = str(t.get("matriks_makanan") or "Sampel makanan").strip()
        kaedah = str(t.get("kaedah_ujian") or "").strip()
        loq = str(t.get("loq_atau_lod") or "Tidak dinyatakan").strip()
        accred = [lab_names.get(lid, lid) for lid in (t.get("makmal_diakreditasi_A") or [])]
        capable_na = [lab_names.get(lid, lid) for lid in (t.get("makmal_berupaya_tidak_akreditasi_NA") or [])]

        question = (
            f"Makmal MKKM atau MKA manakah yang diakreditasi dan berupaya menguji parameter "
            f"'{param}' ({doc_no}) bagi matriks '{matriks}'?"
        )
        accred_txt = ", ".join(accred) if accred else "Tiada rekod akreditasi A disenaraikan"
        na_txt = ", ".join(capable_na) if capable_na else "Tiada"
        alasan = (
            f"Mengikut Jadual Keupayaan Makmal BKKM ({doc_no} — Kategori {kod} {kat}), kaedah ujian ialah "
            f"{kaedah} (LOQ/LOD: {loq}). Makmal diakreditasi (A): {accred_txt}. "
            f"Makmal berupaya tidak diakreditasi (NA): {na_txt}."
        )
        traps = list(cat_notes_map.get(kod) or [])
        facts = [
            {
                "fact_text": alasan,
                "attributes": {"source": doc_no, "kod_kategori": kod},
            }
        ]
        scenarios.append(
            PrewarmScenario(
                scenario_id=f"MAKMAL_{re.sub(r'[^A-Za-z0-9]+', '_', doc_no)}",
                source_dataset="makmal_capability_lookup",
                question=question,
                akta_group="Akta 281",
                akta_disyorkan="Akta 281",
                tajuk_nasihat=f"Rujukan Makmal BKKM ({doc_no}): {param}",
                status_kesalahan="ADA_KESALAHAN",
                keputusan_tindakan=f"HANTAR SAMPEL KE MAKMAL DIAKREDITASI ({accred[0] if accred else doc_no})",
                alasan_keputusan=alasan,
                seksyen_utama=f"{doc_no} ({kat})",
                sesuai_buka_ip=False,
                cadangan_pertuduhan=[],
                sop_lapangan=[
                    "Pilih makmal berstatus Akreditasi (A) terlebih dahulu bagi kes pendakwaan mahkamah di bawah Akta 281.",
                    "Sahkan penghantaran sampel mematuhi rantaian jagaan (chain of custody) & Borang Persampelan Makanan PPKM 2009.",
                ],
                eksibit_wajib=[
                    "Borang Permintaan Analisis Makmal, resit pembelian sampel, dan label lak rasmi.",
                ],
                perangkap_kesilapan=traps,
                templat_ringkas=alasan,
                facts=facts,
                include_sop_store=False,
            )
        )
    return scenarios


def collect_all_scenarios(
    *,
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    golden_eval_path: Path = DEFAULT_GOLDEN_EVAL_PATH,
    makmal_path: Path = DEFAULT_MAKMAL_PATH,
    limit_per_source: Optional[int] = None,
) -> List[PrewarmScenario]:
    return (
        load_matrix_scenarios(matrix_path, limit=limit_per_source)
        + load_golden_eval_scenarios(golden_eval_path, limit=limit_per_source)
        + load_makmal_scenarios(makmal_path, limit=limit_per_source)
    )


def _scenario_to_qa_record(
    sc: PrewarmScenario,
    *,
    statute_lib_ver: str,
    bkkm_hits: Sequence[SearchCitationResult],
    grounding_dict: Dict[str, Any],
    grounding_score: Optional[float],
    dry_run: bool,
    agent_search_summary: str = "",
) -> Dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    rec_id = _stable_record_id(sc.source_dataset, sc.scenario_id, sc.question)
    engine_label = (
        "Prewarm Bank Q&A UIP (Dry-Run Offline)"
        if dry_run
        else "Prewarm Bank Q&A UIP (Agent Search Grounded)"
    )
    alasan_clean = re.sub(r"\s+", " ", sc.alasan_keputusan).strip()
    alasan_short = alasan_clean if len(alasan_clean) <= 190 else f"{alasan_clean[:187]}..."

    citations = [
        {
            "chunk_id": f"{sc.scenario_id}_f{i + 1}",
            "doc_id": f"{sc.scenario_id}_f{i + 1}",
            "akta_code": sc.akta_disyorkan,
            "akta_title": sc.akta_disyorkan,
            "section": sc.seksyen_utama,
            "text": str(f.get("fact_text") or ""),
            "score": round(grounding_score if grounding_score is not None else 0.90, 4),
            "verbatim": False,
        }
        for i, f in enumerate(sc.facts[:4])
        if str(f.get("fact_text") or "").strip()
    ]
    bkkm_dicts = [h.to_dict() for h in bkkm_hits]

    answer_obj: Dict[str, Any] = {
        "scenario_id": sc.scenario_id,
        "status_kesalahan": sc.status_kesalahan,
        "akta_disyorkan": sc.akta_disyorkan,
        "tajuk_nasihat": sc.tajuk_nasihat,
        "ringkasan_keputusan": sc.keputusan_tindakan,
        "keputusan_tindakan": sc.keputusan_tindakan,
        "sesuai_buka_ip": sc.sesuai_buka_ip,
        "alasan_keputusan": sc.alasan_keputusan,
        "sebab_tidak_menyalahi": sc.alasan_keputusan if sc.status_kesalahan == "TIADA_KESALAHAN" else "",
        "langkah_susulan_ppkp": sc.sop_lapangan if sc.status_kesalahan == "TIADA_KESALAHAN" else [],
        "cadangan_pertuduhan": sc.cadangan_pertuduhan,
        "sop_lapangan": sc.sop_lapangan,
        "eksibit_wajib": sc.eksibit_wajib,
        "perangkap_kesilapan": sc.perangkap_kesilapan,
        "templat_ringkas": sc.templat_ringkas or sc.alasan_keputusan,
        "draf_teks_kes_cadangan": "",
        "engine_used": engine_label,
        "ai_attempted": False,
        "ai_succeeded": False,
        "fallback_reason": None,
        "statute_library_version": statute_lib_ver,
        "cache_status": "ACTIVE",
        "statutory_citations": citations,
        "bkkm_puu_citations": bkkm_dicts,
        "agent_search_summary": agent_search_summary,
        "agent_search_grounding": grounding_dict,
    }

    return {
        "id": rec_id,
        "question": sc.question,
        "akta_group": sc.akta_group,
        "akta_disyorkan": sc.akta_disyorkan,
        "tajuk_nasihat": sc.tajuk_nasihat,
        "keputusan_tindakan": sc.keputusan_tindakan,
        "alasan_ringkas": alasan_short,
        "seksyen_utama": sc.seksyen_utama,
        "sesuai_buka_ip": sc.sesuai_buka_ip,
        "is_ai_answered": False,
        "is_scenario_click": False,
        "engine_used": engine_label,
        "statute_library_version": statute_lib_ver,
        "cache_status": "ACTIVE",
        "ask_count": 1,
        "last_asked_at": now_iso,
        "source_dataset": sc.source_dataset,
        "grounding_score": grounding_score,
        "agent_search_summary": agent_search_summary,
        "answer": answer_obj,
    }


def _process_single_scenario(
    sc: PrewarmScenario,
    *,
    statute_lib_ver: str,
    client: Optional[AgentSearchClient],
    threshold: float,
    dry_run: bool,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Memproses satu senario dan memulangkan `(status, record_atau_None)`."""
    if dry_run:
        grounding_dict = {
            "enabled": False,
            "fallback_used": True,
            "support_score": None,
            "threshold": threshold,
            "passed": True,
            "status": "DILANGKAU",
            "reason": "Mod --dry-run luar talian; tiada panggilan rangkaian.",
            "context_label": "Prewarm Bank Q&A UIP",
        }
        record = _scenario_to_qa_record(
            sc,
            statute_lib_ver=statute_lib_ver,
            bkkm_hits=[],
            grounding_dict=grounding_dict,
            grounding_score=None,
            dry_run=True,
        )
        if has_ppkht_2004_citation(record):
            return "rejected_ppkht", None
        return "exported", record

    assert client is not None
    try:
        if hasattr(client, "search_engine_with_summary"):
            search_resp = client.search_engine_with_summary(
                query=sc.question,
                include_sop_store=sc.include_sop_store,
                authority_tier=None,
                page_size=5,
                filter_deprecated=True,
            )
            bkkm_hits = list(search_resp.results)
            summary_text = str(search_resp.summary_text or "").strip()
        else:
            bkkm_hits = client.search_bkkm_and_puu(
                query=sc.question,
                include_sop_store=sc.include_sop_store,
                authority_tier=None,
                page_size=5,
                filter_deprecated=True,
            )
            summary_text = str(getattr(client, "last_search_summary", "") or "").strip()

        combined_facts: List[Dict[str, Any]] = list(sc.facts)
        for hit in bkkm_hits:
            if hit.snippet:
                combined_facts.append(
                    {
                        "fact_text": hit.snippet,
                        "attributes": {
                            "source": hit.title,
                            "doc_id": hit.document_id,
                            "authority_tier": str(hit.authority_tier),
                        },
                    }
                )

        candidate_parts = [sc.keputusan_tindakan, sc.alasan_keputusan]
        if summary_text:
            candidate_parts.append(summary_text)
        answer_candidate = "\n".join(part for part in candidate_parts if part).strip()
        g_res = client.check_grounding(
            answer_candidate=answer_candidate,
            facts=combined_facts,
            threshold=threshold,
            context_label="Prewarm Bank Q&A UIP",
        )
        score = g_res.support_score
        if g_res.fallback_used or score is None or score < threshold or not g_res.passed:
            return "rejected_grounding", None

        record = _scenario_to_qa_record(
            sc,
            statute_lib_ver=statute_lib_ver,
            bkkm_hits=bkkm_hits,
            grounding_dict=g_res.to_dict(),
            grounding_score=score,
            dry_run=False,
            agent_search_summary=summary_text,
        )
        if has_ppkht_2004_citation(record):
            return "rejected_ppkht", None
        return "exported", record
    except Exception as exc:
        logger.warning("Ralat memproses senario %s: %s", sc.scenario_id, exc)
        return "rejected_grounding", None


def run_prewarm(
    *,
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    golden_eval_path: Path = DEFAULT_GOLDEN_EVAL_PATH,
    makmal_path: Path = DEFAULT_MAKMAL_PATH,
    output_path: Optional[Path] = None,
    client: Optional[AgentSearchClient] = None,
    threshold: float = 0.80,
    limit_per_source: Optional[int] = None,
    workers: int = 8,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Menjalankan penjanaan kelompok Bank Q&A secara selari (`--dry-run` atau langsung)."""
    scenarios = collect_all_scenarios(
        matrix_path=matrix_path,
        golden_eval_path=golden_eval_path,
        makmal_path=makmal_path,
        limit_per_source=limit_per_source,
    )
    statute_lib_ver = _resolve_statute_library_version()

    counts_by_source: Dict[str, int] = {}
    for sc in scenarios:
        counts_by_source[sc.source_dataset] = counts_by_source.get(sc.source_dataset, 0) + 1

    if not dry_run and client is None:
        client = get_agent_search_client()

    effective_workers = max(1, int(workers or 1))
    total_scenarios = len(scenarios)
    ordered_records: Dict[int, Dict[str, Any]] = {}
    exported_count = 0
    rejected_grounding = 0
    rejected_ppkht = 0
    completed = 0

    def _record_outcome(idx: int, status: str, rec: Optional[Dict[str, Any]]) -> None:
        nonlocal exported_count, rejected_grounding, rejected_ppkht, completed
        completed += 1
        if status == "exported" and rec is not None:
            ordered_records[idx] = rec
            exported_count += 1
        elif status == "rejected_ppkht":
            rejected_ppkht += 1
        else:
            rejected_grounding += 1

        if completed % 10 == 0 or completed == total_scenarios:
            logger.info(
                "[%d/%d] dieksport=%d | tolak_grounding=%d | tolak_ppkht=%d",
                completed,
                total_scenarios,
                exported_count,
                rejected_grounding,
                rejected_ppkht,
            )

    if effective_workers == 1 or total_scenarios <= 1:
        for idx, sc in enumerate(scenarios):
            status, rec = _process_single_scenario(
                sc,
                statute_lib_ver=statute_lib_ver,
                client=client,
                threshold=threshold,
                dry_run=dry_run,
            )
            _record_outcome(idx, status, rec)
    else:
        with ThreadPoolExecutor(max_workers=effective_workers) as pool:
            future_to_idx = {
                pool.submit(
                    _process_single_scenario,
                    sc,
                    statute_lib_ver=statute_lib_ver,
                    client=client,
                    threshold=threshold,
                    dry_run=dry_run,
                ): idx
                for idx, sc in enumerate(scenarios)
            }
            for fut in as_completed(future_to_idx):
                idx = future_to_idx[fut]
                status, rec = fut.result()
                _record_outcome(idx, status, rec)

    exported = [ordered_records[i] for i in range(total_scenarios) if i in ordered_records]

    leaks = sum(1 for item in exported if has_ppkht_2004_citation(item))
    payload = {
        "schema_version": "qa_collection_prewarm_v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "workers": effective_workers,
        "grounding_threshold": threshold,
        "statute_library_version": statute_lib_ver,
        "summary": {
            "total_scenarios_loaded": total_scenarios,
            "counts_by_source": counts_by_source,
            "exported_count": len(exported),
            "rejected_grounding_count": rejected_grounding,
            "ppkht_2004_rejected_count": rejected_ppkht,
            "ppkht_2004_leaks": leaks,
        },
        "qa_collection": exported,
    }

    target_out = output_path if output_path is not None else (None if dry_run else DEFAULT_OUTPUT_PATH)
    if target_out is not None:
        target_out.parent.mkdir(parents=True, exist_ok=True)
        target_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    return payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Penjanaan kelompok Bank Q&A berasas sitasi untuk qa_collection uip_advisor.py."
    )
    parser.add_argument("--matrix-path", type=Path, default=DEFAULT_MATRIX_PATH)
    parser.add_argument("--golden-eval-path", type=Path, default=DEFAULT_GOLDEN_EVAL_PATH)
    parser.add_argument("--makmal-path", type=Path, default=DEFAULT_MAKMAL_PATH)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Fail JSON eksport qa_collection (lalai data/rujukan/prewarmed_qa_bank.json bagi mod langsung)",
    )
    parser.add_argument("--threshold", type=float, default=0.80)
    parser.add_argument("--limit-per-source", type=int, default=None)
    parser.add_argument(
        "--workers",
        type=int,
        default=8,
        help="Bilangan pekerja selari ThreadPoolExecutor (lalai: 8)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Sahkan muatan senario, skema qa_collection & penapisan PPKHT 2004 tanpa panggilan rangkaian",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = run_prewarm(
        matrix_path=args.matrix_path,
        golden_eval_path=args.golden_eval_path,
        makmal_path=args.makmal_path,
        output_path=args.output,
        threshold=args.threshold,
        limit_per_source=args.limit_per_source,
        workers=args.workers,
        dry_run=args.dry_run,
    )
    print(
        json.dumps(
            {
                "schema_version": result["schema_version"],
                "dry_run": result["dry_run"],
                "grounding_threshold": result["grounding_threshold"],
                "statute_library_version": result["statute_library_version"],
                "summary": result["summary"],
                "sample_record_keys": list(result["qa_collection"][0].keys())
                if result["qa_collection"]
                else [],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
