"""Servis Modul Khas PPKP Unit Tibi berasaskan Garis Panduan Pengendalian Tibi 2026 (SP KPK Bil. 28/2026).

Menyediakan:
- Rujukan rasmi berstruktur (`gp_tibi_2026_knowledge.json`) + kesalahan Akta 342 berkaitan Tibi
- Kalkulator Garis Masa & SLA rasmi (8 hari notifikasi, 21 hari kontak serumah, 27 hari lain-lain, cicir rawatan S.14)
- Penilaian Risiko Kontak Rapat (Lampiran 13 & Triad Risiko Rajah 7)
- Kalkulator Zon Beban Daerah (Matriks A Zon 1–5) & Setting Khusus (Matriks B)
- Penjana dokumen rasmi Word `.docx` sedia cetak (`perintah_s15`, `perintah_s14`, `borang_kaunseling`, `flow_paper_uipd`)
"""

from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

from backend.core.config import BASE_DIR
from backend.rag.legal_engine import get_legal_library

_KNOWLEDGE_PATH = BASE_DIR / "data" / "rujukan" / "gp_tibi_2026_knowledge.json"
_CACHE: Optional[Dict[str, Any]] = None


def _load_knowledge() -> Dict[str, Any]:
    global _CACHE
    if _CACHE is None:
        if _KNOWLEDGE_PATH.exists():
            _CACHE = json.loads(_KNOWLEDGE_PATH.read_text(encoding="utf-8"))
        else:
            _CACHE = {}
    return _CACHE


def _parse_iso_date(raw: str) -> date:
    clean = str(raw or "").strip()[:10]
    if not clean:
        return date.today()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(clean, fmt).date()
        except ValueError:
            continue
    return date.today()


def _fmt_my_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def _add_months(base: date, months: int) -> date:
    month_idx = base.month - 1 + months
    year = base.year + month_idx // 12
    month = month_idx % 12 + 1
    # Elak hari 29-31 melangkau hujung bulan
    import calendar

    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def get_tb_unit_reference() -> Dict[str, Any]:
    """Mengembalikan rujukan lengkap GP Tibi 2026 beserta kesalahan Akta 342 berkaitan Tibi."""
    data = dict(_load_knowledge())
    lib = get_legal_library()
    tb_offences: List[Dict[str, Any]] = []
    tb_ids = {
        "AKTA_342_S10_2",
        "AKTA_342_S12_1",
        "AKTA_342_S22_A",
        "AKTA_342_S22_B",
        "AKTA_342_S22_B_KONTAK_S15",
        "AKTA_342_S22_C",
        "AKTA_342_S22_D",
        "AKTA_342_PINDAAN_2025_15A",
        "AKTA_342_PINDAAN_2025_21A",
    }
    for off in lib.master_offences_matrix:
        if str(off.get("offence_id") or "") in tb_ids:
            comp = off.get("compound_info") or {}
            pen = off.get("penalty_first_offence") or {}
            tb_offences.append(
                {
                    "offence_id": off.get("offence_id"),
                    "offence_section": off.get("offence_section"),
                    "offence_title": off.get("offence_title"),
                    "is_compoundable": bool(comp.get("is_compoundable")),
                    "compound_summary": comp.get("compound_amount_or_limit") or "",
                    "penalty_summary": pen.get("verbatim_penalty") or off.get("penalty_section") or "",
                    "mandatory_exhibits": list(off.get("mandatory_exhibits") or []),
                }
            )
    data["kesalahan_akta_342"] = tb_offences
    return data


def calculate_tb_sla(mode: str, start_date_iso: str) -> Dict[str, Any]:
    """Mengira tarikh akhir tepat bagi setiap fasa kerja mengikut GP Tibi 2026."""
    data = _load_knowledge()
    timelines = data.get("sla_timelines") or {}
    clean_mode = str(mode or "kontak_serumah_21_hari").strip()
    if clean_mode not in timelines:
        raise ValueError(
            f"Mod SLA tidak sah: '{clean_mode}'. Pilih salah satu daripada: {', '.join(timelines.keys())}"
        )
    spec = timelines[clean_mode]
    start_d = _parse_iso_date(start_date_iso)
    steps_out: List[Dict[str, Any]] = []
    for st in spec.get("langkah") or []:
        hm = int(st.get("hari_mula") or 0)
        ht = int(st.get("hari_tamat") or hm)
        d_mula = start_d + timedelta(days=hm)
        d_tamat = start_d + timedelta(days=ht)
        steps_out.append(
            {
                **st,
                "tarikh_mula": d_mula.isoformat(),
                "tarikh_tamat": d_tamat.isoformat(),
                "tarikh_mula_my": _fmt_my_date(d_mula),
                "tarikh_tamat_my": _fmt_my_date(d_tamat),
            }
        )

    susulan_out: List[Dict[str, Any]] = []
    if clean_mode in ("kontak_serumah_21_hari", "kontak_lain_27_hari"):
        for item in data.get("susulan_kontak_2_tahun") or []:
            bln = int(item.get("bulan") or 0)
            sd = _add_months(start_d, bln)
            susulan_out.append(
                {
                    **item,
                    "tarikh_sasaran": sd.isoformat(),
                    "tarikh_sasaran_my": _fmt_my_date(sd),
                }
            )

    end_date = start_d + timedelta(days=int(spec.get("jumlah_hari") or 0))
    return {
        "mode": clean_mode,
        "label": spec.get("label"),
        "rujukan": spec.get("rujukan"),
        "tarikh_mula": start_d.isoformat(),
        "tarikh_mula_my": _fmt_my_date(start_d),
        "tarikh_tamat_keseluruhan": end_date.isoformat(),
        "tarikh_tamat_keseluruhan_my": _fmt_my_date(end_date),
        "jumlah_hari": int(spec.get("jumlah_hari") or 0),
        "definisi": spec.get("definisi") or "",
        "nota_makmal": spec.get("nota_makmal") or "",
        "prinsip_lokaliti": list(spec.get("prinsip_lokaliti") or []),
        "langkah": steps_out,
        "jadual_susulan_2_tahun": susulan_out,
    }


def assess_contact_risk(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Menilai risiko kontak rapat mengikut Borang Penilaian Risiko Kontak (Lampiran 13 & Rajah 7)."""
    kategori = str(payload.get("kategori_kontak") or "SERUMAH").strip().upper()
    bergejala = bool(payload.get("bergejala", False))
    hos_selected = [str(x) for x in (payload.get("faktor_hos") or []) if x]
    indeks_selected = [str(x) for x in (payload.get("faktor_indeks") or []) if x]
    env_selected = [str(x) for x in (payload.get("faktor_persekitaran") or []) if x]

    data = _load_knowledge()
    cat_map = {c["kod"]: c for c in ((data.get("definisi_kontak_rapat") or {}).get("kategori") or [])}
    cat_info = cat_map.get(kategori) or cat_map.get("LAIN_LAIN") or {
        "kod": kategori,
        "nama": kategori,
        "serahan_tbis10c1": "5 hari",
        "hadir_pr": "5 hari",
    }

    triad = data.get("triad_penilaian_risiko") or {}
    label_lookup: Dict[str, str] = {}
    for grp in ("hos_hrg", "kes_indeks", "persekitaran"):
        for item in triad.get(grp) or []:
            label_lookup[item["kod"]] = item["label"]

    is_serumah = kategori == "SERUMAH"
    has_high_hos = any(
        k in hos_selected for k in ("umur_bawah_5", "status_imun", "komorbiditi", "warga_emas_60", "malnutrisi_substan")
    )
    has_high_indeks = any(
        k in indeks_selected for k in ("smear_positif", "cxr_kaviti", "tidak_dirawat_bid")
    )
    score = (2 if is_serumah else 0) + (2 if bergejala else 0) + len(hos_selected) * 2 + len(indeks_selected) * 2 + len(env_selected)

    if bergejala or is_serumah or has_high_hos or (has_high_indeks and env_selected) or score >= 4:
        priority = "KEUTAMAAN TINGGI"
        priority_note = "Saringan klinikal segera di Pusat Rawatan & pantau ketat kehadiran TBIS 10C-1."
    elif score >= 2:
        priority = "SEDERHANA"
        priority_note = "Jadualkan saringan dalam tempoh 5 hari & lengkapkan penilaian risiko Lampiran 13."
    else:
        priority = "RUTIN"
        priority_note = "Pengendalian kontak rutin mengikut jadual saringan 4 kali dalam 2 tahun."

    if bergejala:
        laluan = (
            "Kontak BERGEJALA: Utamakan ujian molekular pantas (Rapid Molecular Test), diikuti mikroskopi sapuan kahak AFB "
            "mengikut ketersediaan & X-ray dada sebagai sokongan. Jika penyakit Tibi disingkirkan, teruskan ujian jangkitan Tibi (IGRA / TST)."
        )
    else:
        laluan = (
            "Kontak TANPA GEJALA: Jalani X-ray dada dahulu. Jika abnormal → penilaian diagnostik lanjut (molekular pantas mengikut indikasi). "
            "Jika X-ray dada normal → teruskan ujian jangkitan Tibi (TST atau IGRA)."
        )

    return {
        "kategori_kontak": cat_info["kod"],
        "nama_kategori": cat_info.get("nama", kategori),
        "tahap_keutamaan": priority,
        "skor_risiko": score,
        "ulasan_keutamaan": priority_note,
        "tempoh_serahan_tbis10c1": cat_info.get("serahan_tbis10c1", "5 hari"),
        "tempoh_hadir_pr": cat_info.get("hadir_pr", "5 hari"),
        "laluan_saringan": laluan,
        "nota_keputusan": "Jika TST negatif: teruskan temujanji berkala 2 tahun (4 kali). Jika IGRA negatif: boleh didiscaj.",
        "faktor_dikesan": [label_lookup.get(k, k) for k in (*hos_selected, *indeks_selected, *env_selected)],
        "bergejala": bergejala,
    }


def calculate_burden_zone(
    cases_3y: List[int],
    population: int,
    setting_cases_12m: int = 0,
    epi_linked: bool = False,
) -> Dict[str, Any]:
    """Mengira kadar insiden purata 3 tahun per 100,000 (Matriks A) & kategori Setting Khusus (Matriks B)."""
    if population <= 0:
        raise ValueError("Jumlah populasi setempat mesti lebih daripada 0.")
    clean_cases = [max(0, int(c)) for c in (cases_3y or [])[:3]]
    if not clean_cases:
        raise ValueError("Masukkan sekurang-kurangnya satu tahun bilangan kes Tibi.")
    rates = [round((c / population) * 100_000.0, 2) for c in clean_cases]
    avg_rate = round(sum(rates) / len(rates), 2)

    data = _load_knowledge()
    zones = ((data.get("matriks_zon_beban") or {}).get("matriks_a") or [])
    matched_zone = zones[-1] if zones else {}
    for z in zones:
        z_min = float(z.get("min") or 0.0)
        z_max = z.get("max")
        if avg_rate >= z_min and (z_max is None or avg_rate < float(z_max)):
            matched_zone = z
            break

    setting_n = max(0, int(setting_cases_12m or 0))
    if setting_n >= 2 and epi_linked:
        setting_cat = {
            "kategori": "Kawalan Intensif Setting Khusus",
            "kekerapan": "Harian ke mingguan (penyeliaan setiap 3 bulan oleh PKD)",
            "kriteria": "≥2 kes dalam 12 bulan berkait secara epidemiologi (blok/dorm/unit/sel sama) — bukti transmisi berterusan.",
        }
    elif setting_n >= 2:
        setting_cat = {
            "kategori": "Kawalan Diperkukuh Setting Khusus",
            "kekerapan": "Bulanan (penyeliaan setiap 6 bulan oleh PKD)",
            "kriteria": "≥2 kes dalam 12 bulan atau peningkatan berbanding baseline, kaitan epidemiologi belum jelas.",
        }
    else:
        setting_cat = {
            "kategori": "Kawalan Rutin Setting Khusus",
            "kekerapan": "Setiap 3 bulan (penyeliaan tahunan oleh PKD)",
            "kriteria": "Tiada kluster atau <2 kes dalam 12 bulan tanpa bukti transmisi berterusan.",
        }

    return {
        "kadar_tahunan_per_100k": rates,
        "kadar_purata_3_tahun": avg_rate,
        "populasi": population,
        "zon": matched_zone.get("zon", "Zon 5"),
        "label_kadar": matched_zone.get("label_kadar", ""),
        "tahap_beban": matched_zone.get("tahap_beban", ""),
        "kategori_operasi": matched_zone.get("kategori_operasi", ""),
        "tindakan_wajib": list(matched_zone.get("tindakan") or []),
        "matriks_b_setting": setting_cat,
    }


def _style_header(doc: Document, title: str, subtitle: str, ref_tag: str = "") -> None:
    for s in doc.sections:
        s.top_margin = Cm(2.0)
        s.bottom_margin = Cm(1.8)
        s.left_margin = Cm(2.2)
        s.right_margin = Cm(2.2)

    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10.5)

    p_top = doc.add_paragraph()
    p_top.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_kkm = p_top.add_run("KEMENTERIAN KESIHATAN MALAYSIA\n")
    r_kkm.bold = True
    r_kkm.font.size = Pt(12)
    r_kkm.font.color.rgb = RGBColor(0x0F, 0x27, 0x44)
    if ref_tag:
        r_ref = p_top.add_run(f"{ref_tag}\n")
        r_ref.italic = True
        r_ref.font.size = Pt(9.5)
        r_ref.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rt = p_title.add_run(title)
    rt.bold = True
    rt.font.size = Pt(11.5)
    rt.font.color.rgb = RGBColor(0x0F, 0x27, 0x44)

    if subtitle:
        p_sub = doc.add_paragraph()
        p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
        rs = p_sub.add_run(subtitle)
        rs.bold = True
        rs.font.size = Pt(10)


def _add_kv_line(doc: Document, label: str, value: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(3)
    rl = p.add_run(f"{label:<28}: ")
    rl.bold = True
    p.add_run(value or "................................................................")


def _add_ack_signature_table(doc: Document, officer_name: str, officer_title: str, officer_ic: str, receiver_title: str) -> None:
    tbl = doc.add_table(rows=1, cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.style = "Table Grid"
    c_left, c_right = tbl.rows[0].cells

    pl = c_left.paragraphs[0]
    rl_h = pl.add_run("Tandatangan Pegawai Diberi Kuasa\n\n\n")
    rl_h.bold = True
    pl.add_run(
        f"....................................................\n"
        f"Nama       : {officer_name or '........................................'}\n"
        f"No. K/P    : {officer_ic or '........................................'}\n"
        f"Jawatan    : {officer_title or 'PPKP Unit Tibi'}\n"
        f"Cop Rasmi  :"
    )

    pr = c_right.paragraphs[0]
    rr_h = pr.add_run(f"{receiver_title}\n\n\n")
    rr_h.bold = True
    pr.add_run(
        "Tandatangan : ........................................\n"
        "Nama        : ........................................\n"
        "No. K/P / Pasport : ..............................\n"
        "Tarikh      : ........................................"
    )


def generate_tb_official_docx(doc_type: str, data: Dict[str, Any]) -> Tuple[bytes, str]:
    """Menjana dokumen rasmi Word (.docx) Unit Tibi mengikut templat GP Tibi 2026."""
    clean_type = str(doc_type or "").strip().lower()
    kb = _load_knowledge()
    doc = Document()

    no_siri = str(data.get("no_siri") or "").strip()
    ruj_kami = str(data.get("ruj_kami") or "").strip()
    tarikh_d = _parse_iso_date(str(data.get("tarikh_keluar") or ""))
    tarikh_hadir_raw = str(data.get("tarikh_hadir") or "").strip()
    tarikh_hadir_d = _parse_iso_date(tarikh_hadir_raw) if tarikh_hadir_raw else (tarikh_d + timedelta(days=3))

    nama = str(data.get("nama_penama") or "").strip()
    no_kp = str(data.get("no_kp") or "").strip()
    alamat = str(data.get("alamat") or "").strip()
    fasiliti = str(data.get("fasiliti_kesihatan") or "").strip()
    pejabat_pkd = str(data.get("pejabat_pkd") or "Pejabat Kesihatan Daerah").strip()
    pegawai_nama = str(data.get("pegawai_nama") or "").strip()
    pegawai_jawatan = str(data.get("pegawai_jawatan") or "Penolong Pegawai Kesihatan Persekitaran").strip()
    pegawai_kp = str(data.get("pegawai_kp") or "").strip()
    catatan = str(data.get("catatan") or "").strip()

    if clean_type == "perintah_s15":
        _style_header(
            doc,
            "PERINTAH PEMERHATIAN BAGI PENYAKIT TIBI DI BAWAH SEKSYEN 15",
            "AKTA PENCEGAHAN DAN PENGAWALAN PENYAKIT BERJANGKIT 1988 [AKTA 342]",
            "Lampiran 14 — Garis Panduan Pengendalian Tibi 2026 (SP KPK Bil. 28/2026)",
        )
        _add_kv_line(doc, "No. Siri", no_siri or "........../2026")
        _add_kv_line(doc, "Ruj. Kami (No. Daftar Tibi)", ruj_kami)
        _add_kv_line(doc, "Tarikh", _fmt_my_date(tarikh_d))
        _add_kv_line(doc, "Pejabat Kesihatan", pejabat_pkd)
        doc.add_paragraph("")
        p_kepada = doc.add_paragraph()
        p_kepada.add_run("Kepada:\n").bold = True
        p_kepada.add_run(
            f"Nama              : {nama or '................................................................'}\n"
            f"No. K/P / Pasport : {no_kp or '................................................................'}\n"
            f"Alamat            : {alamat or '................................................................'}"
        )
        doc.add_paragraph("Tuan/Puan,")
        p1 = doc.add_paragraph()
        p1.add_run(
            f"1. Sebagaimana penama di atas / individu yang di bawah jagaan Tuan/Puan, "
            f"{nama or '................................'} (No. K/P / Pasport: {no_kp or '....................'}), "
            f"mempunyai kaitan rapat dengan pesakit TIBI dan telah dikategorikan sebagai Kontak di bawah "
            f"Seksyen 2, Akta Pencegahan dan Pengawalan Penyakit Berjangkit 1988 [Akta 342]."
        )
        p2 = doc.add_paragraph()
        p2.add_run("2. Oleh yang demikian, ")
        p2.add_run(nama or "................................").bold = True
        p2.add_run(" DIPERINTAHKAN HADIR KE ").bold = True
        p2.add_run(fasiliti or "[Nama Klinik Kesihatan / Hospital]").bold = True
        p2.add_run(" sebelum atau pada ").bold = True
        p2.add_run(f"{_fmt_my_date(tarikh_hadir_d)}*").bold = True
        p2.add_run(" bagi menjalani pemeriksaan saringan dan pengesahan penyakit Tibi.")
        p3 = doc.add_paragraph()
        p3.add_run(
            "3. Sekiranya gagal mematuhi Perintah ini, Tuan/Puan adalah melakukan kesalahan di bawah "
            "Perenggan 22(b) Akta 342 dan boleh dikenakan hukuman di bawah Seksyen 24 Akta yang sama "
            "(Pindaan Akta A1742: individu denda tidak melebihi RM10,000.00 atau penjara tidak melebihi "
            "2 tahun atau kedua-duanya). Sekian, terima kasih."
        )
        p_note = doc.add_paragraph()
        rn = p_note.add_run(
            "*Nota: Dalam tempoh 3 hari selepas tarikh kontak dijumpai. Salinan Perintah ini hendaklah dihantar kepada fasiliti kesihatan berkaitan."
        )
        rn.italic = True
        rn.font.size = Pt(9)
        doc.add_paragraph("")
        _add_ack_signature_table(doc, pegawai_nama, pegawai_jawatan, pegawai_kp, "AKUAN PENERIMAAN (Penama/Penjaga)")
        filename = f"Perintah_S15_Tibi_{no_siri.replace('/', '_') or '2026'}.docx"

    elif clean_type == "perintah_s14":
        _style_header(
            doc,
            "PERINTAH HADIR KE STESEN KUARANTIN DI BAWAH SEKSYEN 14",
            "AKTA PENCEGAHAN DAN PENGAWALAN PENYAKIT BERJANGKIT 1988 [AKTA 342]",
            "Bahagian 7.7 & Lampiran 10 — Garis Panduan Pengendalian Tibi 2026 (SP KPK Bil. 28/2026)",
        )
        _add_kv_line(doc, "No. Siri", no_siri or "........../2026")
        _add_kv_line(doc, "Ruj. Kami (No. Daftar Tibi)", ruj_kami)
        _add_kv_line(doc, "Tarikh", _fmt_my_date(tarikh_d))
        _add_kv_line(doc, "Pejabat Kesihatan", pejabat_pkd)
        doc.add_paragraph("")
        p_kepada = doc.add_paragraph()
        p_kepada.add_run("Kepada:\n").bold = True
        p_kepada.add_run(
            f"Nama              : {nama or '................................................................'}\n"
            f"No. K/P / Pasport : {no_kp or '................................................................'}\n"
            f"Alamat            : {alamat or '................................................................'}"
        )
        doc.add_paragraph("Tuan/Puan,")
        doc.add_paragraph(
            "1. Merujuk kepada Notis Pesakit Tibi Cicir Rawatan (TBIS 10D Kedua) dan Notis Peringatan Hadir "
            "Ke Pusat Rawatan yang telah dikeluarkan sebelum ini, Tuan/Puan didapati masih gagal hadir untuk "
            "meneruskan rawatan penyakit Tuberkulosis (Tibi) mengikut jadual yang ditetapkan."
        )
        p2 = doc.add_paragraph()
        p2.add_run("2. Di bawah kuasa ")
        p2.add_run("Seksyen 14 Akta Pencegahan dan Pengawalan Penyakit Berjangkit 1988 [Akta 342]").bold = True
        p2.add_run(", Tuan/Puan adalah DIPERINTAHKAN HADIR ke Stesen Kuarantin di ")
        p2.add_run(fasiliti or "[Nama Hospital / Institut Perubatan Respiratori]").bold = True
        p2.add_run(" dalam tempoh tiga (3) hari iaitu sebelum atau pada ")
        p2.add_run(_fmt_my_date(tarikh_hadir_d)).bold = True
        p2.add_run(" bagi tujuan pengasingan dan meneruskan rawatan penyakit Tibi sehingga dibenarkan keluar oleh Pakar/Pegawai Perubatan.")
        doc.add_paragraph(
            "3. Sekiranya Tuan/Puan enggan mematuhi Perintah ini, Tuan/Puan melakukan kesalahan di bawah "
            "Perenggan 22(b) Akta 342 dan boleh dihukum di bawah Seksyen 24(a) Akta yang sama (Pindaan Akta A1742: "
            "denda tidak melebihi RM10,000.00 atau penjara tidak melebihi 2 tahun atau kedua-duanya). "
            "Bantuan pihak polis boleh dipohon di bawah Seksyen 5 Akta 342 sekiranya enggan menerima atau mematuhi Perintah ini."
        )
        if catatan:
            doc.add_paragraph(f"Catatan Tambahan: {catatan}")
        p_note = doc.add_paragraph()
        rn = p_note.add_run(
            "Nota Stesen Kuarantin: Sebelum pesakit dibenarkan discaj, Pakar/Pegawai Perubatan wajib berbincang dengan PKD "
            "dan menghantar borang TBIS 10F kepada PR1/PR2 asal. Jika pesakit gagal hadir dalam 3 hari, maklumkan PPKP Unit Tibi."
        )
        rn.italic = True
        rn.font.size = Pt(9)
        doc.add_paragraph("")
        _add_ack_signature_table(doc, pegawai_nama, pegawai_jawatan, pegawai_kp, "AKUAN PENERIMAAN (Pesakit/Penjaga)")
        filename = f"Perintah_Kuarantin_S14_Tibi_{no_siri.replace('/', '_') or '2026'}.docx"

    elif clean_type == "borang_kaunseling":
        _style_header(
            doc,
            "KAUNSELING PENYAKIT TIBI",
            "PENGENDALIAN KES & KONTAK PENYAKIT TIBI",
            "Lampiran 15 — Garis Panduan Pengendalian Tibi 2026 (SP KPK Bil. 28/2026)",
        )
        _add_kv_line(doc, "No. Siri", no_siri or "........../2026")
        _add_kv_line(doc, "Nama", nama)
        _add_kv_line(doc, "No. Kad Pengenalan / Pasport", no_kp)
        _add_kv_line(doc, "Tarikh", _fmt_my_date(tarikh_d))
        doc.add_paragraph("")
        doc.add_paragraph("Saya sebagaimana penama di atas telah diberi penerangan dan memahami bahawa penyakit Tibi adalah:")
        for idx, clause in enumerate(kb.get("borang_kaunseling_12_klausa") or [], 1):
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.left_indent = Cm(0.5)
            p.add_run(f"{idx}. ").bold = True
            p.add_run(str(clause))
        doc.add_paragraph("")
        doc.add_paragraph("Saya telah memahami dan bersetuju berhubung penerangan yang telah disampaikan kepada saya.")
        _add_ack_signature_table(doc, pegawai_nama, pegawai_jawatan, pegawai_kp, "Tandatangan Penama / Penjaga")
        filename = f"Borang_Kaunseling_Tibi_{no_siri.replace('/', '_') or '2026'}.docx"

    elif clean_type == "flow_paper_uipd":
        jenis_semak = str(data.get("jenis_senarai_semak") or "s15_kontak").strip()
        if jenis_semak not in ("s15_kontak", "s22_halang"):
            jenis_semak = "s15_kontak"
        chk_cfg = ((kb.get("senarai_semak_lampiran_17") or {}).get(jenis_semak) or {})
        checked_indices = set(int(i) for i in (data.get("checked_items") or []) if str(i).isdigit())

        _style_header(
            doc,
            chk_cfg.get("tajuk", "SENARAI SEMAK DOKUMEN ADUAN UNIT TIBI KE UIPD"),
            "AKTA PENCEGAHAN DAN PENGAWALAN PENYAKIT BERJANGKIT 1988 [AKTA 342]",
            f"{chk_cfg.get('kod', 'Lampiran 17')} — Garis Panduan Pengendalian Tibi 2026 (SP KPK Bil. 28/2026)",
        )
        _add_kv_line(doc, "No. Siri", no_siri or "........../2026")
        _add_kv_line(doc, "Ruj. Fail / No. Daftar Tibi", ruj_kami)
        _add_kv_line(doc, "Pejabat Kesihatan Daerah", pejabat_pkd)
        _add_kv_line(doc, "Nama OKT / Kontak", nama)
        _add_kv_line(doc, "No. K/P / Pasport", no_kp)
        _add_kv_line(doc, "Tarikh Serahan Flow Paper", _fmt_my_date(tarikh_d))
        doc.add_paragraph("")

        tbl = doc.add_table(rows=1, cols=4)
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        tbl.style = "Table Grid"
        hdr = tbl.rows[0].cells
        for col_i, txt in enumerate(("BIL", "PERKARA / DOKUMEN WAJIB", "ADA", "TIADA")):
            hdr[col_i].paragraphs[0].add_run(txt).bold = True
        for idx, item_txt in enumerate(chk_cfg.get("items") or []):
            row = tbl.add_row().cells
            row[0].paragraphs[0].add_run(str(idx + 1))
            row[1].paragraphs[0].add_run(str(item_txt))
            is_ada = idx in checked_indices
            row[2].paragraphs[0].add_run("✓" if is_ada else "")
            row[3].paragraphs[0].add_run("" if is_ada else "✓")

        if catatan:
            doc.add_paragraph("")
            pc = doc.add_paragraph()
            pc.add_run("Ringkasan Kronologi / Catatan Aduan:\n").bold = True
            pc.add_run(catatan)
        doc.add_paragraph("")
        _add_ack_signature_table(doc, pegawai_nama, pegawai_jawatan, pegawai_kp, "Disemak Oleh Penyelia PPKP Unit Tibi")
        filename = f"FlowPaper_UIPD_Tibi_{jenis_semak}_{no_siri.replace('/', '_') or '2026'}.docx"

    else:
        raise ValueError(
            "Jenis dokumen tidak sah. Pilih: perintah_s15, perintah_s14, borang_kaunseling, atau flow_paper_uipd."
        )

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), filename
