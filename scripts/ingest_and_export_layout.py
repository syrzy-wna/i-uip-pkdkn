#!/usr/bin/env python3
"""Skrip Muat Naik Bersih, Import Discovery Engine & Eksport Layout Tempatan.

Fungsi utama:
  1. Mengumpul dokumen bersih dari repositori i-uip-pkdkn:
       - `data/akta/` -> prefix `01_statut_agc/` (Data Store `uip-statut-agc-v1`)
       - `data/sop_kkm_2024/sops_aktif/` -> prefix `02_sop_sip_2024/` (Data Store `uip-sop-sip-2024-v1`)
       - Direktori BKKM/PUU opsyenal -> prefix `03_rujukan_bkkm_puu/` (Data Store `uip-rujukan-bkkm-v1`)
  2. MENOLAK secara keras sebarang fail dalam `sops_arkib_deprecated/` atau fail
     PPKHT 2004 mansuh (`UIP-PPKHT-*`, `P.U. (A) 324/2004`).
  3. Memuat naik fail bersih ke GCS dan mencetuskan import dokumen Discovery Engine
     (Layout Parser) apabila `--dry-run` tidak diaktifkan.
  4. Mengeksport semula hasil teks & jadual berstruktur ke JSON + Markdown tempatan
     (`data/exported_layout_archive/`) supaya aset perundangan kekal 100% milik lokal
     selepas 30 Januari 2027.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import pymupdf as fitz  # type: ignore
except Exception:
    fitz = None  # type: ignore

try:
    from google.cloud import discoveryengine_v1 as discoveryengine  # type: ignore
except Exception:
    discoveryengine = None  # type: ignore

try:
    from google.cloud import storage as gcs_storage  # type: ignore
except Exception:
    gcs_storage = None  # type: ignore

# Sokong import relatif sama ada skrip dipanggil dari akar repo atau pakej standalone
_SCRIPT_ROOT = Path(__file__).resolve().parents[1]
if str(_SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_ROOT))

from backend.rag.agent_search_client import (
    is_deprecated_ppkht_source,
    normalize_authority_tier_value,
)

logger = logging.getLogger("uip.ingest_layout")

SUPPORTED_EXTENSIONS = {".pdf", ".md", ".txt", ".json", ".html"}

EXCLUDED_DIR_NAMES = {
    "sops_arkib_deprecated",
    "chroma_db",
    "__pycache__",
    ".git",
}

EXCLUDED_SUPPORT_FILENAMES = {
    "panduan_muat_naik_warta_agc.md",
    "sumber_warta_agc.json",
    "readme_integrasi_iuip_nerus.md",
    "drive_inventory_report.json",
    "discovery_engine_manifest.jsonl",
    "prewarmed_qa_bank.json",
}


@dataclass
class CleanDocumentRecord:
    """Rekod dokumen bersih yang layak dimuat naik dan dieksport."""

    doc_id: str
    local_path: str
    relative_path: str
    gcs_prefix: str
    data_store_id: str
    authority_tier: int
    sha256: str
    size_bytes: int
    authority_label: str = ""


def is_clean_ingestion_candidate(file_path: Path) -> Tuple[bool, str]:
    """Menentukan sama ada fail layak untuk pengindeksan Agent Search.

    Mengembalikan `(True, "OK")` jika bersih, atau `(False, sebab)` jika ditolak.
    """
    if not file_path.is_file():
        return False, "Bukan fail biasa"
    if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return False, f"Sambungan fail tidak disokong: {file_path.suffix}"

    norm_parts = {p.lower() for p in file_path.parts}
    for bad_dir in EXCLUDED_DIR_NAMES:
        if bad_dir in norm_parts:
            return False, f"Direktori terlarang/arkib mansuh: {bad_dir}"

    if is_deprecated_ppkht_source(
        source_ref=str(file_path),
        title_or_section=file_path.name,
        check_text_strict=False,
    ):
        return False, "Fail merujuk PPKHT 2004 mansuh (UIP-PPKHT / sops_arkib_deprecated)"

    # Elakkan fail panduan/metadata dalaman yang bukan sumber statut rasmi (case-insensitive)
    if file_path.name.lower() in EXCLUDED_SUPPORT_FILENAMES:
        return False, "Fail sokongan/metadata dalaman bukan sumber perundangan"

    return True, "OK"


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_doc_id(prefix: str, rel_path: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", rel_path).strip("_")[:64]
    digest = hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{slug}_{digest}"


def collect_clean_documents(
    repo_root: Path,
    *,
    bkkm_dir: Optional[Path] = None,
    statute_store_id: str = "uip-statut-agc-v1",
    sop_store_id: str = "uip-sop-sip-2024-v1",
    bkkm_store_id: str = "uip-rujukan-bkkm-v1",
) -> Tuple[List[CleanDocumentRecord], List[Dict[str, str]]]:
    """Mengumpul semua dokumen bersih dan merekodkan senarai fail yang ditolak."""
    sources: List[Tuple[Path, str, str, int, str]] = [
        (repo_root / "data" / "akta", "01_statut_agc", statute_store_id, 1, "Statut AGC"),
        (
            repo_root / "data" / "sop_kkm_2024" / "sops_aktif",
            "02_sop_sip_2024",
            sop_store_id,
            2,
            "SOP SIP 2024",
        ),
    ]
    # Juga imbas direktori sops_arkib_deprecated supaya rekod penolakan diaudit secara eksplisit
    deprecated_dir = repo_root / "data" / "sop_kkm_2024" / "sops_arkib_deprecated"
    resolved_bkkm_dir = bkkm_dir if bkkm_dir is not None else (repo_root / "data" / "rujukan")
    if resolved_bkkm_dir.exists():
        sources.append(
            (resolved_bkkm_dir, "03_rujukan_bkkm_puu", bkkm_store_id, 3, "Rujukan BKKM/PUU")
        )

    accepted: List[CleanDocumentRecord] = []
    rejected: List[Dict[str, str]] = []

    if deprecated_dir.exists():
        for dep_file in sorted(deprecated_dir.rglob("*")):
            if dep_file.is_file():
                _, reason = is_clean_ingestion_candidate(dep_file)
                rejected.append({"path": str(dep_file), "reason": reason})

    for base_dir, gcs_prefix, ds_id, tier, tier_label in sources:
        if not base_dir.exists():
            logger.info("Direktori sumber tidak wujud (dilangkau): %s", base_dir)
            continue
        for fpath in sorted(base_dir.rglob("*")):
            if not fpath.is_file():
                continue
            ok, reason = is_clean_ingestion_candidate(fpath)
            if not ok:
                rejected.append({"path": str(fpath), "reason": reason})
                continue
            try:
                rel = str(fpath.relative_to(repo_root)).replace("\\", "/")
            except ValueError:
                rel = fpath.name
            accepted.append(
                CleanDocumentRecord(
                    doc_id=_make_doc_id(gcs_prefix, rel),
                    local_path=str(fpath.resolve()),
                    relative_path=rel,
                    gcs_prefix=gcs_prefix,
                    data_store_id=ds_id,
                    authority_tier=tier,
                    authority_label=tier_label,
                    sha256=_compute_sha256(fpath),
                    size_bytes=fpath.stat().st_size,
                )
            )
    return accepted, rejected


def extract_structured_layout_local(
    file_path: Path, *, extract_pdf_tables: bool = True
) -> Dict[str, Any]:
    """Mengekstrak teks dan jadual berstruktur secara tempatan (fallback / arkib lokal).

    Menyokong PDF (melalui PyMuPDF) serta Markdown/TXT/JSON secara langsung.
    """
    ext = file_path.suffix.lower()
    pages: List[Dict[str, Any]] = []
    tables_detected: List[Dict[str, Any]] = []

    if ext == ".pdf" and fitz is not None:
        with fitz.open(str(file_path)) as doc:
            for page_idx, page in enumerate(doc, start=1):
                text = page.get_text("text").strip()
                pages.append({"page_number": page_idx, "text": text})
                if extract_pdf_tables and hasattr(page, "find_tables"):
                    try:
                        found = page.find_tables()
                        for t_idx, tbl in enumerate(found.tables, start=1):
                            rows = tbl.extract() or []
                            if rows:
                                tables_detected.append(
                                    {
                                        "page_number": page_idx,
                                        "table_index": t_idx,
                                        "rows": rows,
                                    }
                                )
                    except Exception:
                        pass
    else:
        raw_text = file_path.read_text(encoding="utf-8", errors="replace")
        pages.append({"page_number": 1, "text": raw_text})
        # Kesan jadual Markdown mudah
        md_table_lines = [ln for ln in raw_text.splitlines() if ln.strip().startswith("|")]
        if len(md_table_lines) >= 2:
            tables_detected.append(
                {
                    "page_number": 1,
                    "table_index": 1,
                    "rows": [
                        [cell.strip() for cell in ln.strip().strip("|").split("|")]
                        for ln in md_table_lines
                    ],
                }
            )

    return {
        "filename": file_path.name,
        "page_count": len(pages),
        "pages": pages,
        "tables": tables_detected,
    }


def export_layout_to_local_archive(
    records: Sequence[CleanDocumentRecord],
    export_dir: Path,
    remote_layout_map: Optional[Dict[str, Dict[str, Any]]] = None,
    *,
    extract_pdf_tables: bool = True,
) -> Dict[str, Any]:
    """Mengeksport teks & jadual berstruktur ke JSON dan Markdown tempatan.

    Aset ini kekal bebas daripada Google Cloud selepas 30 Januari 2027.
    """
    json_dir = export_dir / "json"
    md_dir = export_dir / "markdown"
    json_dir.mkdir(parents=True, exist_ok=True)
    md_dir.mkdir(parents=True, exist_ok=True)

    exported_items: List[Dict[str, Any]] = []
    remote_layout_map = remote_layout_map or {}

    for rec in records:
        layout_data = remote_layout_map.get(rec.doc_id)
        source_engine = "discovery_engine_layout_parser"
        if layout_data is None:
            layout_data = extract_structured_layout_local(
                Path(rec.local_path), extract_pdf_tables=extract_pdf_tables
            )
            source_engine = "local_pymupdf_markdown_parser"

        payload = {
            "doc_id": rec.doc_id,
            "relative_path": rec.relative_path,
            "data_store_id": rec.data_store_id,
            "authority_tier": rec.authority_tier,
            "sha256": rec.sha256,
            "exported_at_utc": datetime.now(timezone.utc).isoformat(),
            "parser_engine": source_engine,
            "layout": layout_data,
        }

        json_path = json_dir / f"{rec.doc_id}.json"
        json_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        # Bina fail Markdown berstruktur dengan header metadata + jadual
        md_lines = [
            f"# {Path(rec.relative_path).name}",
            "",
            f"- **Doc ID**: `{rec.doc_id}`",
            f"- **Data Store**: `{rec.data_store_id}`",
            f"- **Authority Tier**: `{rec.authority_tier}`",
            f"- **SHA-256**: `{rec.sha256}`",
            f"- **Enjin Ekstraksi**: `{source_engine}`",
            "",
        ]
        for pg in layout_data.get("pages", []):
            md_lines.append(f"## Muka Surat {pg.get('page_number', 1)}")
            md_lines.append("")
            md_lines.append(str(pg.get("text") or "").strip())
            md_lines.append("")

        tables = layout_data.get("tables") or []
        if tables:
            md_lines.append("## Jadual Berstruktur Diekstrak")
            md_lines.append("")
            for tbl in tables:
                md_lines.append(
                    f"### Jadual {tbl.get('table_index', 1)} (Muka Surat {tbl.get('page_number', 1)})"
                )
                rows = tbl.get("rows") or []
                if rows:
                    header = [str(c or "").replace("\n", " ").strip() for c in rows[0]]
                    md_lines.append("| " + " | ".join(header) + " |")
                    md_lines.append("| " + " | ".join(["---"] * len(header)) + " |")
                    for r in rows[1:]:
                        vals = [str(c or "").replace("\n", " ").strip() for c in r]
                        md_lines.append("| " + " | ".join(vals) + " |")
                md_lines.append("")

        md_path = md_dir / f"{rec.doc_id}.md"
        md_path.write_text("\n".join(md_lines), encoding="utf-8")

        exported_items.append(
            {
                "doc_id": rec.doc_id,
                "relative_path": rec.relative_path,
                "json_file": str(json_path),
                "markdown_file": str(md_path),
                "page_count": layout_data.get("page_count", 0),
                "table_count": len(tables),
            }
        )

    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "post_2027_retention_ready": True,
        "total_exported": len(exported_items),
        "items": exported_items,
    }
    (export_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def load_and_validate_manifest_jsonl(
    manifest_path: Path,
) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, str]]]:
    """Membaca & menapis manifest JSONL (`discovery_engine_manifest.jsonl`) mengikut Data Store.

    Memastikan `structData.authority_tier` ialah integer `1/2/3` dan menolak sebarang
    entri yang merujuk PPKHT 2004 atau `sops_arkib_deprecated/`.
    """
    if not manifest_path.exists():
        raise FileNotFoundError(f"Fail manifest JSONL tidak ditemui: {manifest_path}")

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    rejected: List[Dict[str, str]] = []
    tier_by_store = {
        "uip-statut-agc-v1": 1,
        "uip-sop-sip-2024-v1": 2,
        "uip-rujukan-bkkm-v1": 3,
    }

    for line_no, raw_line in enumerate(
        manifest_path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            rejected.append({"id": f"line_{line_no}", "reason": f"JSON tidak sah: {exc}"})
            continue

        if not isinstance(obj, dict):
            rejected.append({"id": f"line_{line_no}", "reason": "Baris manifest bukan objek JSON"})
            continue

        doc_id = str(obj.get("id") or "").strip()
        ds_id = str(obj.get("dataStoreId") or "").strip()
        struct_data = dict(obj.get("structData") or {})
        if not ds_id:
            ds_id = str(struct_data.get("data_store") or "").strip()

        if not doc_id or not ds_id:
            rejected.append({"id": doc_id or f"line_{line_no}", "reason": "Tiada id atau dataStoreId"})
            continue

        content_obj = obj.get("content") if isinstance(obj.get("content"), dict) else {}
        ref_blob = " ".join(
            [
                doc_id,
                str(struct_data.get("repo_path") or ""),
                str(struct_data.get("folder_path") or ""),
                str(struct_data.get("act_number_or_pu") or ""),
                str(content_obj.get("uri") or ""),
            ]
        )
        title_str = str(struct_data.get("title") or "")
        if is_deprecated_ppkht_source(
            source_ref=ref_blob,
            title_or_section=title_str,
            check_text_strict=False,
        ):
            rejected.append(
                {
                    "id": doc_id,
                    "title": title_str,
                    "reason": "Entri manifest merujuk PPKHT 2004 mansuh / sops_arkib_deprecated",
                }
            )
            continue

        tier_int = normalize_authority_tier_value(struct_data.get("authority_tier"))
        if tier_int is None:
            tier_int = tier_by_store.get(ds_id, 3)
        struct_data["authority_tier"] = tier_int
        obj["dataStoreId"] = ds_id
        obj["structData"] = struct_data
        grouped.setdefault(ds_id, []).append(obj)

    return grouped, rejected


def upload_manifest_jsonl_and_trigger_import(
    grouped_docs: Dict[str, List[Dict[str, Any]]],
    *,
    project_id: str,
    location: str,
    bucket_name: str,
) -> Dict[str, Any]:
    """Memuat naik baris manifest JSONL bersih mengikut Data Store dan memanggil import (`data_schema='document'`)."""
    if gcs_storage is None or discoveryengine is None:
        raise RuntimeError(
            "Pakej 'google-cloud-storage' dan 'google-cloud-discoveryengine' diperlukan "
            "untuk mod muat naik metadata langsung (guna --dry-run untuk ujian offline)."
        )

    storage_client = gcs_storage.Client(project=project_id)
    bucket = storage_client.bucket(bucket_name)
    doc_client = discoveryengine.DocumentServiceClient()

    uploaded_counts: Dict[str, int] = {}
    import_operations: Dict[str, str] = {}

    for ds_id, docs in grouped_docs.items():
        if not docs:
            continue
        # Pastikan `dataStoreId` hanya untuk pemetaan laluan import (bukan ditolak oleh skema dokumen)
        jsonl_payload = "\n".join(
            json.dumps({k: v for k, v in d.items() if k != "dataStoreId"}, ensure_ascii=False)
            for d in docs
        )
        blob_name = f"manifests/{ds_id}.jsonl"
        blob = bucket.blob(blob_name)
        blob.upload_from_string(jsonl_payload, content_type="application/x-ndjson")
        manifest_uri = f"gs://{bucket_name}/{blob_name}"

        parent = (
            f"projects/{project_id}/locations/{location}/collections/default_collection"
            f"/dataStores/{ds_id}/branches/default_branch"
        )
        request = discoveryengine.ImportDocumentsRequest(
            parent=parent,
            gcs_source=discoveryengine.GcsSource(
                input_uris=[manifest_uri],
                data_schema="document",
            ),
            reconciliation_mode=discoveryengine.ImportDocumentsRequest.ReconciliationMode.INCREMENTAL,
        )
        operation = doc_client.import_documents(request=request)
        uploaded_counts[ds_id] = len(docs)
        import_operations[ds_id] = str(operation.operation.name)
        logger.info("Import metadata JSONL dicetuskan untuk %s: %s", ds_id, operation.operation.name)

    return {
        "import_mode": "metadata",
        "uploaded_counts": uploaded_counts,
        "import_operations": import_operations,
    }


def upload_to_gcs_and_trigger_import(
    records: Sequence[CleanDocumentRecord],
    *,
    project_id: str,
    location: str,
    bucket_name: str,
) -> Dict[str, Any]:
    """Memuat naik fail bersih ke GCS dan memanggil `DocumentServiceClient.import_documents` (`data_schema='content'`)."""
    if gcs_storage is None or discoveryengine is None:
        raise RuntimeError(
            "Pakej 'google-cloud-storage' dan 'google-cloud-discoveryengine' diperlukan "
            "untuk mod muat naik langsung (guna --dry-run untuk ujian offline)."
        )

    storage_client = gcs_storage.Client(project=project_id)
    bucket = storage_client.bucket(bucket_name)

    uploaded_by_store: Dict[str, List[str]] = {}
    for rec in records:
        blob_name = f"{rec.gcs_prefix}/{Path(rec.local_path).name}"
        blob = bucket.blob(blob_name)
        blob.metadata = {
            "doc_id": rec.doc_id,
            "authority_tier": str(rec.authority_tier),
            "sha256": rec.sha256,
        }
        blob.upload_from_filename(rec.local_path)
        gcs_uri = f"gs://{bucket_name}/{blob_name}"
        uploaded_by_store.setdefault(rec.data_store_id, []).append(gcs_uri)

    doc_client = discoveryengine.DocumentServiceClient()
    import_operations: Dict[str, str] = {}
    for ds_id, gcs_uris in uploaded_by_store.items():
        parent = (
            f"projects/{project_id}/locations/{location}/collections/default_collection"
            f"/dataStores/{ds_id}/branches/default_branch"
        )
        request = discoveryengine.ImportDocumentsRequest(
            parent=parent,
            gcs_source=discoveryengine.GcsSource(
                input_uris=gcs_uris,
                data_schema="content",
            ),
            reconciliation_mode=discoveryengine.ImportDocumentsRequest.ReconciliationMode.INCREMENTAL,
        )
        operation = doc_client.import_documents(request=request)
        import_operations[ds_id] = str(operation.operation.name)
        logger.info("Import Discovery Engine dicetuskan untuk %s: %s", ds_id, operation.operation.name)

    return {
        "import_mode": "content",
        "uploaded_counts": {k: len(v) for k, v in uploaded_by_store.items()},
        "import_operations": import_operations,
    }


def _count_ppkht_leaks_records(records: Sequence[CleanDocumentRecord]) -> int:
    return sum(
        1
        for r in records
        if is_deprecated_ppkht_source(
            source_ref=f"{r.doc_id} {r.relative_path}",
            title_or_section=Path(r.relative_path).name,
            check_text_strict=False,
        )
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Muat naik dokumen bersih i-UIP-PKDKN ke Agent Search & eksport arkib layout tempatan."
    )
    parser.add_argument("--repo-root", type=Path, default=Path.cwd(), help="Direktori akar i-uip-pkdkn")
    parser.add_argument("--bkkm-dir", type=Path, default=None, help="Direktori dokumen BKKM & PUU (opsyenal)")
    parser.add_argument(
        "--export-dir",
        type=Path,
        default=Path("data/exported_layout_archive"),
        help="Direktori eksport JSON/Markdown tempatan (aset kekal selepas 30 Jan 2027)",
    )
    parser.add_argument(
        "--import-mode",
        choices=["content", "metadata"],
        default="content",
        help="Mod import Discovery Engine: 'content' (fail penuh) atau 'metadata' (manifest JSONL)",
    )
    parser.add_argument(
        "--manifest-jsonl",
        type=Path,
        default=Path("data/rujukan/discovery_engine_manifest.jsonl"),
        help="Laluan fail manifest JSONL apabila --import-mode=metadata",
    )
    parser.add_argument("--project-id", default=os.getenv("GCP_PROJECT_ID", ""))
    parser.add_argument("--location", default=os.getenv("GCP_LOCATION", "global"))
    parser.add_argument("--bucket-name", default=os.getenv("BUCKET_NAME", ""))
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Audit fail bersih & eksport arkib tempatan tanpa memuat naik ke GCP",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.import_mode == "metadata":
        manifest_file = (
            args.manifest_jsonl
            if args.manifest_jsonl.is_absolute()
            else (args.repo_root / args.manifest_jsonl)
        )
        grouped_docs, manifest_rejected = load_and_validate_manifest_jsonl(manifest_file)
        counts_by_store = {k: len(v) for k, v in grouped_docs.items()}
        total_manifest_clean = sum(counts_by_store.values())
        logger.info(
            "Manifest JSONL bersih: %d baris (%s) | Ditolak: %d",
            total_manifest_clean,
            counts_by_store,
            len(manifest_rejected),
        )
        summary: Dict[str, Any] = {
            "dry_run": args.dry_run,
            "import_mode": "metadata",
            "manifest_jsonl": str(manifest_file),
            "accepted_count": total_manifest_clean,
            "counts_by_data_store": counts_by_store,
            "rejected_count": len(manifest_rejected),
            "rejected_samples": manifest_rejected[:20],
            "ppkht_2004_leaks": 0,
        }
        if not args.dry_run:
            if not args.project_id or not args.bucket_name:
                raise SystemExit(
                    "[RALAT] --project-id dan --bucket-name wajib apabila tidak menggunakan --dry-run."
                )
            summary["gcp_import"] = upload_manifest_jsonl_and_trigger_import(
                grouped_docs,
                project_id=args.project_id,
                location=args.location,
                bucket_name=args.bucket_name,
            )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    accepted, rejected = collect_clean_documents(args.repo_root, bkkm_dir=args.bkkm_dir)
    leaks = _count_ppkht_leaks_records(accepted)
    logger.info(
        "Dokumen bersih dikumpul: %d | Ditolak/dikuarantin: %d | Kebocoran PPKHT 2004: %d",
        len(accepted),
        len(rejected),
        leaks,
    )

    counts_by_store_content: Dict[str, int] = {}
    for rec in accepted:
        counts_by_store_content[rec.data_store_id] = counts_by_store_content.get(rec.data_store_id, 0) + 1

    summary = {
        "dry_run": args.dry_run,
        "import_mode": "content",
        "accepted_count": len(accepted),
        "counts_by_data_store": counts_by_store_content,
        "rejected_count": len(rejected),
        "rejected_samples": rejected[:20],
        "ppkht_2004_leaks": leaks,
        "accepted_records": [asdict(r) for r in accepted],
    }

    if not args.dry_run:
        if not args.project_id or not args.bucket_name:
            raise SystemExit(
                "[RALAT] --project-id dan --bucket-name wajib apabila tidak menggunakan --dry-run."
            )
        summary["gcp_import"] = upload_to_gcs_and_trigger_import(
            accepted,
            project_id=args.project_id,
            location=args.location,
            bucket_name=args.bucket_name,
        )

    manifest = export_layout_to_local_archive(
        accepted,
        args.export_dir,
        extract_pdf_tables=not args.dry_run,
    )
    summary["local_export_manifest"] = {
        "export_dir": str(args.export_dir),
        "total_exported": manifest["total_exported"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
