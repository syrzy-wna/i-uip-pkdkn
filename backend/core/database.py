"""Pangkalan Data SQLite tempatan (`data/uip_command.db`) untuk UIP-Command.

Menyimpan:
1. Tetapan runtime (GEMINI_API_KEY, OLLAMA_BASE_URL, pilihan model) supaya
   boleh diubah terus dari antaramuka web tanpa menyunting fail .env.
2. Daftar Kes IP PKD (ip_cases) lengkap dengan teks kes, status senarai semak
   fail IP (Bahagian A-G), laporan semakan Pra-TPR terkini, dan draf dokumen.
"""

from __future__ import annotations

import base64
import difflib
import hashlib
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from backend.core.config import BASE_DIR, settings
from backend.services.sample_cases import SAMPLE_CASES

logger = logging.getLogger("uip.database")


LEGACY_TO_SSPA_GRADE: Dict[str, str] = {
    "U29": "U5",
    "U32": "U6",
    "U36": "U7",
    "U38": "U7",
    "U40": "U8",
    "U41": "U9",
    "U42": "U9",
    "U41/U42": "U9",
    "U44": "U10",
    "U48": "U12",
    "U52": "U13",
    "U54": "U14",
    "UD41": "UD9",
    "UD43": "UD9",
    "UD44": "UD10",
    "UD48": "UD12",
    "UD52": "UD13",
    "UD54": "UD14",
    "C41": "C9",
    "C44": "C10",
    "C48": "C12",
    "C52": "C13",
    "C54": "C14",
}

ADVISOR_ACT_META: tuple[tuple[str, str], ...] = (
    ("Akta 852", "Akta Kawalan Produk Merokok Demi Kesihatan Awam 2024"),
    ("Akta 281", "Akta Makanan 1983 & Peraturan-Peraturan Kebersihan Makanan 2009"),
    ("Akta 154", "Akta Pemusnahan Serangga Pembawa Penyakit 1975"),
    ("Akta 342", "Akta Pencegahan dan Pengawalan Penyakit Berjangkit 1988"),
    ("Akta 593", "Kanun Tatacara Jenayah (KTJ)"),
    ("Akta 574", "Kanun Keseksaan (Penal Code)"),
    ("Akta 344", "Akta Polis 1967"),
    ("Akta 388", "Akta Tafsiran 1948 dan 1967"),
    ("Akta 92", "Akta Mahkamah Rendah 1948"),
    ("Akta 56", "Akta Keterangan 1950 (Seksyen 90A)"),
    ("Akta 611", "Akta Kanak-Kanak 2001"),
    ("Akta Lain / Rujukan Silang", "Rujukan Silang Agensi & Akta Berkaitan"),
)


def _match_canonical_act_from_text(text: str) -> Optional[str]:
    low = (text or "").strip().lower()
    if not low:
        return None
    if re.search(r"(?<!\d)(?:akta\s*)?852(?!\d)", low) or "produk merokok" in low or "ppkht" in low:
        return "Akta 852"
    if (
        re.search(r"(?<!\d)(?:akta\s*)?281(?!\d)", low)
        or "akta makanan" in low
        or "ppkm" in low
        or "ppm 1985" in low
    ):
        return "Akta 281"
    if (
        re.search(r"(?<!\d)(?:akta\s*)?154(?!\d)", low)
        or "serangga pembawa penyakit" in low
        or "apspp" in low
    ):
        return "Akta 154"
    if (
        re.search(r"(?<!\d)(?:akta\s*)?342(?!\d)", low)
        or "penyakit berjangkit" in low
        or "apppb" in low
    ):
        return "Akta 342"
    if (
        re.search(r"(?<!\d)(?:akta\s*)?593(?!\d)", low)
        or "kanun tatacara jenayah" in low
        or "criminal procedure code" in low
        or re.search(r"\b(?:ktj|cpc)\b", low)
    ):
        return "Akta 593"
    if (
        re.search(r"(?<!\d)(?:akta\s*)?574(?!\d)", low)
        or "kanun keseksaan" in low
        or "penal code" in low
    ):
        return "Akta 574"
    if (
        re.search(r"(?<!\d)(?:akta\s*)?344(?!\d)", low)
        or "akta polis" in low
        or "police act" in low
    ):
        return "Akta 344"
    if (
        re.search(r"(?<!\d)(?:akta\s*)?388(?!\d)", low)
        or "akta tafsiran" in low
        or "tafsiran 1948" in low
        or "tafsiran 1967" in low
        or "interpretation act" in low
    ):
        return "Akta 388"
    if (
        re.search(r"\b(?:akta|act)\s*92\b", low)
        or "mahkamah rendah" in low
        or "subordinate courts" in low
    ):
        return "Akta 92"
    if re.search(r"\b(?:akta|act)\s*56\b", low) or "akta keterangan" in low or "keterangan 1950" in low or "evidence act" in low:
        return "Akta 56"
    if re.search(r"(?<!\d)(?:akta\s*)?611(?!\d)", low) or "kanak-kanak 2001" in low or "child act" in low:
        return "Akta 611"
    return None


def classify_advisor_akta_group(
    raw_akta: Optional[str],
    analysis: Optional[Dict[str, Any]] = None,
) -> str:
    """Mengelaskan rekod Tanya Pakar kepada kategori Akta KKM yang konsisten."""
    ana = analysis if isinstance(analysis, dict) else {}
    primary_charge = ""
    charges = ana.get("cadangan_pertuduhan")
    if isinstance(charges, list) and charges and isinstance(charges[0], dict):
        primary_charge = str(charges[0].get("seksyen_kesalahan") or "")

    first_cit_act = ""
    citations = ana.get("statutory_citations")
    if isinstance(citations, list) and citations and isinstance(citations[0], dict):
        first_cit_act = str(citations[0].get("akta_code") or "")

    for candidate in (
        str(ana.get("akta_disyorkan") or ""),
        str(raw_akta or ""),
        primary_charge,
        first_cit_act,
    ):
        matched = _match_canonical_act_from_text(candidate)
        if matched:
            return matched
    return "Akta Lain / Rujukan Silang"


def _normalize_advisor_question_key(text: str) -> str:
    cleaned = re.sub(r"[^\w]+", " ", (text or "").lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


_EXTRA_QA_NORMALIZATIONS: Dict[str, str] = {
    "tak": "tidak",
    "tk": "tidak",
    "x": "tidak",
    "buleh": "boleh",
    "bleh": "boleh",
    "kompun": "kompaun",
    "keje": "kerja",
    "tmpt": "tempat",
    "klu": "kalau",
    "klo": "kalau",
    "mcmana": "bagaimana",
    "camana": "bagaimana",
    "restoren": "restoran",
    "berkarat": "karat",
    "luput tarikh": "luput",
    "tamat tempoh": "luput",
}

_EXTRA_QA_NORM_RE = re.compile(
    r"(?<!\w)(?:"
    + "|".join(re.escape(k) for k in sorted(_EXTRA_QA_NORMALIZATIONS.keys(), key=len, reverse=True))
    + r")(?!\w)"
)

_GENERIC_QA_TOKENS = {
    "kes",
    "boleh",
    "kompaun",
    "seksyen",
    "peraturan",
    "akta",
    "tindakan",
    "soalan",
    "caj",
    "dakwa",
    "siasat",
    "buka",
    "notis",
    "hukuman",
    "denda",
    "buat",
    "guna",
    "rujuk",
    "pakar",
    "uip",
    "ppkp",
    "kkm",
    "pkd",
    "sila",
    "mohon",
    "tanya",
    "tahu",
    "kena",
    "perlu",
    "wajib",
    "minta",
    "mana",
    "berapa",
    "status",
    "prosedur",
    "langkah",
    "sop",
    "terus",
    "terima",
    "runcit",
    "serbaneka",
    "orang",
    "lelaki",
    "perempuan",
    "wanita",
    "individu",
    "barang",
    "produk",
    "ada",
    "tidak",
    "tiada",
    "belum",
    "sudah",
    "telah",
    "bukan",
    "hanya",
    "kecuali",
}

_QA_STEM_PROTECTED = {
    "pengawal",
    "pemilik",
    "restoran",
    "merokok",
    "perokok",
    "suntikan",
    "pengusaha",
    "penjaga",
    "pelawat",
    "pekerja",
    "kontraktor",
    "penjaja",
    "gerai",
    "masjid",
    "surau",
    "pagar",
    "pondok",
    "lesen",
    "daftar",
    "berdaftar",
    "fosim",
    "slpm",
    "lalat",
    "terdedah",
    "penutup",
    "keluarga",
    "bapa",
    "ibu",
    "guru",
    "pelajar",
    "murid",
    "budak",
    "menjual",
    "membeli",
}

_DISTINCT_QA_SUBJECTS: tuple[tuple[str, ...], ...] = (
    ("covid",),
    ("tibi", "ptb", "tb"),
    ("aedes", "denggi"),
    ("tifoid",),
    ("hfmd",),
    ("vape", "rokok", "tembakau"),
)

_POLARITY_KEEP_WORDS: set[str] = {
    "tidak",
    "tiada",
    "belum",
    "sudah",
    "telah",
    "ada",
    "bukan",
    "tanpa",
    "hanya",
    "kecuali",
}


_NEGATION_BIGRAM_WORDS: set[str] = {"tidak", "tiada", "belum", "bukan"}


def _qa_is_ref_code(tok: str) -> bool:
    if tok.startswith(("seksyen_", "peraturan_", "akta_", "moh_")):
        return True
    if re.fullmatch(r"\d+_(?:meter|m|hari|tahun)", tok):
        return True
    if len(tok) < 5:
        return False
    has_d = any(c.isdigit() for c in tok)
    has_a = any(c.isalpha() for c in tok)
    return (has_d and has_a) or tok.isdigit() or bool(re.fullmatch(r"[0-9a-f]{6,}", tok))


def _qa_tok_weights(tokens: set[str]) -> float:
    total = 0.0
    for tok in tokens:
        if tok in _GENERIC_QA_TOKENS:
            total += 0.6
        elif _qa_is_ref_code(tok):
            total += 7.5
        else:
            total += 2.5
    return total


def _extract_compound_legal_refs(clean_norm: str) -> set[str]:
    """Mengekstrak rujukan peraturan/seksyen/kod makmal/jarak termasuk nombor 1 digit."""
    refs: set[str] = set()
    for kind, num, sub in re.findall(
        r"\b(seksyen|sek|peraturan|per)\s+(\d+[a-z]?)(?:\s+(\d+[a-z]?))?\b",
        clean_norm,
    ):
        prefix = "seksyen" if kind.startswith("s") else "peraturan"
        refs.add(f"{prefix}_{num}")
        if sub:
            refs.add(f"{prefix}_{num}_{sub}")
    for act_num in re.findall(r"\bakta\s+(\d+)\b", clean_norm):
        refs.add(f"akta_{act_num}")
    for grp, num, var in re.findall(
        r"\bmoh\s+([a-z]\d{2})\s+(\d{3})(?:\s+(\d+))?\b",
        clean_norm,
    ):
        base = f"moh_{grp}_{num}"
        refs.add(base)
        if var:
            refs.add(f"{base}_{var}")
    for val, unit in re.findall(r"\b(\d+)\s+(meter|hari|tahun)\b", clean_norm):
        refs.add(f"{val}_{unit}")
    for val in re.findall(r"\b(\d+)m\b", clean_norm):
        refs.add(f"{val}_meter")
    return refs


def _qa_extract_tokens(text: str) -> tuple[str, set[str], set[str]]:
    """Menormalkan soalan perbualan PPKP sambil mengekalkan kata penafian, arah tindakan, dan nombor peraturan 1-digit."""
    from backend.rag.statutory_store import MALAY_STOPWORDS, _normalize_query_text, _stem_malay_legal

    stripped = re.sub(r"\[[A-Z0-9_]+\]", " ", text or "")
    norm = _normalize_query_text(stripped)
    norm = _EXTRA_QA_NORM_RE.sub(lambda m: _EXTRA_QA_NORMALIZATIONS.get(m.group(0), m.group(0)), norm)
    clean_norm = _normalize_advisor_question_key(norm)

    raw_words = re.findall(r"[a-zA-Z0-9]+", clean_norm)
    all_tokens: set[str] = set(_extract_compound_legal_refs(clean_norm))
    prev_polarity = ""
    prev_raw = ""
    for w in raw_words:
        if w in _POLARITY_KEEP_WORDS:
            # "tanpa" setara "tiada" (kedua-duanya menafikan kewujudan) — satukan supaya parafrasa sah masih sepadan
            w = "tiada" if w == "tanpa" else w
            all_tokens.add(w)
            prev_polarity = w if w in _NEGATION_BIGRAM_WORDS else ""
            prev_raw = w
            continue
        if w == "kepada":
            if prev_raw in ("jual", "menjual", "beri", "memberi", "bekal", "membekal"):
                all_tokens.add(f"{prev_raw}_kepada")
            prev_raw = "kepada"
            prev_polarity = ""
            continue
        if len(w) < 2 or w in MALAY_STOPWORDS:
            prev_polarity = ""
            prev_raw = w
            continue
        if w in _QA_STEM_PROTECTED:
            tok = w
        else:
            stemmed = _stem_malay_legal(w)
            tok = stemmed if len(stemmed) >= 2 else w
        all_tokens.add(tok)
        if prev_raw == "kepada":
            all_tokens.add(f"kepada_{tok}")
        if prev_polarity:
            all_tokens.add(f"{prev_polarity}_{tok}")
            prev_polarity = ""
        prev_raw = w

    if re.search(
        r"\b(?:budak|remaja|pelajar|murid|obd|bawah\s+18|bawah\s+umur|1[0-7]\s+tahun)\b(?:\s+\w+){0,4}\s+\b(?:jual|menjual|bekerja|jaga\s+kedai|membantu\s+jual)\b",
        clean_norm,
    ):
        all_tokens.add("arah_obd_menjual")
    if re.search(
        r"\b(?:jual|menjual|beli|membeli)\b(?:\s+\w+){0,3}\s+\bkepada\s+(?:budak|remaja|pelajar|murid|obd|bawah\s+18|bawah\s+umur|1[0-7]\s+tahun)\b",
        clean_norm,
    ):
        all_tokens.add("arah_jual_kepada_obd")

    specific_tokens = all_tokens - _GENERIC_QA_TOKENS
    return clean_norm, all_tokens, specific_tokens


def _has_legal_fact_conflict(q_norm: str, cand_norm: str, cand_item: Dict[str, Any]) -> bool:
    """Mengelak padanan palsu antara kes yang berlawanan fakta kritikal (positif vs negatif, ada vs tiada, OBD vs dewasa, arah jual, lokasi, lesen, nombor seksyen/makmal)."""
    # 1. Positif vs Negatif (cth. PTB Smear Positif vs Smear Negatif)
    q_has_neg = bool(re.search(r"\bnegatif\b", q_norm))
    q_has_pos = bool(re.search(r"\bpositif\b", q_norm))
    c_has_neg = bool(re.search(r"\bnegatif\b", cand_norm))
    c_has_pos = bool(re.search(r"\bpositif\b", cand_norm))
    if (q_has_neg and not q_has_pos and c_has_pos and not c_has_neg) or (
        c_has_neg and not c_has_pos and q_has_pos and not q_has_neg
    ):
        return True

    # 1b. Polariti penafian (ada vs tiada/tidak/belum/tanpa/bukan) pada istilah kritikal undang-undang
    neg_words = ("tiada", "tidak", "belum", "tanpa", "bukan")
    pos_words = ("ada", "sudah", "telah", "jumpa", "ditemui", "dijumpai", "wujud", "sah")
    critical_polarity_nouns = (
        "larva", "jentik", "aedes", "suntikan", "tifoid", "slpm", "tanda",
        "perintah", "notis", "bukti", "penghuni", "lesen", "daftar", "berdaftar",
        "fosim", "merokok", "hisap", "menghisap", "jual", "menjual", "beli", "membeli",
    )
    for noun in critical_polarity_nouns:
        if re.search(rf"\b{noun}\b", q_norm) and re.search(rf"\b{noun}\b", cand_norm):
            q_neg_n = bool(re.search(rf"\b(?:{'|'.join(neg_words)})\s+(?:\w+\s+){{0,2}}{noun}\b", q_norm))
            c_neg_n = bool(re.search(rf"\b(?:{'|'.join(neg_words)})\s+(?:\w+\s+){{0,2}}{noun}\b", cand_norm))
            if q_neg_n != c_neg_n:
                return True
            q_pos_n = bool(re.search(rf"\b(?:{'|'.join(pos_words)})\s+(?:\w+\s+){{0,2}}{noun}\b", q_norm))
            c_pos_n = bool(re.search(rf"\b(?:{'|'.join(pos_words)})\s+(?:\w+\s+){{0,2}}{noun}\b", cand_norm))
            if (q_neg_n and c_pos_n) or (c_neg_n and q_pos_n):
                return True

    # 1c. Polariti keseluruhan (satu soalan mempunyai penafian utama tiada/tidak/belum/tanpa, satu lagi tidak)
    # Abaikan ungkapan tanya pilihan ("ke tidak", "atau tidak") dan frasa statutori "orang belum dewasa" agar "belum" tidak meneutralkan polariti
    q_for_neg = re.sub(r"\b(?:ke|atau|ataupun)\s+(?:tidak|tak|bukan)\b|\borang\s+belum\s+dewasa\b|\bbelum\s+dewasa\b", " ", q_norm)
    c_for_neg = re.sub(r"\b(?:ke|atau|ataupun)\s+(?:tidak|tak|bukan)\b|\borang\s+belum\s+dewasa\b|\bbelum\s+dewasa\b", " ", cand_norm)
    q_any_neg = bool(re.search(r"\b(?:tiada|tidak|belum|tanpa|bukan)\b", q_for_neg))
    c_any_neg = bool(re.search(r"\b(?:tiada|tidak|belum|tanpa|bukan)\b", c_for_neg))
    if q_any_neg != c_any_neg:
        return True

    # 1c-bis. Pengubah fakta kritikal berlawanan (kedai khas vs kedai runcit, legap vs lutsinar/kelihatan, tamat tempoh vs masih elok)
    _opposite_fact_pairs = (
        (
            ("kedai khas", "kedai khusus", "specialty shop"),
            ("kedai runcit", "kedai serbaneka", "pasar mini", "convenience store"),
        ),
        (
            ("tidak nampak dari luar", "tak nampak dari luar", "tidak kelihatan dari luar", "legap", "kabinet bertutup", "bertutup rapat", "opaque"),
            ("kelihatan dari luar", "nampak dari luar", "jelas kelihatan", "lutsinar", "cermin jelas", "terbuka sepenuhnya"),
        ),
        (
            ("tamat tempoh", "sudah luput", "telah luput", "luput tarikh", "tarikh luput", "rosak", "basi", "berkulat"),
            ("masih elok", "belum tamat tempoh", "masih dalam tempoh", "tidak luput"),
        ),
    )
    for grp_a, grp_b in _opposite_fact_pairs:
        q_a = any(t in q_norm for t in grp_a)
        q_b = any(t in q_norm for t in grp_b)
        c_a = any(t in cand_norm for t in grp_a)
        c_b = any(t in cand_norm for t in grp_b)
        if (q_a and c_b and not c_a) or (q_b and c_a and not c_b):
            return True

    # 1d. OBD / Bawah 18 tahun vs Orang Dewasa (PENTING: 'sekolah' BUKAN penanda OBD — pengawal/guru sekolah ialah dewasa!)
    obd_terms = ("pelajar", "murid", "budak", "obd", "bawah 18", "bawah umur", "remaja", "kanak")
    adult_terms = (
        "dewasa", "orang dewasa", "lelaki dewasa", "wanita dewasa", "pekerja dewasa",
        "pemandu", "pengawal", "pak guard", "guru", "cikgu", "pengetua", "guru besar",
        "kakitangan", "kerani", "bapa", "ayah", "ibu", "penjaga", "pelawat",
        "pekerja", "pemilik", "peniaga", "pengusaha", "juruwang", "pelanggan", "kontraktor",
    )
    q_obd = any(re.search(rf"\b{t}", q_norm) for t in obd_terms) or bool(re.search(r"\b1[0-7]\s*tahun\b", q_norm))
    c_obd = any(re.search(rf"\b{t}", cand_norm) for t in obd_terms) or bool(re.search(r"\b1[0-7]\s*tahun\b", cand_norm))
    q_adult = any(re.search(rf"\b{re.escape(t)}\b", q_norm) for t in adult_terms)
    c_adult = any(re.search(rf"\b{re.escape(t)}\b", cand_norm) for t in adult_terms)
    if (q_obd and c_adult and not c_obd) or (c_obd and q_adult and not q_obd):
        return True
    # Pengawal/guru sekolah dewasa (tanpa pelajar/murid) tidak boleh padan kes pelajar/OBD
    if q_obd != c_obd:
        return True

    # 1d-bis. Arah peranan OBD (OBD bekerja menjual rokok vs menjual KEPADA OBD vs OBD merokok/membeli)
    obd_seller_pat = r"\b(?:budak|remaja|pelajar|murid|obd|bawah\s+18|bawah\s+umur|1[0-7]\s+tahun)\b(?:\s+\w+){0,4}\s+\b(?:jual|menjual|bekerja|jaga\s+kedai|membantu\s+jual)\b"
    sell_to_obd_pat = r"\b(?:jual|menjual|beri|memberi|bekal)\b(?:\s+\w+){0,4}\s+\bkepada\s+(?:budak|remaja|pelajar|murid|obd|bawah\s+18|bawah\s+umur|1[0-7]\s+tahun)\b"
    q_obd_seller = bool(re.search(obd_seller_pat, q_norm)) and not bool(re.search(sell_to_obd_pat, q_norm))
    c_obd_seller = bool(re.search(obd_seller_pat, cand_norm)) and not bool(re.search(sell_to_obd_pat, cand_norm))
    if q_obd_seller != c_obd_seller:
        return True

    # 1e. Kesalahan pertama vs Kesalahan berulang / kedua
    repeat_terms = ("kedua", "berulang", "ulangan", "kali kedua", "sabit kali kedua")
    if any(t in q_norm for t in repeat_terms) != any(t in cand_norm for t in repeat_terms):
        return True

    # 1f. Stok pelupusan (bukan untuk dijual) vs pamer di rak jualan
    disposal_terms = ("pelupusan", "tidak untuk dijual", "bukan untuk dijual", "stor pelupusan", "best before")
    if any(t in q_norm for t in disposal_terms) != any(t in cand_norm for t in disposal_terms):
        return True

    # 2. Taska/HFMD vs Premis Makanan
    taska_terms = ("taska", "tadika", "tabika", "hfmd")
    food_terms = ("restoran", "kedai makan", "dapur", "gerai", "tikus", "tifoid")
    q_taska = any(re.search(rf"\b{t}\b", q_norm) for t in taska_terms)
    c_taska = any(re.search(rf"\b{t}\b", cand_norm) for t in taska_terms)
    q_food = any(re.search(rf"\b{t}\b", q_norm) for t in food_terms)
    c_food = any(re.search(rf"\b{t}\b", cand_norm) for t in food_terms)
    if (q_taska and c_food and not c_taska) or (c_taska and q_food and not q_taska):
        return True

    # 3. Tapak Bina vs Kediaman (Akta 154)
    bina_terms = ("tapak bina", "pembinaan", "kontraktor")
    rumah_terms = ("rumah", "kediaman", "taman perumahan")
    q_bina = any(t in q_norm for t in bina_terms)
    c_bina = any(t in cand_norm for t in bina_terms)
    q_rumah = any(t in q_norm for t in rumah_terms)
    c_rumah = any(t in cand_norm for t in rumah_terms)
    if (q_bina and c_rumah and not c_bina) or (c_bina and q_rumah and not q_bina):
        return True

    # 4. Menjual kepada OBD vs OBD Merokok (Akta 852)
    jual_terms = ("jual", "menjual", "penjual", "pekedai")
    hisap_terms = ("hisap", "menghisap", "merokok")
    q_jual = any(re.search(rf"\b{t}\b", q_norm) for t in jual_terms)
    c_jual = any(re.search(rf"\b{t}\b", cand_norm) for t in jual_terms)
    q_hisap = any(re.search(rf"\b{t}\b", q_norm) for t in hisap_terms)
    c_hisap = any(re.search(rf"\b{t}\b", cand_norm) for t in hisap_terms)
    if (q_jual and not q_hisap and c_hisap and not c_jual) or (
        c_jual and not c_hisap and q_hisap and not q_jual
    ):
        return True

    # 5. Ketidaksepadanan penyakit/subjek berbeza (cth. COVID vs Tibi vs Aedes vs Tifoid)
    q_subjs = {
        idx
        for idx, group in enumerate(_DISTINCT_QA_SUBJECTS)
        if any(re.search(rf"\b{t}\b", q_norm) for t in group)
    }
    c_subjs = {
        idx
        for idx, group in enumerate(_DISTINCT_QA_SUBJECTS)
        if any(re.search(rf"\b{t}\b", cand_norm) for t in group)
    }
    if q_subjs and c_subjs and not (q_subjs & c_subjs):
        return True

    # 5b. Ketidaksepadanan kategori lokasi/premis & sempadan (masjid vs sekolah vs restoran vs pondok pengawal vs luar 3m)
    loc_groups = (
        ("masjid", "surau", "rumah ibadat", "kuil", "gereja", "tokong", "keagamaan"),
        ("sekolah", "institusi pendidikan", "tadika", "kolej", "asrama"),
        ("universiti", "university", "ipt", "kampus"),
        ("hospital", "klinik", "pusat kesihatan"),
        ("mall", "kompleks membeli", "parkir bertingkat", "parkir berbumbung"),
        ("pantai", "taman awam", "taman rekreasi", "padang"),
        ("pondok pengawal", "pos pengawal"),
        ("pagar", "sempadan pagar", "luar pagar", "luar 3 meter", "3 meter"),
        ("restoran", "tempat makan", "kedai makan", "medan selera", "kafe", "gerai"),
    )
    q_locs = {idx for idx, grp in enumerate(loc_groups) if any(re.search(rf"\b{re.escape(t)}\b", q_norm) for t in grp)}
    c_locs = {idx for idx, grp in enumerate(loc_groups) if any(re.search(rf"\b{re.escape(t)}\b", cand_norm) for t in grp)}
    if (q_locs and not c_locs) or (c_locs and not q_locs) or (q_locs and c_locs and q_locs != c_locs):
        return True

    # 5c. Skop agensi / jenis lesen berbeza (lesen perniagaan PBT vs pendaftaran FoSIM vs lesen MJA vs halal vs imigresen vs bising)
    scope_groups = (
        ("lesen perniagaan", "lesen majlis", "keluarkan lesen", "pbt", "majlis perbandaran", "majlis bandaraya", "akta 171"),
        ("fosim", "pendaftaran premis", "peraturan 3"),
        ("mesin jual air", "mja", "360c"),
        ("halal", "jakim"),
        ("permit kerja", "imigresen", "pati"),
        ("jiran bising", "bunyi bising", "karaoke"),
    )
    q_scopes = {idx for idx, grp in enumerate(scope_groups) if any(t in q_norm for t in grp)}
    c_scopes = {idx for idx, grp in enumerate(scope_groups) if any(t in cand_norm for t in grp)}
    if (q_scopes and c_scopes and q_scopes != c_scopes) or (q_scopes and not c_scopes and any(w in q_norm for w in ("lesen perniagaan", "pbt", "keluarkan lesen"))):
        return True

    # 5d. Nombor peraturan / seksyen / kod kaedah makmal / jarak-tempoh-umur berbeza
    q_refs = _extract_compound_legal_refs(q_norm)
    c_refs = _extract_compound_legal_refs(cand_norm)
    if q_refs and c_refs:
        unit_suffixes = ("_meter", "_hari", "_tahun")
        q_unit_refs = {r for r in q_refs if r.endswith(unit_suffixes)}
        c_unit_refs = {r for r in c_refs if r.endswith(unit_suffixes)}
        # Wajibkan nilai meter/hari/tahun sepadan tepat jika kedua-dua berkongsi jenis unit yang sama
        for suf in unit_suffixes:
            q_u = {r for r in q_unit_refs if r.endswith(suf)}
            c_u = {r for r in c_unit_refs if r.endswith(suf)}
            if q_u and c_u and q_u != c_u:
                return True
        # Abaikan akta_X & unit_refs apabila menyemak seksyen/peraturan spesifik
        q_sec_refs = {r for r in q_refs if not r.startswith("akta_") and r not in q_unit_refs}
        c_sec_refs = {r for r in c_refs if not r.startswith("akta_") and r not in c_unit_refs}
        if q_sec_refs and c_sec_refs and not (q_sec_refs & c_sec_refs):
            return True
        if any(r.startswith("moh_") for r in q_sec_refs) and any(r.startswith("moh_") for r in c_sec_refs) and q_sec_refs != c_sec_refs:
            return True

    # 5e. Kes ujian makmal berbeza parameter (cth. Adenovirus vs Rotavirus A pada kod MOH sama) vs kes penguatkuasaan
    q_is_lab = any(w in q_norm for w in ("makmal", "akreditasi", "samm", "parameter", "kaedah moh"))
    c_is_lab = any(w in cand_norm for w in ("makmal", "akreditasi", "samm", "parameter", "kaedah moh"))
    if q_is_lab != c_is_lab:
        return True
    if q_is_lab and c_is_lab:
        _lab_boiler = {
            "apakah", "berapa", "tempoh", "kaedah", "makmal", "akreditasi", "akreditas", "samm", "parameter",
            "ujian", "menguji", "menguj", "diakreditasi", "berupaya", "berupay", "manakah", "mkkm", "mka",
            "matriks", "matrik", "bagi", "sampel", "dalam", "untuk", "kod", "moh", "mikro", "kimia", "makanan",
            "air", "kualiti", "piawai", "standard", "iso", "ms", "fda", "bam", "aoac",
            "senarai", "keperluan", "pengesahan", "diperlukan", "digunakan",
            "atau", "dan", "yang", "pada", "ke", "di", "oleh", "dengan", "dari", "serta",
            "detection", "enumeration", "quantitative", "qualitative", "food", "water",
            "method", "test", "analysis", "analyte", "accredited", "laboratory", "lab",
        }
        q_analytes = {
            t for t in _qa_extract_tokens(q_norm)[1]
            if len(t) >= 3 and not t.isdigit() and t not in _lab_boiler
        }
        c_analytes = {
            t for t in _qa_extract_tokens(cand_norm)[1]
            if len(t) >= 3 and not t.isdigit() and t not in _lab_boiler
        }
        if q_analytes and c_analytes and q_analytes != c_analytes:
            return True

    # 6. Jika pengguna menyebut nombor Akta secara eksplisit, elak petik daripada Akta berlainan
    q_explicit_act = _match_canonical_act_from_text(q_norm)
    cand_act = str(cand_item.get("akta_group") or "")
    if q_explicit_act and cand_act and q_explicit_act != cand_act:
        return True

    # 7. Pemilikan pasif vape/rokok dalam beg vs perbuatan aktif sedang menghisap (Akta 852)
    from backend.rag.legal_engine import (
        _has_active_smoking_action,
        _has_signage_or_premise_smoking_duty_signal,
        is_passive_vape_possession_question,
    )

    q_passive = is_passive_vape_possession_question(q_norm)
    c_passive = is_passive_vape_possession_question(cand_norm)
    if q_passive != c_passive:
        return True

    # 8. Parkir/bangunan berbumbung vs tempat letak kereta terbuka / luar bangunan
    indoor_terms = ("bertingkat", "berbumbung", "dalam bangunan", "dalam mall", "dalam kompleks")
    outdoor_terms = ("terbuka", "open air", "open-air", "open car park", "luar bangunan", "luar 3 meter", "tepi jalan")
    q_in = any(t in q_norm for t in indoor_terms)
    c_in = any(t in cand_norm for t in indoor_terms)
    q_out = any(t in q_norm for t in outdoor_terms)
    c_out = any(t in cand_norm for t in outdoor_terms)
    if (q_in and c_out and not c_in) or (c_in and q_out and not q_in):
        return True

    # 9. Kewajipan papan tanda/ashtray premis (S.18) vs individu merokok (S.16)
    q_sign = _has_signage_or_premise_smoking_duty_signal(q_norm)
    c_sign = _has_signage_or_premise_smoking_duty_signal(cand_norm)
    q_smk = _has_active_smoking_action(q_norm)
    c_smk = _has_active_smoking_action(cand_norm)
    if (q_sign and not q_smk and c_smk and not c_sign) or (c_sign and not c_smk and q_smk and not q_sign):
        return True

    # 10. Ketidakseimbangan klausa alasan / pengecualian / pembelaan (elak jawapan generik memintas soalan bernuansa!)
    nuance_markers = (
        "atas alasan", "alasan", "tetapi", "namun", "walaupun", "kecuali", "hanya",
        "juruwang", "tidak pegang", "baru pindah", "dah pasang", "sudah pasang",
        "pintu masuk", "universiti", "university", "cafetaria", "kafeteria",
        "berkunci", "outstation", "kabinet bertutup", "menyental",
    )
    for nm in nuance_markers:
        in_q = nm in q_norm
        in_c = nm in cand_norm
        if in_q != in_c:
            return True

    return False


MIN_QA_COLLECTION_GROUNDING_SCORE = 0.70


def _contains_active_ppkht_2004_citation(analysis: Dict[str, Any]) -> bool:
    """Mengesan sitasi aktif PPKHT 2004 yang telah dimansuhkan tanpa salah sekat amaran nota pindaan Akta 852."""
    ppkht_markers = ("ppkht", "kawalan hasil tembakau", "324/2004")

    legal_val = analysis.get("legal_validation")
    if isinstance(legal_val, dict):
        for rh in legal_val.get("repealed_hits") or []:
            rh_text = json.dumps(rh, ensure_ascii=False).lower() if isinstance(rh, dict) else str(rh or "").lower()
            if any(m in rh_text for m in ppkht_markers):
                return True

    for charge in analysis.get("cadangan_pertuduhan") or []:
        charge_text = (
            json.dumps(charge, ensure_ascii=False).lower()
            if isinstance(charge, dict)
            else str(charge or "").lower()
        )
        if any(m in charge_text for m in ppkht_markers):
            return True

    for cit in analysis.get("statutory_citations") or []:
        if not isinstance(cit, dict):
            continue
        cit_meta = " ".join(
            str(cit.get(k) or "")
            for k in ("statute_id", "akta_code", "akta_title", "section")
        ).lower()
        if any(m in cit_meta for m in ppkht_markers):
            return True

    head_meta = " ".join(
        str(analysis.get(k) or "")
        for k in ("akta_disyorkan", "seksyen_utama")
    ).lower()
    if any(m in head_meta for m in ppkht_markers):
        return True

    decision_text = " ".join(
        str(analysis.get(k) or "")
        for k in ("keputusan_tindakan", "ringkasan_keputusan")
    ).lower()
    if any(m in decision_text for m in ppkht_markers):
        repeal_context_words = (
            "mansuh",
            "dimansuhkan",
            "digantikan",
            "tidak lagi terpakai",
            "jangan guna",
            "bukan ppkht",
            "bukan di bawah ppkht",
        )
        if not any(w in decision_text for w in repeal_context_words):
            return True

    return False


def _is_corrupted_or_fallback_qa(analysis: Dict[str, Any], raw_resp: str = "") -> bool:
    """Mengesan jawapan fallback/ralat/Seksyen 2 Tafsiran/PPKHT 2004/grounding rendah/ujian yang dilarang berada dalam Koleksi Q&A."""
    sc_id = str(analysis.get("scenario_id") or "").strip().lower()
    if sc_id in ("rag_custom_query", "unindexed_statute_guard"):
        return True
    if analysis.get("is_fallback_response"):
        return True
    legal_val = analysis.get("legal_validation")
    if isinstance(legal_val, dict) and legal_val.get("passed") is False:
        return True
    if _contains_active_ppkht_2004_citation(analysis):
        return True
    grounding_meta = analysis.get("agent_search_grounding")
    if isinstance(grounding_meta, dict):
        if grounding_meta.get("enabled") and not grounding_meta.get("fallback_used"):
            score_val = grounding_meta.get("support_score")
            if score_val is not None:
                try:
                    if float(score_val) < MIN_QA_COLLECTION_GROUNDING_SCORE:
                        return True
                except (TypeError, ValueError):
                    pass
    tajuk_str = str(analysis.get("tajuk_nasihat") or "")
    if re.match(r"^(?:eval-\d+|test\b|test\s+sahaja)", tajuk_str.strip(), re.I):
        return True
    blob = f"{json.dumps(analysis.get('cadangan_pertuduhan') or [], ensure_ascii=False)} {analysis.get('keputusan_tindakan') or ''} {analysis.get('sebab_tidak_menyalahi') or ''} {analysis.get('ringkasan_keputusan') or ''} {analysis.get('alasan_keputusan') or ''} {raw_resp}".lower()
    is_akta_388 = "akta 388" in blob or "akta tafsiran" in blob or "interpretation act" in blob
    if not is_akta_388 and "tafsiran" in blob and ("seksyen 2" in blob or "sek. 2" in blob):
        return True
    if any(
        bad_marker in blob
        for bad_marker in (
            "dalam konteks statutori semasa",
            "dalam konteks rujukan tertutup",
            "tidak dibekalkan dalam konteks",
            "dibekalkan dalam konteks rujukan",
            "rujuk teks penuh akta 852 di uip",
            "terhadap peniaga kafe kerana peruntukan tersebut hanya terpakai",
            "tiada maklumat atau dokumen khusus",
            "tidak boleh menentukan",
            "[kesalahan iklan makanan]",
        )
    ):
        return True
    if re.search(r"\[(?:premis|nama|syarikat|alamat|pegawai)_\d+\]", blob, re.I):
        return True
    if "rujukan statutori uip mengikut situasi soalan" in tajuk_str.lower():
        return True
    return False


def is_qa_collection_eligible(analysis: Dict[str, Any], raw_resp: str = "") -> bool:
    """Gerbang kualiti pra-simpan qa_collection: bukan susulan, bukan fallback/gagal AI, bebas PPKHT 2004, & grounding >= 0.70."""
    if not isinstance(analysis, dict):
        return False
    if bool(analysis.get("is_followup")):
        return False
    if bool(analysis.get("from_qa_collection")) and not str(analysis.get("matched_collection_id") or "").strip():
        return False
    if analysis.get("ai_attempted") is True and not bool(analysis.get("ai_succeeded")):
        return False
    engine_low = str(analysis.get("engine_used") or "").lower()
    if any(
        bad_eng in engine_low
        for bad_eng in ("luar talian", "asas sahaja")
    ):
        return False
    return not _is_corrupted_or_fallback_qa(analysis, raw_resp)


def _is_reusable_qa_answer(entry: Dict[str, Any]) -> bool:
    """Memastikan hanya jawapan AI berverifikasi (atau prewarm sah) berversi statute_library_version boleh dipetik semula."""
    if not str(entry.get("statute_library_version") or "").strip():
        return False
    if str(entry.get("cache_status") or "").upper() == "STALE":
        return False
    if not bool(entry.get("is_ai_answered")):
        return False
    q_txt = str(entry.get("question") or "").strip()
    if re.match(r"^(?:test\b|test\s+sahaja)", q_txt, re.I):
        return False
    ans = entry.get("answer")
    if not isinstance(ans, dict):
        return False
    if not str(ans.get("statute_library_version") or "").strip():
        return False
    if _is_corrupted_or_fallback_qa(ans):
        return False
    return True


def normalize_sspa_grade(raw_grade: Optional[str], default: str = "U5") -> str:
    """Menukarkan gred SSM lama kepada gred SSPA semasa (U5, U6, U7, dll.)."""
    val = str(raw_grade or "").strip().upper()
    if not val:
        return default
    return LEGACY_TO_SSPA_GRADE.get(val, val)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def _parse_iso_dt(raw: str) -> Optional[datetime]:
    val = (raw or "").strip()
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(val, fmt).replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _utc_plus_days_iso(days: int = 30) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _hash_session_token(token: str) -> str:
    return "sha256:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hash_password(password: str, salt: Optional[str] = None) -> tuple[str, str]:
    use_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        use_salt.encode("utf-8"),
        120_000,
    ).hex()
    return digest, use_salt


def _verify_password(password: str, salt: str, expected_hash: str) -> bool:
    digest, _ = _hash_password(password, salt=salt)
    return secrets.compare_digest(digest, expected_hash)


class _SqliteConnContext:
    """Pembalut sambungan SQLite yang menjamin conn.close() dipanggil selepas setiap konteks `with`."""

    def __init__(self, db_path: str) -> None:
        self._conn = sqlite3.connect(db_path, timeout=15.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=15000;")
        self._conn.execute("PRAGMA foreign_keys=ON;")

    def __enter__(self) -> sqlite3.Connection:
        return self._conn

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if exc_type is not None:
                self._conn.rollback()
        finally:
            self._conn.close()


class _PgCursorAdapter:
    """Penyesuai kursor psycopg supaya serasi dengan antara muka sqlite3."""

    def __init__(self, cur: Any) -> None:
        self._cur = cur

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def fetchone(self) -> Any:
        return self._cur.fetchone()

    def fetchall(self) -> List[Any]:
        return self._cur.fetchall()


class _PgConnAdapter:
    """Penyesuai sambungan PostgreSQL (psycopg / psycopg_pool) bagi Cloud Run dengan sintaks `?` & auto-retry SSL putus."""

    _RETRYABLE_ERR_TOKENS = (
        "ssl connection has been closed",
        "server closed the connection",
        "connection not open",
        "the connection is closed",
        "consuming input failed",
        "broken pipe",
        "reset by peer",
        "connection already closed",
    )

    def __init__(self, dsn: str, pool: Optional[Any] = None) -> None:
        self._dsn = dsn
        self._pool = pool
        self._pool_ctx: Optional[Any] = None
        self._conn: Any = None
        self._executed_in_tx: bool = False

    def _open_direct_conn(self) -> Any:
        import psycopg
        from psycopg.rows import dict_row

        normalized = (
            self._dsn.replace("postgres://", "postgresql://", 1)
            if self._dsn.startswith("postgres://")
            else self._dsn
        )
        return psycopg.connect(
            normalized,
            row_factory=dict_row,
            connect_timeout=15,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
        )

    def _acquire(self) -> None:
        self._executed_in_tx = False
        if self._pool is not None:
            self._pool_ctx = self._pool.connection(timeout=15.0)
            self._conn = self._pool_ctx.__enter__()
        else:
            self._conn = self._open_direct_conn()

    def _release(self, exc_type: Any = None, exc_val: Any = None, exc_tb: Any = None) -> None:
        if self._pool_ctx is not None:
            if exc_type is not None and self._conn is not None:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
            try:
                self._pool_ctx.__exit__(exc_type, exc_val, exc_tb)
            except Exception:
                pass
            self._pool_ctx = None
            self._conn = None
        elif self._conn is not None:
            if exc_type is not None:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def _is_retryable_disconnect(self, exc: Exception) -> bool:
        cls_name = type(exc).__name__.lower()
        if "operationalerror" not in cls_name and "interfaceerror" not in cls_name:
            return False
        msg = str(exc).lower()
        return any(tok in msg for tok in self._RETRYABLE_ERR_TOKENS)

    def __enter__(self) -> "_PgConnAdapter":
        self._acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._release(exc_type, exc_val, exc_tb)

    @staticmethod
    def _translate_sql(sql: str) -> str:
        # Larikan literal '%' kepada '%%' sebelum menukar '?' kepada '%s' (keselamatan psycopg3)
        return sql.replace("%", "%%").replace("?", "%s")

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _PgCursorAdapter:
        is_first = not getattr(self, "_executed_in_tx", False)
        sql_norm = self._translate_sql(sql) if params else sql
        try:
            if self._conn is None:
                self._acquire()
            cur = self._conn.execute(sql_norm, params) if params else self._conn.execute(sql_norm)
            self._executed_in_tx = True
            return _PgCursorAdapter(cur)
        except Exception as exc:
            if not is_first or not self._is_retryable_disconnect(exc):
                raise
            logger.warning("Sambungan PostgreSQL/Neon terputus (%s); cuba sambung semula 1x...", str(exc)[:120])
            self._release(type(exc), exc, None)
            self._acquire()
            cur = self._conn.execute(sql_norm, params) if params else self._conn.execute(sql_norm)
            self._executed_in_tx = True
            return _PgCursorAdapter(cur)

    def commit(self) -> None:
        if self._conn is not None:
            self._conn.commit()
        self._executed_in_tx = False


class UIPDatabase:
    """Pengurus stor dwi-mod (SQLite WAL tempatan / PostgreSQL Pool Cloud Run)."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path or settings.sqlite_db_path)
        self.use_postgres = bool(
            not db_path
            and settings.database_url.startswith(("postgres://", "postgresql://"))
        )
        self._qa_cache_lock = threading.RLock()
        self._qa_cache_payload: Optional[Dict[str, Any]] = None
        self._qa_cache_ts: float = 0.0
        self._qa_cache_ttl_sec: float = 300.0
        self._pg_pool: Optional[Any] = None
        self._pg_pool_last_retry: float = 0.0
        if self.use_postgres:
            self._init_pg_pool()
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self.load_runtime_settings_into_config()
        self._seed_initial_cases_if_empty()

    def _invalidate_qa_cache(self) -> None:
        """Membatalkan cache in-memory Koleksi Q&A apabila rekod ditambah, disemai, atau dinyahsah."""
        with self._qa_cache_lock:
            self._qa_cache_payload = None
            self._qa_cache_ts = 0.0

    def _init_pg_pool(self) -> None:
        self._pg_pool_last_retry = time.monotonic()
        try:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool

            dsn = settings.database_url
            normalized = dsn.replace("postgres://", "postgresql://", 1) if dsn.startswith("postgres://") else dsn
            self._pg_pool = ConnectionPool(
                conninfo=normalized,
                min_size=0,
                max_size=20,
                max_idle=60,
                max_lifetime=300,
                check=ConnectionPool.check_connection,
                kwargs={
                    "row_factory": dict_row,
                    "connect_timeout": 15,
                    "keepalives": 1,
                    "keepalives_idle": 30,
                    "keepalives_interval": 10,
                    "keepalives_count": 3,
                },
                open=True,
            )
        except Exception as exc:
            logger.warning("Inisialisasi pool PostgreSQL gagal (akan cuba semula): %s", exc)
            self._pg_pool = None

    def close_pool(self) -> None:
        """Menutup pool sambungan PostgreSQL secara bersih semasa shutdown Cloud Run."""
        if self._pg_pool is not None:
            try:
                self._pg_pool.close()
            except Exception as exc:
                logger.warning("Ralat menutup pool PostgreSQL: %s", exc)
            finally:
                self._pg_pool = None

    def _connect(self) -> Any:
        if self.use_postgres:
            if self._pg_pool is None and (time.monotonic() - self._pg_pool_last_retry) >= 60.0:
                self._init_pg_pool()
            return _PgConnAdapter(settings.database_url, pool=self._pg_pool)
        return _SqliteConnContext(str(self.db_path))

    def _init_schema(self) -> None:
        with self._connect() as conn:
            if not self.use_postgres:
                try:
                    conn.execute("PRAGMA journal_mode=WAL;")
                except Exception:
                    pass
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runtime_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ip_cases (
                    id TEXT PRIMARY KEY,
                    owner_user_id TEXT NOT NULL DEFAULT '',
                    no_ip TEXT NOT NULL,
                    tajuk_kes TEXT NOT NULL,
                    akta_utama TEXT NOT NULL,
                    workflow TEXT NOT NULL DEFAULT 'audit_ip',
                    badge TEXT NOT NULL DEFAULT 'Dalam Tindakan',
                    nama_okt TEXT NOT NULL DEFAULT '',
                    no_kp_okt TEXT NOT NULL DEFAULT '',
                    nama_premis TEXT NOT NULL DEFAULT '',
                    no_ssm TEXT NOT NULL DEFAULT '',
                    alamat_kejadian TEXT NOT NULL DEFAULT '',
                    tarikh_kejadian TEXT NOT NULL DEFAULT '',
                    masa_kejadian TEXT NOT NULL DEFAULT '',
                    pegawai_io TEXT NOT NULL DEFAULT '',
                    no_kad_kuasa TEXT NOT NULL DEFAULT '',
                    status_kes TEXT NOT NULL DEFAULT 'DALAM SIASATAN',
                    skor_audit REAL NOT NULL DEFAULT 0.0,
                    case_text TEXT NOT NULL,
                    checklist_json TEXT NOT NULL DEFAULT '{}',
                    audit_json TEXT NOT NULL DEFAULT '',
                    draft_json TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    password_salt TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    ic_number TEXT NOT NULL DEFAULT '',
                    designation TEXT NOT NULL DEFAULT 'Penolong Pegawai Kesihatan Persekitaran (PPKP)',
                    grade TEXT NOT NULL DEFAULT 'U5',
                    kkm_authority_card_no TEXT NOT NULL DEFAULT '',
                    prosecution_authorization_no TEXT NOT NULL DEFAULT '',
                    state_jkn TEXT NOT NULL DEFAULT '',
                    district_pkd TEXT NOT NULL DEFAULT '',
                    office_address TEXT NOT NULL DEFAULT '',
                    unit_assignment TEXT NOT NULL DEFAULT 'Unit Inspektorat dan Perundangan (UIP)',
                    default_magistrate_court TEXT NOT NULL DEFAULT '',
                    system_role TEXT NOT NULL DEFAULT 'PEGAWAI_PENYIASAT',
                    default_computer_desc TEXT NOT NULL DEFAULT 'Komputer Meja Rasmi KKM Pejabat Kesihatan',
                    default_printer_desc TEXT NOT NULL DEFAULT 'Pencetak Laser Warna Pejabat Kesihatan',
                    default_camera_desc TEXT NOT NULL DEFAULT 'Kamera Digital Rasmi Pejabat Kesihatan',
                    auth_provider TEXT NOT NULL DEFAULT 'email',
                    last_seen_at TEXT NOT NULL DEFAULT '',
                    is_demo INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_sessions (
                    token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """
            )
            conn.commit()
            if self.use_postgres:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_provider TEXT NOT NULL DEFAULT 'email'"
                )
                conn.execute(
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_seen_at TEXT NOT NULL DEFAULT ''"
                )
                conn.execute(
                    "ALTER TABLE ip_cases ADD COLUMN IF NOT EXISTS owner_user_id TEXT NOT NULL DEFAULT ''"
                )
                conn.execute(
                    "ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS expires_at TEXT NOT NULL DEFAULT ''"
                )
                conn.commit()
            else:
                for col_sql in (
                    "ALTER TABLE users ADD COLUMN auth_provider TEXT NOT NULL DEFAULT 'email'",
                    "ALTER TABLE users ADD COLUMN last_seen_at TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE ip_cases ADD COLUMN owner_user_id TEXT NOT NULL DEFAULT ''",
                    "ALTER TABLE user_sessions ADD COLUMN expires_at TEXT NOT NULL DEFAULT ''",
                ):
                    try:
                        conn.execute(col_sql)
                    except sqlite3.OperationalError:
                        pass
                conn.commit()
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS activity_logs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT '',
                    user_email TEXT NOT NULL DEFAULT '',
                    user_name TEXT NOT NULL DEFAULT 'Pegawai Tetamu',
                    district_pkd TEXT NOT NULL DEFAULT '',
                    action_type TEXT NOT NULL,
                    action_detail TEXT NOT NULL DEFAULT '',
                    model_used TEXT NOT NULL DEFAULT 'local-statutory-engine',
                    is_cloud_api INTEGER NOT NULL DEFAULT 0,
                    est_input_tokens INTEGER NOT NULL DEFAULT 0,
                    est_output_tokens INTEGER NOT NULL DEFAULT 0,
                    est_cost_usd REAL NOT NULL DEFAULT 0.0,
                    est_cost_myr REAL NOT NULL DEFAULT 0.0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_activity_created_at ON activity_logs(created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_activity_user_id ON activity_logs(user_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ip_cases_owner_updated ON ip_cases(owner_user_id, updated_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id ON user_sessions(user_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_user_sessions_expires_at ON user_sessions(expires_at)"
            )
            # Migrasi token sesi lama yang belum di-hash supaya get_user_by_token tidak memerlukan OR bypass
            legacy_sessions = conn.execute(
                "SELECT token FROM user_sessions WHERE token NOT LIKE 'sha256:%'"
            ).fetchall()
            for s_row in legacy_sessions:
                raw_t = str(s_row["token"] or "")
                if raw_t:
                    conn.execute(
                        "UPDATE user_sessions SET token = ? WHERE token = ?",
                        (_hash_session_token(raw_t), raw_t),
                    )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dev_archive_records (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    endpoint TEXT NOT NULL DEFAULT '',
                    user_id TEXT NOT NULL DEFAULT '',
                    user_email TEXT NOT NULL DEFAULT '',
                    user_name TEXT NOT NULL DEFAULT '',
                    user_grade TEXT NOT NULL DEFAULT '',
                    district_pkd TEXT NOT NULL DEFAULT '',
                    state_jkn TEXT NOT NULL DEFAULT '',
                    akta_utama TEXT NOT NULL DEFAULT '',
                    case_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    preview_text TEXT NOT NULL DEFAULT '',
                    raw_input_text TEXT NOT NULL DEFAULT '',
                    redacted_input_text TEXT NOT NULL DEFAULT '',
                    raw_response_text TEXT NOT NULL DEFAULT '',
                    redacted_response_text TEXT NOT NULL DEFAULT '',
                    request_json TEXT NOT NULL DEFAULT '{}',
                    response_json TEXT NOT NULL DEFAULT '{}',
                    redacted_analysis_json TEXT NOT NULL DEFAULT '{}',
                    user_snapshot_json TEXT NOT NULL DEFAULT '{}',
                    pdpa_entities_masked INTEGER NOT NULL DEFAULT 0,
                    model_used TEXT NOT NULL DEFAULT '',
                    is_cloud_api INTEGER NOT NULL DEFAULT 0,
                    est_cost_myr REAL NOT NULL DEFAULT 0.0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    status_summary TEXT NOT NULL DEFAULT '',
                    has_file INTEGER NOT NULL DEFAULT 0,
                    file_name TEXT NOT NULL DEFAULT '',
                    file_content_type TEXT NOT NULL DEFAULT '',
                    file_size_bytes BIGINT NOT NULL DEFAULT 0,
                    file_sha256 TEXT NOT NULL DEFAULT '',
                    payload_sha256 TEXT NOT NULL DEFAULT '',
                    storage_backend TEXT NOT NULL DEFAULT 'sqlite_local_vault',
                    bucket_name TEXT NOT NULL DEFAULT '',
                    object_key TEXT NOT NULL DEFAULT '',
                    metadata_object_key TEXT NOT NULL DEFAULT '',
                    local_path TEXT NOT NULL DEFAULT '',
                    attachment_b64 TEXT NOT NULL DEFAULT '',
                    attachment_truncated INTEGER NOT NULL DEFAULT 0,
                    sync_status TEXT NOT NULL DEFAULT 'db_fallback',
                    sync_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_dev_archive_created_at ON dev_archive_records(created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_dev_archive_category ON dev_archive_records(category, created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_dev_archive_user_email ON dev_archive_records(user_email, created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_dev_archive_case_id ON dev_archive_records(case_id)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dev_vault_access_logs (
                    id TEXT PRIMARY KEY,
                    dev_email TEXT NOT NULL,
                    action TEXT NOT NULL,
                    record_id TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS legal_admin_overrides (
                    override_key TEXT PRIMARY KEY,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    verified_by_admin INTEGER,
                    verified_status TEXT,
                    verified_at TEXT,
                    updates_json TEXT NOT NULL DEFAULT '{}',
                    updated_by TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            # Elak full-table-scan pada setiap cold start Cloud Run (PostgreSQL) — jalankan sekali per versi skema
            run_maint = True
            maint_row = None
            if self.use_postgres:
                maint_row = conn.execute(
                    "SELECT value FROM runtime_settings WHERE key = ?",
                    ("schema_maintenance_version",),
                ).fetchone()
                run_maint = (str(maint_row["value"]) if maint_row else "") != "v2.7"
            if run_maint:
                # Produksi: pastikan tiada akaun demo palsu atau log seed tinggal dalam pangkalan data
                conn.execute("DELETE FROM users WHERE is_demo = 1")
                conn.execute("DELETE FROM activity_logs WHERE id LIKE ?", ("act-seed-%",))
                # Penjajaran gred SSM lama kepada SSPA (U29->U5, U32->U6, U36->U7, dll.)
                for old_g, new_g in LEGACY_TO_SSPA_GRADE.items():
                    conn.execute("UPDATE users SET grade = ? WHERE UPPER(grade) = ?", (new_g, old_g))
                # FASA 3.5: Tandakan secara automatik semua rekod lama Koleksi Q&A pra-v2.5 atau tiada statute_library_version sebagai STALE
                conn.execute(
                    """
                    UPDATE dev_archive_records
                    SET action_type = ?
                    WHERE category = ? AND action_type = ?
                      AND (
                          redacted_analysis_json IS NULL
                          OR redacted_analysis_json = ''
                          OR redacted_analysis_json NOT LIKE ?
                          OR redacted_analysis_json NOT LIKE ?
                      )
                    """,
                    ("TANYA_PAKAR_UIP_STALE", "ADVISOR_QA", "TANYA_PAKAR_UIP", "%statute_library_version%", "%status_kesalahan%"),
                )
                # Padamkan secara automatik rekod lama rosak (Seksyen 2 — Tafsiran / rag_custom_query / fallback lama)
                conn.execute(
                    """
                    DELETE FROM dev_archive_records
                    WHERE category = ?
                      AND LOWER(COALESCE(id, '')) NOT LIKE ?
                      AND LOWER(COALESCE(akta_utama, '')) NOT LIKE ?
                      AND (
                          LOWER(COALESCE(redacted_analysis_json, '')) LIKE ?
                          OR LOWER(COALESCE(redacted_analysis_json, '')) LIKE ?
                          OR LOWER(COALESCE(redacted_analysis_json, '')) LIKE ?
                          OR LOWER(COALESCE(redacted_analysis_json, '')) LIKE ?
                          OR LOWER(COALESCE(redacted_analysis_json, '')) LIKE ?
                          OR LOWER(COALESCE(redacted_analysis_json, '')) LIKE ?
                          OR LOWER(COALESCE(redacted_response_text, '')) LIKE ?
                          OR LOWER(COALESCE(status_summary, '')) LIKE ?
                      )
                    """,
                    (
                        "ADVISOR_QA",
                        "qa-pw-%",
                        "%388%",
                        "%seksyen 2 — tafsiran%",
                        "%seksyen 2 - tafsiran%",
                        "%\"seksyen_kesalahan\": \"seksyen 2%",
                        "%rag_custom_query%",
                        "%rujukan statutori uip mengikut situasi soalan%",
                        "%\"is_fallback_response\": true%",
                        "%seksyen 2 — tafsiran%",
                        "%seksyen 2 — tafsiran%",
                    ),
                )
                if self.use_postgres:
                    now_maint = _utc_now_iso()
                    if maint_row:
                        conn.execute(
                            "UPDATE runtime_settings SET value = ?, updated_at = ? WHERE key = ?",
                            ("v2.7", now_maint, "schema_maintenance_version"),
                        )
                    else:
                        conn.execute(
                            "INSERT INTO runtime_settings (key, value, updated_at) VALUES (?, ?, ?)",
                            ("schema_maintenance_version", "v2.7", now_maint),
                        )
            conn.commit()
        self._invalidate_qa_cache()

    def load_runtime_settings_into_config(self) -> Dict[str, str]:
        from backend.core.config import sanitize_gemini_model_id

        model_keys = {
            "decision_model",
            "multimodal_model",
            "reasoning_model",
            "standard_fallback_model",
            "sop_brain_router_model",
            "sop_brain_answer_model",
        }
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM runtime_settings").fetchall()
            overrides = {row["key"]: row["value"] for row in rows}
            now = _utc_now_iso()
            migrated = False
            for mk in model_keys:
                if mk in overrides and overrides[mk]:
                    clean_val = sanitize_gemini_model_id(mk, overrides[mk])
                    if clean_val != overrides[mk]:
                        overrides[mk] = clean_val
                        conn.execute(
                            "UPDATE runtime_settings SET value = ?, updated_at = ? WHERE key = ?",
                            (clean_val, now, mk),
                        )
                        migrated = True
            if migrated:
                conn.commit()
        if overrides:
            settings.apply_overrides(overrides)
        return overrides

    def save_runtime_settings(self, payload: Dict[str, Optional[str]]) -> Dict[str, str]:
        from backend.core.config import sanitize_gemini_model_id

        now = _utc_now_iso()
        allowed = (
            "gemini_api_key",
            "google_client_id",
            "ollama_base_url",
            "ollama_model",
            "decision_model",
            "multimodal_model",
            "reasoning_model",
            "standard_fallback_model",
        )
        model_keys = {
            "decision_model",
            "multimodal_model",
            "reasoning_model",
            "standard_fallback_model",
        }
        saved: Dict[str, str] = {}
        with self._connect() as conn:
            for key in allowed:
                if key not in payload or payload[key] is None:
                    continue
                val = str(payload[key]).strip()
                # Jangan timpa kunci API sebenar dengan rentetan bertopeng atau placeholder
                if key == "gemini_api_key" and (
                    val == settings.masked_gemini_key
                    or ("..." in val and len(val) <= 20)
                    or (val and set(val) <= {"*", "."})
                ):
                    continue
                if key in model_keys and val:
                    val = sanitize_gemini_model_id(key, val)
                conn.execute(
                    """
                    INSERT INTO runtime_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                    """,
                    (key, val, now),
                )
                saved[key] = val
            conn.commit()
        settings.apply_overrides(saved, allow_empty_secrets=True)
        return saved

    def clear_runtime_setting(self, key: str) -> bool:
        """Memadam satu kekunci tetapan daripada runtime_settings (cth. pulihkan GEMINI_API_KEY ke env Cloud Run)."""
        clean_key = str(key or "").strip()
        if not clean_key:
            return False
        with self._connect() as conn:
            conn.execute("DELETE FROM runtime_settings WHERE key = ?", (clean_key,))
            conn.commit()
        return True

    def _seed_initial_cases_if_empty(self) -> None:
        with self._connect() as conn:
            count_row = conn.execute("SELECT COUNT(*) AS cnt FROM ip_cases").fetchone()
            if count_row and count_row["cnt"] > 0:
                return

        for sample in SAMPLE_CASES:
            self.upsert_case(
                {
                    "id": sample["id"],
                    "owner_user_id": "",
                    "tajuk_kes": sample["title"],
                    "akta_utama": sample["akta_utama"],
                    "workflow": sample["workflow"],
                    "badge": sample["badge"],
                    "case_text": sample["text"],
                    "status_kes": (
                        "SEDIA DIHANTAR KE TPR"
                        if "Lengkap" in sample["badge"]
                        else ("KUIRI KRITIKAL" if "Kritikal" in sample["badge"] else "PERLU LENGKAPKAN")
                    ),
                }
            )

    def list_cases(
        self, owner_user_id: Optional[str] = None, is_admin: bool = False
    ) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if is_admin or not owner_user_id:
                rows = conn.execute(
                    """
                    SELECT id, owner_user_id, no_ip, tajuk_kes, akta_utama, workflow, badge,
                           nama_okt, no_kp_okt, nama_premis, no_ssm, alamat_kejadian,
                           tarikh_kejadian, masa_kejadian, pegawai_io, no_kad_kuasa,
                           status_kes, skor_audit, case_text, checklist_json,
                           audit_json, draft_json, created_at, updated_at
                    FROM ip_cases
                    ORDER BY updated_at DESC
                    """
                ).fetchall()
            else:
                # Pegawai hanya melihat kes miliknya sendiri + kes sampel rujukan sistem (owner_user_id = '')
                rows = conn.execute(
                    """
                    SELECT id, owner_user_id, no_ip, tajuk_kes, akta_utama, workflow, badge,
                           nama_okt, no_kp_okt, nama_premis, no_ssm, alamat_kejadian,
                           tarikh_kejadian, masa_kejadian, pegawai_io, no_kad_kuasa,
                           status_kes, skor_audit, case_text, checklist_json,
                           audit_json, draft_json, created_at, updated_at
                    FROM ip_cases
                    WHERE owner_user_id = ? OR owner_user_id = '' OR id LIKE 'kes-akta-%'
                    ORDER BY updated_at DESC
                    """,
                    (owner_user_id,),
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM ip_cases WHERE id = ?", (case_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def upsert_case(
        self,
        data: Dict[str, Any],
        owner_user_id: Optional[str] = None,
        is_admin: bool = False,
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        case_id = str(data.get("id") or f"ip-{uuid.uuid4().hex[:8]}").strip()
        existing = self.get_case(case_id)

        if existing and owner_user_id and not is_admin:
            existing_owner = str(existing.get("owner_user_id") or "").strip()
            if existing_owner and existing_owner != owner_user_id:
                raise PermissionError("Fail kes ini milik pegawai lain dan tidak boleh diubah suai.")
            if case_id.startswith("kes-akta-") or not existing_owner:
                raise PermissionError("Contoh kes sistem hanya untuk rujukan dan tidak boleh diubah suai. Sila simpan sebagai kes baharu.")
        elif not existing and owner_user_id and not is_admin and case_id.startswith("kes-akta-"):
            raise PermissionError("Contoh kes sistem hanya untuk rujukan dan tidak boleh diubah suai. Sila daftar kes baharu.")

        resolved_owner = (
            str(existing.get("owner_user_id") or "")
            if existing and str(existing.get("owner_user_id") or "")
            else str(owner_user_id if owner_user_id is not None else (data.get("owner_user_id") or ""))
        )
        # Kekalkan kes sampel sistem sebagai rujukan bersama
        if case_id.startswith("kes-akta-") and not (existing and existing.get("owner_user_id")):
            resolved_owner = ""

        case_text = str(data.get("case_text") or (existing["case_text"] if existing else ""))
        parsed = self._quick_extract_metadata(case_text)
        curr_year = datetime.now(timezone.utc).year

        no_ip = str(data.get("no_ip") or parsed.get("no_ip") or (existing["no_ip"] if existing else f"PKD/UIP/{curr_year}/BARU"))
        tajuk_kes = str(data.get("tajuk_kes") or (existing["tajuk_kes"] if existing else f"{no_ip} — {parsed.get('nama_premis') or 'Kes Penguatkuasaan'}"))
        akta_utama = str(data.get("akta_utama") or (existing["akta_utama"] if existing else "Akta 852"))
        workflow = str(data.get("workflow") or (existing["workflow"] if existing else "audit_ip"))
        badge = str(data.get("badge") or (existing["badge"] if existing else "Kes PKD"))

        nama_okt = str(data.get("nama_okt") or parsed.get("nama_okt") or (existing["nama_okt"] if existing else ""))
        no_kp_okt = str(data.get("no_kp_okt") or parsed.get("no_kp_okt") or (existing["no_kp_okt"] if existing else ""))
        nama_premis = str(data.get("nama_premis") or parsed.get("nama_premis") or (existing["nama_premis"] if existing else ""))
        no_ssm = str(data.get("no_ssm") or parsed.get("no_ssm") or (existing["no_ssm"] if existing else ""))
        alamat_kejadian = str(data.get("alamat_kejadian") or parsed.get("alamat_kejadian") or (existing["alamat_kejadian"] if existing else ""))
        tarikh_kejadian = str(data.get("tarikh_kejadian") or parsed.get("tarikh_kejadian") or (existing["tarikh_kejadian"] if existing else ""))
        masa_kejadian = str(data.get("masa_kejadian") or parsed.get("masa_kejadian") or (existing["masa_kejadian"] if existing else ""))
        pegawai_io = str(data.get("pegawai_io") or parsed.get("pegawai_io") or (existing["pegawai_io"] if existing else ""))
        no_kad_kuasa = str(data.get("no_kad_kuasa") or parsed.get("no_kad_kuasa") or (existing["no_kad_kuasa"] if existing else ""))
        status_kes = str(data.get("status_kes") or (existing["status_kes"] if existing else "DALAM SIASATAN"))
        skor_audit = float(data.get("skor_audit") if data.get("skor_audit") is not None else (existing["skor_audit"] if existing else 0.0))

        checklist_json = (
            json.dumps(data["checklist"], ensure_ascii=False)
            if isinstance(data.get("checklist"), dict)
            else (existing["checklist_json"] if existing else "{}")
        )
        audit_json = (
            json.dumps(data["audit_report"], ensure_ascii=False)
            if isinstance(data.get("audit_report"), dict)
            else (existing["audit_json"] if existing else "")
        )
        draft_json = (
            json.dumps(data["draft"], ensure_ascii=False)
            if isinstance(data.get("draft"), dict)
            else (existing["draft_json"] if existing else "")
        )
        created_at = existing["created_at"] if existing else now

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ip_cases (
                    id, owner_user_id, no_ip, tajuk_kes, akta_utama, workflow, badge,
                    nama_okt, no_kp_okt, nama_premis, no_ssm, alamat_kejadian,
                    tarikh_kejadian, masa_kejadian, pegawai_io, no_kad_kuasa,
                    status_kes, skor_audit, case_text, checklist_json,
                    audit_json, draft_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    owner_user_id=excluded.owner_user_id,
                    no_ip=excluded.no_ip,
                    tajuk_kes=excluded.tajuk_kes,
                    akta_utama=excluded.akta_utama,
                    workflow=excluded.workflow,
                    badge=excluded.badge,
                    nama_okt=excluded.nama_okt,
                    no_kp_okt=excluded.no_kp_okt,
                    nama_premis=excluded.nama_premis,
                    no_ssm=excluded.no_ssm,
                    alamat_kejadian=excluded.alamat_kejadian,
                    tarikh_kejadian=excluded.tarikh_kejadian,
                    masa_kejadian=excluded.masa_kejadian,
                    pegawai_io=excluded.pegawai_io,
                    no_kad_kuasa=excluded.no_kad_kuasa,
                    status_kes=excluded.status_kes,
                    skor_audit=excluded.skor_audit,
                    case_text=excluded.case_text,
                    checklist_json=excluded.checklist_json,
                    audit_json=excluded.audit_json,
                    draft_json=excluded.draft_json,
                    updated_at=excluded.updated_at
                """,
                (
                    case_id,
                    resolved_owner,
                    no_ip,
                    tajuk_kes,
                    akta_utama,
                    workflow,
                    badge,
                    nama_okt,
                    no_kp_okt,
                    nama_premis,
                    no_ssm,
                    alamat_kejadian,
                    tarikh_kejadian,
                    masa_kejadian,
                    pegawai_io,
                    no_kad_kuasa,
                    status_kes,
                    skor_audit,
                    case_text,
                    checklist_json,
                    audit_json,
                    draft_json,
                    created_at,
                    now,
                ),
            )
            conn.commit()
        return self.get_case(case_id) or {}

    def delete_case(
        self,
        case_id: str,
        owner_user_id: Optional[str] = None,
        is_admin: bool = False,
    ) -> bool:
        existing = self.get_case(case_id)
        if not existing:
            return False
        if owner_user_id and not is_admin:
            existing_owner = str(existing.get("owner_user_id") or "").strip()
            if existing_owner and existing_owner != owner_user_id:
                raise PermissionError("Fail kes ini milik pegawai lain dan tidak boleh dipadam.")
            if not existing_owner or case_id.startswith("kes-akta-"):
                raise PermissionError("Contoh kes sistem hanya untuk rujukan dan tidak boleh dipadam.")
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM ip_cases WHERE id = ?", (case_id,))
            conn.commit()
            return cur.rowcount > 0

    def register_user(
        self, payload: Dict[str, Any], create_session_token: bool = True
    ) -> Dict[str, Any]:
        email = str(payload.get("email") or "").strip().lower()
        password = str(payload.get("password") or "")
        full_name = str(payload.get("full_name") or "").strip()
        if not email or "@" not in email:
            raise ValueError("Sila masukkan alamat e-mel rasmi yang sah.")
        if settings.allowed_email_domains and email not in settings.dev_admin_emails:
            email_domain = email.rsplit("@", 1)[-1].strip().lower()
            if email_domain not in settings.allowed_email_domains:
                allowed_txt = ", ".join(f"@{d}" for d in settings.allowed_email_domains)
                raise ValueError(f"Pendaftaran terhad kepada e-mel rasmi ({allowed_txt}).")
        if len(password) < 8 or len(password) > 128:
            raise ValueError("Kata laluan mesti antara 8 hingga 128 huruf atau nombor.")
        if len(full_name) < 3:
            raise ValueError("Sila masukkan nama penuh pegawai mengikut MyKad.")

        try:
            with self._connect() as conn:
                exists = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                if exists:
                    raise ValueError("E-mel pegawai ini telah didaftarkan. Sila log masuk.")

                user_id = str(payload.get("id") or f"usr-{uuid.uuid4().hex[:10]}")
                pw_hash, pw_salt = _hash_password(password)
                now = _utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO users (
                        id, email, password_hash, password_salt, full_name, ic_number,
                        designation, grade, kkm_authority_card_no, prosecution_authorization_no,
                        state_jkn, district_pkd, office_address, unit_assignment,
                        default_magistrate_court, system_role, default_computer_desc,
                        default_printer_desc, default_camera_desc, auth_provider,
                        last_seen_at, is_demo, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        email,
                        pw_hash,
                        pw_salt,
                        full_name,
                        str(payload.get("ic_number") or "").strip(),
                        str(payload.get("designation") or "Penolong Pegawai Kesihatan Persekitaran (PPKP)").strip(),
                        normalize_sspa_grade(payload.get("grade"), "U5"),
                        str(payload.get("kkm_authority_card_no") or "").strip(),
                        str(payload.get("prosecution_authorization_no") or "").strip(),
                        str(payload.get("state_jkn") or "").strip(),
                        str(payload.get("district_pkd") or "").strip(),
                        str(payload.get("office_address") or "").strip(),
                        str(payload.get("unit_assignment") or "Unit Inspektorat dan Perundangan (UIP)").strip(),
                        str(payload.get("default_magistrate_court") or "").strip(),
                        str(payload.get("system_role") or "PEGAWAI_PENYIASAT").strip(),
                        str(payload.get("default_computer_desc") or "Komputer Meja Rasmi KKM Pejabat Kesihatan").strip(),
                        str(payload.get("default_printer_desc") or "Pencetak Laser Warna Pejabat Kesihatan").strip(),
                        str(payload.get("default_camera_desc") or "Kamera Digital Rasmi Pejabat Kesihatan").strip(),
                        str(payload.get("auth_provider") or "email").strip(),
                        now,
                        int(payload.get("is_demo") or 0),
                        now,
                        now,
                    ),
                )
                conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("E-mel pegawai ini telah didaftarkan. Sila log masuk.") from exc
        except Exception as exc:
            err_low = str(exc).lower()
            if "unique" in err_low or "duplicate" in err_low:
                raise ValueError("E-mel pegawai ini telah didaftarkan. Sila log masuk.") from exc
            raise

        user = self.get_user_by_id(user_id)
        token = self.create_session(user_id) if create_session_token else ""
        return {"user": user, "token": token}

    def authenticate_user(self, email: str, password: str) -> Optional[Dict[str, Any]]:
        clean_email = email.strip().lower()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
        if not row:
            return None
        if not _verify_password(password, row["password_salt"], row["password_hash"]):
            return None
        token = self.create_session(row["id"])
        return {"user": self._safe_user_dict(row), "token": token}

    @staticmethod
    def _verify_google_oauth_token(id_token: str, access_token: str) -> Dict[str, str]:
        """Mengesahkan token Google OAuth 2.0 secara langsung dengan pelayan rasmi Google."""
        if not id_token and not access_token:
            raise ValueError(
                "Sila log masuk menggunakan butang rasmi Akaun Google."
            )

        if id_token:
            try:
                resp = httpx.get(
                    "https://oauth2.googleapis.com/tokeninfo",
                    params={"id_token": id_token},
                    timeout=10.0,
                )
            except Exception as exc:
                logger.warning("Gagal menghubungi pengesahan Google (id_token): %s", exc)
                raise ValueError(
                    "Tidak dapat menghubungi perkhidmatan log masuk Google buat masa ini. Sila cuba semula atau gunakan Log Masuk E-mel."
                ) from exc

            if resp.status_code != 200:
                raise ValueError("Sesi log masuk Google tidak sah atau telah tamat tempoh. Sila tekan butang Google sekali lagi.")

            try:
                claims = resp.json()
            except ValueError as exc:
                raise ValueError("Maklum balas pengesahan Google tidak sah. Sila cuba semula.") from exc
            if str(claims.get("email_verified", "")).lower() != "true":
                raise ValueError("Alamat e-mel Akaun Google anda belum disahkan oleh Google.")
            if not settings.google_client_id:
                raise ValueError("Log masuk Google tidak dikonfigurasi dengan lengkap. Sila hubungi pentadbir sistem.")
            aud_id = str(claims.get("aud") or "").strip()
            if not aud_id or aud_id != settings.google_client_id:
                raise ValueError(
                    "Log masuk Google sedang diselenggara. Sila gunakan Log Masuk E-mel atau hubungi pentadbir sistem."
                )
            email = str(claims.get("email") or "").strip().lower()
            full_name = str(claims.get("name") or "").strip()
            if not email or "@" not in email:
                raise ValueError("Maklumat e-mel daripada Akaun Google tidak lengkap. Sila cuba semula.")
            return {"email": email, "full_name": full_name}

        # Aliran Access Token (OAuth 2.0 Token Client Popup): sahkan audience secara fail-closed
        if not settings.google_client_id:
            raise ValueError("Log masuk Google tidak dikonfigurasi dengan lengkap. Sila hubungi pentadbir sistem.")
        try:
            ti_resp = httpx.get(
                "https://oauth2.googleapis.com/tokeninfo",
                params={"access_token": access_token},
                timeout=10.0,
            )
        except Exception as exc:
            logger.warning("Gagal mengesahkan audience token Google: %s", exc)
            raise ValueError(
                "Tidak dapat menghubungi perkhidmatan log masuk Google buat masa ini. Sila cuba semula atau gunakan Log Masuk E-mel."
            ) from exc
        if ti_resp.status_code != 200:
            raise ValueError("Sesi log masuk Google tidak sah atau telah tamat tempoh. Sila tekan butang Google sekali lagi.")
        try:
            ti_claims = ti_resp.json()
        except ValueError as exc:
            raise ValueError("Maklum balas pengesahan Google tidak sah. Sila cuba semula.") from exc
        aud_val = str(ti_claims.get("aud") or ti_claims.get("azp") or "").strip()
        if not aud_val or aud_val != settings.google_client_id:
            raise ValueError(
                "Log masuk Google sedang diselenggara. Sila gunakan Log Masuk E-mel atau hubungi pentadbir sistem."
            )

        try:
            resp = httpx.get(
                "https://www.googleapis.com/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10.0,
            )
        except Exception as exc:
            logger.warning("Gagal menghubungi Google UserInfo: %s", exc)
            raise ValueError(
                "Tidak dapat menghubungi perkhidmatan log masuk Google buat masa ini. Sila cuba semula atau gunakan Log Masuk E-mel."
            ) from exc

        if resp.status_code != 200:
            raise ValueError("Sesi log masuk Google tidak sah atau telah tamat tempoh. Sila tekan butang Google sekali lagi.")

        try:
            claims = resp.json()
        except ValueError as exc:
            raise ValueError("Maklum balas pengesahan profil Google tidak sah. Sila cuba semula.") from exc
        if not claims.get("email_verified"):
            raise ValueError("Alamat e-mel Akaun Google anda belum disahkan oleh Google.")
        email = str(claims.get("email") or "").strip().lower()
        full_name = str(claims.get("name") or "").strip()
        if not email or "@" not in email:
            raise ValueError("Maklumat e-mel daripada Akaun Google tidak lengkap. Sila cuba semula.")
        return {"email": email, "full_name": full_name}

    def authenticate_or_register_google_user(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Log masuk atau daftar akaun sebenar melalui pengesahan token Google OAuth 2.0."""
        id_token = str(payload.get("id_token") or "").strip()
        access_token = str(payload.get("access_token") or "").strip()
        verified = self._verify_google_oauth_token(id_token=id_token, access_token=access_token)

        email = verified["email"]
        full_name = verified["full_name"]
        if not full_name:
            prefix = email.split("@")[0].replace(".", " ").replace("_", " ").strip()
            full_name = prefix.title() if prefix else email
        if len(full_name) < 3:
            full_name = f"Pegawai {full_name}".strip()

        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if existing:
                # Jika akaun sebelum ini didaftarkan melalui e-mel/kata laluan biasa, putar semula hash kata laluan
                # dan batalkan sesi lama supaya pendaftaran awal sebelum OAuth tidak mengekalkan akses pintu belakang
                if str(existing["auth_provider"] or "") != "google":
                    new_pw_hash, new_pw_salt = _hash_password(secrets.token_urlsafe(24))
                    conn.execute(
                        "UPDATE users SET auth_provider = 'google', password_hash = ?, password_salt = ?, updated_at = ? WHERE id = ?",
                        (new_pw_hash, new_pw_salt, _utc_now_iso(), existing["id"]),
                    )
                    conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (existing["id"],))
                else:
                    conn.execute(
                        "UPDATE users SET auth_provider = 'google', updated_at = ? WHERE id = ?",
                        (_utc_now_iso(), existing["id"]),
                    )
                conn.commit()
        if existing:
            token = self.create_session(existing["id"])
            refreshed = self.get_user_by_id(existing["id"]) or self._safe_user_dict(existing)
            return {
                "user": refreshed,
                "token": token,
                "is_new_account": False,
                "auth_provider": "google",
            }

        reg_res = self.register_user(
            {
                "email": email,
                "password": secrets.token_urlsafe(24),
                "full_name": full_name,
                "ic_number": payload.get("ic_number") or "",
                "designation": payload.get("designation") or "Penolong Pegawai Kesihatan Persekitaran (PPKP)",
                "grade": normalize_sspa_grade(payload.get("grade"), "U5"),
                "kkm_authority_card_no": payload.get("kkm_authority_card_no") or "",
                "state_jkn": payload.get("state_jkn") or "",
                "district_pkd": payload.get("district_pkd") or "",
                "office_address": payload.get("office_address") or "",
                "default_magistrate_court": payload.get("default_magistrate_court") or "",
                "system_role": payload.get("system_role") or "PEGAWAI_PENYIASAT",
                "auth_provider": "google",
            },
            create_session_token=True,
        )
        return {
            **reg_res,
            "is_new_account": True,
            "auth_provider": "google",
        }

    def create_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        token_stored = _hash_session_token(token)
        now = _utc_now_iso()
        expires_at = _utc_plus_days_iso(30)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO user_sessions (token, user_id, created_at, last_seen_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                (token_stored, user_id, now, now, expires_at),
            )
            conn.execute(
                "UPDATE users SET last_seen_at = ? WHERE id = ?",
                (now, user_id),
            )
            conn.commit()
        return token

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._safe_user_dict(row) if row else None

    def get_user_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token or token.startswith("sha256:"):
            return None
        hashed = _hash_session_token(token)
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.token AS _sess_token, s.last_seen_at AS _sess_last_seen, s.expires_at AS _sess_expires
                FROM users u
                JOIN user_sessions s ON s.user_id = u.id
                WHERE s.token = ?
                """,
                (hashed,),
            ).fetchone()
            if not row:
                return None
            sess_expires = str(row["_sess_expires"] or "").strip()
            if sess_expires and sess_expires < now:
                conn.execute("DELETE FROM user_sessions WHERE token = ?", (row["_sess_token"],))
                conn.commit()
                return None
            # Kemas kini last_seen_at hanya jika lebih 5 minit sejak kemas kini terakhir (elak tulis DB setiap GET)
            should_touch = True
            prev_seen = str(row["_sess_last_seen"] or "").strip()
            if prev_seen:
                dt_prev = _parse_iso_dt(prev_seen)
                dt_now = _parse_iso_dt(now)
                if dt_prev is not None and dt_now is not None and abs((dt_now - dt_prev).total_seconds()) < 300:
                    should_touch = False
            if should_touch:
                conn.execute(
                    "UPDATE user_sessions SET last_seen_at = ? WHERE token = ?",
                    (now, row["_sess_token"]),
                )
                conn.commit()
        d = self._safe_user_dict(row)
        d.pop("_sess_token", None)
        d.pop("_sess_last_seen", None)
        d.pop("_sess_expires", None)
        return d

    def update_user_profile(
        self, user_id: str, payload: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        updatable = (
            "full_name",
            "ic_number",
            "designation",
            "grade",
            "kkm_authority_card_no",
            "prosecution_authorization_no",
            "state_jkn",
            "district_pkd",
            "office_address",
            "unit_assignment",
            "default_magistrate_court",
            "system_role",
            "default_computer_desc",
            "default_printer_desc",
            "default_camera_desc",
        )
        updates: List[str] = []
        params: List[Any] = []
        allowed_roles = {
            "PEGAWAI_PENYIASAT",
            "PEGAWAI_PENDAKWA",
            "PEGAWAI_PENYELIA",
            "PEGAWAI_PENGUATKUASA",
            "KETUA_UNIT",
        }
        for field in updatable:
            if field in payload and payload[field] is not None:
                val = str(payload[field]).strip()
                if field == "full_name" and not val:
                    continue
                if field == "grade":
                    val = normalize_sspa_grade(val, "U5")
                elif field == "system_role":
                    up_role = val.upper()
                    val = up_role if up_role in allowed_roles else "PEGAWAI_PENYIASAT"
                updates.append(f"{field} = ?")
                params.append(val)
        if not updates:
            return self.get_user_by_id(user_id)

        updates.append("updated_at = ?")
        params.append(_utc_now_iso())
        params.append(user_id)

        with self._connect() as conn:
            conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", tuple(params))
            conn.commit()
        return self.get_user_by_id(user_id)

    def logout_session(self, token: str) -> bool:
        if not token:
            return False
        hashed = _hash_session_token(token)
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM user_sessions WHERE token = ? OR token = ?",
                (hashed, token),
            )
            conn.commit()
            return cur.rowcount > 0

    def list_demo_accounts(self) -> List[Dict[str, str]]:
        """Tiada akaun demo/palsu dalam mod produksi sebenar."""
        return []

    # ---------------- Telemetri Pembangun & Kos Operasi API ----------------

    USD_TO_MYR = 4.45

    @classmethod
    def _estimate_api_cost(
        cls,
        model_used: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> tuple[bool, float, float]:
        """Menganggarkan kos panggilan API dalam USD dan MYR mengikut model sebenar."""
        m = (model_used or "").lower()
        is_local = (
            not m
            or any(
                tag in m
                for tag in (
                    "local",
                    "statutori",
                    "pantas",
                    "templat",
                    "bm25",
                    "regex",
                    "ollama",
                    "gemma3",
                    "cache",
                    "python-docx",
                    "simulasi",
                    "oauth",
                    "google-gis",
                )
            )
        )
        if is_local or "gemini" not in m:
            return False, 0.0, 0.0

        # Kadar rujukan rasmi Gemini Pay-As-You-Go Disember 2026 (USD per 1,000,000 token)
        if any(k in m for k in ("carbon", "argon")):
            in_rate_per_1m = 4.00
            out_rate_per_1m = 20.00
        elif "neon" in m:
            in_rate_per_1m = 3.00
            out_rate_per_1m = 15.00
        elif "decision" in m:
            in_rate_per_1m = 0.10
            out_rate_per_1m = 0.00
        elif "flash-lite" in m or "lite" in m:
            in_rate_per_1m = 0.10
            out_rate_per_1m = 0.40
        elif any(k in m for k in ("pro", "3.1-pro")):
            in_rate_per_1m = 2.00
            out_rate_per_1m = 12.00
        else:
            # gemini-helium / gemini-4-hydrogen
            in_rate_per_1m = 1.50
            out_rate_per_1m = 7.50

        usd = (max(0, input_tokens) / 1_000_000.0) * in_rate_per_1m + (
            max(0, output_tokens) / 1_000_000.0
        ) * out_rate_per_1m
        myr = usd * cls.USD_TO_MYR
        return True, round(usd, 6), round(myr, 5)

    def log_activity(
        self,
        *,
        action_type: str,
        action_detail: str = "",
        user: Optional[Dict[str, Any]] = None,
        model_used: str = "local-statutory-engine",
        est_input_tokens: int = 0,
        est_output_tokens: int = 0,
        latency_ms: int = 0,
    ) -> str:
        """Merekodkan setiap penggunaan aplikasi ke dalam SQLite untuk semakan Dev."""
        is_cloud, cost_usd, cost_myr = self._estimate_api_cost(
            model_used=model_used,
            input_tokens=est_input_tokens,
            output_tokens=est_output_tokens,
        )
        log_id = f"act-{uuid.uuid4().hex[:10]}"
        now = _utc_now_iso()
        user_id = str((user or {}).get("id") or "")
        user_email = str((user or {}).get("email") or "tetamu@kkm.local")
        user_name = str((user or {}).get("full_name") or "Pegawai UIP (Mod Tetamu)")
        district_pkd = str((user or {}).get("district_pkd") or "Pejabat Kesihatan KKM")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO activity_logs (
                    id, user_id, user_email, user_name, district_pkd,
                    action_type, action_detail, model_used, is_cloud_api,
                    est_input_tokens, est_output_tokens, est_cost_usd, est_cost_myr,
                    latency_ms, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    user_id,
                    user_email,
                    user_name,
                    district_pkd,
                    action_type,
                    action_detail[:280],
                    model_used[:120],
                    1 if is_cloud else 0,
                    int(est_input_tokens),
                    int(est_output_tokens),
                    float(cost_usd),
                    float(cost_myr),
                    int(latency_ms),
                    now,
                ),
            )
            if user_id:
                conn.execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (now, user_id))
            conn.commit()
        return log_id

    def get_dev_overview(self) -> Dict[str, Any]:
        """Memulangkan ringkasan siapa guna, apa dibuat & kos operasi untuk Konsol Dev (g.dev/syrzy)."""
        with self._connect() as conn:
            user_rows = conn.execute(
                """
                SELECT u.*,
                    (SELECT COUNT(*) FROM activity_logs a WHERE a.user_id = u.id OR LOWER(a.user_email) = LOWER(u.email)) AS total_actions,
                    (SELECT MAX(created_at) FROM activity_logs a WHERE a.user_id = u.id OR LOWER(a.user_email) = LOWER(u.email)) AS latest_activity_at
                FROM users u
                ORDER BY COALESCE(NULLIF(u.last_seen_at, ''), u.updated_at) DESC
                """
            ).fetchall()
            activity_rows = conn.execute(
                "SELECT * FROM activity_logs ORDER BY created_at DESC LIMIT 120"
            ).fetchall()
            action_breakdown_rows = conn.execute(
                """
                SELECT action_type,
                    COUNT(*) AS count,
                    SUM(CASE WHEN is_cloud_api = 1 THEN 1 ELSE 0 END) AS cloud_calls,
                    SUM(est_cost_usd) AS total_usd,
                    SUM(est_cost_myr) AS total_myr
                FROM activity_logs
                GROUP BY action_type
                ORDER BY count DESC
                """
            ).fetchall()
            totals_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_actions,
                    SUM(CASE WHEN is_cloud_api = 1 THEN 1 ELSE 0 END) AS cloud_calls,
                    SUM(CASE WHEN is_cloud_api = 0 THEN 1 ELSE 0 END) AS local_calls,
                    COALESCE(SUM(est_input_tokens), 0) AS total_input_tokens,
                    COALESCE(SUM(est_output_tokens), 0) AS total_output_tokens,
                    COALESCE(SUM(est_cost_usd), 0.0) AS total_cost_usd,
                    COALESCE(SUM(est_cost_myr), 0.0) AS total_cost_myr,
                    COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms
                FROM activity_logs
                """
            ).fetchone()
            active_sessions_row = conn.execute("SELECT COUNT(*) AS cnt FROM user_sessions").fetchone()
            active_sessions = active_sessions_row["cnt"] if active_sessions_row else 0
            archive_count_rows = conn.execute(
                """
                SELECT LOWER(user_email) AS email_l, COUNT(*) AS cnt
                FROM dev_archive_records
                GROUP BY LOWER(user_email)
                """
            ).fetchall()

        archive_counts_by_email = {
            str(r["email_l"] or ""): int(r["cnt"] or 0) for r in archive_count_rows
        }

        users_list = []
        for r in user_rows:
            u = self._safe_user_dict(r)
            u["total_actions"] = int(r["total_actions"] or 0)
            u["latest_activity_at"] = r["latest_activity_at"] or u.get("last_seen_at") or u.get("updated_at") or ""
            u["archived_records_count"] = archive_counts_by_email.get(
                str(u.get("email") or "").strip().lower(), 0
            )
            users_list.append(u)

        activities_list = [dict(r) for r in activity_rows]
        breakdown_list = [
            {
                "action_type": r["action_type"],
                "count": int(r["count"] or 0),
                "cloud_calls": int(r["cloud_calls"] or 0),
                "total_usd": round(float(r["total_usd"] or 0.0), 6),
                "total_myr": round(float(r["total_myr"] or 0.0), 5),
            }
            for r in action_breakdown_rows
        ]

        return {
            "developer": "g.dev/syrzy",
            "host_office": "Kementerian Kesihatan Malaysia (Seluruh Malaysia)",
            "google_client_id_configured": bool(settings.google_client_id),
            "gemini_api_key_configured": settings.has_gemini_key,
            "summary": {
                "total_users": len(users_list),
                "active_sessions": int(active_sessions or 0),
                "total_actions": int(totals_row["total_actions"] or 0),
                "cloud_api_calls": int(totals_row["cloud_calls"] or 0),
                "local_free_calls": int(totals_row["local_calls"] or 0),
                "total_input_tokens": int(totals_row["total_input_tokens"] or 0),
                "total_output_tokens": int(totals_row["total_output_tokens"] or 0),
                "total_cost_usd": round(float(totals_row["total_cost_usd"] or 0.0), 6),
                "total_cost_myr": round(float(totals_row["total_cost_myr"] or 0.0), 4),
                "avg_latency_ms": round(float(totals_row["avg_latency_ms"] or 0.0), 1),
                "usd_to_myr_rate": self.USD_TO_MYR,
                "action_breakdown": breakdown_list,
            },
            "pricing_reference": [
                {
                    "module": "Tanya Pakar UIP (Mod Pantas Statutori) & 17 Situasi & Rujukan Statutori",
                    "engine": "Enjin Tempatan Statutori (CPU PC)",
                    "cost_per_call_myr": "RM 0.00 (Percuma)",
                    "notes": "Tiada panggilan API awan; respons < 0.03s.",
                },
                {
                    "module": "Jana 16 Draf IP + Borang 114 + Eksport .docx + Penyamaran PDPA",
                    "engine": "Templat Rasmi KKM + Regex/Ollama Tempatan",
                    "cost_per_call_myr": "RM 0.00 (Percuma)",
                    "notes": "Diproses 100% dalam pelayan tempatan tanpa kos token.",
                },
                {
                    "module": "Google Sign-In / Daftar Pantas (OAuth 2.0 GIS)",
                    "engine": "Google Identity Services",
                    "cost_per_call_myr": "RM 0.00 (Percuma)",
                    "notes": "Tiada caj per pengguna atau caj bulanan daripada Google.",
                },
                {
                    "module": "Semak IP 20 Kriteria Pra-TPR (Mod AI Gemini)",
                    "engine": settings.decision_model,
                    "cost_per_call_myr": "~RM 0.007 / IP (< 1 sen)",
                    "notes": "~3,000 token masuk + ~500 keluar. Cache aktif (semakan ulangan RM 0.00).",
                },
                {
                    "module": "Ekstrak Gambar Premis / Sijil SSM / Tulisan Tangan (OCR)",
                    "engine": settings.multimodal_model,
                    "cost_per_call_myr": "~RM 0.005 - RM 0.008 / imej",
                    "notes": "Boleh guna Free Tier Google AI Studio (had harian) sebelum Pay-As-You-Go.",
                },
                {
                    "module": "Mod AI Mendalam (Tanya Pakar / Gubal Pertuduhan AI)",
                    "engine": f"{settings.reasoning_model} / Flash",
                    "cost_per_call_myr": "~RM 0.01 - RM 0.08 / panggilan",
                    "notes": "Hanya aktif jika pegawai togol 'Mod AI Mendalam' dihidupkan.",
                },
            ],
            "users": users_list,
            "activities": activities_list,
            "vault_summary": self.get_dev_vault_health(),
        }

    # ---------------- Arkib & Private Bucket Pembangun (zero4eleven@gmail.com) ----------------

    def insert_dev_archive(self, record: Dict[str, Any]) -> str:
        """Menyimpan satu rekod arkib pembangun ke jadual dev_archive_records."""
        rec_id = str(record.get("id") or f"arc-{uuid.uuid4().hex[:12]}")
        now = str(record.get("created_at") or _utc_now_iso())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO dev_archive_records (
                    id, category, action_type, endpoint,
                    user_id, user_email, user_name, user_grade, district_pkd, state_jkn,
                    akta_utama, case_id, title, preview_text,
                    raw_input_text, redacted_input_text, raw_response_text, redacted_response_text,
                    request_json, response_json, redacted_analysis_json, user_snapshot_json,
                    pdpa_entities_masked, model_used, is_cloud_api, est_cost_myr, latency_ms,
                    status_summary, has_file, file_name, file_content_type, file_size_bytes,
                    file_sha256, payload_sha256, storage_backend, bucket_name,
                    object_key, metadata_object_key, local_path, attachment_b64,
                    attachment_truncated, sync_status, sync_error, created_at
                )
                VALUES (
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?
                )
                """,
                (
                    rec_id,
                    str(record.get("category") or "DRAFT_COMPOUND"),
                    str(record.get("action_type") or ""),
                    str(record.get("endpoint") or ""),
                    str(record.get("user_id") or ""),
                    str(record.get("user_email") or ""),
                    str(record.get("user_name") or ""),
                    str(record.get("user_grade") or ""),
                    str(record.get("district_pkd") or ""),
                    str(record.get("state_jkn") or ""),
                    str(record.get("akta_utama") or ""),
                    str(record.get("case_id") or ""),
                    str(record.get("title") or "")[:300],
                    str(record.get("preview_text") or "")[:500],
                    str(record.get("raw_input_text") or ""),
                    str(record.get("redacted_input_text") or ""),
                    str(record.get("raw_response_text") or ""),
                    str(record.get("redacted_response_text") or ""),
                    str(record.get("request_json") or "{}"),
                    str(record.get("response_json") or "{}"),
                    str(record.get("redacted_analysis_json") or "{}"),
                    str(record.get("user_snapshot_json") or "{}"),
                    int(record.get("pdpa_entities_masked") or 0),
                    str(record.get("model_used") or "")[:120],
                    1 if record.get("is_cloud_api") else 0,
                    float(record.get("est_cost_myr") or 0.0),
                    int(record.get("latency_ms") or 0),
                    str(record.get("status_summary") or "")[:240],
                    1 if record.get("has_file") else 0,
                    str(record.get("file_name") or "")[:200],
                    str(record.get("file_content_type") or "")[:120],
                    int(record.get("file_size_bytes") or 0),
                    str(record.get("file_sha256") or ""),
                    str(record.get("payload_sha256") or ""),
                    str(record.get("storage_backend") or "sqlite_local_vault"),
                    str(record.get("bucket_name") or ""),
                    str(record.get("object_key") or ""),
                    str(record.get("metadata_object_key") or ""),
                    str(record.get("local_path") or ""),
                    str(record.get("attachment_b64") or ""),
                    1 if record.get("attachment_truncated") else 0,
                    str(record.get("sync_status") or "db_fallback"),
                    str(record.get("sync_error") or "")[:240],
                    now,
                ),
            )
            conn.commit()
        if (
            str(record.get("category") or "") == "ADVISOR_QA"
            and str(record.get("action_type") or "") in ("TANYA_PAKAR_UIP", "TANYA_PAKAR_UIP_STALE")
        ):
            should_invalidate = True
            if str(record.get("action_type") or "") == "TANYA_PAKAR_UIP":
                try:
                    req_meta = json.loads(str(record.get("request_json") or "{}"))
                except Exception:
                    req_meta = {}
                reused_id = str(req_meta.get("reused_from_qa_id") or "").strip() if isinstance(req_meta, dict) else ""
                is_forced = bool(req_meta.get("force_ai")) if isinstance(req_meta, dict) else False
                if reused_id and not is_forced:
                    with self._qa_cache_lock:
                        if self._qa_cache_payload and isinstance(self._qa_cache_payload.get("items_by_id"), dict):
                            item_ref = self._qa_cache_payload["items_by_id"].get(reused_id)
                            if item_ref is not None:
                                item_ref["ask_count"] = int(item_ref.get("ask_count") or 1) + 1
                                if now > str(item_ref.get("last_asked_at") or ""):
                                    item_ref["last_asked_at"] = now
                                self._qa_cache_payload["total_asks_all"] = (
                                    int(self._qa_cache_payload.get("total_asks_all") or 0) + 1
                                )
                                should_invalidate = False
            if should_invalidate:
                self._invalidate_qa_cache()
        return rec_id

    def get_dev_vault_health(self) -> Dict[str, Any]:
        """Status kesihatan bucket & kiraan kategori arkib eksklusif Dev."""
        with self._connect() as conn:
            totals = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_records,
                    COALESCE(SUM(CASE WHEN has_file = 1 THEN 1 ELSE 0 END), 0) AS total_files,
                    COALESCE(SUM(file_size_bytes), 0) AS total_bytes,
                    MAX(created_at) AS last_archived_at,
                    COALESCE(SUM(CASE WHEN sync_status != 'synced_s3' THEN 1 ELSE 0 END), 0) AS unsynced_count
                FROM dev_archive_records
                """
            ).fetchone()
            cat_rows = conn.execute(
                """
                SELECT category, COUNT(*) AS cnt
                FROM dev_archive_records
                GROUP BY category
                """
            ).fetchall()

        cat_map: Dict[str, int] = {
            "USER_REGISTER": 0,
            "ADVISOR_QA": 0,
            "AUDIT_IP": 0,
            "OCR_EVIDENCE": 0,
            "DRAFT_COMPOUND": 0,
        }
        for r in cat_rows:
            k = str(r["category"] or "")
            if k in cat_map:
                cat_map[k] = int(r["cnt"] or 0)

        totals_dict = dict(totals) if totals else {}
        total_records = int(totals_dict.get("total_records") or 0)
        cat_counts = {"ALL": total_records, **cat_map}

        s3_active = settings.has_dev_archive_s3
        if s3_active:
            backend_type = "s3_neon"
            backend_label = "Private S3 / Neon Object Storage Aktif"
        elif self.use_postgres:
            backend_type = "postgres_local_vault"
            backend_label = "PostgreSQL Vault + Local Vault"
        else:
            backend_type = "sqlite_local_vault"
            backend_label = "SQLite Vault + Local Vault"

        local_vault_rel = "dev_vault"
        try:
            local_vault_rel = str(settings.dev_archive_local_dir.name or "dev_vault")
        except Exception:
            pass

        return {
            "backend_type": backend_type,
            "backend_label": backend_label,
            "db_engine": "postgresql" if self.use_postgres else "sqlite",
            "is_cloud_bucket": bool(s3_active),
            "is_private_locked": True,
            "bucket_name": settings.dev_archive_bucket if s3_active else None,
            "bucket_prefix": settings.dev_archive_prefix if s3_active else None,
            "bucket_endpoint_host": settings.dev_archive_s3_host if s3_active else None,
            "bucket_region": settings.dev_archive_s3_region if s3_active else None,
            "local_vault_path": f"data/{local_vault_rel}" if settings.dev_archive_local_enabled else None,
            "is_ephemeral_warning": bool(not s3_active and not self.use_postgres),
            "total_records": total_records,
            "total_files": int(totals_dict.get("total_files") or 0),
            "total_bytes": int(totals_dict.get("total_bytes") or 0),
            "unsynced_count": int(totals_dict.get("unsynced_count") or 0),
            "last_archived_at": totals_dict.get("last_archived_at") or None,
            "allowed_dev_emails": list(settings.dev_admin_emails),
            "category_counts": cat_counts,
        }

    @staticmethod
    def _build_dev_archive_where(
        category: Optional[str] = None,
        q: Optional[str] = None,
        user_email: Optional[str] = None,
        has_file: bool = False,
    ) -> tuple[str, List[Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if category and category != "ALL":
            clauses.append("category = ?")
            params.append(category.strip())
        if user_email and user_email.strip():
            clauses.append("LOWER(user_email) = LOWER(?)")
            params.append(user_email.strip())
        if has_file:
            clauses.append("has_file = 1")
        if q and q.strip():
            pat = f"%{q.strip()}%"
            clauses.append(
                "("
                "LOWER(title) LIKE LOWER(?) OR "
                "LOWER(preview_text) LIKE LOWER(?) OR "
                "LOWER(user_name) LIKE LOWER(?) OR "
                "LOWER(user_email) LIKE LOWER(?) OR "
                "LOWER(district_pkd) LIKE LOWER(?) OR "
                "LOWER(file_name) LIKE LOWER(?) OR "
                "LOWER(akta_utama) LIKE LOWER(?) OR "
                "LOWER(redacted_input_text) LIKE LOWER(?)"
                ")"
            )
            params.extend([pat] * 8)
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return where_sql, params

    def list_dev_archive(
        self,
        *,
        category: Optional[str] = None,
        q: Optional[str] = None,
        user_email: Optional[str] = None,
        has_file: bool = False,
        limit: int = 30,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """Menyenaraikan rekod arkib ringan (tanpa blob attachment_b64) untuk Konsol Dev."""
        where_sql, params = self._build_dev_archive_where(
            category=category, q=q, user_email=user_email, has_file=has_file
        )
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))

        with self._connect() as conn:
            count_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM dev_archive_records {where_sql}",
                tuple(params),
            ).fetchone()
            rows = conn.execute(
                f"""
                SELECT
                    id, category, action_type, title, preview_text,
                    akta_utama, user_id, user_email, user_name, district_pkd,
                    model_used, is_cloud_api, est_cost_myr, latency_ms,
                    has_file, file_name, file_content_type, file_size_bytes,
                    storage_backend, pdpa_entities_masked, created_at
                FROM dev_archive_records
                {where_sql}
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params + [safe_limit, safe_offset]),
            ).fetchall()

        health = self.get_dev_vault_health()
        items = []
        for r in rows:
            d = dict(r)
            items.append(
                {
                    "id": d["id"],
                    "category": d["category"],
                    "action_type": d["action_type"],
                    "title": d["title"],
                    "preview_text": d["preview_text"],
                    "akta_utama": d.get("akta_utama") or None,
                    "user_id": d.get("user_id") or None,
                    "user_email": d.get("user_email") or "",
                    "user_name": d.get("user_name") or "",
                    "district_pkd": d.get("district_pkd") or "",
                    "model_used": d.get("model_used") or "",
                    "is_cloud_api": bool(d.get("is_cloud_api")),
                    "est_cost_myr": round(float(d.get("est_cost_myr") or 0.0), 5),
                    "latency_ms": int(d.get("latency_ms") or 0),
                    "has_file": bool(d.get("has_file")),
                    "file_name": d.get("file_name") or None,
                    "file_content_type": d.get("file_content_type") or None,
                    "file_size_bytes": int(d.get("file_size_bytes") or 0) if d.get("has_file") else None,
                    "storage_backend": d.get("storage_backend") or health["backend_type"],
                    "pdpa_entities_masked": int(d.get("pdpa_entities_masked") or 0),
                    "created_at": d.get("created_at") or "",
                }
            )

        count_dict = dict(count_row) if count_row else {}
        return {
            "developer": "g.dev/syrzy",
            "storage_health": health,
            "category_counts": health["category_counts"],
            "total_matching": int(count_dict.get("cnt") or 0),
            "limit": safe_limit,
            "offset": safe_offset,
            "items": items,
        }

    def get_dev_archive_record(
        self, record_id: str, include_b64: bool = False
    ) -> Optional[Dict[str, Any]]:
        """Mendapatkan satu rekod arkib lengkap berdasarkan ID."""
        cols = (
            "*"
            if include_b64
            else (
                "id, category, action_type, endpoint, user_id, user_email, user_name, "
                "user_grade, district_pkd, state_jkn, akta_utama, case_id, title, "
                "preview_text, raw_input_text, redacted_input_text, raw_response_text, "
                "redacted_response_text, request_json, response_json, redacted_analysis_json, "
                "user_snapshot_json, pdpa_entities_masked, model_used, is_cloud_api, "
                "est_cost_myr, latency_ms, status_summary, has_file, file_name, "
                "file_content_type, file_size_bytes, file_sha256, payload_sha256, "
                "storage_backend, bucket_name, object_key, metadata_object_key, "
                "local_path, attachment_truncated, sync_status, sync_error, created_at"
            )
        )
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {cols} FROM dev_archive_records WHERE id = ?",
                (record_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_dev_archive_for_export(
        self,
        *,
        category: Optional[str] = None,
        q: Optional[str] = None,
        user_email: Optional[str] = None,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        """Mendapatkan senarai rekod arkib (termasuk attachment_b64) bagi eksport bundle."""
        where_sql, params = self._build_dev_archive_where(
            category=category, q=q, user_email=user_email, has_file=False
        )
        safe_limit = max(1, min(int(limit), 2000))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM dev_archive_records
                {where_sql}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                tuple(params + [safe_limit]),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_unsynced_dev_archive(self, limit: int = 50) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM dev_archive_records
                WHERE sync_status != 'synced_s3'
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_dev_archive_synced(
        self,
        record_id: str,
        *,
        storage_backend: str,
        bucket_name: str,
        object_key: str,
        metadata_object_key: str,
        clear_b64: bool = True,
    ) -> None:
        with self._connect() as conn:
            if clear_b64:
                conn.execute(
                    """
                    UPDATE dev_archive_records
                    SET storage_backend = ?, bucket_name = ?, object_key = ?,
                        metadata_object_key = ?, sync_status = 'synced_s3',
                        sync_error = '', attachment_b64 = ''
                    WHERE id = ?
                    """,
                    (storage_backend, bucket_name, object_key, metadata_object_key, record_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE dev_archive_records
                    SET storage_backend = ?, bucket_name = ?, object_key = ?,
                        metadata_object_key = ?, sync_status = 'synced_s3',
                        sync_error = ''
                    WHERE id = ?
                    """,
                    (storage_backend, bucket_name, object_key, metadata_object_key, record_id),
                )
            conn.commit()

    def log_dev_vault_access(
        self,
        dev_email: str,
        action: str,
        record_id: str = "",
        detail: str = "",
    ) -> None:
        log_id = f"dva-{uuid.uuid4().hex[:10]}"
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO dev_vault_access_logs (id, dev_email, action, record_id, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (log_id, dev_email, action[:60], record_id[:60], detail[:240], now),
            )
            conn.commit()

    def list_all_users_safe(self) -> List[Dict[str, Any]]:
        """Memulangkan semua profil pengguna berdaftar (tanpa hash/salt) untuk dokumentasi Dev."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
        return [self._safe_user_dict(r) for r in rows]

    @staticmethod
    def _sanitize_advisor_answer(
        analysis: Dict[str, Any],
        *,
        akta_group: str,
        fallback_title: str,
        fallback_status: str,
        fallback_resp: str,
        fallback_model: str,
    ) -> Dict[str, Any]:
        """Menormalkan struktur jawapan Pakar UIP daripada rekod terkelas PDPA."""
        charges_raw = analysis.get("cadangan_pertuduhan")
        charges = [c for c in charges_raw if isinstance(c, dict)] if isinstance(charges_raw, list) else []
        citations_raw = analysis.get("statutory_citations")
        citations = [c for c in citations_raw if isinstance(c, dict)] if isinstance(citations_raw, list) else []

        def _str_list(key: str) -> List[str]:
            val = analysis.get(key)
            if isinstance(val, list):
                return [str(x) for x in val if str(x).strip()]
            return []

        return {
            "scenario_id": str(analysis.get("scenario_id") or "answered_archive"),
            "status_kesalahan": (
                str(analysis.get("status_kesalahan") or "").upper()
                if str(analysis.get("status_kesalahan") or "").upper() in ("TIADA_KESALAHAN", "ADA_KESALAHAN")
                else ("TIADA_KESALAHAN" if "tiada kesalahan" in str(analysis.get("keputusan_tindakan") or "").lower() else "ADA_KESALAHAN")
            ),
            "akta_disyorkan": str(analysis.get("akta_disyorkan") or akta_group),
            "tajuk_nasihat": str(analysis.get("tajuk_nasihat") or fallback_title),
            "ringkasan_keputusan": str(
                analysis.get("ringkasan_keputusan")
                or analysis.get("keputusan_tindakan")
                or fallback_status
                or ""
            ),
            "keputusan_tindakan": str(
                analysis.get("keputusan_tindakan")
                or fallback_status
                or "Rujuk langkah SOP & petikan akta."
            ),
            "sesuai_buka_ip": bool(analysis.get("sesuai_buka_ip", False)),
            "alasan_keputusan": str(analysis.get("alasan_keputusan") or fallback_resp or ""),
            "sebab_tidak_menyalahi": str(analysis.get("sebab_tidak_menyalahi") or ""),
            "langkah_susulan_ppkp": _str_list("langkah_susulan_ppkp"),
            "punca_kuasa": analysis.get("punca_kuasa") if isinstance(analysis.get("punca_kuasa"), dict) else None,
            "cadangan_pertuduhan": charges,
            "sop_lapangan": _str_list("sop_lapangan"),
            "eksibit_wajib": _str_list("eksibit_wajib"),
            "perangkap_kesilapan": _str_list("perangkap_kesilapan"),
            "templat_ringkas": str(analysis.get("templat_ringkas") or ""),
            "draf_teks_kes_cadangan": re.sub(
                r"(?im)^(Pegawai Penyiasat \(IO\)|Pejabat|DAERAH(?:\s*/\s*KAWASAN\s*/\s*BAHAGIAN)?):\s*.*$",
                r"\1: [DIISI MENGIKUT PROFIL PEGAWAI]",
                str(analysis.get("draf_teks_kes_cadangan") or ""),
            ),
            "engine_used": str(
                analysis.get("engine_used")
                or fallback_model
                or "Rujukan Pantas UIP"
            ),
            "ai_attempted": bool(analysis.get("ai_attempted", False)),
            "ai_succeeded": bool(analysis.get("ai_succeeded", False)),
            "fallback_reason": analysis.get("fallback_reason"),
            "statute_library_version": str(
                analysis.get("statute_library_version") or ""
            ).strip(),
            "cache_status": str(analysis.get("cache_status") or "ACTIVE"),
            "legal_validation": analysis.get("legal_validation"),
            "element_evaluations": analysis.get("element_evaluations") or [],
            "statutory_citations": citations,
            "repealed_warnings": (
                analysis.get("repealed_warnings")
                if isinstance(analysis.get("repealed_warnings"), list)
                else []
            ),
            "sop_routing": (
                analysis.get("sop_routing")
                if isinstance(analysis.get("sop_routing"), dict)
                else None
            ),
            "sop_references": (
                [r for r in analysis.get("sop_references") if isinstance(r, dict)]
                if isinstance(analysis.get("sop_references"), list)
                else []
            ),
            "nota_pindaan": (
                " | ".join(str(x) for x in analysis.get("nota_pindaan") if str(x).strip()) or None
                if isinstance(analysis.get("nota_pindaan"), list)
                else (str(analysis.get("nota_pindaan") or "").strip() or None)
            ),
            "jawapan_4_lapisan_sop": str(analysis.get("jawapan_4_lapisan_sop") or "").strip() or None,
        }

    def invalidate_advisor_qa_cache(
        self,
        *,
        akta_code: Optional[str] = None,
        new_version: Optional[str] = None,
    ) -> int:
        """FASA 3.5: Menandakan rekod cache Koleksi Q&A lama sebagai STALE apabila PDF akta dikemas kini."""
        with self._connect() as conn:
            if akta_code and akta_code.strip() and akta_code.strip().lower() != "semua":
                pat = f"%{akta_code.strip()}%"
                cur = conn.execute(
                    """
                    UPDATE dev_archive_records
                    SET action_type = ?
                    WHERE category = ? AND action_type = ?
                      AND (LOWER(akta_utama) LIKE LOWER(?) OR LOWER(redacted_analysis_json) LIKE LOWER(?))
                    """,
                    ("TANYA_PAKAR_UIP_STALE", "ADVISOR_QA", "TANYA_PAKAR_UIP", pat, pat),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE dev_archive_records
                    SET action_type = ?
                    WHERE category = ? AND action_type = ?
                    """,
                    ("TANYA_PAKAR_UIP_STALE", "ADVISOR_QA", "TANYA_PAKAR_UIP"),
                )
            affected = int(cur.rowcount or 0) if cur.rowcount is not None and cur.rowcount >= 0 else 0
            if new_version:
                conn.execute(
                    """
                    INSERT INTO runtime_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                    """,
                    ("statute_library_version", new_version, _utc_now_iso()),
                )
            conn.commit()
        self._invalidate_qa_cache()
        return affected

    def purge_advisor_qa_cache(self, akta_code: Optional[str] = None) -> int:
        """Memadam/mengarkibkan semua rekod cache Koleksi Soalan & Jawapan Pakar yang lama."""
        return self.invalidate_advisor_qa_cache(akta_code=akta_code)

    def _get_cached_advisor_qa_snapshot(self) -> Dict[str, Any]:
        """Membina & menyimpan snapshot in-memory Koleksi Q&A (+ pra-token) supaya semakan pantas siap < 100ms."""
        from backend.rag.legal_engine import get_legal_library

        active_lib_ver = get_legal_library().statute_library_version
        now_mono = time.monotonic()
        with self._qa_cache_lock:
            if (
                self._qa_cache_payload is not None
                and (now_mono - self._qa_cache_ts) < self._qa_cache_ttl_sec
                and self._qa_cache_payload.get("statute_library_version") == active_lib_ver
            ):
                return self._qa_cache_payload

            order_tie_col = "id" if self.use_postgres else "rowid"
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT
                        id, akta_utama, title, redacted_input_text, redacted_response_text,
                        request_json, redacted_analysis_json, model_used, is_cloud_api, status_summary, created_at
                    FROM dev_archive_records
                    WHERE category = ? AND action_type = ?
                    ORDER BY created_at DESC, {order_tie_col} DESC
                    LIMIT ?
                    """,
                    ("ADVISOR_QA", "TANYA_PAKAR_UIP", 5000),
                ).fetchall()

            deduped: Dict[tuple[str, str], Dict[str, Any]] = {}
            id_to_dedup_key: Dict[str, tuple[str, str]] = {}
            forced_norm_key_to_dedup_key: Dict[str, tuple[str, str]] = {}
            ai_norm_key_to_dedup_key: Dict[str, tuple[str, str]] = {}
            deferred_reused: List[tuple[str, str, tuple[str, str], Dict[str, Any]]] = []

            for r in rows:
                row = dict(r)
                raw_json_str = str(row.get("redacted_analysis_json") or "").strip()
                analysis: Dict[str, Any] = {}
                if raw_json_str and raw_json_str != "{}":
                    try:
                        parsed = json.loads(raw_json_str)
                        if isinstance(parsed, dict):
                            analysis = parsed
                    except Exception:
                        analysis = {}

                # Abaikan secara automatik sebarang rekod lama pra-v2 yang tiada medan statute_library_version, STALE, atau fallback/rosak
                record_lib_ver = str(analysis.get("statute_library_version") or "").strip()
                if not record_lib_ver:
                    continue
                if str(analysis.get("cache_status") or "").upper() == "STALE":
                    continue

                redacted_resp = str(row.get("redacted_response_text") or "").strip()
                if _is_corrupted_or_fallback_qa(analysis, redacted_resp):
                    continue

                req_obj: Dict[str, Any] = {}
                raw_req_str = str(row.get("request_json") or "").strip()
                if raw_req_str and raw_req_str != "{}":
                    try:
                        parsed_req = json.loads(raw_req_str)
                        if isinstance(parsed_req, dict):
                            req_obj = parsed_req
                    except Exception:
                        req_obj = {}

                is_scenario_click = bool(req_obj.get("scenario_id") and not req_obj.get("use_ai"))

                if not analysis and not redacted_resp:
                    continue

                redacted_q = re.sub(r"\s+", " ", str(row.get("redacted_input_text") or "")).strip()
                is_template_placeholder = (
                    not redacted_q
                    or redacted_q == "Rujuk templat situasi ini"
                    or redacted_q.startswith("[Templat Situasi:")
                )
                fallback_tajuk = str(analysis.get("tajuk_nasihat") or "").strip()
                if is_template_placeholder:
                    question_text = fallback_tajuk or re.sub(
                        r"\s+", " ", str(row.get("title") or "")
                    ).strip()
                else:
                    question_text = redacted_q

                if not question_text:
                    continue

                norm_key = _normalize_advisor_question_key(question_text)
                if not norm_key:
                    continue

                akta_group = classify_advisor_akta_group(row.get("akta_utama"), analysis)
                is_ai = bool(
                    analysis.get("ai_succeeded")
                    or row.get("is_cloud_api")
                    or str(analysis.get("engine_used") or "").startswith("Prewarm")
                )

                safe_fallback_title = fallback_tajuk or (
                    question_text if len(question_text) <= 120 else f"{question_text[:117]}..."
                )
                answer_obj = self._sanitize_advisor_answer(
                    analysis,
                    akta_group=akta_group,
                    fallback_title=safe_fallback_title,
                    fallback_status=str(row.get("status_summary") or ""),
                    fallback_resp=redacted_resp,
                    fallback_model=str(row.get("model_used") or ""),
                )

                charges = answer_obj.get("cadangan_pertuduhan") or []
                primary_sec = (
                    str(charges[0].get("seksyen_kesalahan") or "").strip()
                    if charges and isinstance(charges[0], dict)
                    else ""
                )
                alasan_clean = re.sub(r"\s+", " ", str(answer_obj.get("alasan_keputusan") or "")).strip()
                alasan_short = (
                    alasan_clean if len(alasan_clean) <= 190 else f"{alasan_clean[:187]}..."
                )

                entry = {
                    "id": str(row.get("id") or ""),
                    "question": question_text,
                    "akta_group": akta_group,
                    "akta_disyorkan": str(answer_obj.get("akta_disyorkan") or akta_group),
                    "tajuk_nasihat": str(answer_obj.get("tajuk_nasihat") or safe_fallback_title),
                    "keputusan_tindakan": str(answer_obj.get("keputusan_tindakan") or ""),
                    "alasan_ringkas": alasan_short,
                    "seksyen_utama": primary_sec,
                    "sesuai_buka_ip": bool(answer_obj.get("sesuai_buka_ip", False)),
                    "is_ai_answered": is_ai,
                    "is_scenario_click": is_scenario_click,
                    "engine_used": str(answer_obj.get("engine_used") or ""),
                    "statute_library_version": record_lib_ver,
                    "cache_status": str(answer_obj.get("cache_status") or "ACTIVE"),
                    "ask_count": 1,
                    "last_asked_at": str(row.get("created_at") or ""),
                    "answer": answer_obj,
                }

                dedup_key = (akta_group, norm_key)
                matched_coll_id = str(analysis.get("matched_collection_id") or "").strip()
                if analysis.get("from_qa_collection") and matched_coll_id:
                    deferred_reused.append((matched_coll_id, entry["last_asked_at"], dedup_key, entry))
                    continue

                existing_ai_key = forced_norm_key_to_dedup_key.get(norm_key) or ai_norm_key_to_dedup_key.get(norm_key)
                if existing_ai_key is not None:
                    ai_entry = deduped.get(existing_ai_key)
                    if ai_entry is not None:
                        ai_entry["ask_count"] += 1
                        if entry["last_asked_at"] > ai_entry["last_asked_at"]:
                            ai_entry["last_asked_at"] = entry["last_asked_at"]
                        id_to_dedup_key[entry["id"]] = existing_ai_key
                        continue

                existing = deduped.get(dedup_key)
                if not existing:
                    deduped[dedup_key] = entry
                    if is_ai:
                        ai_norm_key_to_dedup_key.setdefault(norm_key, dedup_key)
                        if bool(req_obj.get("force_ai")):
                            forced_norm_key_to_dedup_key.setdefault(norm_key, dedup_key)
                else:
                    existing["ask_count"] += 1
                    if entry["last_asked_at"] > existing["last_asked_at"]:
                        existing["last_asked_at"] = entry["last_asked_at"]
                    if not existing["is_ai_answered"] and entry["is_ai_answered"]:
                        ask_total = existing["ask_count"]
                        latest_ts = existing["last_asked_at"]
                        deduped[dedup_key] = {
                            **entry,
                            "ask_count": ask_total,
                            "last_asked_at": latest_ts,
                        }
                id_to_dedup_key[entry["id"]] = dedup_key

            for target_id, reused_ts, dkey, fallback_entry in deferred_reused:
                resolved_key = id_to_dedup_key.get(target_id)
                if resolved_key and resolved_key in deduped:
                    target_entry = deduped[resolved_key]
                    target_entry["ask_count"] += 1
                    if reused_ts > target_entry["last_asked_at"]:
                        target_entry["last_asked_at"] = reused_ts
                    # Jika rekod asal ialah klik templat scenario_id, kemas kini teks soalan kepada soalan bebas pengguna
                    if target_entry.get("is_scenario_click") and not fallback_entry.get("is_scenario_click"):
                        target_entry["question"] = fallback_entry["question"]
                        target_entry["is_scenario_click"] = False
                elif dkey in deduped:
                    target_entry = deduped[dkey]
                    target_entry["ask_count"] += 1
                    if reused_ts > target_entry["last_asked_at"]:
                        target_entry["last_asked_at"] = reused_ts
                else:
                    deduped[dkey] = fallback_entry
                    id_to_dedup_key[fallback_entry["id"]] = dkey

            all_items = sorted(
                deduped.values(),
                key=lambda x: x.get("last_asked_at") or "",
                reverse=True,
            )

            act_counts: Dict[str, int] = {code: 0 for code, _ in ADVISOR_ACT_META}
            total_asks_all = 0
            search_haystacks: List[str] = []
            reusable_entries: List[tuple[Dict[str, Any], str, set[str], set[str], float, set[str]]] = []
            exact_index: Dict[str, List[int]] = {}
            spec_token_index: Dict[str, List[int]] = {}

            for it in all_items:
                grp = str(it.get("akta_group") or "Akta Lain / Rujukan Silang")
                act_counts[grp] = act_counts.get(grp, 0) + 1
                total_asks_all += int(it.get("ask_count") or 1)
                search_haystacks.append(
                    " ".join(
                        [
                            it.get("question", ""),
                            it.get("tajuk_nasihat", ""),
                            it.get("keputusan_tindakan", ""),
                            it.get("seksyen_utama", ""),
                            it.get("akta_group", ""),
                            it.get("akta_disyorkan", ""),
                        ]
                    ).lower()
                )
                if not it.get("is_scenario_click") and _is_reusable_qa_answer(it):
                    cand_q = str(it.get("question") or "").strip()
                    if cand_q:
                        cand_norm, cand_all, cand_spec = _qa_extract_tokens(cand_q)
                        if cand_all:
                            cand_w = _qa_tok_weights(cand_all)
                            cand_ref_codes = {t for t in cand_spec if _qa_is_ref_code(t)}
                            r_idx = len(reusable_entries)
                            reusable_entries.append(
                                (it, cand_norm, cand_all, cand_spec, cand_w, cand_ref_codes)
                            )
                            exact_index.setdefault(cand_norm, []).append(r_idx)
                            for sp in cand_spec:
                                spec_token_index.setdefault(sp, []).append(r_idx)

            snapshot = {
                "statute_library_version": active_lib_ver,
                "all_items": all_items,
                "items_by_id": {it["id"]: it for it in all_items},
                "act_counts": act_counts,
                "total_asks_all": total_asks_all,
                "search_haystacks": search_haystacks,
                "reusable_entries": reusable_entries,
                "exact_index": exact_index,
                "spec_token_index": spec_token_index,
            }
            self._qa_cache_payload = snapshot
            self._qa_cache_ts = time.monotonic()
            return snapshot

    def get_advisor_qa_count(self) -> int:
        """Memulangkan jumlah pantas soalan terdahulu aktif untuk lencana UI & `/api/status`."""
        return len(self._get_cached_advisor_qa_snapshot()["all_items"])

    def list_advisor_answered_questions(
        self,
        *,
        akta: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 120,
    ) -> Dict[str, Any]:
        """Mengumpul semua soalan Tanya Pakar yang telah dijawab (versi PDPA) daripada cache in-memory & mengelaskannya mengikut Akta."""
        snapshot = self._get_cached_advisor_qa_snapshot()
        all_items: List[Dict[str, Any]] = snapshot["all_items"]
        search_haystacks: List[str] = snapshot["search_haystacks"]

        akta_filter = (akta or "").strip()
        akta_low = akta_filter.lower()
        q_filter = (q or "").strip().lower()

        filtered: List[Dict[str, Any]] = []
        for idx, it in enumerate(all_items):
            if akta_filter and akta_low != "semua":
                if (
                    it["akta_group"].lower() != akta_low
                    and akta_low not in it["akta_disyorkan"].lower()
                ):
                    continue
            if q_filter and q_filter not in search_haystacks[idx]:
                continue
            filtered.append(it)

        safe_limit = max(1, min(int(limit), 1000))
        limited_items = filtered[:safe_limit]

        grouped_map: Dict[str, List[Dict[str, Any]]] = {}
        for it in limited_items:
            grouped_map.setdefault(it["akta_group"], []).append(it)

        groups = []
        for code, title in ADVISOR_ACT_META:
            grp_items = grouped_map.get(code)
            if grp_items:
                groups.append(
                    {
                        "akta_code": code,
                        "akta_title": title,
                        "count": len(grp_items),
                        "items": grp_items,
                    }
                )

        return {
            "statute_library_version": snapshot["statute_library_version"],
            "total_questions": len(all_items),
            "total_asks": snapshot["total_asks_all"],
            "total_matching": len(limited_items),
            "act_counts": dict(snapshot["act_counts"]),
            "groups": groups,
            "items": limited_items,
        }

    def seed_prewarmed_qa_bank(
        self, json_path: Optional[Path] = None
    ) -> Dict[str, int]:
        """Menyemai & menyelaras rekod Bank Q&A secara idempoten (upsert perubahan, tanda rekod yatim/beracun STALE tanpa DELETE).

        Membaca `data/rujukan/prewarmed_qa_bank.json` jika wujud, menguarantin rekod yatim `qa-pw-*` dan
        rekod bukan-AI/ujian lama ke `TANYA_PAKAR_UIP_STALE`, serta mengemaskini rekod berubah supaya
        **Soalan Terdahulu** dan `find_similar_answered_question()` sentiasa bersih dan sepadan dengan repo.
        """
        is_default_bank = json_path is None
        target_path = (
            Path(json_path)
            if json_path is not None
            else (BASE_DIR / "data" / "rujukan" / "prewarmed_qa_bank.json")
        )
        if not target_path.exists():
            return {"loaded": 0, "inserted": 0, "skipped": 0}

        try:
            raw_bytes = target_path.read_bytes()
            raw = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            return {"loaded": 0, "inserted": 0, "skipped": 0}

        if isinstance(raw, dict):
            entries = raw.get("qa_collection") or []
            outer_lib_ver = str(raw.get("statute_library_version") or "").strip()
        elif isinstance(raw, list):
            entries = raw
            outer_lib_ver = ""
        else:
            return {"loaded": 0, "inserted": 0, "skipped": 0}

        if not entries:
            return {"loaded": 0, "inserted": 0, "skipped": 0}

        try:
            from backend.rag.legal_engine import get_legal_library

            active_lib_ver = str(get_legal_library().statute_library_version or "").strip()
        except Exception:
            active_lib_ver = ""
        default_lib_ver = active_lib_ver or outer_lib_ver or "AGC-VERBATIM-2026-V1"

        try:
            from backend.rag.agent_search_client import is_deprecated_ppkht_source
        except Exception:
            is_deprecated_ppkht_source = None  # type: ignore[assignment]

        bank_sig = hashlib.sha256(
            raw_bytes + active_lib_ver.encode("utf-8") + b"|v2_clean_sync"
        ).hexdigest()

        with self._connect() as conn:
            if is_default_bank:
                sig_row = conn.execute(
                    "SELECT value FROM runtime_settings WHERE key = ?",
                    ("prewarm_bank_sync_sig",),
                ).fetchone()
                qa_pw_cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM dev_archive_records WHERE category = ? AND action_type = ? AND id LIKE ?",
                    ("ADVISOR_QA", "TANYA_PAKAR_UIP", "qa-pw-%"),
                ).fetchone()
                qa_pw_cnt = int((dict(qa_pw_cnt_row) if qa_pw_cnt_row else {}).get("cnt") or 0)
                if sig_row and str(dict(sig_row).get("value") or "") == bank_sig and qa_pw_cnt > 0:
                    return {"loaded": len(entries), "inserted": 0, "skipped": len(entries)}

            existing_rows = conn.execute(
                """
                SELECT id, redacted_input_text, payload_sha256
                FROM dev_archive_records
                WHERE category = ? AND action_type = ?
                """,
                ("ADVISOR_QA", "TANYA_PAKAR_UIP"),
            ).fetchall()

            existing_ids: set[str] = set()
            existing_sha_by_id: Dict[str, str] = {}
            existing_norm_q: set[str] = set()
            for er in existing_rows:
                row_d = dict(er)
                rid = str(row_d.get("id") or "").strip()
                if rid:
                    existing_ids.add(rid)
                    existing_sha_by_id[rid] = str(row_d.get("payload_sha256") or "").strip()
                nq = _normalize_advisor_question_key(str(row_d.get("redacted_input_text") or ""))
                if nq:
                    existing_norm_q.add(nq)

            # Kuarantin selamat (bukan DELETE) ke atas rekod bukan-AI / ujian TEST* lama yang mencemari carian Q&A
            changed = False
            poison_cur = conn.execute(
                """
                UPDATE dev_archive_records
                SET action_type = ?
                WHERE category = ? AND action_type = ?
                  AND id NOT LIKE ?
                  AND (
                      LOWER(COALESCE(model_used, '')) LIKE ?
                      OR LOWER(COALESCE(model_used, '')) LIKE ?
                      OR LOWER(COALESCE(model_used, '')) LIKE ?
                      OR LOWER(COALESCE(model_used, '')) LIKE ?
                      OR LOWER(TRIM(COALESCE(redacted_input_text, ''))) LIKE ?
                      OR LOWER(TRIM(COALESCE(redacted_input_text, ''))) = ?
                      OR (
                          COALESCE(is_cloud_api, 0) = 0
                          AND LOWER(COALESCE(redacted_analysis_json, '')) NOT LIKE ?
                      )
                  )
                """,
                (
                    "TANYA_PAKAR_UIP_STALE",
                    "ADVISOR_QA",
                    "TANYA_PAKAR_UIP",
                    "qa-pw-%",
                    "%rujukan pantas uip%",
                    "%rujukan akta kkm%",
                    "%carian akta uip%",
                    "%koleksi q&a pakar%",
                    "test %",
                    "test",
                    "%\"ai_succeeded\": true%",
                ),
            )
            if poison_cur.rowcount and poison_cur.rowcount > 0:
                changed = True

            inserted = 0
            skipped = 0
            now_iso = _utc_now_iso()
            current_bank_ids: set[str] = set()

            for item in entries:
                if not isinstance(item, dict):
                    skipped += 1
                    continue
                question = re.sub(r"\s+", " ", str(item.get("question") or "")).strip()
                norm_q = _normalize_advisor_question_key(question)
                if not question or not norm_q:
                    skipped += 1
                    continue

                rec_id = str(item.get("id") or "").strip()
                if not rec_id:
                    digest = hashlib.sha1(question.encode("utf-8")).hexdigest()[:12]
                    rec_id = f"qa-pw-{digest}"

                current_bank_ids.add(rec_id)
                ans_raw = item.get("answer")
                ans_obj = dict(ans_raw) if isinstance(ans_raw, dict) else {}
                akta_utama = str(
                    item.get("akta_disyorkan")
                    or item.get("akta_group")
                    or ans_obj.get("akta_disyorkan")
                    or "Akta Lain / Rujukan Silang"
                ).strip()

                if is_deprecated_ppkht_source is not None and is_deprecated_ppkht_source(
                    source_ref=f"{rec_id} {ans_obj.get('scenario_id', '')}",
                    title_or_section=f"{akta_utama} {item.get('seksyen_utama', '')}",
                    text=f"{ans_obj.get('keputusan_tindakan', '')} {ans_obj.get('alasan_keputusan', '')}",
                    check_text_strict=True,
                ):
                    skipped += 1
                    continue

                lib_ver = (
                    active_lib_ver
                    or str(ans_obj.get("statute_library_version") or "").strip()
                    or str(item.get("statute_library_version") or "").strip()
                    or default_lib_ver
                )
                keputusan = str(
                    ans_obj.get("keputusan_tindakan")
                    or item.get("keputusan_tindakan")
                    or "Rujuk langkah SOP & petikan akta."
                ).strip()
                alasan = str(
                    ans_obj.get("alasan_keputusan")
                    or item.get("alasan_ringkas")
                    or keputusan
                ).strip()
                engine_used = str(
                    ans_obj.get("engine_used")
                    or item.get("engine_used")
                    or "Prewarm Bank Q&A UIP (Agent Search Grounded)"
                ).strip()

                ans_obj.setdefault("scenario_id", str(item.get("source_dataset") or "prewarm_qa_bank"))
                ans_obj.setdefault("akta_disyorkan", akta_utama)
                ans_obj.setdefault(
                    "tajuk_nasihat",
                    str(item.get("tajuk_nasihat") or question[:120]),
                )
                ans_obj.setdefault("ringkasan_keputusan", keputusan)
                ans_obj["keputusan_tindakan"] = keputusan
                ans_obj["alasan_keputusan"] = alasan
                ans_obj["engine_used"] = engine_used
                ans_obj["statute_library_version"] = lib_ver
                ans_obj["cache_status"] = "ACTIVE"
                ans_obj["ai_succeeded"] = True

                req_json = json.dumps(
                    {
                        "question": question,
                        "akta_hint": akta_utama,
                        "use_ai": False,
                        "seeded_prewarm": True,
                    },
                    ensure_ascii=False,
                )
                ans_json = json.dumps(ans_obj, ensure_ascii=False)
                entry_sha = hashlib.sha256(
                    f"{question}|{akta_utama}|{ans_json}".encode("utf-8")
                ).hexdigest()[:32]
                title = f"Tanya Pakar UIP: {question[:120]}"

                if rec_id in existing_ids:
                    if is_default_bank and existing_sha_by_id.get(rec_id) != entry_sha:
                        conn.execute(
                            """
                            UPDATE dev_archive_records
                            SET akta_utama = ?, title = ?, preview_text = ?,
                                raw_input_text = ?, redacted_input_text = ?,
                                raw_response_text = ?, redacted_response_text = ?,
                                request_json = ?, response_json = ?, redacted_analysis_json = ?,
                                model_used = ?, status_summary = ?, payload_sha256 = ?
                            WHERE id = ?
                            """,
                            (
                                akta_utama,
                                title[:300],
                                keputusan[:500],
                                question,
                                question,
                                alasan,
                                alasan,
                                req_json,
                                ans_json,
                                ans_json,
                                engine_used[:120],
                                keputusan[:240],
                                entry_sha,
                                rec_id,
                            ),
                        )
                        changed = True
                    skipped += 1
                    continue

                if norm_q in existing_norm_q:
                    skipped += 1
                    continue

                conn.execute(
                    """
                    INSERT INTO dev_archive_records (
                        id, category, action_type, endpoint,
                        user_id, user_email, user_name, user_grade, district_pkd, state_jkn,
                        akta_utama, case_id, title, preview_text,
                        raw_input_text, redacted_input_text, raw_response_text, redacted_response_text,
                        request_json, response_json, redacted_analysis_json, user_snapshot_json,
                        pdpa_entities_masked, model_used, is_cloud_api, est_cost_myr, latency_ms,
                        status_summary, has_file, file_name, file_content_type, file_size_bytes,
                        file_sha256, payload_sha256, storage_backend, bucket_name,
                        object_key, metadata_object_key, local_path, attachment_b64,
                        attachment_truncated, sync_status, sync_error, created_at
                    )
                    VALUES (
                        ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?
                    )
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        rec_id,
                        "ADVISOR_QA",
                        "TANYA_PAKAR_UIP",
                        "/api/advisor/consult",
                        "system-prewarm-seeder",
                        "system@iuip-pkdkn.local",
                        "Bank Q&A Agent Search (UIP)",
                        "U7",
                        "PKD Kuala Nerus",
                        "JKN Terengganu",
                        akta_utama,
                        "",
                        title[:300],
                        keputusan[:500],
                        question,
                        question,
                        alasan,
                        alasan,
                        req_json,
                        ans_json,
                        ans_json,
                        "{}",
                        0,
                        engine_used[:120],
                        0,
                        0.0,
                        0,
                        keputusan[:240],
                        0,
                        "",
                        "",
                        0,
                        "",
                        entry_sha,
                        "postgres_neon" if self.use_postgres else "sqlite_local_vault",
                        "",
                        "",
                        "",
                        "",
                        "",
                        0,
                        "seeded_local",
                        "",
                        now_iso,
                    ),
                )
                existing_ids.add(rec_id)
                existing_norm_q.add(norm_q)
                inserted += 1
                changed = True

            # Tanda rekod yatim qa-pw-* yang sudah dikeluarkan daripada prewarmed_qa_bank.json sebagai STALE (selamat, tanpa DELETE)
            if is_default_bank and current_bank_ids:
                orphan_ids = [
                    eid
                    for eid in existing_ids
                    if eid.startswith("qa-pw-") and eid not in current_bank_ids
                ]
                for oid in orphan_ids:
                    conn.execute(
                        "UPDATE dev_archive_records SET action_type = ? WHERE id = ?",
                        ("TANYA_PAKAR_UIP_STALE", oid),
                    )
                    changed = True

                conn.execute(
                    """
                    INSERT INTO runtime_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                    """,
                    ("prewarm_bank_sync_sig", bank_sig, now_iso),
                )
                changed = True

            if changed:
                conn.commit()

        if changed:
            self._invalidate_qa_cache()
        return {"loaded": len(entries), "inserted": inserted, "skipped": skipped}

    def find_similar_answered_question(
        self,
        question: str,
        *,
        akta_hint: str = "Semua",
        min_score: float = 0.85,
        exact_only: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Mencari padanan soalan tepat atau hampir sama daripada Koleksi Soalan & Jawapan Pakar (< 50ms dengan indeks terbalik in-memory)."""
        raw_q = (question or "").strip()
        if len(raw_q) < 8 or raw_q.lower().startswith("rujuk templat situasi ini"):
            return None

        q_norm, q_all, q_spec = _qa_extract_tokens(raw_q)
        if len(q_all) < 3 or len(q_spec) < 2:
            return None

        snapshot = self._get_cached_advisor_qa_snapshot()
        reusable_entries = snapshot.get("reusable_entries") or []
        if not reusable_entries:
            return None

        akta_filter = (akta_hint or "").strip()
        akta_low = akta_filter.lower()
        has_act_filter = bool(akta_filter and akta_low != "semua")

        q_w = _qa_tok_weights(q_all)
        q_ref_codes = {t for t in q_spec if _qa_is_ref_code(t)}

        exact_index: Dict[str, List[int]] = snapshot.get("exact_index") or {}
        spec_token_index: Dict[str, List[int]] = snapshot.get("spec_token_index") or {}

        best_item: Optional[Dict[str, Any]] = None
        best_sim = 0.0
        best_rank = (-1.0, "")

        # 1. Semakan tepat O(1) dahulu
        for idx in exact_index.get(q_norm) or ():
            item, cand_norm, _c_all, _c_spec, _c_w, _c_refs = reusable_entries[idx]
            if not item.get("is_ai_answered"):
                continue
            if has_act_filter and (
                item["akta_group"].lower() != akta_low
                and akta_low not in item["akta_disyorkan"].lower()
            ):
                continue
            if _has_legal_fact_conflict(q_norm, cand_norm, item):
                continue
            rank_score = 1.05
            rank_key = (rank_score, str(item.get("last_asked_at") or ""))
            if rank_key > best_rank:
                best_rank = rank_key
                best_sim = 1.0
                best_item = item

        if exact_only:
            if not best_item:
                return None
            return {
                **best_item,
                "similarity": 1.0,
                "similarity_percent": 100,
            }

        # 2. Semakan kabur berasaskan indeks terbalik (hanya calon AI yang berkongsi >= 2 token spesifik & lulus semakan simetri)
        if best_item is None:
            overlap_counts: Dict[int, int] = {}
            for sp in q_spec:
                for idx in spec_token_index.get(sp) or ():
                    overlap_counts[idx] = overlap_counts.get(idx, 0) + 1

            for idx, shared_cnt in overlap_counts.items():
                if shared_cnt < 2:
                    continue
                item, cand_norm, cand_all, cand_spec, cand_w, cand_ref_codes = reusable_entries[idx]
                if q_norm == cand_norm or not item.get("is_ai_answered"):
                    continue
                if has_act_filter and (
                    item["akta_group"].lower() != akta_low
                    and akta_low not in item["akta_disyorkan"].lower()
                ):
                    continue

                shared_spec = q_spec & cand_spec
                if len(shared_spec) < 2:
                    continue
                unmatched_q_facts = len(q_spec - cand_spec)
                unmatched_cand_facts = len(cand_spec - q_spec)
                max_unmatched = max(unmatched_q_facts, unmatched_cand_facts)
                spec_ratio = len(shared_spec) / max(1, max(len(q_spec), len(cand_spec)))
                if min_score >= 0.92 and max_unmatched >= 2:
                    continue
                if min_score < 0.85:
                    if max_unmatched >= 4 and spec_ratio < 0.65:
                        continue
                elif max_unmatched >= 3 and spec_ratio < 0.75:
                    continue
                unit_suffixes = ("_meter", "_hari", "_tahun")
                q_unit_refs = {r for r in q_ref_codes if r.endswith(unit_suffixes)}
                c_unit_refs = {r for r in cand_ref_codes if r.endswith(unit_suffixes)}
                unit_conflict = False
                for suf in unit_suffixes:
                    q_u = {r for r in q_unit_refs if r.endswith(suf)}
                    c_u = {r for r in c_unit_refs if r.endswith(suf)}
                    if q_u and c_u and q_u != c_u:
                        unit_conflict = True
                        break
                if unit_conflict:
                    continue
                q_sec_refs = {r for r in q_ref_codes if not r.startswith("akta_") and r not in q_unit_refs}
                c_sec_refs = {r for r in cand_ref_codes if not r.startswith("akta_") and r not in c_unit_refs}
                if q_sec_refs and c_sec_refs and not (q_sec_refs & c_sec_refs):
                    continue
                if any(r.startswith("moh_") for r in q_sec_refs | c_sec_refs) and q_sec_refs != c_sec_refs:
                    continue
                if q_w + cand_w <= 0:
                    continue
                shared_w = _qa_tok_weights(q_all & cand_all)
                weighted_dice = (2.0 * shared_w) / (q_w + cand_w)
                if (0.72 * weighted_dice + 0.28) < min_score:
                    continue
                if _has_legal_fact_conflict(q_norm, cand_norm, item):
                    continue

                char_sim = difflib.SequenceMatcher(None, q_norm, cand_norm).ratio()
                sim = 0.72 * weighted_dice + 0.28 * char_sim
                if sim < min_score:
                    continue

                rank_score = sim + 0.05
                rank_key = (rank_score, str(item.get("last_asked_at") or ""))
                if rank_key > best_rank:
                    best_rank = rank_key
                    best_sim = min(1.0, sim)
                    best_item = item

        if not best_item:
            return None

        return {
            **best_item,
            "similarity": round(best_sim, 4),
            "similarity_percent": min(100, int(round(best_sim * 100))),
        }

    # ---------------- Ketahanan Pengesahan Admin Pustaka Akta (Cloud Run PostgreSQL / SQLite) ----------------

    def upsert_legal_statute_override(
        self,
        statute_id: str,
        *,
        verified_by_admin: bool,
        verified_at: Optional[str] = None,
        updated_by: str = "",
    ) -> None:
        sid = statute_id.strip().upper()
        if not sid:
            return
        now = _utc_now_iso()
        eff_verified_at = (verified_at or now) if verified_by_admin else None
        status_str = "VERIFIED_AGC" if verified_by_admin else "DRAFT_PENDING_REVIEW"
        key = f"STATUTE:{sid}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO legal_admin_overrides (
                    override_key, entity_type, entity_id,
                    verified_by_admin, verified_status, verified_at,
                    updates_json, updated_by, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(override_key) DO UPDATE SET
                    verified_by_admin = excluded.verified_by_admin,
                    verified_status = excluded.verified_status,
                    verified_at = excluded.verified_at,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    "STATUTE",
                    sid,
                    1 if verified_by_admin else 0,
                    status_str,
                    eff_verified_at,
                    "{}",
                    updated_by or "",
                    now,
                ),
            )
            conn.commit()

    def upsert_legal_offence_override(
        self,
        offence_id: str,
        *,
        verified_status: Optional[str] = None,
        verified_at: Optional[str] = None,
        updates: Optional[Dict[str, Any]] = None,
        updated_by: str = "",
    ) -> None:
        oid = offence_id.strip().upper()
        if not oid:
            return
        now = _utc_now_iso()
        key = f"OFFENCE:{oid}"
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT verified_status, verified_at, updates_json, updated_by FROM legal_admin_overrides WHERE override_key = ?",
                (key,),
            ).fetchone()
            merged_updates: Dict[str, Any] = {}
            prev_status: Optional[str] = None
            prev_verified_at: Optional[str] = None
            prev_by: str = ""
            if existing is not None:
                prev_status = existing["verified_status"]
                prev_verified_at = existing["verified_at"]
                prev_by = str(existing["updated_by"] or "")
                try:
                    loaded = json.loads(existing["updates_json"] or "{}")
                    if isinstance(loaded, dict):
                        merged_updates.update(loaded)
                except Exception:
                    pass
            if isinstance(updates, dict):
                for k, v in updates.items():
                    if k == "verified_status":
                        verified_status = str(v)
                    else:
                        merged_updates[k] = v

            final_status = verified_status if verified_status is not None else prev_status
            if verified_status is not None:
                final_verified_at = (
                    (verified_at or now) if verified_status == "VERIFIED_AGC" else None
                )
            else:
                final_verified_at = prev_verified_at
            final_by = updated_by or prev_by

            conn.execute(
                """
                INSERT INTO legal_admin_overrides (
                    override_key, entity_type, entity_id,
                    verified_by_admin, verified_status, verified_at,
                    updates_json, updated_by, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(override_key) DO UPDATE SET
                    verified_by_admin = excluded.verified_by_admin,
                    verified_status = excluded.verified_status,
                    verified_at = excluded.verified_at,
                    updates_json = excluded.updates_json,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    "OFFENCE",
                    oid,
                    1 if final_status == "VERIFIED_AGC" else (0 if final_status is not None else None),
                    final_status,
                    final_verified_at,
                    json.dumps(merged_updates, ensure_ascii=False),
                    final_by,
                    now,
                ),
            )
            conn.commit()

    def list_legal_admin_overrides(self) -> Dict[str, Dict[str, Dict[str, Any]]]:
        statutes: Dict[str, Dict[str, Any]] = {}
        offences: Dict[str, Dict[str, Any]] = {}
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT entity_type, entity_id, verified_by_admin, verified_status,
                       verified_at, updates_json, updated_by, updated_at
                FROM legal_admin_overrides
                """
            ).fetchall()
        for r in rows:
            etype = str(r["entity_type"] or "").upper()
            eid = str(r["entity_id"] or "").upper()
            if not eid:
                continue
            try:
                upd = json.loads(r["updates_json"] or "{}")
                if not isinstance(upd, dict):
                    upd = {}
            except Exception:
                upd = {}
            rec = {
                "verified_by_admin": (
                    bool(r["verified_by_admin"]) if r["verified_by_admin"] is not None else None
                ),
                "verified_status": r["verified_status"],
                "verified_at": r["verified_at"],
                "updates": upd,
                "updated_by": str(r["updated_by"] or ""),
                "updated_at": str(r["updated_at"] or ""),
            }
            if etype == "STATUTE":
                statutes[eid] = rec
            elif etype == "OFFENCE":
                offences[eid] = rec
        return {"statutes": statutes, "offences": offences}

    def delete_legal_admin_override(self, entity_type: str, entity_id: str) -> None:
        key = f"{entity_type.strip().upper()}:{entity_id.strip().upper()}"
        with self._connect() as conn:
            conn.execute("DELETE FROM legal_admin_overrides WHERE override_key = ?", (key,))
            conn.commit()

    @staticmethod
    def _safe_user_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d.pop("password_hash", None)
        d.pop("password_salt", None)
        d["is_demo"] = bool(d.get("is_demo", 0))
        d["is_dev_admin"] = str(d.get("email") or "").strip().lower() in settings.dev_admin_emails
        return d

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["is_sample"] = bool(str(d.get("id") or "").startswith("kes-akta-"))
        try:
            d["checklist"] = json.loads(d.get("checklist_json") or "{}")
        except Exception:
            d["checklist"] = {}
        try:
            d["audit_report"] = json.loads(d["audit_json"]) if d.get("audit_json") else None
        except Exception:
            d["audit_report"] = None
        try:
            d["draft"] = json.loads(d["draft_json"]) if d.get("draft_json") else None
        except Exception:
            d["draft"] = None
        return d

    @staticmethod
    def _quick_extract_metadata(text: str) -> Dict[str, str]:
        import re

        def _find(pat: str) -> str:
            m = re.search(pat, text, flags=re.I | re.M)
            return m.group(1).strip() if m else ""

        return {
            "no_ip": _find(r"(?:no\.?\s*ip|no\.?\s*kertas\s+siasatan)\s*[:\-]\s*([^\n\r]+)"),
            "tarikh_kejadian": _find(r"tarikh\s+kejadian\s*[:\-]\s*([^\n\r]+)"),
            "masa_kejadian": _find(r"masa\s+kejadian\s*[:\-]\s*([^\n\r]+)"),
            "nama_premis": _find(r"nama\s+premis\s*[:\-]\s*([^\n\r]+)"),
            "no_ssm": _find(r"no\.?\s*ssm\s*[:\-]\s*([^\n\r]+)"),
            "alamat_kejadian": _find(r"(?:alamat\s+kejadian|tempat\s+kejadian|alamat\s+premis)\s*[:\-]\s*([^\n\r]+)"),
            "nama_okt": _find(r"(?:nama\s+(?:suspek|okt|pemilik|pengurus\s+tapak|tertuduh)(?:\s*\([^)]+\))?)\s*[:\-]\s*([^\n\r]+)"),
            "no_kp_okt": _find(r"no\.?\s*k/?p\s*[:\-]\s*(\d{6}-\d{2}-\d{4})"),
            "pegawai_io": _find(r"(?:pegawai\s+penyiasat(?:\s*\(io\))?)\s*[:\-]\s*([^\n\r(]+)"),
            "no_kad_kuasa": _find(r"kad\s+kuasa\s*[:\-]\s*([A-Za-z0-9\-]+)"),
        }


_db_instance: Optional[UIPDatabase] = None
_db_lock = threading.RLock()


def get_uip_db() -> UIPDatabase:
    global _db_instance
    if _db_instance is None:
        with _db_lock:
            if _db_instance is None:
                _db_instance = UIPDatabase()
    return _db_instance
