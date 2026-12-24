"""Ujian pengesahan komprehensif bertaraf produksi untuk UIP-Command."""

from __future__ import annotations

import io
import json

import pymupdf as fitz
from docx import Document
from fastapi.testclient import TestClient

from backend.core.redactor import PrivacyRedactor
from backend.main import app
from backend.rag.statutory_store import get_statutory_store
from backend.services.doc_generator import generate_docx_by_type
from backend.services.sample_cases import SAMPLE_CASES
from training.prepare_dataset import build_training_records

client = TestClient(app)
_CACHED_TEST_HEADERS: dict[str, str] | None = None
_CACHED_DEV_HEADERS: dict[str, str] | None = None


def _get_auth_headers() -> dict[str, str]:
    global _CACHED_TEST_HEADERS
    if _CACHED_TEST_HEADERS is not None:
        return _CACHED_TEST_HEADERS
    import uuid

    email = f"ppkp.pytest.{uuid.uuid4().hex[:6]}@moh.gov.my"
    res = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "PytestKKM#2026",
            "full_name": "PPKP Ujian Pytest",
        },
    )
    assert res.status_code == 200
    assert res.json()["user"]["is_dev_admin"] is False
    _CACHED_TEST_HEADERS = {"Authorization": f"Bearer {res.json()['token']}"}
    return _CACHED_TEST_HEADERS


def _get_dev_admin_headers() -> dict[str, str]:
    global _CACHED_DEV_HEADERS
    if _CACHED_DEV_HEADERS is not None:
        return _CACHED_DEV_HEADERS

    res = client.post(
        "/api/auth/register",
        json={
            "email": "zero4eleven@gmail.com",
            "password": "DevAdminKKM#2026",
            "full_name": "Ihsan Syairazy",
        },
    )
    if res.status_code == 400:
        res = client.post(
            "/api/auth/login",
            json={
                "email": "zero4eleven@gmail.com",
                "password": "DevAdminKKM#2026",
            },
        )
    assert res.status_code == 200
    assert res.json()["user"]["is_dev_admin"] is True
    _CACHED_DEV_HEADERS = {"Authorization": f"Bearer {res.json()['token']}"}
    return _CACHED_DEV_HEADERS


def test_privacy_redaction_whitelists_io_and_masks_cleanly() -> None:
    redactor = PrivacyRedactor()
    raw = (
        "Nama Premis: Kedai Serbaneka Harmoni Jaya Sdn. Bhd.\n"
        "No. SSM: 202101034892 (1435192-K)\n"
        "Alamat Kejadian: No. 18, Jalan PJS 8/9, Petaling Jaya\n"
        "Nama Suspek (OKT): Mohd Hafizuddin bin Kamaruddin\n"
        "No. K/P: 890415-10-5321\n"
        "No. Tel: 012-7748392\n"
        "Pegawai Penyiasat (IO): PPKP Ahmad Faizal bin Ramli (No. Kad Kuasa: KKM-PKD-0842)\n"
        "Saksi: Nurul Ain binti Zulkifli (No. K/P: 950821-08-6124, Juruwang Kedai)\n"
        "Nama Pengurus Tapak: Tan Wei Ming\n"
        "No. Pasport: A1234567"
    )
    res = redactor.redact(raw, use_ollama=False)
    assert "Mohd Hafizuddin bin Kamaruddin" not in res.redacted_text
    assert "Nurul Ain binti Zulkifli" not in res.redacted_text
    assert "Tan Wei Ming" not in res.redacted_text
    assert "890415-10-5321" not in res.redacted_text
    assert "A1234567" not in res.redacted_text
    assert "Kedai Serbaneka Harmoni Jaya Sdn. Bhd." not in res.redacted_text
    # Pegawai Penyiasat mesti dikekalkan (tidak disamarkan sebagai suspek) & No. 18 alamat tidak jadi PREMIS
    assert "Ahmad Faizal bin Ramli" in res.redacted_text
    assert "No. 18, Jalan PJS 8/9" in res.redacted_text

    restored = redactor.rehydrate(res.redacted_text, res.token_map)
    assert restored == raw


def test_statutory_rag_store_exact_malaysian_sections() -> None:
    store = get_statutory_store()
    assert store.chunk_count >= 20
    acts = {a["akta_code"] for a in store.list_available_acts()}
    assert {"Akta 852", "Akta 281", "Akta 154", "Akta 342", "Akta 593", "Akta 56"}.issubset(acts)

    hits_sitaan = store.search_statutes("senarai benda disita sitaan Akta 852", akta_filter="Akta 852", top_k=3)
    assert any("36" in h.section or "35" in h.section for h in hits_sitaan)

    hits_kompaun = store.search_statutes("kuasa mengkompaun kesalahan P.U. 259", akta_filter="Akta 852", top_k=3)
    assert any("48" in h.section for h in hits_kompaun)

    hits_tifoid = store.search_statutes("vaksinasi suntikan anti tifoid pengendali", akta_filter="Akta 281", top_k=3)
    assert any("31" in h.section for h in hits_tifoid)

    # Uji domain routing RAG bagi soalan luar templat Unit CDC / penyakit berjangkit (tanpa penapis akta)
    hits_cdc = store.search_statutes("kes positif penyakit berjangkit datang pejabat aduan unit cdc boleh kompaun", top_k=3)
    assert hits_cdc
    assert hits_cdc[0].akta_code == "Akta 342"
    assert "(Akta 852)" not in hits_cdc[0].section


def test_audit_ip_detects_wrong_sections_and_date_conflicts() -> None:
    headers = _get_auth_headers()
    # Kes 1 (Akta 852 tanpa Sijil 90A): C12 GAGAL, C11 LULUS (tidak perlukan makmal)
    kes1 = SAMPLE_CASES[0]
    resp1 = client.post(
        "/api/audit-ip",
        headers=headers,
        data={"text": kes1["text"], "akta_utama": kes1["akta_utama"], "use_ollama": "false"},
    )
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert len(body1["criteria_results"]) == 20
    by_code1 = {c["code"]: c for c in body1["criteria_results"]}
    assert by_code1["C12"]["status"] == "GAGAL"
    assert by_code1["C11"]["status"] == "LULUS"
    assert len(body1["ip_folder_checklist"]) == 7

    # Kes 2 (Akta Makanan 1983 lengkap): mesti SEDIA DIHANTAR KE TPR
    kes2 = SAMPLE_CASES[1]
    resp2 = client.post(
        "/api/audit-ip",
        headers=headers,
        data={"text": kes2["text"], "akta_utama": kes2["akta_utama"], "use_ollama": "false"},
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["counts"]["GAGAL"] == 0
    assert body2["readiness_status"] == "SEDIA DIHANTAR KE TPR"

    # Kes 3 (Akta 154): tarikh bercanggah & kuiri kritikal
    kes3 = SAMPLE_CASES[2]
    resp3 = client.post(
        "/api/audit-ip",
        headers=headers,
        data={"text": kes3["text"], "akta_utama": kes3["akta_utama"], "use_ollama": "false"},
    )
    assert resp3.status_code == 200
    body3 = resp3.json()
    by_code3 = {c["code"]: c for c in body3["criteria_results"]}
    assert by_code3["C01"]["status"] == "GAGAL"
    assert body3["counts"]["GAGAL"] >= 3

    # Kes salah petikan seksyen (Seksyen 38 sitaan, Seksyen 44 kompaun, Peraturan 30 tifoid)
    bad_statutes_text = (
        "Tarikh Kejadian: 10 Mei 2026\n"
        "Borang Sitaan Seksyen 38 Akta 852 telah diserahkan.\n"
        "Tawaran kompaun Seksyen 44 Akta 852 dikeluarkan.\n"
        "Kesalahan tiada suntikan anti-tifoid di bawah Peraturan 30 PPKM 2009."
    )
    resp_bad = client.post(
        "/api/audit-ip",
        headers=headers,
        data={"text": bad_statutes_text, "akta_utama": "Akta 852", "use_ollama": "false"},
    )
    assert resp_bad.status_code == 200
    by_bad = {c["code"]: c for c in resp_bad.json()["criteria_results"]}
    assert by_bad["C09"]["status"] == "GAGAL"
    assert by_bad["C16"]["status"] == "GAGAL"
    assert by_bad["C14"]["status"] == "GAGAL"

    # Kes 4 (Akta 342 Tibi lengkap - rujukan PKD/JKNS): mesti lulus tanpa kuiri gagal
    kes4 = SAMPLE_CASES[3]
    resp4 = client.post(
        "/api/audit-ip",
        headers=headers,
        data={"text": kes4["text"], "akta_utama": kes4["akta_utama"], "use_ollama": "false"},
    )
    assert resp4.status_code == 200
    body4 = resp4.json()
    assert body4["counts"]["GAGAL"] == 0

    # Semakan kesilapan sebenar: PPKP tersilap tulis "Seksyen 22(b) Akta 514" untuk kes Tibi
    bad_tb_514_text = (
        "KERTAS MINIT: Minit 2\n"
        "Kes pesakit tibi PTB smear positif cicir rawatan (TBIS 10D).\n"
        "Berdasarkan seksyen 22(b) Akta 514 mohon tindakan mahkamah."
    )
    resp_tb_bad = client.post(
        "/api/audit-ip",
        headers=headers,
        data={"text": bad_tb_514_text, "akta_utama": "Akta 342", "use_ollama": "false"},
    )
    assert resp_tb_bad.status_code == 200
    by_tb_bad = {c["code"]: c for c in resp_tb_bad.json()["criteria_results"]}
    assert by_tb_bad["C14"]["status"] == "GAGAL"
    assert "Akta 342" in by_tb_bad["C14"]["recommendation"]


def test_generate_drafts_uses_real_case_facts_and_official_docx_format() -> None:
    custom_case = (
        "NO. IP: PKD-SBN/UIP/281/2026/099\n"
        "DAERAH: Seremban, Negeri Sembilan\n"
        "Tarikh Kejadian: 19 Disember 2026\n"
        "Masa Kejadian: 11.20 pagi\n"
        "Nama Premis: Restoran Sedap Selalu Enterprise\n"
        "No. SSM: NS0098123-K\n"
        "Alamat Kejadian: No. 5, Jalan Dato Bandar Tunggal, 70000 Seremban\n"
        "Nama Pemilik (OKT): Lim Kah Wai\n"
        "No. K/P: 820312-05-5123\n"
        "Pegawai Penyiasat (IO): PPKP Noraini binti Yusof (Kad Kuasa: KKM-NS-091)\n"
        "Saksi: Kamal bin Kassim (No. K/P: 900101-05-5211, PPKP Pengiring)\n"
        "Kesalahan: membiarkan pengendali makanan bekerja tanpa suntikan anti-tifoid yang sah di bawah Peraturan 31(1) PPKM 2009."
    )
    resp = client.post(
        "/api/generate-draft",
        headers=_get_auth_headers(),
        json={
            "case_text": custom_case,
            "akta_utama": "Akta 281",
            "workflow": "ip_builder",
            "use_ollama": False,
        },
    )
    assert resp.status_code == 200
    draft = resp.json()

    # Pastikan guna fakta sebenar kes ini, BUKAN hardcoded kes lain!
    pertuduhan = draft["borang_114"]["teks_pertuduhan"]
    assert "19 Disember 2026" in pertuduhan
    assert "Restoran Sedap Selalu Enterprise" in pertuduhan
    assert "Seremban" in pertuduhan
    assert "14 Oktober 2026" not in pertuduhan
    assert "Ahmad Faizal" not in draft["fakta_kes"]
    assert "Peraturan 31(1)" in draft["borang_114"]["akta_dan_seksyen"]

    # Semak kandungan fail Word .docx rasmi
    raw_full, _ = generate_docx_by_type("pakej_ip", draft)
    word_doc = Document(io.BytesIO(raw_full))
    full_text = "\n".join(p.text for p in word_doc.paragraphs)
    assert "(Mahkamah 114)" in full_text
    assert "(Mahkamah 143)" in full_text
    assert "KULIT KERTAS SIASATAN (IP)" in full_text
    assert "sepanjang pengetahuan dan kepercayaan saya" in full_text
    assert "SEKSYEN 112(5)" in full_text


def test_tb_akta_342_draft_and_pkd_docx_sections() -> None:
    kes4 = SAMPLE_CASES[3]
    resp = client.post(
        "/api/generate-draft",
        headers=_get_auth_headers(),
        json={
            "case_text": kes4["text"],
            "akta_utama": kes4["akta_utama"],
            "workflow": "ip_builder",
            "use_ollama": False,
        },
    )
    assert resp.status_code == 200
    draft = resp.json()

    assert "Seksyen 22(b)" in draft["borang_114"]["akta_dan_seksyen"]
    assert "Seksyen 24(a)" in draft["borang_114"]["seksyen_hukuman"]
    assert draft["borang_114"]["nama_tertuduh"] == "Muthusamy a/l Ramasamy"
    assert "13 Januari 2026" in draft["borang_114"]["teks_pertuduhan"]
    assert "Tuberkulosis" in draft["borang_114"]["teks_pertuduhan"]
    assert "Harmoni Jaya" not in draft["fakta_kes"]
    assert len(draft.get("kronologi_kes") or []) >= 2
    assert len(draft.get("kertas_cadangan_io") or "") >= 40
    assert "22(b)" in (draft.get("kertas_cadangan_io") or "")
    assert len(draft.get("pemberatan_hukuman") or []) >= 4
    assert draft.get("saman_111", {}).get("nama_oks") == "Muthusamy a/l Ramasamy"

    raw_full, _ = generate_docx_by_type("pakej_ip", draft)
    word_doc = Document(io.BytesIO(raw_full))
    para_text = "\n".join(p.text for p in word_doc.paragraphs)
    table_text = "\n".join(
        cell.text
        for tbl in word_doc.tables
        for row in tbl.rows
        for cell in row.cells
    )
    assert "(Am 6)" in para_text
    assert "KRONOLOGI KES" in para_text
    assert "KERTAS CADANGAN PEGAWAI PENYIASAT" in para_text
    assert "(Mahkamah 111 - Pin. 1/85)" in para_text
    assert "HUJAHAN PEMBERATAN HUKUMAN" in para_text
    assert "No. Butir-Butir Penyiasatan" in table_text

    raw_saman, fname_saman = generate_docx_by_type("saman_111", draft)
    assert fname_saman.startswith("Saman_Mahkamah_111") and fname_saman.endswith(".docx")
    saman_doc = Document(io.BytesIO(raw_saman))
    saman_text = "\n".join(p.text for p in saman_doc.paragraphs)
    assert "(Mahkamah 111 - Pin. 1/85)" in saman_text
    assert "Muthusamy a/l Ramasamy" in saman_text


def test_compound_notice_checker_statutory_limits_and_ic_validation() -> None:
    # Kes Akta 154 amaun RM800 (> RM500) + MyKad bulan 13 + Peraturan 30 tifoid -> mesti GAGAL
    invalid_payload = {
        "no_notis": "KKM/KOM/154/001",
        "nama_penerima": "Tan Wei Ming",
        "no_kp": "841319-01-5523",  # Bulan 13 tidak sah
        "nama_premis": "Tapak Bina Maju Sdn. Bhd.",
        "alamat_kejadian": "Lot 4501, Mukim Tebrau, 81100 Johor Bahru",
        "no_ssm": "201801009821",
        "tarikh_masa": "20/09/2026, 08.40 pagi",
        "peruntukan_undang": "Seksyen 13(1) Akta 154",
        "kesalahan_ringkas": "membiarkan air bertakung membiak larva nyamuk Aedes aegypti di tapak binaan.",
        "amaun_kompaun_rm": "RM 800.00",  # Ultra vires > RM500 Seksyen 25 Akta 154
        "tempoh_bayaran": "14 hari",
        "pegawai_pengeluar": "PPKP Zulhilmi bin Mansor",
        "no_kad_kuasa": "KKM-JHR-112",
        "status_serahan": "enggan_tandatangan",
        "saksi_ppkp": "",
    }
    resp_bad = client.post("/api/check-compound", headers=_get_auth_headers(), json=invalid_payload)
    assert resp_bad.status_code == 200
    body_bad = resp_bad.json()
    by_code = {c["code"]: c for c in body_bad["checks"]}
    assert by_code["K02"]["status"] == "GAGAL"
    assert by_code["K08"]["status"] == "GAGAL"
    assert by_code["K10"]["status"] == "GAGAL"

    # Kes sah Akta 154 (RM500)
    valid_payload = {
        **invalid_payload,
        "no_kp": "840919-01-5523",
        "amaun_kompaun_rm": "RM 500.00",
        "status_serahan": "tandatangan_terima",
    }
    resp_ok = client.post("/api/check-compound", headers=_get_auth_headers(), json=valid_payload)
    assert resp_ok.status_code == 200
    assert resp_ok.json()["counts"]["GAGAL"] == 0


def test_sqlite_cases_crud_and_runtime_settings() -> None:
    headers = _get_auth_headers()
    # Cipta kes baharu dalam SQLite
    resp_create = client.post(
        "/api/cases",
        headers=headers,
        json={
            "no_ip": "PKD-TEST/2026/777",
            "tajuk_kes": "Kes Ujian SQLite",
            "akta_utama": "Akta 852",
            "case_text": "Tarikh Kejadian: 18 November 2026\nNama Premis: Kedai Ujian Enterprise\nKesalahan: pamer vape.",
        },
    )
    assert resp_create.status_code == 200
    created_id = resp_create.json()["case"]["id"]

    resp_list = client.get("/api/cases", headers=headers)
    assert resp_list.status_code == 200
    case_ids = {c["id"] for c in resp_list.json()["cases"]}
    assert created_id in case_ids
    assert "kes-akta-342-tibi" in case_ids

    resp_del = client.delete(f"/api/cases/{created_id}", headers=headers)
    assert resp_del.status_code == 200

    # Uji endpoint GET/POST /api/settings (tanpa merosakkan kunci sebenar jika ada)
    resp_get_set = client.get("/api/settings")
    assert resp_get_set.status_code == 200
    assert "ollama_base_url" in resp_get_set.json()


def test_training_dataset_preparation_masks_pii() -> None:
    redactor = PrivacyRedactor()
    records = build_training_records(SAMPLE_CASES[0]["text"], "kes_uji", redactor, use_ollama=False)
    assert len(records) == 2
    serialized = json.dumps(records, ensure_ascii=False)
    assert "Mohd Hafizuddin bin Kamaruddin" not in serialized
    assert "890415-10-5321" not in serialized
    assert "[SUSPEK_1]" in serialized


def test_officer_account_register_login_profile_and_autofill() -> None:
    import uuid

    resp_demos = client.get("/api/auth/demo-accounts")
    assert resp_demos.status_code == 200
    assert resp_demos.json()["accounts"] == []

    unique_email = f"ppkp.ujian.{uuid.uuid4().hex[:6]}@moh.gov.my"
    resp_reg = client.post(
        "/api/auth/register",
        json={
            "email": unique_email,
            "password": "RahsiaKKM#2026",
            "full_name": "PPKP Mohd Amirul bin Zaki",
            "ic_number": "910412-10-5511",
            "designation": "Penolong Pegawai Kesihatan Persekitaran (PPKP)",
            "grade": "U32",
            "kkm_authority_card_no": "KKM-SEL-U6-991",
            "district_pkd": "Pejabat Kesihatan Daerah Hulu Langat",
            "default_computer_desc": "Komputer Meja HP EliteDesk PKD Hulu Langat",
            "default_camera_desc": "Kamera Digital Canon EOS PKD Hulu Langat",
        },
    )
    assert resp_reg.status_code == 200
    reg_body = resp_reg.json()
    assert reg_body["user"]["email"] == unique_email
    # Sahkan gred lama U32 dinormalkan secara automatik ke gred SSPA U6
    assert reg_body["user"]["grade"] == "U6"
    assert "password_hash" not in reg_body["user"]
    assert reg_body["token"]

    resp_login = client.post(
        "/api/auth/login",
        json={"email": unique_email, "password": "RahsiaKKM#2026"},
    )
    assert resp_login.status_code == 200
    token = resp_login.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    resp_me = client.get("/api/auth/me", headers=headers)
    assert resp_me.status_code == 200
    assert resp_me.json()["user"]["kkm_authority_card_no"] == "KKM-SEL-U6-991"

    resp_upd = client.put(
        "/api/auth/profile",
        headers=headers,
        json={"grade": "U7"},
    )
    assert resp_upd.status_code == 200
    assert resp_upd.json()["user"]["grade"] == "U7"

    # Pastikan janaan draf mengisi profil & perkakasan S.90A pegawai yang log masuk secara automatik
    resp_draft = client.post(
        "/api/generate-draft",
        headers=headers,
        json={
            "case_text": "Tarikh Kejadian: 18 November 2026\nNama Premis: Kedai Runcit Ujian\nKesalahan: pamer vape.",
            "akta_utama": "Akta 852",
            "workflow": "ip_builder",
            "use_ollama": False,
        },
    )
    assert resp_draft.status_code == 200
    s90 = resp_draft.json()["sijil_90a"]
    assert s90["peranti_kamera"] == "Kamera Digital Canon EOS PKD Hulu Langat"
    assert s90["perihal_komputer"] == "Komputer Meja HP EliteDesk PKD Hulu Langat"

    resp_out = client.post("/api/auth/logout", headers=headers)
    assert resp_out.status_code == 200
    assert resp_out.json()["logged_out"] is True
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_uip_advisor_scenarios_and_consult() -> None:
    import time

    headers = _get_auth_headers()
    resp_list = client.get("/api/advisor/scenarios", headers=headers)
    assert resp_list.status_code == 200
    scenarios = resp_list.json()["scenarios"]
    assert len(scenarios) == 29
    acts = {s["akta_utama"] for s in scenarios}
    assert {
        "Akta 852",
        "Akta 281",
        "Akta 154",
        "Akta 342",
        "Akta 574",
        "Akta 593",
        "Akta 388",
        "Akta 92",
        "Akta 344",
    }.issubset(acts)

    # Uji klik templat terus (pantasklik tapak binaan Akta 154)
    resp_tapak = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Tapak pembinaan membiak Aedes, boleh kompaun atau buka IP?",
            "akta_hint": "Akta 154",
            "scenario_id": "ak154_aedes_tapak_bina",
        },
    )
    assert resp_tapak.status_code == 200
    tapak_body = resp_tapak.json()
    assert tapak_body["sesuai_buka_ip"] is True
    assert tapak_body["akta_disyorkan"] == "Akta 154"
    assert len(tapak_body["sop_lapangan"]) >= 3
    assert len(tapak_body["eksibit_wajib"]) >= 3
    assert len(tapak_body["perangkap_kesilapan"]) >= 1
    assert "draf_teks_kes_cadangan" in tapak_body

    # Uji soalan seperti tangkapan skrin pengguna: budak sekolah hisap rokok tepi jalan (Mod Pantas < 2s)
    t0 = time.monotonic()
    resp_obd = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "ada budak sekolah hisap rokok tepi jalan",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    elapsed_obd = time.monotonic() - t0
    assert resp_obd.status_code == 200
    obd_body = resp_obd.json()
    assert obd_body["scenario_id"] == "ak852_obd_merokok_tepi_jalan"
    assert "17(1)" in json.dumps(obd_body["cadangan_pertuduhan"], ensure_ascii=False)
    assert "16(2)" not in json.dumps(obd_body["cadangan_pertuduhan"], ensure_ascii=False)
    assert elapsed_obd < 2.0

    # Uji kes Tibi PTB Smear Negatif (AFB Negatif) enggan mula rawatan TIDAK disalah tafsir sebagai Smear Positif
    resp_tb_neg = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "kes yang disaring tibi telah diminta untuk mula rawatan ptb smear negatif - afb negatif namun taknak mulakan rawatan",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    assert resp_tb_neg.status_code == 200
    tb_neg_body = resp_tb_neg.json()
    assert tb_neg_body["scenario_id"] == "ak342_tibi_smear_negatif_enggan_mula"
    assert tb_neg_body["sesuai_buka_ip"] is False
    assert "Smear Positif" not in tb_neg_body["tajuk_nasihat"]
    assert "15(1)" in json.dumps(tb_neg_body["cadangan_pertuduhan"], ensure_ascii=False)

    # Uji soalan tangkapan skrin pengguna: kes COVID-19 positif datang kerja diadukan majikan ke Unit CDC
    resp_covid = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "ada kes covid positif datng kerja. majikan adukan kepada unit cdc. boleh kompaun ke?",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    assert resp_covid.status_code == 200
    covid_body = resp_covid.json()
    assert covid_body["scenario_id"] == "ak342_covid_positif_tempat_kerja"
    assert covid_body["akta_disyorkan"] == "Akta 342"
    assert covid_body["sesuai_buka_ip"] is False
    covid_dump = json.dumps(covid_body, ensure_ascii=False)
    assert "15 Julai 2024" in covid_dump
    assert "139/2025" in covid_dump
    assert "Akta 852" not in covid_body["tajuk_nasihat"]

    # Uji soalan di luar templat tetap tidak terperangkap pada kad pertama (ak852_pamer_vape)
    resp_unmatched = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "adakah pegawai kesihatan berkuasa memasuki gudang untuk pemeriksaan bahan bercetak import tanpa waran?",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    assert resp_unmatched.status_code == 200
    unmatched_body = resp_unmatched.json()
    assert unmatched_body["scenario_id"] == "rag_custom_query"
    assert "(Akta 852) (Akta 852)" not in json.dumps(unmatched_body, ensure_ascii=False)

    # Uji gabungan multi-kesalahan (< 2s): restoran ada najis tikus + pekerja tiada tifoid
    t1 = time.monotonic()
    resp_combo = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Restoran kotor ada najis tikus di dapur dan 2 pekerja tiada suntikan tifoid",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    elapsed_combo = time.monotonic() - t1
    assert resp_combo.status_code == 200
    combo_body = resp_combo.json()
    combo_charges = json.dumps(combo_body["cadangan_pertuduhan"], ensure_ascii=False)
    assert "11(1)" in combo_charges
    assert "31(1)" in combo_charges
    assert elapsed_combo < 2.0

    # Uji soalan bebas (pengendali makanan tiada suntikan tifoid)
    resp_free = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Tukang masak restoran tiada suntikan tifoid dan tiada sijil LPM, nak caj peraturan mana?",
            "akta_hint": "Akta 281",
            "use_ai": False,
        },
    )
    assert resp_free.status_code == 200
    free_body = resp_free.json()
    assert free_body["akta_disyorkan"] == "Akta 281"
    combined_charges = json.dumps(free_body["cadangan_pertuduhan"], ensure_ascii=False)
    assert "31" in combined_charges


def test_uip_advisor_use_ai_runs_even_with_scenario_id_and_fallback_diag(monkeypatch) -> None:
    """Memastikan use_ai=True memanggil Gemini walaupun scenario_id dihantar & memparse JSON fallback."""
    from types import SimpleNamespace
    from backend.main import advisor_service, router_service

    advisor_service.clear_cache()
    headers = _get_auth_headers()

    captured_gc: dict = {}

    class _FakeInteractions:
        def create(self, **kwargs):
            raise RuntimeError("Simulasi Interactions gagal sementara")

    class _FakeModels:
        def generate_content(self, *, model, contents, config):
            captured_gc["model"] = model
            captured_gc["has_schema"] = bool(getattr(config, "response_json_schema", None))
            return SimpleNamespace(
                text=(
                    "```json\n"
                    + json.dumps(
                        {
                            "tajuk_nasihat": "Analisis AI Khusus: PTB Smear Negatif Enggan Mula Rawatan",
                            "keputusan_tindakan": "SAHKAN DIAGNOSIS MO/FMS & SERAH NOTIS S.15(1)/S.14 SEBELUM IP",
                            "sesuai_buka_ip": False,
                            "alasan_keputusan": "Keputusan makmal AFB negatif belum membolehkan dakwaan S.22(b) tanpa pengesahan klinikal dan serahan notis bertulis.",
                            "cadangan_pertuduhan": [
                                {
                                    "perihal": "Perintah Pengawasan/Ujian Lanjutan",
                                    "seksyen_kesalahan": "Seksyen 15(1) Akta 342",
                                    "seksyen_hukuman": "Seksyen 24 Akta 342",
                                    "hukuman_maksimum": "Denda maks RM10,000 atau penjara 2 tahun",
                                    "boleh_kompaun": "Tidak sesuai dibuka IP S.22(b) sebelum notis bertulis diingkari",
                                }
                            ],
                            "sop_lapangan": ["Rujuk MO/FMS sahkan GeneXpert/Kultur TBIS 20C."],
                            "eksibit_wajib": ["Laporan Klinikal MO/FMS & TBIS 20C."],
                            "perangkap_kesilapan": ["Jangan tuduh sebagai kes PTB Smear Positif cicir rawatan."],
                            "templat_ringkas": "Siasatan kes PTB Smear Negatif enggan mula rawatan di bawah Akta 342.",
                        }
                    )
                    + "\n```"
                )
            )

    fake_client = SimpleNamespace(interactions=_FakeInteractions(), models=_FakeModels())
    monkeypatch.setattr(router_service, "_genai_client", fake_client)

    resp_ai = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "kes yang disaring tibi telah diminta untuk mula rawatan ptb smear negatif - afb negatif namun taknak mulakan rawatan",
            "akta_hint": "Semua",
            "scenario_id": "ak342_tibi_smear_negatif_enggan_mula",
            "use_ai": True,
        },
    )
    assert resp_ai.status_code == 200
    body = resp_ai.json()
    assert body["ai_attempted"] is True
    assert body["ai_succeeded"] is True
    assert body["fallback_reason"] is None
    assert "Analisis AI Khusus" in body["tajuk_nasihat"]
    assert captured_gc.get("has_schema") is True
    assert "Gemini API" in body["engine_used"]

    # Uji jika semua model gagal -> fallback_reason dipulangkan secara telus (tidak disenyapkan)
    advisor_service.clear_cache()

    class _AlwaysFailModels:
        def generate_content(self, **kwargs):
            raise TimeoutError("APITimeoutError: Request timed out. This is a client-side timeout")

    monkeypatch.setattr(
        router_service,
        "_genai_client",
        SimpleNamespace(interactions=_FakeInteractions(), models=_AlwaysFailModels()),
    )
    resp_fail = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Soalan ujian apabila semua model gagal buat sementara waktu",
            "akta_hint": "Akta 342",
            "use_ai": True,
        },
    )
    assert resp_fail.status_code == 200
    fail_body = resp_fail.json()
    assert fail_body["ai_attempted"] is True
    assert fail_body["ai_succeeded"] is False
    assert fail_body["fallback_reason"]
    assert "Pelayan AI" in fail_body["fallback_reason"]
    assert "APITimeoutError" not in fail_body["fallback_reason"]
    assert "client-side timeout" not in fail_body["fallback_reason"]
    advisor_service.clear_cache()


def test_google_auth_requires_real_oauth_token_and_no_demo_accounts(monkeypatch) -> None:
    import uuid
    import httpx

    # 1. Pastikan tiada akaun demo/palsu dalam mod produksi sebenar
    resp_demos = client.get("/api/auth/demo-accounts")
    assert resp_demos.status_code == 200
    assert resp_demos.json()["accounts"] == []

    # 2. Pastikan log masuk Google tanpa token OAuth rasmi DITOLAK (tiada pintasan emel palsu)
    resp_no_token = client.post("/api/auth/google", json={})
    assert resp_no_token.status_code == 400

    # 3. Uji aliran pengesahan token rasmi Google (tokeninfo id_token + userinfo access_token)
    from backend.core.config import DEFAULT_GOOGLE_CLIENT_ID

    g_email = f"ppkp.nerus.{uuid.uuid4().hex[:6]}@gmail.com"
    dev_headers = _get_dev_admin_headers()
    test_gid = "test-google-client.apps.googleusercontent.com"
    client.post("/api/settings", headers=dev_headers, json={"google_client_id": ""})

    class _MockResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    def _fake_httpx_get(url: str, **kwargs):
        if "tokeninfo" in url:
            return _MockResp(
                200,
                {
                    "email": g_email,
                    "email_verified": "true",
                    "name": "PPKP Syafiqah binti Mohd Noor",
                    "aud": test_gid,
                },
            )
        if "userinfo" in url:
            return _MockResp(
                200,
                {
                    "email": g_email,
                    "email_verified": True,
                    "name": "PPKP Syafiqah binti Mohd Noor",
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(httpx, "get", _fake_httpx_get)

    # Fail-closed: jika google_client_id kosong, token Google WAJIB ditolak
    resp_closed = client.post(
        "/api/auth/google",
        json={"id_token": "real-google-id-token-placeholder"},
    )
    assert resp_closed.status_code == 400

    client.post("/api/settings", headers=dev_headers, json={"google_client_id": test_gid})

    resp_first = client.post(
        "/api/auth/google",
        json={
            "id_token": "real-google-id-token-placeholder",
            "kkm_authority_card_no": "KKM/TRG/PKD-KN/0555",
            "grade": "U6",
        },
    )
    assert resp_first.status_code == 200
    b1 = resp_first.json()
    assert b1["is_new_account"] is True
    assert b1["user"]["email"] == g_email
    assert b1["user"]["grade"] == "U6"
    assert b1["user"]["is_dev_admin"] is False
    # Akaun baharu seluruh Malaysia: tiada lalai terkunci PKD Kuala Nerus / Terengganu
    assert "Kuala Nerus" not in (b1["user"]["district_pkd"] or "")
    assert "Terengganu" not in (b1["user"]["state_jkn"] or "")
    assert b1["token"]

    # Log masuk kali kedua guna access_token OAuth2 popup -> guna akaun sedia ada
    resp_second = client.post(
        "/api/auth/google",
        json={"access_token": "ya29.real-access-token"},
    )
    assert resp_second.status_code == 200
    b2 = resp_second.json()
    assert b2["is_new_account"] is False
    assert b2["user"]["full_name"] == "PPKP Syafiqah binti Mohd Noor"
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {b2['token']}"}).status_code == 200
    client.post("/api/settings", headers=dev_headers, json={"google_client_id": DEFAULT_GOOGLE_CLIENT_ID})


def test_dev_overview_tracks_who_uses_what_and_api_costs(monkeypatch) -> None:
    import uuid
    import httpx
    from backend.core.config import DEFAULT_GOOGLE_CLIENT_ID

    # 0. Sahkan pengguna biasa (bukan zero4eleven@gmail.com) disekat HTTP 403 daripada Konsol Dev & Tetapan
    regular_headers = _get_auth_headers()
    assert client.get("/api/dev/overview", headers=regular_headers).status_code == 403
    assert client.post("/api/settings", headers=regular_headers, json={"google_client_id": "x"}).status_code == 403

    # 1. Uji simpan & dapatkan google_client_id menggunakan akaun pembangun Ihsan Syairazy (zero4eleven@gmail.com)
    dev_headers = _get_dev_admin_headers()
    client_id_test = f"123456-{uuid.uuid4().hex[:6]}.apps.googleusercontent.com"
    resp_save = client.post("/api/settings", headers=dev_headers, json={"google_client_id": client_id_test})
    assert resp_save.status_code == 200
    assert resp_save.json()["settings"]["google_client_id"] == client_id_test
    assert resp_save.json()["settings"]["google_client_id_configured"] is True

    # 2. Daftar / log masuk pengguna Google sebenar dengan token yang disahkan aud-nya
    g_email = f"devcheck.{uuid.uuid4().hex[:6]}@gmail.com"

    class _MockGoogleTokenResp:
        status_code = 200

        def json(self) -> dict:
            return {
                "email": g_email,
                "email_verified": "true",
                "name": "PPKP Zulkifli bin Rashid",
                "aud": client_id_test,
            }

    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: _MockGoogleTokenResp())

    auth_res = client.post(
        "/api/auth/google",
        json={
            "id_token": "verified-jwt-for-client-id",
            "kkm_authority_card_no": "KKM/TRG/PKD-KN/0912",
        },
    ).json()
    token = auth_res["token"]

    consult_res = client.post(
        "/api/advisor/consult",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "question": "Kedai pamer vape terbuka dan jual kepada pelajar sekolah",
            "akta_hint": "Akta 852",
            "use_ai": False,
        },
    )
    assert consult_res.status_code == 200

    # 3. Semak /api/dev/overview dibenarkan untuk zero4eleven@gmail.com dan disekat 403 untuk pengguna Google lain
    assert client.get("/api/dev/overview", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    dev_resp = client.get("/api/dev/overview", headers=dev_headers)
    assert dev_resp.status_code == 200
    overview = dev_resp.json()
    assert overview["developer"] == "g.dev/syrzy"
    assert overview["google_client_id_configured"] is True

    user_emails = {u["email"] for u in overview["users"]}
    assert g_email in user_emails

    # Sahkan aktiviti LOGIN_GOOGLE dan TANYA_PAKAR_UIP direkodkan di bawah pegawai itu
    matching_acts = [a for a in overview["activities"] if a["user_email"] == g_email]
    act_types = {a["action_type"] for a in matching_acts}
    assert "LOGIN_GOOGLE" in act_types
    assert "TANYA_PAKAR_UIP" in act_types
    assert overview["summary"]["total_actions"] >= 2
    assert overview["summary"]["local_free_calls"] >= 1
    assert len(overview["pricing_reference"]) >= 4

    # Pulihkan google_client_id kepada Client ID lalai
    client.post("/api/settings", headers=dev_headers, json={"google_client_id": DEFAULT_GOOGLE_CLIENT_ID})


def test_unauthenticated_requests_are_blocked_401() -> None:
    assert client.get("/api/cases").status_code == 401
    assert client.post("/api/cases", json={"case_text": "test"}).status_code == 401
    assert client.post("/api/audit-ip", data={"text": "test"}).status_code == 401
    assert client.post("/api/generate-draft", json={"case_text": "test"}).status_code == 401
    assert client.post("/api/advisor/consult", json={"question": "test"}).status_code == 401
    assert client.get("/api/dev/overview").status_code == 401
    assert client.post("/api/settings", json={"ollama_model": "gemma3:12b"}).status_code == 401


def test_cloud_run_healthz_and_postgres_adapter(monkeypatch) -> None:
    import uuid
    import httpx
    from backend.core.config import DEFAULT_GOOGLE_CLIENT_ID, _normalize_database_url
    from backend.core.database import _PgConnAdapter

    for path in ("/healthz", "/api/health"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "db": "sqlite"}

    assert (
        _PgConnAdapter._translate_sql("SELECT * FROM users WHERE email = ? AND id = ?")
        == "SELECT * FROM users WHERE email = %s AND id = %s"
    )
    assert (
        _PgConnAdapter._translate_sql(
            "DELETE FROM activity_logs WHERE id LIKE 'act-seed-%' AND user_id = ?"
        )
        == "DELETE FROM activity_logs WHERE id LIKE 'act-seed-%%' AND user_id = %s"
    )

    # Uji execute() tanpa params tidak menghantar tuple kosong ke psycopg3
    recorded_calls: list[tuple[Any, ...]] = []

    class _FakeCur:
        rowcount = 1

        def fetchone(self):
            return None

        def fetchall(self):
            return []

    class _FakeRawConn:
        def execute(self, *args):
            recorded_calls.append(args)
            return _FakeCur()

    pg_adapter = object.__new__(_PgConnAdapter)
    pg_adapter._conn = _FakeRawConn()
    pg_adapter.execute("DELETE FROM activity_logs WHERE id LIKE 'act-seed-%'")
    pg_adapter.execute("SELECT * FROM users WHERE email = ?", ("test@moh.gov.my",))
    assert recorded_calls[0] == ("DELETE FROM activity_logs WHERE id LIKE 'act-seed-%'",)
    assert recorded_calls[1] == ("SELECT * FROM users WHERE email = %s", ("test@moh.gov.my",))

    # Uji _normalize_database_url membersihkan 'psql ', tanda petik, & fallback alias
    for env_key in ("DATABASE_URL", "NEON_DATABASE_URL", "POSTGRES_URL", "POSTGRESQL_URL"):
        monkeypatch.delenv(env_key, raising=False)

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@ep-demo.aws.neon.tech/neondb?sslmode=require")
    assert _normalize_database_url("DATABASE_URL") == "postgresql://user:pass@ep-demo.aws.neon.tech/neondb?sslmode=require"

    monkeypatch.setenv("DATABASE_URL", "psql 'postgresql://user:pass@ep-demo.aws.neon.tech/neondb?sslmode=require'")
    assert _normalize_database_url("DATABASE_URL") == "postgresql://user:pass@ep-demo.aws.neon.tech/neondb?sslmode=require"

    monkeypatch.setenv("DATABASE_URL", '"postgresql://user:pass@ep-demo.aws.neon.tech/neondb"')
    assert _normalize_database_url("DATABASE_URL") == "postgresql://user:pass@ep-demo.aws.neon.tech/neondb"

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("NEON_DATABASE_URL", "postgres://user:pass@ep-alt.aws.neon.tech/neondb")
    assert (
        _normalize_database_url("DATABASE_URL", "NEON_DATABASE_URL", "POSTGRES_URL", "POSTGRESQL_URL")
        == "postgres://user:pass@ep-alt.aws.neon.tech/neondb"
    )

    # Uji nama Google pendek (cth. "Al") tidak gagal sekatan 3 aksara
    short_email = f"al.{uuid.uuid4().hex[:6]}@gmail.com"

    class _ShortResp:
        status_code = 200

        def json(self) -> dict:
            return {
                "email": short_email,
                "email_verified": "true",
                "name": "Al",
                "aud": DEFAULT_GOOGLE_CLIENT_ID,
            }

    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: _ShortResp())
    resp_short = client.post("/api/auth/google", json={"id_token": "tok-short"})
    assert resp_short.status_code == 200
    assert resp_short.json()["user"]["email"] == short_email


def test_dev_vault_archives_users_questions_docs_and_enforces_exclusive_access(monkeypatch) -> None:
    import uuid
    import zipfile
    import httpx
    from backend.core.config import settings

    # 1. Tanpa token -> 401 pada semua endpoint Arkib & Bucket Dev
    assert client.get("/api/dev/vault/health").status_code == 401
    assert client.get("/api/dev/vault/records").status_code == 401
    assert client.post("/api/dev/vault/export", json={"mode": "redacted"}).status_code == 401
    assert client.post("/api/dev/vault/retry-s3-sync").status_code == 401

    # 2. Pegawai biasa daftar & guna sistem -> disekat 403 daripada /api/dev/vault/* dan /api/rag/ingest
    unique_email = f"ppkp.vault.{uuid.uuid4().hex[:6]}@moh.gov.my"
    reg_res = client.post(
        "/api/auth/register",
        json={
            "email": unique_email,
            "password": "VaultUserKKM#2026",
            "full_name": "PPKP Nurul Huda binti Ismail",
            "ic_number": "920518-11-5214",
            "grade": "U5",
            "kkm_authority_card_no": "KKM-TRG-9988",
            "district_pkd": "Pejabat Kesihatan Daerah Kuala Nerus",
        },
    )
    assert reg_res.status_code == 200
    user_token = reg_res.json()["token"]
    user_headers = {"Authorization": f"Bearer {user_token}"}

    assert client.get("/api/dev/vault/health", headers=user_headers).status_code == 403
    assert client.get("/api/dev/vault/records", headers=user_headers).status_code == 403
    assert client.post("/api/dev/vault/export", headers=user_headers, json={"mode": "redacted"}).status_code == 403
    assert client.post("/api/dev/vault/retry-s3-sync", headers=user_headers).status_code == 403
    assert (
        client.post(
            "/api/rag/ingest",
            headers=user_headers,
            files={"file": ("akta_test.txt", b"teks ujian", "text/plain")},
        ).status_code
        == 403
    )

    # Kemaskini profil
    upd_res = client.put("/api/auth/profile", headers=user_headers, json={"grade": "U6"})
    assert upd_res.status_code == 200

    # Tanya Pakar UIP
    consult_res = client.post(
        "/api/advisor/consult",
        headers=user_headers,
        json={
            "question": "Kedai makan di Kuala Nerus jual vape kepada remaja bawah 18 tahun",
            "akta_hint": "Akta 852",
            "use_ai": False,
        },
    )
    assert consult_res.status_code == 200

    # Muat naik PDF sebenar untuk Audit IP
    pdf_doc = fitz.open()
    page = pdf_doc.new_page()
    page.insert_text(
        (72, 72),
        "KERTAS SIASATAN UIP PKD KUALA NERUS\n"
        "Tarikh Kejadian: 12 November 2026\n"
        "Nama Premis: Kedai Vape Nerus Jaya Enterprise\n"
        "Nama Suspek (OKT): Ahmad Kamil bin Othman\n"
        "No. K/P: 880102-11-5011\n"
        "Pegawai Penyiasat (IO): PPKP Nurul Huda binti Ismail\n"
        "Kesalahan: pamer produk merokok secara terbuka di bawah Seksyen 10(1) Akta 852.",
    )
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    audit_res = client.post(
        "/api/audit-ip",
        headers=user_headers,
        data={"akta_utama": "Akta 852", "use_ollama": "false", "fast_mode": "true"},
        files={"file": ("ip_ujian_nerus.pdf", pdf_bytes, "application/pdf")},
    )
    assert audit_res.status_code == 200

    # Muat naik imej PNG sebenar untuk Ekstrak Bukti OCR
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
        b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    ocr_res = client.post(
        "/api/extract-evidence",
        headers=user_headers,
        data={"doc_hint": "gambar_premis"},
        files={"file": ("bukti_premis_nerus.png", png_1x1, "image/png")},
    )
    assert ocr_res.status_code == 200

    # Jana Draf & Semak Kompaun & Eksport DOCX
    draft_res = client.post(
        "/api/generate-draft",
        headers=user_headers,
        json={
            "case_text": "Tarikh Kejadian: 12 November 2026\nNama Premis: Kedai Vape Nerus Jaya Enterprise\nNama Pemilik (OKT): Ahmad Kamil bin Othman\nNo. K/P: 880102-11-5011\nKesalahan: pamer vape secara terbuka.",
            "akta_utama": "Akta 852",
            "workflow": "ip_builder",
            "use_ollama": False,
        },
    )
    assert draft_res.status_code == 200

    comp_res = client.post(
        "/api/check-compound",
        headers=user_headers,
        json={
            "no_notis": "KKM/KOM/852/099",
            "nama_penerima": "Ahmad Kamil bin Othman",
            "no_kp": "880102-11-5011",
            "nama_premis": "Kedai Vape Nerus Jaya Enterprise",
            "peruntukan_undang": "Seksyen 10(1) Akta 852",
            "amaun_kompaun_rm": "RM 500.00",
        },
    )
    assert comp_res.status_code == 200

    docx_res = client.post(
        "/api/export-docx",
        headers=user_headers,
        json={"doc_type": "borang_114", "payload": draft_res.json()},
    )
    assert docx_res.status_code == 200

    # 3. Akses eksklusif Pembangun (zero4eleven@gmail.com) menggunakan header X-Auth-Token & Bearer
    dev_headers = _get_dev_admin_headers()
    dev_token = dev_headers["Authorization"].split(" ", 1)[1]
    x_auth_headers = {"X-Auth-Token": dev_token}

    health_res = client.get("/api/dev/vault/health", headers=x_auth_headers)
    assert health_res.status_code == 200
    health = health_res.json()
    assert health["is_private_locked"] is True
    assert "zero4eleven@gmail.com" in health["allowed_dev_emails"]
    assert health["total_records"] >= 7
    assert health["total_files"] >= 3
    assert "aws_secret_access_key" not in json.dumps(health).lower()

    list_res = client.get(
        "/api/dev/vault/records",
        headers=dev_headers,
        params={"user_email": unique_email, "limit": 50},
    )
    assert list_res.status_code == 200
    items = list_res.json()["items"]
    actions_archived = {i["action_type"] for i in items}
    expected_actions = {
        "REGISTER_ACCOUNT",
        "UPDATE_PROFILE",
        "TANYA_PAKAR_UIP",
        "AUDIT_IP_20",
        "EKSTRAK_BUKTI_OCR",
        "JANA_DRAF_IP",
        "SEMAK_KOMPAUN",
        "EXPORT_DOCX",
    }
    assert expected_actions.issubset(actions_archived), (
        f"Tindakan tidak diarkibkan: {expected_actions - actions_archived}; ada: {actions_archived}"
    )

    # Semak rekod pendaftaran tidak menyimpan kata laluan / token & IC disamarkan
    reg_item = next(i for i in items if i["action_type"] == "REGISTER_ACCOUNT")
    reg_detail = client.get(f"/api/dev/vault/records/{reg_item['id']}", headers=dev_headers).json()
    reg_dump = json.dumps(reg_detail, ensure_ascii=False)
    assert "VaultUserKKM#2026" not in reg_dump
    assert "password_hash" not in reg_dump
    assert user_token not in reg_dump

    # Semak rekod Audit IP PDF: muat turun fail asal mesti 100% sepadan & versi PDPA menutup No. K/P
    pdf_item = next(i for i in items if i["action_type"] == "AUDIT_IP_20")
    pdf_detail = client.get(f"/api/dev/vault/records/{pdf_item['id']}", headers=dev_headers).json()
    assert "880102-11-5011" not in pdf_detail["redacted_input_text"]
    assert "880102-11-5011" in pdf_detail["raw_input_text"]
    assert pdf_detail["file_attachment"]["original_filename"] == "ip_ujian_nerus.pdf"

    dl_pdf = client.get(f"/api/dev/vault/records/{pdf_item['id']}/file", headers=x_auth_headers)
    assert dl_pdf.status_code == 200
    assert dl_pdf.content == pdf_bytes
    assert dl_pdf.headers.get("x-content-type-options") == "nosniff"
    assert "attachment" in (dl_pdf.headers.get("content-disposition") or "").lower()

    # Semak Eksport Bundle ZIP (mod redacted & mod full)
    exp_redacted = client.post(
        "/api/dev/vault/export",
        headers=dev_headers,
        json={"mode": "redacted", "format": "zip", "user_email": unique_email},
    )
    assert exp_redacted.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exp_redacted.content)) as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "users_registered.json", "records.jsonl"}.issubset(names)
        assert not any(n.startswith("attachments/") for n in names)
        users_text = zf.read("users_registered.json").decode("utf-8")
        assert "920518-11-5214" not in users_text
        assert "password_hash" not in users_text

    exp_full = client.post(
        "/api/dev/vault/export",
        headers=dev_headers,
        json={"mode": "full", "format": "zip", "user_email": unique_email},
    )
    assert exp_full.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exp_full.content)) as zf:
        names = set(zf.namelist())
        assert any(n.endswith("ip_ujian_nerus.pdf") for n in names)

    # 4. Uji klien S3 SigV4 (Neon Object Storage) + fallback non-fatal jika S3 gagal
    s3_calls = []

    class _FakeS3Resp:
        def __init__(self, code: int = 200) -> None:
            self.status_code = code
            self.text = ""
            self.content = b""

    def _fake_s3_put(url: str, content: bytes = b"", headers: dict | None = None, **kwargs):
        s3_calls.append({"url": url, "headers": headers or {}, "len": len(content)})
        return _FakeS3Resp(200)

    monkeypatch.setattr(settings, "dev_archive_s3_endpoint", "https://br-test.storage.ap-southeast-1.aws.neon.tech")
    monkeypatch.setattr(settings, "dev_archive_s3_access_key", "nak_test_id")
    monkeypatch.setattr(settings, "dev_archive_s3_secret_key", "nak_test_secret")
    monkeypatch.setattr(settings, "dev_archive_bucket", "dev-vault")
    monkeypatch.setattr(httpx, "put", _fake_s3_put)

    q2 = client.post(
        "/api/advisor/consult",
        headers=user_headers,
        json={"question": "Ujian S3 Neon Object Storage sigv4", "akta_hint": "Akta 154", "use_ai": False},
    )
    assert q2.status_code == 200
    assert len(s3_calls) >= 1
    assert "AWS4-HMAC-SHA256" in s3_calls[0]["headers"].get("Authorization", "")
    assert "/dev-vault/" in s3_calls[0]["url"]

    # Uji fallback non-fatal apabila S3 memulangkan 500
    monkeypatch.setattr(httpx, "put", lambda url, **kwargs: _FakeS3Resp(500))
    q3 = client.post(
        "/api/advisor/consult",
        headers=user_headers,
        json={"question": "Ujian fallback jika S3 terputus", "akta_hint": "Akta 281", "use_ai": False},
    )
    assert q3.status_code == 200
    monkeypatch.setattr(settings, "dev_archive_s3_endpoint", "")
    monkeypatch.setattr(settings, "dev_archive_s3_access_key", "")
    monkeypatch.setattr(settings, "dev_archive_s3_secret_key", "")


def test_advisor_answered_questions_grouped_by_act_and_redacted() -> None:
    import uuid

    # 1. Tanpa token -> 401
    assert client.get("/api/advisor/answered").status_code == 401

    def _register_officer(tag: str) -> tuple[str, dict[str, str]]:
        email = f"ppkp.{tag}.{uuid.uuid4().hex[:6]}@moh.gov.my"
        reg = client.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "AdvisorQAPass#2026",
                "full_name": f"PPKP {tag.upper()} Ujian",
            },
        )
        assert reg.status_code == 200
        return email, {"Authorization": f"Bearer {reg.json()['token']}"}

    email_a, headers_a = _register_officer("a")
    email_b, headers_b = _register_officer("b")
    _email_c, headers_c = _register_officer("c")

    # Pengguna A tanya Akta 852 (mengandungi PII OKT & No. K/P sintetik) + Akta 154
    q_852 = "OKT: Ali bin Baba No. K/P 900101-11-5123 pamer vape secara terbuka di kaunter kedai"
    r_852 = client.post(
        "/api/advisor/consult",
        headers=headers_a,
        json={"question": q_852, "akta_hint": "Semua", "use_ai": False},
    )
    assert r_852.status_code == 200

    q_154 = "Tapak pembinaan membiak nyamuk Aedes aegypti boleh terus kompaun ke?"
    r_154_a = client.post(
        "/api/advisor/consult",
        headers=headers_a,
        json={"question": q_154, "akta_hint": "Semua", "use_ai": False},
    )
    assert r_154_a.status_code == 200

    # Pengguna B tanya Akta 281 + Akta 342 + ulang soalan Akta 154 (uji penyahduplikasian ask_count)
    r_281 = client.post(
        "/api/advisor/consult",
        headers=headers_b,
        json={
            "question": "Pengendali makanan restoran kotor tiada suntikan tifoid, nak guna peraturan mana?",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    assert r_281.status_code == 200

    q_342 = "ada kes covid positif datng kerja. majikan adukan kepada unit cdc. boleh kompaun ke?"
    r_342 = client.post(
        "/api/advisor/consult",
        headers=headers_b,
        json={"question": q_342, "akta_hint": "Semua", "use_ai": False},
    )
    assert r_342.status_code == 200

    r_154_b = client.post(
        "/api/advisor/consult",
        headers=headers_b,
        json={"question": q_154, "akta_hint": "Semua", "use_ai": False},
    )
    assert r_154_b.status_code == 200

    # Pengguna C baca himpunan soalan telah dijawab daripada semua pengguna & dikelaskan mengikut Akta
    resp_all = client.get("/api/advisor/answered", headers=headers_c)
    assert resp_all.status_code == 200
    body = resp_all.json()
    assert body["total_questions"] >= 4
    assert body["total_asks"] >= 5

    groups_by_code = {g["akta_code"]: g for g in body["groups"]}
    for code in ("Akta 852", "Akta 281", "Akta 154", "Akta 342"):
        assert code in groups_by_code
        assert groups_by_code[code]["count"] >= 1
        assert body["act_counts"][code] >= 1

    # Pastikan soalan berulang Akta 154 digabung dan ask_count >= 2
    ak154_item = next(
        it for it in groups_by_code["Akta 154"]["items"] if "aedes aegypti" in it["question"].lower()
    )
    assert ak154_item["ask_count"] >= 2

    # Pastikan privasi PDPA ketat: No. K/P & emel pengguna tidak bocor dalam jawapan awam
    dumped = json.dumps(body, ensure_ascii=False)
    assert "900101-11-5123" not in dumped
    assert "Ali bin Baba" not in dumped
    assert email_a not in dumped
    assert email_b not in dumped
    assert "token_map" not in dumped

    # Pastikan objek jawapan penuh tersedia untuk dipaparkan terus pada klik kad
    covid_item = next(
        it for it in groups_by_code["Akta 342"]["items"] if "covid" in it["question"].lower()
    )
    assert covid_item["answer"] is not None
    assert covid_item["answer"]["tajuk_nasihat"]
    assert covid_item["answer"]["keputusan_tindakan"]
    assert len(covid_item["answer"]["sop_lapangan"]) >= 1
    assert len(covid_item["answer"]["cadangan_pertuduhan"]) >= 1

    # Uji tapisan API mengikut Akta dan kata kunci carian
    resp_342_only = client.get(
        "/api/advisor/answered",
        headers=headers_c,
        params={"akta": "Akta 342", "q": "covid"},
    )
    assert resp_342_only.status_code == 200
    b342 = resp_342_only.json()
    assert [g["akta_code"] for g in b342["groups"]] == ["Akta 342"]
    assert any("covid" in it["question"].lower() for it in b342["items"])


def test_advisor_reuses_similar_question_from_qa_collection_and_respects_guards(monkeypatch) -> None:
    import uuid
    from types import SimpleNamespace
    from backend.main import advisor_service, router_service

    advisor_service.clear_cache()

    def _reg_with_card(tag: str, full_name: str, card_no: str) -> dict[str, str]:
        email = f"ppkp.{tag}.{uuid.uuid4().hex[:6]}@moh.gov.my"
        reg = client.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "QACollection#2026",
                "full_name": full_name,
                "kkm_authority_card_no": card_no,
            },
        )
        assert reg.status_code == 200
        return {"Authorization": f"Bearer {reg.json()['token']}"}

    headers_x = _reg_with_card("x", "PPKP Encik Ahmad X", "KKM-TRG-X111")
    headers_y = _reg_with_card("y", "PPKP Puan Siti Y", "KKM-TRG-Y222")

    unique_tag = uuid.uuid4().hex[:6]
    ai_marker_title = f"Nasihat AI: Pemprosesan Kicap Berkarat & Label Luput ({unique_tag})"

    class _FakeInteractions:
        def create(self, **kwargs):
            raise RuntimeError("Guna models.generate_content terus")

    class _FakeModelsSeed:
        def generate_content(self, *, model, contents, config):
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "tajuk_nasihat": ai_marker_title,
                        "keputusan_tindakan": "SITA PRODUK LUPUT S.4(1)(f) & PERINTAH TUTUP S.11 AKTA MAKANAN 1983",
                        "sesuai_buka_ip": True,
                        "alasan_keputusan": "Mesin pemprosesan kicap berkarat dan label tamat tempoh tanpa kelulusan MeSTI mendedahkan risiko keselamatan makanan.",
                        "cadangan_pertuduhan": [
                            {
                                "perihal": "Mengilang makanan dalam keadaan tidak suci & berkarat",
                                "seksyen_kesalahan": "Peraturan 11(1) PPKM 2009 / Seksyen 11 Akta 281",
                                "seksyen_hukuman": "Peraturan 11(2) PPKM 2009",
                                "hukuman_maksimum": "Denda maks RM10,000 atau penjara maks 2 tahun",
                                "boleh_kompaun": "Tutup premis S.11 serta sitaan/Buka IP",
                            }
                        ],
                        "sop_lapangan": ["Tutup kilang S.11 Akta 281 serta-merta & sita botol berlabel luput."],
                        "eksibit_wajib": ["Sampel botol kicap luput tarikh + Sijil S.90A(2)."],
                        "perangkap_kesilapan": ["Pastikan label asal tidak diubah selepas sitaan."],
                        "templat_ringkas": "Pemeriksaan kilang kicap mendapati mesin karat dan label luput tarikh tanpa MeSTI.",
                    }
                )
            )

    monkeypatch.setattr(
        router_service,
        "_genai_client",
        SimpleNamespace(interactions=_FakeInteractions(), models=_FakeModelsSeed()),
    )

    q_orig = f"kilang kicap guna mesin berkarat dan label tamat tempoh tanpa sijil MeSTI {unique_tag}, boleh sita dan tutup premis?"
    seed_resp = client.post(
        "/api/advisor/consult",
        headers=headers_x,
        json={"question": q_orig, "akta_hint": "Semua", "use_ai": True},
    )
    assert seed_resp.status_code == 200
    assert seed_resp.json()["tajuk_nasihat"] == ai_marker_title

    # Pastikan tersimpan dalam Koleksi Q&A di bawah Akta 281 sebagai jawapan AI
    qa_list_1 = client.get("/api/advisor/answered", headers=headers_y, params={"akta": "Akta 281", "q": unique_tag})
    assert qa_list_1.status_code == 200
    items_1 = qa_list_1.json()["items"]
    assert len(items_1) == 1
    assert items_1[0]["is_ai_answered"] is True
    seed_qa_id = items_1[0]["id"]

    # Pasang spy: tidak boleh memanggil Gemini apabila soalan lebih kurang sama ditanya tanpa use_ai=True
    class _ForbiddenModels:
        def generate_content(self, **kwargs):
            raise AssertionError("Tidak sepatutnya panggil Gemini apabila padan Koleksi Q&A!")

    monkeypatch.setattr(
        router_service,
        "_genai_client",
        SimpleNamespace(interactions=_FakeInteractions(), models=_ForbiddenModels()),
    )

    # Pengguna Y tanya soalan berbeza ayat tetapi maksud lebih kurang sama (use_ai=False)
    q_similar = f"kilang buat kicap ada mesin karat serta label luput tarikh tiada sijil MeSTI {unique_tag}, boleh tutup dan sita?"
    reuse_resp = client.post(
        "/api/advisor/consult",
        headers=headers_y,
        json={"question": q_similar, "akta_hint": "Semua", "use_ai": False},
    )
    assert reuse_resp.status_code == 200
    reuse_body = reuse_resp.json()
    assert reuse_body["from_qa_collection"] is True
    assert reuse_body["matched_collection_id"] == seed_qa_id
    assert reuse_body["matched_collection_similarity"] >= 62
    assert reuse_body["tajuk_nasihat"] == ai_marker_title
    assert reuse_body["ai_succeeded"] is True
    assert reuse_body["ai_attempted"] is False
    assert "Koleksi Q&A Pakar" in reuse_body["engine_used"]
    # Pastikan templat kes dipersonalisasi dengan profil Pengguna Y, BUKAN Pengguna X
    assert "PPKP Puan Siti Y" in reuse_body["draf_teks_kes_cadangan"]
    assert "KKM-TRG-Y222" in reuse_body["draf_teks_kes_cadangan"]
    assert "PPKP Encik Ahmad X" not in reuse_body["draf_teks_kes_cadangan"]

    # Koleksi Q&A tidak mewujudkan kad pendua, sebaliknya ask_count meningkat >= 2
    qa_list_2 = client.get("/api/advisor/answered", headers=headers_y, params={"akta": "Akta 281", "q": unique_tag})
    assert qa_list_2.status_code == 200
    items_2 = qa_list_2.json()["items"]
    assert len(items_2) == 1
    assert items_2[0]["ask_count"] >= 2

    # Uji pengawal polariti klinikal: PTB Smear Positif tidak boleh dipadankan ke soalan PTB Smear Negatif
    r_pos = client.post(
        "/api/advisor/consult",
        headers=headers_x,
        json={
            "question": f"pesakit tibi PTB smear positif AFB positif enggan sambung rawatan {unique_tag}",
            "akta_hint": "Akta 342",
            "use_ai": False,
        },
    )
    assert r_pos.status_code == 200
    r_neg = client.post(
        "/api/advisor/consult",
        headers=headers_y,
        json={
            "question": f"pesakit saringan tibi PTB smear negatif afb negatif enggan mula rawatan {unique_tag}",
            "akta_hint": "Akta 342",
            "use_ai": False,
        },
    )
    assert r_neg.status_code == 200
    neg_body = r_neg.json()
    assert neg_body["sesuai_buka_ip"] is False
    assert "Smear Positif" not in neg_body["tajuk_nasihat"]

    # Uji butang 'Analisa Baharu dengan AI' (use_ai=True) sentiasa memanggil Gemini segar
    fresh_title = f"Analisis AI Segar Baharu ({unique_tag})"

    class _FreshModels:
        def generate_content(self, *, model, contents, config):
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "tajuk_nasihat": fresh_title,
                        "keputusan_tindakan": "BUKA IP SEGERA & SITAAAN AKTA 281",
                        "sesuai_buka_ip": True,
                        "alasan_keputusan": "Analisa AI baharu khusus bagi keadaan mesin berkarat.",
                        "cadangan_pertuduhan": [
                            {
                                "perihal": "Premis pengilangan tidak bersih",
                                "seksyen_kesalahan": "Peraturan 11(1) PPKM 2009",
                                "seksyen_hukuman": "Peraturan 11(2) PPKM 2009",
                                "hukuman_maksimum": "Denda maks RM10,000 atau penjara 2 tahun",
                                "boleh_kompaun": "Buka IP & tutup S.11",
                            }
                        ],
                        "sop_lapangan": ["Sita mesin dan produk luput tarikh."],
                        "eksibit_wajib": ["Gambar mesin karat + Sijil S.90A."],
                        "perangkap_kesilapan": ["Rekod nombor batch produk dengan tepat."],
                        "templat_ringkas": "Analisa segar kilang kicap.",
                    }
                )
            )

    monkeypatch.setattr(
        router_service,
        "_genai_client",
        SimpleNamespace(interactions=_FakeInteractions(), models=_FreshModels()),
    )
    fresh_resp = client.post(
        "/api/advisor/consult",
        headers=headers_y,
        json={"question": q_similar, "akta_hint": "Semua", "use_ai": True},
    )
    assert fresh_resp.status_code == 200
    fresh_body = fresh_resp.json()
    assert fresh_body["from_qa_collection"] is False
    assert fresh_body["ai_attempted"] is True
    assert fresh_body["ai_succeeded"] is True
    assert fresh_body["tajuk_nasihat"] == fresh_title
    advisor_service.clear_cache()


def test_fasa5_validate_legal_output_blocks_fabricated_repealed_and_unfulfilled_elements() -> None:
    """
    FASA 5 (1): Mengesahkan validateLegalOutput() menangkap & menyekat:
    (a) Seksyen rekaan yang tidak wujud dalam statute_sections_verbatim (cth: Seksyen 999 Akta 852)
    (b) Undang-undang terbatal dalam repealed_and_blocked_provisions (cth: Peraturan 13(1) PPKHT 2004, Ordinan Darurat 2021)
    (c) Cadangan kompaun S.17(1) Akta 852 apabila unsur mandatori tidak dipenuhi (pelajar memiliki vape dalam beg sekolah tanpa bukti merokok/mengunyah/menggunakan/membeli).
    """
    headers = _get_auth_headers()

    # (a) Seksyen rekaan: Seksyen 999 Akta 852
    resp_fabricated = client.post(
        "/api/legal/validate",
        headers=headers,
        json={
            "ai_response": {
                "tajuk_nasihat": "Ujian Seksyen Rekaan",
                "keputusan_tindakan": "KELUARKAN NOTIS KOMPAUN",
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Kesalahan rekaan",
                        "seksyen_kesalahan": "Seksyen 999 Akta 852",
                        "seksyen_hukuman": "Seksyen 999(2) Akta 852",
                        "hukuman_maksimum": "Denda RM50,000",
                        "boleh_kompaun": "Boleh dikompaun",
                    }
                ],
            },
            "question_context": "Periksa kedai runcit jual rokok",
        },
    )
    assert resp_fabricated.status_code == 200
    fab_data = resp_fabricated.json()
    assert fab_data["passed"] is False
    assert any("999" in s for s in fab_data["invalid_citations"])
    assert "Amaran Sistem: Cadangan petikan undang-undang gagal pengesahan Pustaka Akta." in (
        fab_data["warning_banner"] or ""
    )

    # (b) Undang-undang yang telah dimansuhkan: Peraturan 13(1) PPKHT 2004 & Ordinan Darurat 2021
    resp_repealed = client.post(
        "/api/legal/validate",
        headers=headers,
        json={
            "ai_response": {
                "tajuk_nasihat": "Kompaun Pelajar Memiliki Rokok",
                "keputusan_tindakan": "KELUARKAN KOMPAUN PPKHT 2004",
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Orang belum dewasa memiliki hasil tembakau",
                        "seksyen_kesalahan": "Peraturan 13(1) PPKHT 2004 dan Ordinan Darurat 2021 Akta 342",
                        "seksyen_hukuman": "Peraturan 13(2) PPKHT 2004",
                    }
                ],
            },
            "question_context": "Pelajar sekolah ada rokok",
        },
    )
    assert resp_repealed.status_code == 200
    rep_data = resp_repealed.json()
    assert rep_data["passed"] is False
    assert len(rep_data["repealed_hits"]) >= 1
    assert "PPKHT 2004" in (rep_data["warning_banner"] or "")

    # (c) Unsur mandatori tidak dipenuhi: Pelajar memiliki vape di dalam beg sekolah tanpa bukti merokok/menggunakan/membeli
    resp_unfulfilled = client.post(
        "/api/legal/validate",
        headers=headers,
        json={
            "ai_response": {
                "tajuk_nasihat": "Kompaun Pelajar Simpan Vape Dalam Beg",
                "keputusan_tindakan": "KELUARKAN NOTIS KOMPAUN SEKSYEN 17(1) AKTA 852",
                "sesuai_buka_ip": False,
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Orang belum dewasa memiliki vape dalam beg sekolah",
                        "seksyen_kesalahan": "Seksyen 17(1) Akta 852",
                        "seksyen_hukuman": "Seksyen 17(2) Akta 852",
                        "hukuman_maksimum": "Denda RM500",
                        "boleh_kompaun": "Boleh dikompaun RM50",
                    }
                ],
            },
            "question_context": "Cikgu disiplin jumpa vape dalam beg sekolah pelajar semasa spotcheck, pelajar tidak menghisap atau membeli",
        },
    )
    assert resp_unfulfilled.status_code == 200
    unf_data = resp_unfulfilled.json()
    assert unf_data["passed"] is False
    assert len(unf_data["unfulfilled_element_errors"]) >= 1
    assert any("17(1)" in err for err in unf_data["unfulfilled_element_errors"])

    # Uji terus melalui /api/advisor/consult: situasi pelajar simpan vape dalam beg sekolah WAJIB menolak kompaun S.17(1)
    resp_bag_consult = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Guru disiplin rampas pod vape dijumpai dalam beg sekolah pelajar tingkatan 3 semasa spotcheck, tiada saksi nampak pelajar menghisap atau membeli. Boleh keluar kompaun Seksyen 17(1) Akta 852?",
            "akta_hint": "Akta 852",
            "use_ai": False,
        },
    )
    assert resp_bag_consult.status_code == 200
    bag_body = resp_bag_consult.json()
    assert "BUKAN KESALAHAN" in bag_body["keputusan_tindakan"].upper()
    assert "UNSUR MANDATORI TIDAK TERPENUHI" in bag_body["keputusan_tindakan"].upper()
    assert "17(1)" in bag_body["keputusan_tindakan"].upper()
    assert bag_body["sesuai_buka_ip"] is False
    evals = bag_body.get("element_evaluations") or []
    assert len(evals) >= 1
    assert any(
        el.get("status") == "TIDAK TERPENUHI"
        for ev in evals
        for el in ev.get("element_evaluations", [])
    )
    assert bag_body["legal_validation"]["passed"] is True


def test_fasa5_unindexed_statute_refuses_to_guess_and_verbatim_citations_match_100_percent() -> None:
    """
    FASA 5 (2) & (3):
    - Apabila suatu akta mempunyai total_sections_indexed == 0, sistem enggan meneka dan memulangkan
      status 'AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA'.
    - Semua teks dalam 'statutory_citations' (tab Petikan Akta) sepadan 100% aksara-demi-aksara
      dengan 'verbatim_text_bm' dalam 'statute_sections_verbatim'.
    """
    headers = _get_auth_headers()
    admin_headers = _get_dev_admin_headers()

    # 1. Daftarkan satu statut ujian dengan total_sections_indexed == 0
    reg_resp = client.post(
        "/api/legal/register-statute",
        headers=admin_headers,
        json={
            "statute_id": "AKTA_999_UJIAN",
            "official_title_bm": "Akta Kesihatan Persekitaran Ujian 2026 [Akta 999]",
            "act_number_or_pu": "Akta 999",
            "official_title_en": "Environmental Health Test Act 2026 [Act 999]",
        },
    )
    assert reg_resp.status_code == 200
    assert reg_resp.json()["statute"]["total_sections_indexed"] == 0

    # Tanya Pakar mengenai Akta 999 yang belum diindeks
    consult_unindexed = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Apakah seksyen kesalahan dan kompaun di bawah Akta 999?",
            "akta_hint": "AKTA_999_UJIAN",
            "use_ai": False,
        },
    )
    assert consult_unindexed.status_code == 200
    unindexed_body = consult_unindexed.json()
    assert "AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA" in unindexed_body["keputusan_tindakan"]
    assert unindexed_body["cadangan_pertuduhan"] == []

    # Semak juga /api/legal/sections untuk statut yang belum diindeks
    sec_unindexed = client.get(
        "/api/legal/sections",
        headers=headers,
        params={"statute_id": "AKTA_999_UJIAN"},
    )
    assert sec_unindexed.status_code == 200
    assert (
        sec_unindexed.json()["status"]
        == "AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA"
    )

    # 2. Ambil snapshot penuh statute_sections_verbatim dan sahkan 100% padanan aksara-demi-aksara
    snap_resp = client.get("/api/legal/snapshot", headers=headers)
    assert snap_resp.status_code == 200
    snap = snap_resp.json()
    verbatim_by_doc_id = {
        sec["doc_id"]: sec["verbatim_text_bm"]
        for sec in snap["statute_sections_verbatim"]
    }
    verbatim_texts_set = set(verbatim_by_doc_id.values())
    assert len(verbatim_by_doc_id) >= 35

    # Uji beberapa pertanyaan Pakar UIP merentasi Akta 852, Akta 281, Akta 154, Akta 342
    sample_queries = [
        ("Budak sekolah hisap rokok di tepi jalan", "Akta 852"),
        ("Premis restoran kotor ada lipas dan pengendali tiada suntikan tifoid", "Akta 281"),
        ("Tapak binaan ada pembiakan jentik-jentik Aedes", "Akta 154"),
        ("Pesakit Tibi smear positif ingkar perintah pengawasan Seksyen 15(1)", "Akta 342"),
    ]
    for q_text, akta_hint in sample_queries:
        r = client.post(
            "/api/advisor/consult",
            headers=headers,
            json={"question": q_text, "akta_hint": akta_hint, "use_ai": False},
        )
        assert r.status_code == 200
        body = r.json()
        citations = body.get("statutory_citations", [])
        assert len(citations) >= 1
        for cit in citations:
            doc_id = cit.get("doc_id") or cit.get("chunk_id")
            assert doc_id in verbatim_by_doc_id, f"doc_id {doc_id} tiada dalam statute_sections_verbatim"
            # Sahkan 100% aksara-demi-aksara (character-for-character)
            assert cit["text"] == verbatim_by_doc_id[doc_id]
            assert cit["text"] in verbatim_texts_set


def test_fasa5_gazette_ingestion_pipeline_and_admin_verification() -> None:
    """
    FASA 5 (4): Mengesahkan saluran paip pengekstrakan Warta (/api/legal/ingest),
    penyaringan kesalahan DRAFT_PENDING_REVIEW, dan pengesahan Admin (/api/legal/verify).
    """
    headers = _get_auth_headers()
    admin_headers = _get_dev_admin_headers()
    sample_gazette_text = (
        "BAHAGIAN I - PERMULAAN\n"
        "Seksyen 1. Tajuk ringkas dan permulaan kuat kuasa.\n"
        "(1) Akta ini bolehlah dinamakan Akta Ujian Warta 2026.\n\n"
        "BAHAGIAN II - KAWALAN KESIHATAN\n"
        "Seksyen 5. Larangan membuang sisa klinikal.\n"
        "(1) Tiada seorang pun boleh membuang sisa klinikal di tempat awam.\n"
        "(2) Mana-mana orang yang melanggar subseksyen (1) melakukan suatu kesalahan dan boleh, "
        "apabila disabitkan, didenda tidak melebihi sepuluh ribu ringgit atau dipenjara selama tempoh "
        "tidak melebihi dua tahun atau kedua-duanya.\n"
    )

    resp_ingest = client.post(
        "/api/legal/ingest",
        headers=admin_headers,
        files={
            "file": (
                "AKTA_999_UJIAN.txt",
                sample_gazette_text.encode("utf-8"),
                "text/plain",
            )
        },
        data={
            "statute_id": "AKTA_999_UJIAN",
            "official_title_bm": "Akta Ujian Warta 2026 [Akta 999]",
            "act_number_or_pu": "Akta 999",
            "verified_by_admin": "false",
        },
    )
    assert resp_ingest.status_code == 200
    ing_data = resp_ingest.json()["legal_library_ingest"]
    assert ing_data["sections_extracted"] == 2
    assert ing_data["new_offences_swept"] >= 1

    # Semak kesalahan yang disapu berada dalam status DRAFT_PENDING_REVIEW sebelum disahkan Admin
    off_resp = client.get(
        "/api/legal/offences",
        headers=headers,
        params={"statute_id": "AKTA_999_UJIAN"},
    )
    assert off_resp.status_code == 200
    swept_offences = off_resp.json()["offences"]
    assert len(swept_offences) >= 1
    draft_offence = swept_offences[0]
    assert draft_offence["verified_status"] == "DRAFT_PENDING_REVIEW"

    # Admin klik "Sahkan Warta"
    ver_resp = client.post(
        "/api/legal/verify",
        headers=admin_headers,
        json={"statute_id": "AKTA_999_UJIAN", "verified": True},
    )
    assert ver_resp.status_code == 200
    assert ver_resp.json()["updated_statutes"] >= 1

    off_resp_after = client.get(
        "/api/legal/offences",
        headers=headers,
        params={"statute_id": "AKTA_999_UJIAN"},
    )
    assert off_resp_after.status_code == 200
    assert off_resp_after.json()["offences"][0]["verified_status"] == "VERIFIED_AGC"

    # Bersihkan fail ujian sementara & override DB supaya data/akta/ dan data/legal_library/ kekal bersih
    from backend.core.config import settings
    from backend.core.database import get_uip_db
    from backend.rag.legal_engine import get_legal_library

    test_akta_file = settings.akta_dir / "AKTA_999_UJIAN.txt"
    if test_akta_file.exists():
        test_akta_file.unlink()
    get_uip_db().delete_legal_admin_override("STATUTE", "AKTA_999_UJIAN")
    get_legal_library()._bootstrap_library()


def test_predeploy_audit_draft_only_defaults_pdf_parser_and_legacy_qa_filtering() -> None:
    """
    Audit 3 perkara kritikal pra-deploy:
    1. TIADA entri hardcoded atau .txt bertanda VERIFIED_AGC / verified_by_admin=True dalam legal_engine.py & data/legal_library/*.json.
    2. Penghurai PDF (pymupdf) berfungsi untuk muat naik PDF Warta sebenar serta tersenarai dalam backend/requirements.txt & Dockerfile.
    3. Rekod lama dalam Koleksi Q&A tanpa medan `statute_library_version` diabaikan secara automatik dan tidak dipaparkan kepada pengguna.
    """
    from pathlib import Path
    import uuid
    from backend.core.database import get_uip_db
    from backend.rag.legal_engine import (
        DEFAULT_MASTER_OFFENCES_MATRIX,
        DEFAULT_STATUTES_REGISTRY_META,
        get_legal_library,
    )

    root = Path(__file__).resolve().parents[2]
    headers = _get_auth_headers()
    admin_headers = _get_dev_admin_headers()

    # --- 1. Audit semua entri hardcoded & JSON snapshots ---
    lib = get_legal_library()
    lib._bootstrap_library()

    assert all(s["verified_by_admin"] is False for s in DEFAULT_STATUTES_REGISTRY_META)
    assert all(o["verified_status"] == "DRAFT_PENDING_REVIEW" for o in DEFAULT_MASTER_OFFENCES_MATRIX)

    reg_json = json.loads((root / "data/legal_library/statutes_registry.json").read_text(encoding="utf-8"))
    off_json = json.loads((root / "data/legal_library/master_offences_matrix.json").read_text(encoding="utf-8"))
    for st in reg_json["statutes_registry"]:
        if not str(st.get("source_pdf_filename") or "").lower().endswith(".pdf"):
            assert st["verified_by_admin"] is False, f"{st['statute_id']} bukan PDF tetapi verified_by_admin=True"
    for off in off_json:
        assert off["verified_status"] == "DRAFT_PENDING_REVIEW", (
            f"{off['offence_id']} bertanda {off['verified_status']} walaupun tiada PDF Warta rasmi"
        )

    # --- 2. Sahkan penghurai PDF sebenar (pymupdf) + backend/requirements.txt + Dockerfile ---
    reqs = (root / "backend/requirements.txt").read_text(encoding="utf-8").lower()
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "pymupdf" in reqs
    assert "python-multipart" in reqs
    assert "COPY backend/requirements.txt" in dockerfile
    assert "COPY scripts/" not in dockerfile
    assert "COPY data/legal_library/" in dockerfile
    assert "import pymupdf" in dockerfile

    # Jana fail PDF Warta ujian menggunakan PyMuPDF dan muat naik ke /api/legal/ingest
    pdf_doc = fitz.open()
    page = pdf_doc.new_page()
    page.insert_text(
        (50, 72),
        "BAHAGIAN I - PERMULAAN\n"
        "Seksyen 1. Tajuk ringkas.\n"
        "(1) Akta ini dinamakan Akta Ujian PDF Warta 2026.\n\n"
        "BAHAGIAN II - KESALAHAN\n"
        "Seksyen 8. Larangan pencemaran air.\n"
        "(1) Mana-mana orang yang mencemarkan air melakukan suatu kesalahan dan boleh didenda RM5000.\n",
    )
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    resp_pdf = client.post(
        "/api/legal/ingest",
        headers=admin_headers,
        files={"file": ("AKTA_998_PDF.pdf", pdf_bytes, "application/pdf")},
        data={
            "statute_id": "AKTA_998_PDF",
            "official_title_bm": "Akta Ujian PDF Warta 2026 [Akta 998]",
            "act_number_or_pu": "Akta 998",
            "verified_by_admin": "false",
        },
    )
    assert resp_pdf.status_code == 200
    pdf_ing = resp_pdf.json()["legal_library_ingest"]
    assert pdf_ing["sections_extracted"] >= 2
    assert pdf_ing["verified_by_admin"] is False

    # Bersihkan fail PDF ujian sementara
    test_pdf_file = root / "data/akta/AKTA_998_PDF.pdf"
    if test_pdf_file.exists():
        test_pdf_file.unlink()
    lib._bootstrap_library()

    # --- 3. Sahkan rekod lama Koleksi Q&A tanpa `statute_library_version` diabaikan secara automatik ---
    db = get_uip_db()
    legacy_tag = f"legacynover{uuid.uuid4().hex[:6]}"
    legacy_id = f"arc-legacy-{uuid.uuid4().hex[:8]}"
    legacy_analysis = {
        "scenario_id": "legacy_pre_v2",
        "akta_disyorkan": "Akta 852",
        "tajuk_nasihat": f"Jawapan Lama Pra-V2 Tanpa Versi ({legacy_tag})",
        "keputusan_tindakan": "KOMPAUN LAMA PPKHT 2004",
        "sesuai_buka_ip": False,
        "alasan_keputusan": "Jawapan lama sebelum rombakan Closed-Book.",
        "cadangan_pertuduhan": [
            {
                "perihal": "Kesalahan lama",
                "seksyen_kesalahan": "Peraturan 13(1) PPKHT 2004",
                "seksyen_hukuman": "Peraturan 13(2) PPKHT 2004",
                "hukuman_maksimum": "RM1,000",
                "boleh_kompaun": "Kompaun RM50",
            }
        ],
        "sop_lapangan": ["Langkah lama 1", "Langkah lama 2"],
        "eksibit_wajib": ["Eksibit lama"],
        "perangkap_kesilapan": [],
        "templat_ringkas": "Templat lama",
        "ai_succeeded": True,
        # SENGAJA TIADA medan `statute_library_version`
    }

    with db._connect() as conn:
        conn.execute(
            """
            INSERT INTO dev_archive_records (
                id, category, action_type, endpoint, user_email, user_name,
                akta_utama, title, preview_text, redacted_input_text,
                redacted_response_text, request_json, redacted_analysis_json,
                model_used, is_cloud_api, status_summary, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                legacy_id,
                "ADVISOR_QA",
                "TANYA_PAKAR_UIP",
                "/api/advisor/consult",
                "legacy@moh.gov.my",
                "Pegawai Lama",
                "Akta 852",
                f"Soalan Lama {legacy_tag}",
                f"Soalan Lama {legacy_tag}",
                f"pelajar sekolah bawa vape dalam beg {legacy_tag} boleh kompaun?",
                "Jawapan lama",
                json.dumps({"question": f"pelajar sekolah bawa vape dalam beg {legacy_tag} boleh kompaun?"}),
                json.dumps(legacy_analysis, ensure_ascii=False),
                "gemini-legacy",
                1,
                "KOMPAUN LAMA",
                "2025-01-01 08:00:00",
            ),
        )
        conn.commit()

    # 3a. list_advisor_answered_questions & endpoint /api/advisor/answered WAJIB mengabaikan rekod lama ini
    resp_answered = client.get(
        "/api/advisor/answered",
        headers=headers,
        params={"q": legacy_tag},
    )
    assert resp_answered.status_code == 200
    assert resp_answered.json()["items"] == []

    # 3b. find_similar_answered_question WAJIB tidak memetik semula rekod lama ini
    sim_match = db.find_similar_answered_question(
        f"pelajar sekolah bawa vape dalam beg {legacy_tag} boleh kompaun?"
    )
    assert sim_match is None

    # 3c. _init_schema() (simulasi restart/deploy ke produksi) WAJIB menandakan rekod lama itu sebagai TANYA_PAKAR_UIP_STALE
    db._init_schema()
    with db._connect() as conn:
        row = conn.execute(
            "SELECT action_type FROM dev_archive_records WHERE id = ?",
            (legacy_id,),
        ).fetchone()
    assert row is not None
    assert row["action_type"] == "TANYA_PAKAR_UIP_STALE"


def test_official_agc_gazette_pdfs_installed_and_indexed_verbatim() -> None:
    """
    Sahkan kesemua 24 fail PDF Warta Kerajaan Rasmi (16 teras KKM + 8 pelengkap & rujukan silang AGC/KKM)
    wujud dalam data/akta/, sepadan hash SHA-256 dengan SUMBER_WARTA_AGC.json,
    diindeks 100% verbatim tanpa unindexed_statutes, serta mengandungi teks sahih utama.
    """
    import hashlib
    from pathlib import Path
    from backend.rag.legal_engine import get_legal_library

    root = Path(__file__).resolve().parents[2]
    akta_dir = root / "data/akta"
    manifest = json.loads((akta_dir / "SUMBER_WARTA_AGC.json").read_text(encoding="utf-8"))
    docs = manifest["documents"]
    assert len(docs) == 24

    lib = get_legal_library()
    report = lib.get_coverage_audit_report()
    assert report["unindexed_statutes"] == []
    assert report["active_statutes_count"] >= 24
    assert report["total_verbatim_sections"] >= 2200

    reg_by_id = {st["statute_id"]: st for st in report["statutes_registry"]}
    for item in docs:
        pdf_path = akta_dir / item["filename"]
        assert pdf_path.exists(), f"Fail PDF rasmi hilang: {item['filename']}"
        actual_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        assert actual_sha == item["sha256"], f"Hash SHA-256 tidak sepadan bagi {item['filename']}"
        st = reg_by_id[item["statute_id"]]
        assert st["source_pdf_filename"] == item["filename"]
        assert st["source_pdf_hash"] == item["sha256"]
        assert st["total_sections_indexed"] > 0
        assert st["verified_by_admin"] is False

    secs_by_id = {s["doc_id"]: s["verbatim_text_bm"] for s in lib.statute_sections_verbatim}
    expected_snippets = {
        "AKTA_852__S17": "orang belum dewasa",
        "AKTA_852__S24": "perakuan pemberian kuasa",
        "AKTA_852__S48": "mengkompaun",
        "AKTA_852__S49": "pertubuhan perbadanan",
        "AKTA_852_PERATURAN_KOMPAUN_2024__P2": "Jadual Pertama",
        "AKTA_281__S13B": "diadukkan",
        "PPKM_2009__P31": "vaksin",
        "PPKM_2009__P34": "perosak",
        "PPM_1985__P14": "penandaan tarikh",
        "AKTA_154__S13": "serangga pembawa penyakit",
        "AKTA_342__S22": "menghalang",
        "AKTA_342_PERATURAN_KOMPAUN_2025__P2": "Jadual Pertama",
        "AKTA_593__S112": "police investigation",
        "AKTA_56__S73AA": "criminal",
        "AKTA_56__S90A": "computer",
        "AKTA_56__S114A": "publication",
        "AKTA_611__S83": "kanak-kanak",
    }
    for doc_id, needle in expected_snippets.items():
        assert doc_id in secs_by_id, f"Seksyen kritikal hilang: {doc_id}"
        normalized_text = " ".join(secs_by_id[doc_id].lower().split())
        assert needle.lower() in normalized_text, (
            f"Teks sahih '{needle}' tidak ditemui dalam {doc_id}"
        )

    # Sahkan sapuan penuh master_offences_matrix jauh melebihi 25 rekod teras & semua pautan doc_id sah
    assert len(lib.master_offences_matrix) >= 80
    seen_off_ids: set[str] = set()
    for off in lib.master_offences_matrix:
        oid = off["offence_id"]
        assert oid not in seen_off_ids, f"Duplikasi offence_id ditemui: {oid}"
        seen_off_ids.add(oid)
        doc_ids = off.get("source_section_doc_ids") or []
        assert len(doc_ids) >= 1, f"{oid} tiada source_section_doc_ids"
        for did in doc_ids:
            assert did in secs_by_id, f"{oid} memautkan doc_id tidak wujud: {did}"


def test_amendment_companions_auto_inject_akta342_and_akta281_amendments() -> None:
    """
    Sahkan pautan wajib AMENDMENT_COMPANIONS:
    - Pertanyaan berkaitan kompaun/denda Akta 342 secara automatik menarik konteks AKTA_342_PINDAAN_2025
      (Akta A1742) dan AKTA_342_PERATURAN_KOMPAUN_2025 (P.U.(A) 139/2025) beserta arahan keras pindaan 2025.
    - Pertanyaan berkaitan Akta 281 secara automatik menarik konteks AKTA_281_PINDAAN_2024 (Akta A1702).
    """
    from backend.rag.legal_engine import get_legal_library

    lib = get_legal_library()
    headers = _get_auth_headers()

    g342 = lib.search_closed_book_grounding(
        "Berapa had kompaun dan denda maksimum bagi kesalahan di bawah Akta 342 sekarang?",
        akta_hint="Akta 342",
    )
    assert "AKTA_342_PINDAAN_2025" in g342["amendment_companions_applied"]
    assert "AKTA_342_PERATURAN_KOMPAUN_2025" in g342["amendment_companions_applied"]
    v342_sids = {v["statute_id"] for v in g342["verbatim_sections"]}
    assert "AKTA_342_PINDAAN_2025" in v342_sids
    assert "AKTA_342_PERATURAN_KOMPAUN_2025" in v342_sids
    assert "ARAHAN KERAS PINDAAN STATUTORI" in g342["statutory_context_block"]
    assert "RM5,000" in g342["statutory_context_block"]
    assert "139/2025" in g342["statutory_context_block"]

    # Semak juga melalui endpoint /api/advisor/consult
    resp_342 = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Berapa had kompaun individu dan syarikat serta penalti am Seksyen 24 Akta 342 terkini?",
            "akta_hint": "Akta 342",
            "use_ai": False,
        },
    )
    assert resp_342.status_code == 200
    body_342 = resp_342.json()
    assert "AKTA_342_PINDAAN_2025" in (body_342.get("amendment_companions_applied") or [])
    assert "AKTA_342_PERATURAN_KOMPAUN_2025" in (body_342.get("amendment_companions_applied") or [])
    cit_sids = {c.get("statute_id") for c in (body_342.get("statutory_citations") or [])}
    assert "AKTA_342_PINDAAN_2025" in cit_sids
    assert "AKTA_342_PERATURAN_KOMPAUN_2025" in cit_sids

    # Semak pautan Akta 281 <-> Akta A1702
    g281 = lib.search_closed_book_grounding(
        "Apakah pindaan terkini pada Seksyen 2 dan Seksyen 34 Akta Makanan 1983 (Akta 281)?",
        akta_hint="Akta 281",
    )
    assert "AKTA_281_PINDAAN_2024" in g281["amendment_companions_applied"]
    assert any(v["statute_id"] == "AKTA_281_PINDAAN_2024" for v in g281["verbatim_sections"])


def test_admin_verification_and_trap_edits_persist_across_library_restart() -> None:
    """
    Sahkan ketahanan Cloud Run:
    Status VERIFIED_AGC dan suntingan explicit_exclusions_and_traps yang disimpan Admin
    disimpan ke pangkalan data kekal (SQLite/PostgreSQL) dan kekal utuh walaupun
    ClosedBookLegalLibrary dimulakan semula atau _bootstrap_library(force_rebuild=True) dijalankan.
    """
    from backend.core.database import get_uip_db
    from backend.rag.legal_engine import ClosedBookLegalLibrary, get_legal_library

    admin_headers = _get_dev_admin_headers()
    db = get_uip_db()
    lib = get_legal_library()
    custom_trap = "UJIAN KETAHANAN CLOUD RUN: Pastikan sampel larva disahkan oleh Pegawai Entomologi KKM."

    try:
        # 1. Admin sahkan AKTA_154 sebagai VERIFIED_AGC
        ver_resp = client.post(
            "/api/legal/verify",
            headers=admin_headers,
            json={"statute_id": "AKTA_154", "verified": True},
        )
        assert ver_resp.status_code == 200
        assert ver_resp.json()["updated_statutes"] == 1
        assert ver_resp.json()["persisted_to_db"] is True

        # 2. Admin sunting explicit_exclusions_and_traps pada AKTA_154_S13_1
        orig_off = next(o for o in lib.master_offences_matrix if o["offence_id"] == "AKTA_154_S13_1")
        orig_traps = list(orig_off.get("explicit_exclusions_and_traps") or [])
        upd_resp = client.put(
            "/api/legal/offences/AKTA_154_S13_1",
            headers=admin_headers,
            json={"explicit_exclusions_and_traps": orig_traps + [custom_trap]},
        )
        assert upd_resp.status_code == 200

        # 3. Simulasi restart kontena Cloud Run: bina instans baharu + force_rebuild=True
        fresh_lib = ClosedBookLegalLibrary()
        fresh_lib._bootstrap_library(force_rebuild=True)

        ak154_reg = next(r for r in fresh_lib.statutes_registry if r["statute_id"] == "AKTA_154")
        assert ak154_reg["verified_by_admin"] is True
        assert ak154_reg.get("verified_at")

        ak154_offs = [o for o in fresh_lib.master_offences_matrix if o["statute_id"] == "AKTA_154"]
        assert len(ak154_offs) >= 3
        assert all(o["verified_status"] == "VERIFIED_AGC" for o in ak154_offs)

        ak154_s13 = next(o for o in ak154_offs if o["offence_id"] == "AKTA_154_S13_1")
        assert custom_trap in (ak154_s13.get("explicit_exclusions_and_traps") or [])
    finally:
        # Bersihkan override ujian supaya snapshot lalai kekal bersih (DRAFT_PENDING_REVIEW)
        db.delete_legal_admin_override("STATUTE", "AKTA_154")
        db.delete_legal_admin_override("OFFENCE", "AKTA_154_S13_1")
        lib._bootstrap_library(force_rebuild=True)


def test_two_branch_advisor_vape_checking_bag_vs_smoking_and_corrupt_cache_purge() -> None:
    """
    Sahkan Rombakan Aliran Keputusan 2-Cabang & 4 Pembaikan Pepijat Kritikal:
    1. Cabang A (`TIADA_KESALAHAN`): 'Guru maklum PPKP ada pelajar memiliki vape semasa checking bag'
       - status_kesalahan == 'TIADA_KESALAHAN'
       - Terangkan sebab tidak menyalahi S.17(1) Akta 852
       - Cadangkan langkah susulan (serah sekolah/KPM + bukti tambahan S.13(1) / S.13(3))
       - TIADA Seksyen 2 (Tafsiran) / Akta 171 / Akta 281 / PPKM 2009 / unsur palsu TERPENUHI
    2. Cabang B (`ADA_KESALAHAN`): 'Guru tangkap pelajar sedang hisap vape dalam tandas sekolah'
       - status_kesalahan == 'ADA_KESALAHAN'
       - Punca Kuasa lengkap: Seksyen 17(1) Akta 852 + peringatan Akta 611
       - Cadangan tindakan segera, SOP lapangan bernombor, barang bukti wajib, dan teks verbatim sah
       - TIADA Akta 171 / PPKM 2009 / Seksyen 2 (Tafsiran)
    3. Sekat & Bersihkan Cache Rosak:
       - Rekod lama/rosak 'Seksyen 2 — Tafsiran' / 'rag_custom_query' disorok daripada Koleksi Q&A
         dan dipadamkan dari DB semasa startup (`_init_schema()`).
    """
    import uuid
    from backend.core.database import get_uip_db

    headers = _get_auth_headers()
    db = get_uip_db()

    # ------------------------------------------------------------------
    # CABANG A: TIADA_KESALAHAN (Pelajar memiliki vape semasa checking bag)
    # ------------------------------------------------------------------
    resp_bag = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Guru maklum PPKP ada pelajar memiliki vape semasa checking bag",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    assert resp_bag.status_code == 200
    bag = resp_bag.json()
    assert bag["status_kesalahan"] == "TIADA_KESALAHAN"
    assert bag["tajuk_nasihat"] == "TIADA KESALAHAN DI BAWAH AKTA 852"
    assert bag["sesuai_buka_ip"] is False
    assert bag["cadangan_pertuduhan"] == []
    assert bag["ringkasan_keputusan"]
    assert "17(1)" in (bag.get("sebab_tidak_menyalahi") or "")
    assert "PPKHT 2004" in (bag.get("sebab_tidak_menyalahi") or "")

    follow_ups_text = " ".join(bag.get("langkah_susulan_ppkp") or [])
    assert "sekolah" in follow_ups_text.lower() or "kpm" in follow_ups_text.lower()
    assert "13(1)" in follow_ups_text
    assert "13(3)" in follow_ups_text

    # Pastikan TIADA Akta 171 / Akta 281 / PPKM 2009 / Seksyen 2 (Tafsiran) bocor ke respons
    bag_serialized = json.dumps(bag, ensure_ascii=False)
    assert "Akta 171" not in bag_serialized
    assert "PPKM 2009" not in bag_serialized
    assert "PPKM_2009" not in bag_serialized
    assert "Akta 281" not in bag_serialized
    for cit in bag.get("statutory_citations") or []:
        assert "tafsiran" not in str(cit.get("section") or "").lower()
        assert str(cit.get("statute_id") or "").startswith(("AKTA_852", "AKTA_611"))

    # Penilaian unsur mesti 1-2 seksyen Akta 852 relevan sahaja dan TIADA unsur palsu TERPENUHI
    bag_evals = bag.get("element_evaluations") or []
    assert 1 <= len(bag_evals) <= 2
    for ev in bag_evals:
        assert str(ev.get("offence_id") or "").startswith("AKTA_852")
        assert ev.get("action_blocked") is True
        assert ev.get("all_elements_satisfied") is False
        assert any(
            el.get("status") == "TIDAK TERPENUHI"
            for el in (ev.get("element_evaluations") or [])
        )
        assert not any(
            el.get("status") == "TERPENUHI"
            for el in (ev.get("element_evaluations") or [])
        )
    assert bag["legal_validation"]["passed"] is True

    # ------------------------------------------------------------------
    # CABANG B: ADA_KESALAHAN (Pelajar ditangkap sedang hisap vape)
    # ------------------------------------------------------------------
    resp_smoke = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Guru tangkap pelajar sedang hisap vape dalam tandas sekolah",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    assert resp_smoke.status_code == 200
    smoke = resp_smoke.json()
    assert smoke["status_kesalahan"] == "ADA_KESALAHAN"
    assert smoke["akta_disyorkan"] == "Akta 852"

    punca = smoke.get("punca_kuasa") or {}
    assert "17(1)" in str(punca.get("seksyen_kesalahan") or "")
    assert "852" in str(punca.get("seksyen_kesalahan") or "")
    assert "17(2)" in str(punca.get("seksyen_hukuman") or "")
    assert punca.get("kuasa_penguatkuasaan")
    assert "Akta 611" in str(punca.get("peringatan_akta_611") or "")

    assert smoke.get("ringkasan_keputusan")
    assert len(smoke.get("sop_lapangan") or []) >= 4
    assert len(smoke.get("eksibit_wajib") or []) >= 3
    assert len(smoke.get("cadangan_pertuduhan") or []) >= 1
    assert any("17(1)" in c.get("seksyen_kesalahan", "") for c in smoke["cadangan_pertuduhan"])

    # Pastikan TIADA Akta 171 / Akta 281 / PPKM 2009 / Seksyen 2 (Tafsiran) dalam jawapan vape
    smoke_serialized = json.dumps(smoke, ensure_ascii=False)
    assert "Akta 171" not in smoke_serialized
    assert "PPKM 2009" not in smoke_serialized
    assert "PPKM_2009" not in smoke_serialized
    assert "Akta 281" not in smoke_serialized
    smoke_doc_ids = {c.get("doc_id") for c in (smoke.get("statutory_citations") or [])}
    assert "AKTA_852__S17" in smoke_doc_ids
    assert "AKTA_611__S83" in smoke_doc_ids
    for cit in smoke.get("statutory_citations") or []:
        assert "tafsiran" not in str(cit.get("section") or "").lower()
    assert smoke["legal_validation"]["passed"] is True

    # Pastikan cache Q&A tidak mencampurkan soalan memiliki vape dengan soalan hisap vape
    assert smoke.get("matched_collection_id") != bag.get("matched_collection_id") or (
        smoke.get("from_qa_collection") is False
    )

    # ------------------------------------------------------------------
    # SEMAKAN PEMBERSIHAN CACHE ROSAK ('Seksyen 2 — Tafsiran')
    # ------------------------------------------------------------------
    corrupt_tag = f"corruptsec2{uuid.uuid4().hex[:6]}"
    corrupt_id = f"arc-corrupt-{uuid.uuid4().hex[:8]}"
    corrupt_analysis = {
        "scenario_id": "rag_custom_query",
        "akta_disyorkan": "Akta 852",
        "tajuk_nasihat": f"Rujukan Statutori UIP Mengikut Situasi Soalan ({corrupt_tag})",
        "keputusan_tindakan": "SEMAK AKTA",
        "sesuai_buka_ip": False,
        "alasan_keputusan": "Fallback rosak.",
        "cadangan_pertuduhan": [
            {
                "perihal": "Tafsiran",
                "seksyen_kesalahan": "Seksyen 2 — Tafsiran",
                "seksyen_hukuman": "Seksyen 2",
                "hukuman_maksimum": "-",
                "boleh_kompaun": "-",
            }
        ],
        "sop_lapangan": ["Langkah 1"],
        "eksibit_wajib": ["Bukti 1"],
        "perangkap_kesilapan": [],
        "templat_ringkas": "",
        "statute_library_version": "2.5.0-closed-book-agc-pdf",
        "is_fallback_response": True,
    }
    with db._connect() as conn:
        conn.execute(
            """
            INSERT INTO dev_archive_records (
                id, category, action_type, endpoint, user_email, user_name,
                akta_utama, title, preview_text, redacted_input_text,
                redacted_response_text, request_json, redacted_analysis_json,
                model_used, is_cloud_api, status_summary, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                corrupt_id,
                "ADVISOR_QA",
                "TANYA_PAKAR_UIP",
                "/api/advisor/consult",
                "corrupt@moh.gov.my",
                "Pegawai Ujian",
                "Akta 852",
                f"Soalan Rosak {corrupt_tag}",
                f"Soalan Rosak {corrupt_tag}",
                f"pelajar memiliki vape {corrupt_tag}",
                "Seksyen 2 — Tafsiran",
                json.dumps({"question": f"pelajar memiliki vape {corrupt_tag}"}),
                json.dumps(corrupt_analysis, ensure_ascii=False),
                "rag-fallback",
                0,
                "FALLBACK",
                "2026-01-01 08:00:00",
            ),
        )
        conn.commit()

    # 1. Endpoint /api/advisor/answered WAJIB menyembunyikan rekod rosak ini serta-merta
    ans_check = client.get("/api/advisor/answered", headers=headers, params={"q": corrupt_tag})
    assert ans_check.status_code == 200
    assert ans_check.json()["items"] == []

    # 2. _init_schema() (startup produksi) WAJIB memadamkan rekod rosak dari DB
    db._init_schema()
    with db._connect() as conn:
        remaining = conn.execute(
            "SELECT COUNT(*) AS cnt FROM dev_archive_records WHERE id = ?",
            (corrupt_id,),
        ).fetchone()
    assert int(remaining["cnt"]) == 0


def test_five_expert_audit_remediations_security_legal_compound_and_docx() -> None:
    import uuid
    from docx import Document as DocxDocument
    from backend.rag.legal_engine import INITIAL_STATUTE_LIBRARY_VERSION, validate_legal_output

    # ------------------------------------------------------------------
    # 1. KESELAMATAN: IDOR ISOLATION, SETTINGS MASKING & OFFICER LOCKING
    # ------------------------------------------------------------------
    tag = uuid.uuid4().hex[:6]
    reg_a = client.post(
        "/api/auth/register",
        json={
            "email": f"ppkp.idor.a.{tag}@moh.gov.my",
            "password": "IdorTest#2026A",
            "full_name": "PPKP Ahmad Faizal bin Ramli",
            "grade": "U5",
            "kkm_authority_card_no": "KKM-TRG-A101",
            "district_pkd": "Pejabat Kesihatan Daerah Kuala Nerus",
        },
    )
    reg_b = client.post(
        "/api/auth/register",
        json={
            "email": f"ppkp.idor.b.{tag}@moh.gov.my",
            "password": "IdorTest#2026B",
            "full_name": "PPKP Siti Hajar binti Yusof",
            "grade": "U6",
            "kkm_authority_card_no": "KKM-TRG-B202",
            "district_pkd": "Pejabat Kesihatan Daerah Kuala Nerus",
        },
    )
    assert reg_a.status_code == 200 and reg_b.status_code == 200
    headers_a = {"Authorization": f"Bearer {reg_a.json()['token']}"}
    headers_b = {"Authorization": f"Bearer {reg_b.json()['token']}"}

    private_case_id = f"kes-private-{tag}"
    create_a = client.post(
        "/api/cases",
        headers=headers_a,
        json={
            "id": private_case_id,
            "no_ip": f"PKDKN/UIP/852/2026/{tag}",
            "tajuk": "Kes Sulit Pengguna A",
            "akta_utama": "Akta 852",
            "workflow": "ip_builder",
            "status": "Draf",
            "case_text": "Fakta kes sulit pengguna A.",
        },
    )
    assert create_a.status_code == 200

    # Pengguna A nampak kes sendiri; Pengguna B TIDAK nampak kes Pengguna A tetapi masih nampak kes contoh
    list_a_ids = {c["id"] for c in client.get("/api/cases", headers=headers_a).json()["cases"]}
    list_b_ids = {c["id"] for c in client.get("/api/cases", headers=headers_b).json()["cases"]}
    assert private_case_id in list_a_ids
    assert private_case_id not in list_b_ids
    assert any(cid.startswith("kes-akta-") for cid in list_b_ids)

    # Pengguna B disekat 403 daripada menulis ganti atau memadam kes Pengguna A
    overwrite_b = client.post(
        "/api/cases",
        headers=headers_b,
        json={
            "id": private_case_id,
            "no_ip": f"PKDKN/UIP/852/2026/{tag}",
            "tajuk": "Cubaan Rampas Kes A",
            "akta_utama": "Akta 852",
        },
    )
    assert overwrite_b.status_code == 403

    delete_b = client.delete(f"/api/cases/{private_case_id}", headers=headers_b)
    assert delete_b.status_code == 403

    # Pengguna A boleh memadam kes miliknya sendiri
    assert client.delete(f"/api/cases/{private_case_id}", headers=headers_a).status_code == 200

    # Pegawai bukan admin tidak menerima masked_gemini_api_key pada /api/settings
    settings_non_admin = client.get("/api/settings", headers=headers_a)
    assert settings_non_admin.status_code == 200
    assert settings_non_admin.json().get("masked_gemini_api_key", "") == ""

    # Identiti pegawai dalam /api/generate-draft WAJIB menggunakan profil sesi sah (bukan payload palsu)
    spoof_draft = client.post(
        "/api/generate-draft",
        headers=headers_a,
        json={
            "case_text": "Tarikh Kejadian: 18 November 2026\nNama Premis: Kedai Runcit Nerus\nKesalahan: pamer vape secara terbuka.",
            "akta_utama": "Akta 852",
            "workflow": "ip_builder",
            "use_ollama": False,
            "officer_profile": {
                "full_name": "PEGAWAI PALSU",
                "kkm_authority_card_no": "PALSU-999",
            },
        },
    )
    assert spoof_draft.status_code == 200
    draft_dump = json.dumps(spoof_draft.json(), ensure_ascii=False)
    assert "PEGAWAI PALSU" not in draft_dump
    assert "PPKP Ahmad Faizal bin Ramli" in draft_dump

    # ------------------------------------------------------------------
    # 2. KETEPATAN UNDANG-UNDANG (v2.6.0, AKTA A1742, AKTA 852 S.10/S.13(3))
    # ------------------------------------------------------------------
    status_res = client.get("/api/status").json()
    assert status_res["statute_library_version"] == "2.6.0-closed-book-agc-pdf"
    assert INITIAL_STATUTE_LIBRARY_VERSION == "2.6.0-closed-book-agc-pdf"

    snap = client.get("/api/legal/snapshot", headers=headers_a).json()
    offence_by_id = {o["offence_id"]: o for o in snap["master_offences_matrix"]}
    assert "AKTA_852_S13_3" in offence_by_id
    assert "AKTA_342_S22_B" in offence_by_id
    s24_text = json.dumps(offence_by_id["AKTA_342_S22_B"], ensure_ascii=False)
    assert "10,000" in s24_text or "10000" in s24_text
    assert "100,000" in s24_text or "100000" in s24_text
    assert "AKTA_852_S10_1" in offence_by_id
    assert offence_by_id["AKTA_852_S10_1"]["compound_info"]["is_compoundable"] is False

    # Seksyen palsu pada Akta 852 WAJIB ditolak oleh validate_legal_output
    fake_check = validate_legal_output(
        {
            "akta_disyorkan": "Akta 852",
            "cadangan_pertuduhan": [
                {
                    "perihal": "Kesalahan palsu",
                    "seksyen_kesalahan": "Seksyen 99 Akta 852",
                    "seksyen_hukuman": "Seksyen 99(2) Akta 852",
                    "hukuman_maksimum": "RM 50,000",
                    "boleh_kompaun": "Boleh Kompaun",
                }
            ],
        },
        snap,
        question_context="Ujian seksyen palsu Akta 852",
    )
    assert fake_check["passed"] is False
    assert len(fake_check["invalid_citations"]) >= 1

    # Senario kedai pamer vape: TIDAK boleh kompaun + sitaan S.49 + hukuman S.10(2)(a)/(b)
    pamer_res = client.post(
        "/api/advisor/consult",
        headers=headers_a,
        json={
            "question": "Kedai pamer vape secara terbuka di kaunter",
            "akta_hint": "Akta 852",
            "use_ai": False,
        },
    )
    assert pamer_res.status_code == 200
    pamer = pamer_res.json()
    assert pamer["status_kesalahan"] == "ADA_KESALAHAN"
    assert pamer["punca_kuasa"]["boleh_kompaun_flag"] is False
    pamer_dump = json.dumps(pamer, ensure_ascii=False)
    assert "49" in pamer_dump
    assert "10(2)(a)" in pamer_dump and "10(2)(b)" in pamer_dump

    # ------------------------------------------------------------------
    # 3. PENYEMAK NOTIS KOMPAUN (TIDAK BOLEH KOMPAUN, TEMPOH, PASPORT, OBD)
    # ------------------------------------------------------------------
    base_comp = {
        "no_notis": "KKM/852/2026/001",
        "nama_penerima": "Zulkifli bin Hassan",
        "no_kp": "850410-11-5011",
        "nama_premis": "Restoran Pantai Nerus",
        "alamat_kejadian": "Lot 12, Kg. Tok Jembal, 21300 Kuala Nerus, Terengganu",
        "no_ssm": "202101034892",
        "tarikh_masa": "18/11/2026 jam 10:30 pagi",
        "kesalahan_ringkas": "Menghisap rokok di kawasan makan larangan merokok",
        "pegawai_pengeluar": "PPKP Ahmad Faizal bin Ramli",
        "no_kad_kuasa": "KKM-TRG-A101",
    }

    # a) Seksyen 10(1) Akta 852 & Seksyen 13(1) Akta 281 tidak boleh dikompaun -> GAGAL pada K06
    nc_852 = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "peruntukan_undang": "Seksyen 10(1) Akta 852", "amaun_kompaun_rm": "RM 500", "tempoh_bayaran": "30 hari"},
    ).json()
    assert nc_852["counts"]["GAGAL"] >= 1
    assert any(c["code"] == "K06" and c["status"] == "GAGAL" for c in nc_852["checks"])

    nc_281 = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "peruntukan_undang": "Seksyen 13(1) Akta 281", "amaun_kompaun_rm": "RM 500", "tempoh_bayaran": "14 hari"},
    ).json()
    assert nc_281["counts"]["GAGAL"] >= 1
    assert any(c["code"] == "K06" and c["status"] == "GAGAL" for c in nc_281["checks"])

    # b) Tempoh bayaran salah (30 hari pada Akta 154; 14 hari pada Akta 852) -> GAGAL pada K08
    bad_win_154 = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "peruntukan_undang": "Seksyen 13(1) Akta 154", "amaun_kompaun_rm": "RM 500", "tempoh_bayaran": "30 hari"},
    ).json()
    assert any(c["code"] == "K08" and c["status"] == "GAGAL" for c in bad_win_154["checks"])

    bad_win_852 = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "peruntukan_undang": "Seksyen 16(2) Akta 852", "amaun_kompaun_rm": "RM 250", "tempoh_bayaran": "14 hari"},
    ).json()
    assert any(c["code"] == "K08" and c["status"] == "GAGAL" for c in bad_win_852["checks"])

    # c) Amaun julat ("RM 250 - RM 500") -> GAGAL pada K08
    range_amt = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "peruntukan_undang": "Seksyen 16(2) Akta 852", "amaun_kompaun_rm": "RM 250 - RM 500", "tempoh_bayaran": "30 hari"},
    ).json()
    assert any(c["code"] == "K08" and c["status"] == "GAGAL" for c in range_amt["checks"])

    # d) Pasport sah diterima (K02 LULUS) & MyKad OBD (<18 tahun) pada S.16(2) Akta 852 ditolak (GAGAL pada K06)
    passport_ok = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "nama_penerima": "Rahman Hossain", "no_kp": "A54321987", "peruntukan_undang": "Seksyen 16(2) Akta 852", "amaun_kompaun_rm": "RM 250", "tempoh_bayaran": "30 hari"},
    ).json()
    assert any(c["code"] == "K02" and c["status"] == "LULUS" for c in passport_ok["checks"])

    obd_mismatch = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "nama_penerima": "Pelajar Bawah Umur", "no_kp": "120515-11-5011", "peruntukan_undang": "Seksyen 16(2) Akta 852", "amaun_kompaun_rm": "RM 250", "tempoh_bayaran": "30 hari"},
    ).json()
    assert obd_mismatch["counts"]["GAGAL"] >= 1
    assert any(c["code"] == "K06" and c["status"] == "GAGAL" for c in obd_mismatch["checks"])

    # e) Akta 342 memaparkan Seksyen 25 Akta 342 [P.U. (A) 139/2025]
    akta342_comp = client.post(
        "/api/check-compound",
        headers=headers_a,
        json={**base_comp, "peruntukan_undang": "Seksyen 22(b) Akta 342", "amaun_kompaun_rm": "RM 1000", "tempoh_bayaran": "14 hari"},
    ).json()
    assert "P.U. (A) 139/2025" in akta342_comp["peruntukan_kompaun"]

    # ------------------------------------------------------------------
    # 4. PENJANA DOKUMEN WORD (.DOCX): INDEKS 7 BAHAGIAN (A-G) & BAHASA RASMI
    # ------------------------------------------------------------------
    full_docx_res = client.post(
        "/api/export-docx",
        headers=headers_a,
        json={"doc_type": "pakej_ip_lengkap", "payload": spoof_draft.json()},
    )
    assert full_docx_res.status_code == 200
    doc = DocxDocument(io.BytesIO(full_docx_res.content))
    full_text_parts = [p.text for p in doc.paragraphs]
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                full_text_parts.append(cell.text)
    full_docx_text = "\n".join(full_text_parts)
    for part_letter in ["Bahagian A", "Bahagian B", "Bahagian C", "Bahagian D", "Bahagian E", "Bahagian F", "Bahagian G"]:
        assert part_letter in full_docx_text, f"Missing {part_letter} in Indeks Fail IP"
    assert "Bahagian H" not in full_docx_text
    assert "PERMOHONAN IZIN MENDAKWA (KEIZINAN PENDAKWA RAYA)" in full_docx_text
    assert "adalah dituduh" in full_docx_text
    assert "adalah dituntut" not in full_docx_text
    assert "mengperakui" not in full_docx_text

    comp_docx_res = client.post(
        "/api/export-docx",
        headers=headers_a,
        json={
            "doc_type": "notis_kompaun",
            "payload": {
                "no_notis": "KKM/852/2026/099",
                "nama_penerima": "Zulkifli bin Hassan",
                "no_kp": "850410-11-5011",
                "nama_premis": "Restoran Pantai",
                "alamat_premis": "Lot 12, Kg. Tok Jembal, Kuala Nerus",
                "tarikh_kesalahan": "18/11/2026",
                "masa_kesalahan": "09:15 pagi",
                "peruntukan_undang": "Seksyen 16(2) Akta 852",
                "amaun_kompaun_rm": "RM 250.00",
                "tempoh_bayaran_hari": "30 hari",
                "ringkasan_kesalahan": "Menghisap rokok di premis makanan larangan merokok.",
            },
        },
    )
    assert comp_docx_res.status_code == 200
    cdoc = DocxDocument(io.BytesIO(comp_docx_res.content))
    c_parts = [p.text for p in cdoc.paragraphs]
    for tbl in cdoc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                c_parts.append(cell.text)
    comp_docx_text = "\n".join(c_parts)
    assert "Unit Hasil" in comp_docx_text or "UNIT HASIL" in comp_docx_text
    assert "Saksi" in comp_docx_text or "SAKSI" in comp_docx_text


def test_mall_multistorey_parking_smoking_s16_2_and_corrupt_context_guard() -> None:
    """Sahkan kes 'Merokok dalam kereta di parking bertingkat mall' memetik S.16(2) Akta 852 + Jadual Pertama P.U.(A) 257/2024
    (BUKAN Seksyen 3(1) import/edar), semua unsur S.16(2) tepat tanpa bocoran 'transaksi jualan',
    dan cache rosak konteks tertutup ditolak automatik."""
    from backend.core.database import _is_corrupted_or_fallback_qa
    from backend.rag.legal_engine import get_legal_library

    lib = get_legal_library()
    q = "Merokok dalam kereta di parking bertingkat mall"
    grounding = lib.search_closed_book_grounding(q, akta_hint="Semua")

    cand_ids = [o["offence_id"] for o in grounding["candidate_offences"]]
    assert "AKTA_852_S16_2" in cand_ids
    assert "AKTA_852_S3_1" not in cand_ids

    sec_ids = [s["doc_id"] for s in grounding["verbatim_sections"]]
    assert "AKTA_852__S16" in sec_ids
    assert "AKTA_852_PERINTAH_LARANGAN_2024__JADUAL_PERTAMA" in sec_ids

    s16_eval = grounding["candidate_offences"][0]["element_evaluation"]
    assert s16_eval["offence_id"] == "AKTA_852_S16_2"
    assert s16_eval["all_elements_satisfied"] is True
    notes_blob = " ".join(e["notes"] for e in s16_eval["element_evaluations"]).lower()
    assert "transaksi jualan" not in notes_blob
    assert "257/2024" in notes_blob

    # Ujian penuh endpoint /api/advisor/consult
    headers = _get_auth_headers()
    resp = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={"question": q, "akta_hint": "Semua", "use_ai": False},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status_kesalahan"] == "ADA_KESALAHAN"
    assert "16(2)" in data["punca_kuasa"]["seksyen_kesalahan"]
    assert "257/2024" in data["punca_kuasa"]["seksyen_kesalahan"]
    assert data["punca_kuasa"]["boleh_kompaun_flag"] is True
    assert data["legal_validation"]["passed"] is True
    cit_ids = [c.get("doc_id") for c in data["statutory_citations"]]
    assert "AKTA_852__S16" in cit_ids
    assert "AKTA_852_PERINTAH_LARANGAN_2024__JADUAL_PERTAMA" in cit_ids

    # Pastikan jawapan cache lama yang bocor mesej 'dalam konteks statutori semasa' dikesan sebagai rosak
    assert _is_corrupted_or_fallback_qa(
        {
            "status_kesalahan": "TIADA_KESALAHAN",
            "ringkasan_keputusan": "TIADA KESALAHAN dapat dibuktikan di bawah peruntukan yang dibekalkan dalam konteks statutori semasa.",
            "sebab_tidak_menyalahi": "Tiada seksyen kesalahan merokok di kawasan larangan dibekalkan dalam konteks rujukan tertutup ini.",
        }
    ) is True


def test_four_expert_smart_grounding_cafeteria_s18_and_field_cases() -> None:
    """Ujian menyeluruh rombakan 4 pakar:
    1. Kes sebenar pengguna: Kafeteria universiti tiada tanda larangan merokok (alasan universiti sudah pasang di pintu masuk) -> ADA_KESALAHAN Seksyen 18(1)(a) Akta 852 + P.U.(A) 258/2024 + Boleh Kompaun.
    2. Penanda aras 14+ kes lapangan PPKP (Akta 852, 281/PPKM/PPM, 154, 342): tiada kebuluran retrieval, tiada pemotongan Jadual Pertama, dan katalog domain lengkap tersedia.
    3. Penjaga konflik fakta Q&A & pembersihan cache rosak.
    4. Pengesah pasca-penjanaan `validate_legal_output` tanpa false-positive sambil kekal menyekat kesalahan tulen.
    """
    from backend.core.database import _has_legal_fact_conflict, _is_corrupted_or_fallback_qa
    from backend.rag.legal_engine import (
        _has_active_smoking_action,
        _has_signage_or_premise_smoking_duty_signal,
        get_legal_library,
        infer_domain_statute_ids,
        validate_legal_output,
    )

    lib = get_legal_library()

    # ------------------------------------------------------------------
    # 1. KES SEBENAR PENGGUNA: KAFETERIA UNIVERSITI TIADA TANDA LARANGAN MEROKOK
    # ------------------------------------------------------------------
    q_cafe = (
        "dalam cafetaria sebuah universiti, tiada tanda larangan merokok dipasang. "
        "peniaga cafe atas alasan universiti dah pasang pintu masuk university. boleh kompaun?"
    )
    assert _has_active_smoking_action(q_cafe) is False
    assert _has_signage_or_premise_smoking_duty_signal(q_cafe) is True

    g_cafe = lib.search_closed_book_grounding(q_cafe, akta_hint="Semua")
    assert g_cafe["candidate_offences"], "Mesti memulangkan calon kesalahan bagi kes papan tanda kafe"
    assert g_cafe["candidate_offences"][0]["offence_id"] == "AKTA_852_S18_1"
    sec_ids_cafe = [s["doc_id"] for s in g_cafe["verbatim_sections"]]
    assert "AKTA_852__S18" in sec_ids_cafe
    assert "AKTA_852_PERATURAN_TANDA_2024__P2" in sec_ids_cafe
    assert "AKTA_852_PERATURAN_TANDA_2024__JADUAL_PERTAMA" in sec_ids_cafe
    assert "AKTA_852_PERINTAH_LARANGAN_2024__JADUAL_PERTAMA" in sec_ids_cafe
    assert "[KATALOG RINGKAS SEMUA KESALAHAN DOMAIN" in g_cafe["statutory_context_block"]

    # Semak evaluasi unsur S.18(1)(a) sahaja (BUKAN S.16(2) individu merokok!)
    s18_eval = g_cafe["candidate_offences"][0]["element_evaluation"]
    assert s18_eval["offence_id"] == "AKTA_852_S18_1"
    assert s18_eval["action_blocked"] is False

    # Semak penuh endpoint /api/advisor/consult (Mod Pantas)
    headers = _get_auth_headers()
    resp_cafe = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={"question": q_cafe, "akta_hint": "Semua", "use_ai": False},
    )
    assert resp_cafe.status_code == 200
    d_cafe = resp_cafe.json()
    assert d_cafe["status_kesalahan"] == "ADA_KESALAHAN"
    assert d_cafe["akta_disyorkan"] == "Akta 852"
    assert "18(1)(a)" in d_cafe["punca_kuasa"]["seksyen_kesalahan"]
    assert "258/2024" in d_cafe["punca_kuasa"]["seksyen_kesalahan"]
    assert d_cafe["punca_kuasa"]["boleh_kompaun_flag"] is True
    assert d_cafe["legal_validation"]["passed"] is True
    assert all(ev["offence_id"] != "AKTA_852_S16_2" for ev in d_cafe["element_evaluations"])
    cit_ids_cafe = [c.get("doc_id") for c in d_cafe["statutory_citations"]]
    assert "AKTA_852__S18" in cit_ids_cafe
    assert "AKTA_852_PERATURAN_TANDA_2024__P2" in cit_ids_cafe
    # Pastikan alasan universiti / pintu masuk dijawab terus dalam penjelasan
    reason_blob = f"{d_cafe['alasan_keputusan']} {d_cafe['keputusan_tindakan']}".lower()
    assert "pintu masuk" in reason_blob or "universiti" in reason_blob or "tempat makan" in reason_blob
    # Pastikan draf kes juga merujuk S.18(1)(a) & BUKAN S.16(2)
    assert "18(1)(a)" in d_cafe["draf_teks_kes_cadangan"]

    # ------------------------------------------------------------------
    # 2. PENANDA ARAS 12 KES LAPANGAN PPKP (RETRIEVAL + DOMAIN ROUTING)
    # ------------------------------------------------------------------
    field_benchmark = [
        ("Orang merokok di kawasan parkir terbuka R&R lebuh raya, boleh kompaun?", "AKTA_852", "AKTA_852__S16"),
        ("Kedai runcit simpan rokok dalam kabinet bertutup legap tidak nampak dari luar", "AKTA_852", "AKTA_852__S10"),
        ("Kedai serbaneka jual vape kepada remaja 16 tahun tanpa semak kad pengenalan", "AKTA_852", "AKTA_852__S13"),
        ("Restoran sudah daftar FoSIM tetapi gagal pamer sijil pendaftaran di dinding premis", "PPKM_2009", "PPKM_2009__P8"),
        ("Pekerja dapur tidak ambil suntikan tifoid dan tidak pakai apron semasa masak", "PPKM_2009", "PPKM_2009__P31"),
        ("Restoran kena perintah tutup Seksyen 11 tetapi buka pintu untuk cuci dapur sahaja bukan jual makanan", "AKTA_281", "AKTA_281__S11"),
        ("Jumpa lipas dalam makanan yang dihidangkan kepada pelanggan di restoran", "AKTA_281", "AKTA_281__S13A"),
        ("Makanan tamat tarikh luput diasingkan dalam stor pelupusan khas bukan di rak jualan", "PPM_1985", "PPM_1985__P14"),
        ("Pemeriksaan rumah jumpa bekas kosong ada air bertakung tetapi tiada larva Aedes", "AKTA_154", "AKTA_154__S13"),
        ("Tapak pembinaan ingkar perintah pembersihan Seksyen 8 Akta 154, boleh kompaun RM500?", "AKTA_154", "AKTA_154__S8"),
        ("Tuan rumah kunci pagar dan enggan beri kerjasama semburan kabus fogging denggi", "AKTA_154", "AKTA_154__S21"),
        ("Wabak HFMD dikesan di sebuah taska swasta, seksyen apa untuk tutup premis?", "AKTA_342", "AKTA_342__S18"),
    ]
    for q_text, expected_statute, expected_doc in field_benchmark:
        g = lib.search_closed_book_grounding(q_text, akta_hint="Semua")
        inferred = infer_domain_statute_ids(q_text, akta_hint="Semua")
        assert expected_statute in inferred, f"Domain salah untuk '{q_text}': dapat {inferred}"
        doc_ids = [s["doc_id"] for s in g["verbatim_sections"]]
        assert expected_doc in doc_ids, f"Dokumen verbatim '{expected_doc}' tercicir bagi '{q_text}': dapat {doc_ids}"
        assert "[KATALOG RINGKAS SEMUA KESALAHAN DOMAIN" in g["statutory_context_block"]

    # Pastikan Jadual Pertama P.U.(A) 257/2024 diindeks PENUH termasuk item 12 (IPT) & item 28 (dobi)
    g_dobi = lib.search_closed_book_grounding("Ada orang merokok di dalam kedai dobi layan diri", akta_hint="Semua")
    dobi_docs = [s["doc_id"] for s in g_dobi["verbatim_sections"]]
    assert "AKTA_852_PERINTAH_LARANGAN_2024__JADUAL_PERTAMA" in dobi_docs

    # Pastikan konflik auto-swept P.U.(A) 258/2024 Peraturan 2 telah diperbetulkan kepada boleh kompaun
    p2_258 = next(
        (o for o in lib.master_offences_matrix if o.get("offence_id") == "AKTA_852_PERATURAN_TANDA_2024_PERATURAN_2"),
        None,
    )
    if p2_258 is not None:
        assert p2_258["compound_info"]["is_compoundable"] is True

    # ------------------------------------------------------------------
    # 3. PENJAGA KONFLIK FAKTA Q&A & CACHE ROSAK
    # ------------------------------------------------------------------
    assert _has_legal_fact_conflict(
        "Merokok di parkir terbuka R&R",
        "Merokok dalam kereta di parking bertingkat mall",
        {},
    ) is True
    assert _has_legal_fact_conflict(
        "dalam cafetaria universiti tiada tanda larangan merokok dipasang",
        "orang merokok dalam restoran di universiti",
        {},
    ) is True
    assert _has_legal_fact_conflict(
        "Juruwang restoran tidak ambil suntikan tifoid dan tidak pegang makanan",
        "Pekerja dapur tidak ambil suntikan tifoid semasa memasak",
        {},
    ) is True
    assert _is_corrupted_or_fallback_qa(
        {
            "status_kesalahan": "TIADA_KESALAHAN",
            "ringkasan_keputusan": "Sila rujuk teks penuh Akta 852 di UIP.",
            "sebab_tidak_menyalahi": "Tidak boleh dikompaun terhadap peniaga kafe kerana peruntukan tersebut hanya terpakai kepada individu merokok.",
        }
    ) is True

    # ------------------------------------------------------------------
    # 4. PENGESAH PASCA-PENJANAAN `validate_legal_output` (TIADA FALSE POSITIVE)
    # ------------------------------------------------------------------
    # a) Seksyen 90A(2) bersama Akta 852 & amaran had Akta 154 tidak disekat secara palsu
    valid_ai_sample = {
        "akta_disyorkan": "Akta 852",
        "status_kesalahan": "ADA_KESALAHAN",
        "tajuk_nasihat": "Kegagalan Mempamerkan Tanda Larangan Merokok di Kafeteria Universiti",
        "keputusan_tindakan": "ADA KESALAHAN — Keluarkan Notis Seksyen 47 dan tawarkan kompaun Seksyen 48 Akta 852.",
        "alasan_keputusan": (
            "Pemunya kafe melanggar Seksyen 18(1)(a) Akta 852 dibaca bersama Peraturan 2(1) P.U. (A) 258/2024. "
            "Sertakan gambar bersama Sijil Seksyen 90A(2) Akta Keterangan 1950. "
            "Berbeza dengan PPKHT 2004 yang telah dimansuhkan, Akta 852 mengawal selia kewajipan ini secara tegas."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Gagal mempamerkan tanda larangan merokok mengikut spesifikasi",
                "seksyen_kesalahan": "Seksyen 18(1)(a) Akta 852 dibaca bersama Peraturan 2(1) P.U. (A) 258/2024",
                "seksyen_hukuman": "Seksyen 18(2) Akta 852",
                "hukuman_maksimum": "Denda maksimum RM5,000.00",
                "boleh_kompaun": "Boleh Kompaun — RM250 hingga RM2,500 (tempoh 30 hari)",
            }
        ],
    }
    v_ok = validate_legal_output(valid_ai_sample, lib.to_snapshot_dict(), question_context=q_cafe)
    assert v_ok["passed"] is True, f"Sepatutnya LULUS tetapi gagal: {v_ok}"

    # b) Kompaun korporat Akta 342 RM50,000 diluluskan, manakala Akta 154 RM1,000 aktif DISEKAT
    corp_342_sample = {
        "akta_disyorkan": "Akta 342",
        "status_kesalahan": "ADA_KESALAHAN",
        "keputusan_tindakan": "Syarikat boleh dikenakan kompaun RM50,000 di bawah Seksyen 25 Akta 342 (Pindaan Akta A1742).",
        "alasan_keputusan": "Seksyen 25 Akta 342 membenarkan had kompaun korporat sehingga RM50,000 bagi pertubuhan perbadanan.",
        "cadangan_pertuduhan": [],
    }
    assert validate_legal_output(corp_342_sample, lib.to_snapshot_dict(), question_context="Kilang ingkar arahan Akta 342")["passed"] is True

    warn_154_sample = {
        "akta_disyorkan": "Akta 154",
        "status_kesalahan": "ADA_KESALAHAN",
        "keputusan_tindakan": "Buka IP Terus di bawah Seksyen 8(8) Akta 154.",
        "alasan_keputusan": "Jangan keluarkan kompaun RM1,000 di bawah Akta 154 kerana melebihi had RM500 dan tidak sah.",
        "cadangan_pertuduhan": [],
    }
    assert validate_legal_output(warn_154_sample, lib.to_snapshot_dict(), question_context="Tapak binaan ingkar perintah Seksyen 8 Akta 154")["passed"] is True

    bad_154_sample = {
        "akta_disyorkan": "Akta 154",
        "status_kesalahan": "ADA_KESALAHAN",
        "keputusan_tindakan": "Tawarkan kompaun RM1,000 di bawah Seksyen 25 Akta 154.",
        "alasan_keputusan": "Keluarkan kompaun RM1,000 segera.",
        "cadangan_pertuduhan": [],
    }
    assert validate_legal_output(bad_154_sample, lib.to_snapshot_dict(), question_context="Pembiakan Aedes di rumah")["passed"] is False

    bad_sec_sample = {
        "akta_disyorkan": "Akta 852",
        "status_kesalahan": "ADA_KESALAHAN",
        "keputusan_tindakan": "Tuduh di bawah Seksyen 99 Akta 852.",
        "alasan_keputusan": "Kesalahan di bawah Seksyen 99 Akta 852.",
        "cadangan_pertuduhan": [],
    }
    assert validate_legal_output(bad_sec_sample, lib.to_snapshot_dict(), question_context="Merokok di restoran")["passed"] is False


def test_six_expert_nationwide_launch_readiness_all_five_pillars():
    """Ujian menyeluruh 5 Tonggak Kesiapsiagaan Kebangsaan PPKP Seluruh Malaysia."""
    import hashlib
    import uuid
    from backend.core.database import _has_legal_fact_conflict
    from backend.core.malaysia_offices import normalize_malaysia_health_office
    from backend.main import auditor_service, compound_checker, db_service
    from backend.services.doc_generator import generate_docx_by_type
    from backend.services.ip_auditor import extract_text_from_upload
    from backend.rag.legal_engine import get_legal_library

    # 1. Kesiapsiagaan Pelbagai Negeri (Sabah PKK, Sarawak PKB, Labuan, Semenanjung) + sanitasi XML + S.112(4)-(5) & S.90A(3)(a)
    sabah_prof = {
        "full_name": "PPKP Dayang Nurul",
        "designation": "PPKP",
        "grade": "U6",
        "district_pkd": "Pejabat Kesihatan Kawasan Kota Kinabalu",
        "state_jkn": "Jabatan Kesihatan Negeri Sabah",
        "kkm_authority_card_no": "KKM-SBH-2026-009",
    }
    sarawak_prof = {
        "full_name": "PPKP Abang Firdaus",
        "designation": "PPKP",
        "grade": "U6",
        "district_pkd": "Pejabat Kesihatan Bahagian Kuching",
        "state_jkn": "Jabatan Kesihatan Negeri Sarawak",
        "kkm_authority_card_no": "KKM-SWK-2026-014",
    }
    labuan_prof = {
        "full_name": "PPKP Roslan bin Hamid",
        "designation": "PPKP",
        "grade": "U5",
        "district_pkd": "Pejabat Kesihatan Labuan",
        "state_jkn": "Jabatan Kesihatan Wilayah Persekutuan Labuan",
    }
    assert normalize_malaysia_health_office(sabah_prof["district_pkd"], sabah_prof["state_jkn"])["saman_jurisdiction"] == "NEGERI SABAH, MALAYSIA"
    assert normalize_malaysia_health_office(sarawak_prof["district_pkd"], sarawak_prof["state_jkn"])["saman_jurisdiction"] == "NEGERI SARAWAK, MALAYSIA"
    assert normalize_malaysia_health_office(labuan_prof["district_pkd"], labuan_prof["state_jkn"])["saman_jurisdiction"] == "WILAYAH PERSEKUTUAN LABUAN, MALAYSIA"

    base_payload = {
        "akta_utama": "Akta 852",
        "no_ip": "PKK-KK/UIP/852/2026/001",
        "saman_111": {
            "mahkamah": "Mahkamah Majistret Kota Kinabalu",
            "nama_oks": "Ali\x00bin\x0bAbu",  # Aksara kawalan XML haram mesti ditapis tanpa ralat
            "no_kp_oks": "890101-12-5111",
            "alamat_oks": "No. 10, Jalan Gaya, 88000 Kota Kinabalu, Sabah",
            "tarikh_hadir": "20 Disember 2026",
            "masa_hadir": "9.00 pagi",
            "ringkasan_pertuduhan": "Mempamerkan produk merokok di bawah Seksyen 10(1) Akta 852.",
        },
        "borang_114": {
            "mahkamah": "Mahkamah Majistret Kota Kinabalu",
            "daerah": "Kota Kinabalu",
            "negeri": "Sabah",
            "nama_okt": "Ali bin Abu",
            "no_kp_okt": "890101-12-5111",
            "akta_dan_seksyen": "Seksyen 10(1) Akta 852",
            "teks_pertuduhan": "Bahawa kamu pada 10/11/2026 telah mempamerkan produk merokok...",
        },
        "rakaman_112": "Saya mengakui produk tersebut milik kedai saya.\x0c",
        "sijil_90a": {
            "nama_pegawai": "PPKP Dayang Nurul",
            "jawatan": "PPKP U6",
            "pejabat_pkd": "Pejabat Kesihatan Kawasan Kota Kinabalu",
            "peranti_kamera": "Kamera Digital Rasmi KKM",
            "perihal_komputer": "Komputer Meja Rasmi PKK Kota Kinabalu",
            "perihal_pencetak": "Pencetak Laser Pejabat",
            "senarai_dokumen_digital": "Gambar foto pemeriksaan premis",
        },
    }
    raw_sbh, _ = generate_docx_by_type("saman_111", base_payload, officer_profile=sabah_prof)
    txt_sbh = "\n".join(p.text for p in Document(io.BytesIO(raw_sbh)).paragraphs)
    assert "NEGERI SABAH, MALAYSIA" in txt_sbh
    assert "TANAH MELAYU" not in txt_sbh
    assert "SELANGOR" not in txt_sbh

    swk_payload = {
        **base_payload,
        "saman_111": {
            **base_payload["saman_111"],
            "mahkamah": "Mahkamah Majistret Kuching",
            "alamat": "Jalan Padungan, 93100 Kuching, Sarawak",
        },
        "borang_114": {
            **base_payload["borang_114"],
            "mahkamah": "Mahkamah Majistret Kuching",
            "daerah": "Kuching",
            "negeri": "Sarawak",
        },
    }
    raw_swk, _ = generate_docx_by_type("saman_111", swk_payload, officer_profile=sarawak_prof)
    txt_swk = "\n".join(p.text for p in Document(io.BytesIO(raw_swk)).paragraphs)
    assert "NEGERI SARAWAK, MALAYSIA" in txt_swk
    assert "TANAH MELAYU" not in txt_swk

    raw_full, _ = generate_docx_by_type("pakej_ip", base_payload, officer_profile=sabah_prof)
    full_doc = Document(io.BytesIO(raw_full))
    full_txt = "\n".join(p.text for p in full_doc.paragraphs) + "\n" + "\n".join(
        cell.text for tbl in full_doc.tables for row in tbl.rows for cell in row.cells
    )
    assert "112(4)" in full_txt and "112(5)" in full_txt
    assert "90A(2) & (3)(a)" in full_txt and "sepanjang pengetahuan dan kepercayaan saya" in full_txt
    assert "SELANGOR" not in full_txt

    # 2. Ketepatan Senarai Putih Kompaun & PPKM 2009 P.32 RM500
    c_852_bad = compound_checker.check_notice({
        "no_notis": "KKM/UIP/852/01",
        "nama_penerima": "Kedai Maju Sdn Bhd",
        "no_kp": "202101034892",
        "nama_premis": "Kedai Maju Sdn Bhd",
        "no_ssm": "202101034892",
        "alamat_kejadian": "No. 1, Jalan Gaya, Kota Kinabalu",
        "tarikh_masa": "12/11/2026, 10.00 pagi",
        "peruntukan_undang": "Seksyen 10(1) Akta 852",
        "kesalahan_ringkas": "Mempamerkan produk merokok secara terbuka di kaunter jualan kedai.",
        "amaun_kompaun_rm": "RM 500.00",
        "tempoh_bayaran": "30 hari",
        "pegawai_pengeluar": "PPKP Dayang Nurul",
        "no_kad_kuasa": "KKM-SBH-001",
    })
    assert c_852_bad["counts"]["GAGAL"] >= 1
    assert any("TIDAK BOLEH DIKOMPAUN" in x["note"] for x in c_852_bad["checks"])

    c_ppkm_p32 = compound_checker.check_notice({
        "no_notis": "KKM/UIP/281/02",
        "nama_penerima": "Siti binti Ahmad",
        "no_kp": "900512-12-5222",
        "nama_premis": "Restoran Harmoni",
        "alamat_kejadian": "No. 5, Jalan Padungan, Kuching",
        "tarikh_masa": "12/11/2026, 11.00 pagi",
        "peruntukan_undang": "Peraturan 32(1) PPKM 2009",
        "kesalahan_ringkas": "Pengendali makanan tidak memakai apron dan penutup kepala semasa memasak.",
        "amaun_kompaun_rm": "RM 1,000.00",
        "tempoh_bayaran": "14 hari",
        "pegawai_pengeluar": "PPKP Abang Firdaus",
        "no_kad_kuasa": "KKM-SWK-002",
    })
    assert any(x["status"] == "GAGAL" and "500" in x["note"] for x in c_ppkm_p32["checks"])

    # 3. Juruaudit IP: C14 aktif, penapis penafian berfungsi, baca jadual .docx & .txt
    docx_buf = io.BytesIO()
    sample_doc = Document()
    sample_doc.add_paragraph("KERTAS SIASATAN UIP")
    tbl = sample_doc.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "Nama OKS"
    tbl.cell(0, 1).text = "Rahman bin Karim (850101-12-5111)"
    sample_doc.save(docx_buf)
    extracted_docx = extract_text_from_upload(docx_buf.getvalue(), "ujian_jadual.docx")
    assert "Rahman bin Karim" in extracted_docx

    extracted_txt = extract_text_from_upload("Tarikh: 12/11/2026\nFakta kes ujian.".encode("utf-8"), "catatan.txt")
    assert "Fakta kes ujian" in extracted_txt

    audit_neg = auditor_service.audit_ip(
        raw_text="Kes Akta 281. Tiada Sijil 90A dilampirkan dan belum diperoleh izin mendakwa Pendakwa Raya. Tiada laporan juruanalisis.",
        akta_utama="Akta 281",
        use_ollama_redaction=False,
        fast_mode=True,
    )
    by_code = {c.code: c for c in audit_neg.criteria_results}
    assert by_code["C12"].status != "LULUS"
    assert by_code["C14"].status != "LULUS"

    # 4. Keselamatan: Kata laluan <8 ditolak, hash token tidak boleh pintas, kes contoh dilindungi, PII IO dibersihkan, konflik nafi Q&A
    short_pw_resp = client.post(
        "/api/auth/register",
        json={
            "email": f"shortpw.{uuid.uuid4().hex[:6]}@moh.gov.my",
            "password": "1234567",
            "full_name": "PPKP Pendek",
        },
    )
    assert short_pw_resp.status_code == 400

    headers = _get_auth_headers()
    raw_token = headers["Authorization"].split(" ", 1)[1]
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    assert db_service.get_user_by_token(token_hash) is None

    # Kes baharu guna awalan ip- dan kes contoh (kes-akta-*) tidak boleh dipadam pengguna biasa
    new_case_resp = client.post(
        "/api/cases",
        headers=headers,
        json={"akta_utama": "Akta 852", "tajuk_kes": "Ujian Awalan IP", "case_text": "Fakta ringkas ujian."},
    )
    assert new_case_resp.status_code == 200
    assert new_case_resp.json()["case"]["id"].startswith("ip-")

    del_sample_resp = client.delete("/api/cases/kes-akta-852-vape", headers=headers)
    assert del_sample_resp.status_code == 403
    put_sample_resp = client.post(
        "/api/cases",
        headers=headers,
        json={"id": "kes-akta-852-vape", "akta_utama": "Akta 852", "tajuk_kes": "Cuba Ubah Contoh"},
    )
    assert put_sample_resp.status_code == 403

    sanitized = db_service._sanitize_advisor_answer(
        {
            "tajuk_nasihat": "Ujian PII",
            "draf_teks_kes_cadangan": (
                "DAERAH / KAWASAN / BAHAGIAN: Kota Kinabalu, Sabah\n"
                "Pegawai Penyiasat (IO): PPKP Rahsia Bin Sulit (No. Kad Kuasa: KKM-SBH-9999)"
            ),
        },
        akta_group="Akta 852",
        fallback_title="Ujian PII",
        fallback_status="ADA_KESALAHAN",
        fallback_resp="",
        fallback_model="Rujukan Pantas UIP",
    )
    assert "Rahsia Bin Sulit" not in sanitized["draf_teks_kes_cadangan"]
    assert "KKM-SBH-9999" not in sanitized["draf_teks_kes_cadangan"]
    assert "Kota Kinabalu" not in sanitized["draf_teks_kes_cadangan"]

    assert _has_legal_fact_conflict(
        "jumpa bekas air ada larva nyamuk aedes boleh kompaun",
        "jumpa bekas air tiada larva nyamuk aedes boleh kompaun",
        {},
    ) is True

    # 5. Carian BM->EN bagi Akta 593 (KTJ) & Akta 56 (Akta Keterangan)
    lib = get_legal_library()
    g_593 = lib.search_closed_book_grounding("prosedur rakaman percakapan saksi 112 dan saman mahkamah", akta_hint="Akta 593")
    assert any(s.get("statute_id") == "AKTA_593" for s in g_593["verbatim_sections"])
    g_56 = lib.search_closed_book_grounding("sijil keterangan dokumen cetakan komputer kamera digital 90a", akta_hint="Akta 56")
    assert any(s.get("statute_id") == "AKTA_56" for s in g_56["verbatim_sections"])


def test_cross_statute_acts_593_574_344_388_92_grounding_advisor_and_validation() -> None:
    """
    Sahkan integrasi penuh 5 akta rujukan silang (Akta 593, Akta 574, Akta 344,
    Akta 388 [Akta Tafsiran 1948 dan 1967], dan Akta 92):
    - Pendaftaran, pengindeksan verbatim seksyen kritikal & resolusi alias tanpa perlanggaran.
    - Penghalaan lex specialis KKM dahulu -> rujukan silang (PDRM/TPR/Prosedur/Tafsiran/Mahkamah).
    - Pengawal ketat larangan kompaun KKM bagi Akta 574 & Akta 344 + penolakan seksyen palsu.
    - Penapis cache tidak menolak soalan sah Akta 388 ("akta tafsiran" / "10 hari bersih").
    - Pengekalan lex specialis Akta 154 (fogging) & rag_custom_query (gudang waktu malam).
    """
    from backend.core.database import _is_corrupted_or_fallback_qa
    from backend.rag.legal_engine import (
        canonical_akta_code_for_statute,
        get_legal_library,
        infer_domain_statute_ids,
        infer_statute_id_from_filename_or_text,
    )

    lib = get_legal_library()
    reg_by_id = {st["statute_id"]: st for st in lib.statutes_registry}
    secs_by_id = {s["doc_id"]: s for s in lib.statute_sections_verbatim}

    # 1. Sahkan kesemua 5 akta berdaftar & seksyen utama wujud verbatim
    for st_id in ("AKTA_593", "AKTA_574", "AKTA_344", "AKTA_388", "AKTA_92"):
        assert st_id in reg_by_id, f"Statut {st_id} tiada dalam daftar"
        assert reg_by_id[st_id]["total_sections_indexed"] >= 50

    critical_doc_ids = [
        "AKTA_574__S186",
        "AKTA_574__S353",
        "AKTA_574__S465",
        "AKTA_574__S471",
        "AKTA_574__S506",
        "AKTA_344__S20",
        "AKTA_344__S90",
        "AKTA_388__S17A",
        "AKTA_388__S30",
        "AKTA_388__S47",
        "AKTA_388__S54",
        "AKTA_388__S59",
        "AKTA_92__S63",
        "AKTA_92__S64",
        "AKTA_92__S87",
        "AKTA_92__S88",
        "AKTA_593__S51A",
        "AKTA_593__S107",
        "AKTA_593__S108",
        "AKTA_593__S407A",
    ]
    for doc_id in critical_doc_ids:
        assert doc_id in secs_by_id, f"Seksyen verbatim hilang: {doc_id}"
        assert len((secs_by_id[doc_id].get("verbatim_text_bm") or "").strip()) >= 20

    # 2. Resolusi alias & sempadan perkataan (elak 1992 bertindih Akta 92)
    assert infer_statute_id_from_filename_or_text("Akta Tafsiran 1948") == "AKTA_388"
    assert infer_statute_id_from_filename_or_text("Akta Tafsiran 1967 Akta 388") == "AKTA_388"
    assert infer_statute_id_from_filename_or_text("CPC Criminal Procedure Code") == "AKTA_593"
    assert infer_statute_id_from_filename_or_text("Kanun Keseksaan Penal Code") == "AKTA_574"
    assert infer_statute_id_from_filename_or_text("Akta Mahkamah Rendah 1948") == "AKTA_92"
    assert infer_statute_id_from_filename_or_text("Akta Polis 1967") == "AKTA_344"

    assert canonical_akta_code_for_statute("AKTA_388") == "Akta 388"
    assert canonical_akta_code_for_statute("AKTA_92") == "Akta 92"
    assert canonical_akta_code_for_statute("Peraturan Tahun 1992") != "Akta 92"

    # 3. Carian grounding hibrid rujukan silang
    g_halang = lib.search_closed_book_grounding(
        "Pemilik kedai vape halang PPKP, ugut pukul dan tolak pegawai semasa serbuan Akta 852",
        akta_hint="Akta 852",
    )
    halang_doc_ids = {s["doc_id"] for s in g_halang["verbatim_sections"]}
    assert any(d.startswith("AKTA_574__S186") or d.startswith("AKTA_574__S353") or d.startswith("AKTA_574__S506") for d in halang_doc_ids)

    g_sijil = lib.search_closed_book_grounding(
        "Pengendali makanan guna sijil suntikan tifoid palsu semasa pemeriksaan premis makanan",
        akta_hint="Akta 281",
    )
    sijil_statutes = {s["statute_id"] for s in g_sijil["verbatim_sections"]}
    assert "AKTA_574" in sijil_statutes
    assert "PPKM_2009" in sijil_statutes or "AKTA_281" in sijil_statutes

    g_388 = lib.search_closed_book_grounding(
        "Bagaimana pengiraan 10 hari bersih dan cuti umum bawah Akta Tafsiran 1948 untuk serahan sijil juruanalisis?",
        akta_hint="Semua",
    )
    assert any(s["doc_id"] == "AKTA_388__S54" for s in g_388["verbatim_sections"])

    g_92 = lib.search_closed_book_grounding(
        "Kes Seksyen 13(1) Akta 281 denda RM100,000 adakah Mahkamah Majistret ada bidang kuasa atau perlu Mahkamah Sesyen?",
        akta_hint="Akta 281",
    )
    g92_doc_ids = {s["doc_id"] for s in g_92["verbatim_sections"]}
    assert any(d in g92_doc_ids for d in ("AKTA_92__S63", "AKTA_92__S64", "AKTA_92__S87"))

    g_344 = lib.search_closed_book_grounding(
        "Perlu bantuan iringan polis PDRM untuk operasi kuarantin berisiko tinggi malam ini",
        akta_hint="Akta 342",
    )
    assert any(s["doc_id"] == "AKTA_344__S20" for s in g_344["verbatim_sections"])

    # 4. Pengawal validator: tolak seksyen palsu & tolak kompaun KKM bagi Akta 574/344
    from backend.rag.legal_engine import validate_legal_output

    snap = lib.to_snapshot_dict()
    v_fake = validate_legal_output("Tindakan di bawah Seksyen 999 Akta 574 boleh diambil.", snap)
    assert v_fake["passed"] is False
    assert any("999" in str(e) for e in v_fake["invalid_citations"])

    v_comp_574 = validate_legal_output(
        "PPKP boleh menawarkan kompaun RM500 bagi kesalahan Seksyen 186 Akta 574.",
        snap,
    )
    assert v_comp_574["passed"] is False
    assert any("574" in str(e) or "kompaun" in str(e).lower() for e in v_comp_574["penalty_mismatches"])

    v_comp_344 = validate_legal_output(
        {
            "akta_disyorkan": "Akta 344",
            "cadangan_pertuduhan": [
                {
                    "seksyen_kesalahan": "Seksyen 90 Akta 344",
                    "boleh_kompaun": "Boleh Kompaun RM500",
                }
            ],
        },
        snap,
    )
    assert v_comp_344["passed"] is False
    assert any("344" in str(e) for e in v_comp_344["penalty_mismatches"])

    # 5. Penapis cache Q&A TIDAK menolak soalan sah Akta 388 ("tafsiran")
    assert (
        _is_corrupted_or_fallback_qa(
            {
                "scenario_id": "ak388_tafsiran_had_masa_serahan_pemansuhan",
                "akta_disyorkan": "Akta 388",
                "tajuk_nasihat": "Tafsiran Pengiraan Hari Bersih — Seksyen 54 Akta 388",
                "ringkasan_keputusan": "Rujuk Seksyen 54 Akta Tafsiran 1948 dan 1967 [Akta 388] untuk pengiraan hari bersih.",
            }
        )
        is False
    )

    # 6. Pengekalan lex specialis: halang fogging kekal Akta 154, gudang waktu malam kekal rag_custom_query
    fogging_domains = infer_domain_statute_ids("penghuni rumah menghalang pasukan fogging denggi")
    assert "AKTA_154" in fogging_domains
    assert "AKTA_574" not in fogging_domains

    headers = _get_auth_headers()
    resp_halang = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Pemilik premis vape halang PPKP masuk dan ugut pukul pegawai semasa operasi Akta 852, tindakan undang-undang apa?",
            "akta_hint": "Akta 852",
            "use_ai": False,
        },
    )
    assert resp_halang.status_code == 200
    halang_body = resp_halang.json()
    halang_dump = json.dumps(halang_body, ensure_ascii=False)
    assert halang_body["scenario_id"] == "ak574_halang_ugut_serang_ppkp"
    assert "186" in halang_dump and "107" in halang_dump
    assert "PDRM" in halang_dump or "Laporan Polis" in halang_dump

    resp_388 = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Cara kira 10 hari bersih dan cuti hujung minggu di bawah Akta Tafsiran 1948",
            "akta_hint": "Akta 388",
            "use_ai": False,
        },
    )
    assert resp_388.status_code == 200
    b388 = resp_388.json()
    assert b388["akta_disyorkan"] == "Akta 388"
    assert "54" in json.dumps(b388, ensure_ascii=False)

    resp_gudang = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Apakah syarat PPKP untuk memasuki gudang yang berkunci pada waktu malam tanpa waran?",
            "akta_hint": "Semua",
            "use_ai": False,
        },
    )
    assert resp_gudang.status_code == 200
    assert resp_gudang.json()["scenario_id"] == "rag_custom_query"


def test_sop_brain_2024_dual_knowledge_store_and_audit_pra_tpr() -> None:
    """
    Sahkan integrasi penuh Pakej Otak SOP KKM Pindaan 2024 (Dual Knowledge Store):
    - Tepat 22 SOP aktif dimuatkan daripada sop_index_active_router.json; 0 SOP PPKHT 2004 mansuh.
    - Larangan keras: load_full_sops() & RAG menolak sops_arkib_deprecated / UIP-PPKHT-*.
    - build_statutory_context_for_question() menyuntik teks verbatim Akta sedia ada ke konteks_statut_tambahan.
    - Kesemua 20 soalan perangkap tests/golden_test_set.json lulus Penghala Peringkat 1 (20/20).
    - Endpoint /api/status, /api/advisor/consult, /api/advisor/sop-brain & /api/audit-ip berfungsi lengkap.
    """
    from pathlib import Path
    from backend.rag.statutory_store import get_statutory_store
    from backend.services.sop_brain import (
        AUDIT_PRA_TPR_SYSTEM_PROMPT,
        PAKAR_UIP_SYSTEM_PROMPT,
        ROUTER_SYSTEM_PROMPT,
        build_statutory_context_for_question,
        get_sop_brain,
    )

    brain = get_sop_brain()
    assert len(brain.active_index) == 33
    assert all("PPKHT" not in str(r.get("sop_id", "")).upper() for r in brain.active_index)
    assert all("sops_arkib_deprecated" not in str(r.get("fail_md", "")).lower() for r in brain.active_index)

    # Sekatan keras: percubaan memuatkan SOP mansuh PPKHT wajib ditolak
    blocked_xml = brain.load_full_sops(["UIP-PPKHT-01-16", "UIP-PPKHT-04-23"])
    assert "<TIADA_SOP_KHUSUS>" in blocked_xml
    assert "UIP-PPKHT" not in blocked_xml

    # Muatan penuh SOP aktif (tanpa chunking pecah) termasuk penanda muka surat PDF & alias konflik kod
    bwc_xml = brain.load_full_sops(["UIP-UMUM-01-23 (PINDAAN 2024)"])
    assert '<SOP id="UIP-UMUM-01-22 (PINDAAN 2024)">' in bwc_xml
    assert "[Muka Surat PDF:" in bwc_xml

    # Sahkan RAG aktif tidak mengindeks sops_arkib_deprecated / UIP-PPKHT
    store = get_statutory_store()
    rag_acts = store.list_available_acts()
    assert all("PPKHT" not in str(a.get("source_file", "")).upper() for a in rag_acts)
    assert all("sops_arkib_deprecated" not in str(a.get("source_file", "")).lower() for a in rag_acts)

    # Guardrails prompt wajib kekal utuh
    assert "[NOTA PINDAAN]" in PAKAR_UIP_SYSTEM_PROMPT
    assert "4 LAPISAN BUKTI" in PAKAR_UIP_SYSTEM_PROMPT
    assert "UIP-UMUM-01-22 (PINDAAN 2024)" in PAKAR_UIP_SYSTEM_PROMPT
    assert "UIP-APPPB-06-20 (PINDAAN 2024)" in PAKAR_UIP_SYSTEM_PROMPT
    assert "[KRITIKAL - RISIKO K/S DITOLAK TPR]" in AUDIT_PRA_TPR_SYSTEM_PROMPT
    assert "melibatkan_akta_852" in ROUTER_SYSTEM_PROMPT

    # Dual Knowledge Store: konteks_statut_tambahan ditarik terus daripada pustaka Akta sedia ada
    ctx_852 = build_statutory_context_for_question(
        "Remaja 16 tahun hisap vape di kedai makan, boleh keluar notis 32B dan PPKHT 2004?",
        akta_hint="Akta 852",
    )
    assert "852" in ctx_852 and len(ctx_852) > 200

    # Semua 20 soalan perangkap dalam tests/golden_test_set.json lulus Stage 1 Router
    root = Path(__file__).resolve().parents[2]
    golden = json.loads((root / "tests" / "golden_test_set.json").read_text(encoding="utf-8"))
    assert len(golden) == 20
    for tc in golden:
        r = brain.route_question_deterministic(tc["soalan"])
        assert r.melibatkan_akta_852 == tc["must_flag_akta_852"], f"{tc['id']} flag Akta 852 tidak tepat"
        if tc["expected_any_sop_ids"]:
            assert any(s in r.selected_sop_ids for s in tc["expected_any_sop_ids"]), (
                f"{tc['id']} SOP tidak sepadan: {r.selected_sop_ids}"
            )
        assert all("PPKHT" not in s.upper() for s in r.selected_sop_ids)

    # Sahkan /api/status melaporkan sop_brain (33 SOP aktif, temp=0.0)
    st_resp = client.get("/api/status")
    assert st_resp.status_code == 200
    sb_status = st_resp.json().get("sop_brain") or {}
    assert sb_status.get("active_sops_indexed") == 33
    assert sb_status.get("temperature") == 0.0

    # Sahkan /api/advisor/consult & /api/advisor/sop-brain menyertakan sop_routing, sop_references & [NOTA PINDAAN]
    headers = _get_auth_headers()
    resp_tapak = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Pemeriksaan di tapak binaan jumpa 4 tempat pembiakan jentik-jentik besar, berapa hari tutup dan borang apa?",
            "akta_hint": "Akta 154",
            "use_ai": False,
        },
    )
    assert resp_tapak.status_code == 200
    body_tapak = resp_tapak.json()
    assert "UIP-APSPP-01-24" in (body_tapak.get("sop_routing") or {}).get("selected_sop_ids", [])
    assert any(ref["sop_id"] == "UIP-APSPP-01-24" for ref in (body_tapak.get("sop_references") or []))

    resp_vape = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Remaja 16 tahun hisap vape di restoran, boleh keluar Notis 32B dan Borang 4 PPKHT 2004?",
            "akta_hint": "Akta 852",
            "use_ai": False,
        },
    )
    assert resp_vape.status_code == 200
    body_vape = resp_vape.json()
    assert (body_vape.get("sop_routing") or {}).get("melibatkan_akta_852") is True
    assert "[NOTA PINDAAN]" in (body_vape.get("nota_pindaan") or "")
    assert all("PPKHT" not in s.upper() for s in (body_vape.get("sop_routing") or {}).get("selected_sop_ids", []))

    resp_sb = client.post(
        "/api/advisor/sop-brain",
        headers=headers,
        json={
            "question": "Pemilik restoran tolak PPKP sampai jatuh dan luka di tangan semasa pemeriksaan Akta Makanan.",
            "akta_hint": "Akta 281",
        },
    )
    assert resp_sb.status_code == 200
    body_sb = resp_sb.json()
    assert "UIP-UMUM-01-24" in body_sb["routing"]["selected_sop_ids"]
    assert body_sb["statut_disuntik"] is True

    # Sahkan /api/audit-ip menyertakan sop_audit_pra_tpr dan mengesan kesilapan PPKHT 2004 / S.32B bagi kes vape
    resp_audit = client.post(
        "/api/audit-ip",
        headers=headers,
        data={
            "text": (
                "Kertas Siasatan kes remaja 16 tahun hisap vape di restoran pada 10/11/2026. "
                "Pegawai telah mengeluarkan Notis Seksyen 32B Akta Makanan 1983 dan Borang 4 PPKHT 2004. "
                "Tiada sijil Seksyen 90A dilampirkan dan fail video BWC telah di-rename untuk rujukan."
            ),
            "akta_utama": "Akta 852",
            "use_ollama": "false",
            "fast_mode": "true",
        },
    )
    assert resp_audit.status_code == 200
    sop_audit = resp_audit.json().get("sop_audit_pra_tpr") or {}
    assert "[NOTA PINDAAN]" in sop_audit.get("lampiran_ks_wajib", "")
    dapatan_dump = json.dumps(sop_audit.get("dapatan_sop") or [], ensure_ascii=False)
    assert "[KRITIKAL - RISIKO K/S DITOLAK TPR]" in dapatan_dump
    assert "UIP-UMUM-01-22" in dapatan_dump
    assert any(s["sop_id"].startswith("UIP-UMUM-02-07") for s in (sop_audit.get("sops_dirujuk") or []))


def test_comprehensive_audit_remediations_query_anti_miscitation_and_workflows() -> None:
    from backend.rag.legal_engine import (
        expand_query_for_grounding,
        infer_domain_statute_ids,
        normalize_ppkp_query,
        validate_legal_output,
    )
    from backend.services.sop_brain import get_sop_brain
    from backend.services.uip_advisor import UIPAdvisorService

    # 1. Colloquial BM & PPKP acronym normalization + "tak" preserved
    norm_q = normalize_ppkp_query("pekerja xde tifoid n xde lpm, oks xnak sign kompaun")
    assert "tiada" in norm_q
    assert "enggan" in norm_q
    base_tokens, exp_tokens = expand_query_for_grounding("pekerja xde tifoid dan tak pergi kursus pengendali makanan")
    assert "tak" in base_tokens
    assert "31(1)" in exp_tokens
    assert "30(1)" in exp_tokens

    # 2. Fixed \)\b regex for parenthesized citations
    statutes_20_3_c = infer_domain_statute_ids("Seksyen 20(3)(c) bantuan polis")
    assert "AKTA_344" in statutes_20_3_c
    brain = get_sop_brain()
    r_8_3_aa = brain.route_question_deterministic("Pemeriksaan Seksyen 8(3)(aa) Akta 154")
    assert "UIP-APSPP-01-24" in r_8_3_aa.selected_sop_ids

    # 3. Colloquial SOP routing phrases
    assert any(
        s.startswith("UIP-APPPB-06-20")
        for s in brain.route_question_deterministic("macam mana nak tutup taska ada HFMD").selected_sop_ids
    )
    assert any(
        s.startswith("UIP-UMUM-03-07")
        for s in brain.route_question_deterministic("OKS enggan terima saman mahkamah").selected_sop_ids
    )
    assert any(
        s.startswith("UIP-UMUM-04-07")
        for s in brain.route_question_deterministic("cara ambil gambar guna DSLR").selected_sop_ids
    )
    assert any(
        s.startswith("UIP-UMUM-01-22")
        for s in brain.route_question_deterministic("rakaman bodycam semasa pemeriksaan").selected_sop_ids
    )
    assert any(
        s.startswith("UIP-UMUM-02-07")
        for s in brain.route_question_deterministic("buka IP kes OKS mengaku salah").selected_sop_ids
    )

    # 4. Multi-turn follow-up resolution
    resolved_q, history_block = UIPAdvisorService._resolve_followup_question(
        "Berapa kompaunnya?",
        [{"question": "Pekerja restoran tiada suntikan tifoid Peraturan 31 PPKM 2009", "answer": "RM250"}],
    )
    assert "tifoid" in resolved_q.lower()
    assert "tifoid" in history_block.lower()

    # 5. Anti-miscitation validator catches abbreviated, fabricated subsections, SOP IDs & S.4(4)/S.16(3)
    val_res = validate_legal_output(
        {
            "ringkasan_eksekutif": (
                "S. 99(9) Akta 852 dan Seksyen 16(9) Akta 852 serta rujuk SOP UIP-PPKHT-01-12, "
                "UIP-UMUM-01-23 dan UIP-FAKE-99-99. Kesalahan Seksyen 4(4) Akta 281 boleh dikompaun "
                "dan Seksyen 16(3) Akta 852 denda maksimum RM10,000."
            )
        }
    )
    assert val_res["passed"] is False
    inv_dump = " | ".join(val_res["invalid_citations"])
    assert "99(9)" in inv_dump
    assert "16(9)" in inv_dump
    assert "UIP-PPKHT-01-12" in inv_dump
    assert "UIP-UMUM-01-23" in inv_dump
    assert "UIP-FAKE-99-99" in inv_dump
    assert len(val_res["penalty_mismatches"]) >= 2

    # 6. Active SOP directory endpoints (/api/legal/sops)
    headers = _get_auth_headers()
    assert client.get("/api/legal/sops").status_code == 401
    sops_resp = client.get("/api/legal/sops", headers=headers)
    assert sops_resp.status_code == 200
    sops_body = sops_resp.json()
    assert sops_body["total"] == 33
    assert len(sops_body["sops"]) == 33
    assert len(sops_body["items"]) == 33
    assert len(sops_body.get("pekeliling_rujukan") or []) >= 1
    assert all("PPKHT" not in item["sop_id"].upper() for item in sops_body["sops"])
    assert all(item.get("akta") and item.get("tajuk") for item in sops_body["sops"])

    sop_detail = client.get("/api/legal/sops/UIP-UMUM-02-24", headers=headers)
    assert sop_detail.status_code == 200
    assert "Akta Makanan" in sop_detail.json()["markdown_content"]
    assert sop_detail.json().get("structured", {}).get("schema_version") == "2.0"
    assert client.get("/api/legal/sops/UIP-PPKHT-01-12", headers=headers).status_code == 404

    # 7. Unauthenticated /api/status redacts gemini.masked_api_key
    unauth_status = client.get("/api/status").json()
    assert unauth_status.get("masked_api_key") == ""
    assert (unauth_status.get("gemini") or {}).get("masked_api_key") == ""

    # 8. Advisor static scenario guard: online sale & procedural queries not hijacked by ak852_jual_obd
    online_resp = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Peniaga jual vape secara dalam talian di TikTok dan Shopee, seksyen apa?",
            "akta_hint": "Akta 852",
            "use_ai": False,
        },
    )
    assert online_resp.status_code == 200
    online_body = online_resp.json()
    assert "sop_routing" in online_body
    assert "10(1)" in json.dumps(online_body, ensure_ascii=False) or "7(1)" in json.dumps(online_body, ensure_ascii=False)

    # 9. Compound checker: invalid MyKad month, non-compoundable S.13A(2) with PPKM mention, and Akta 852 P.U.(A) 259/2024
    comp_bad_ic = client.post(
        "/api/check-compound",
        headers=headers,
        json={
            "no_notis": "KKM/KOM/852/2026/901",
            "nama_penerima": "Ali bin Abu",
            "no_kp": "841319015523",
            "nama_premis": "Restoran Maju",
            "alamat_kejadian": "No. 1, Jalan Maju, Kuala Nerus",
            "tarikh_masa": "18/11/2026, 10.30 pagi",
            "peruntukan_undang": "Seksyen 16(2) Akta 852",
            "peruntukan_kompaun": "Seksyen 48 Akta 852 [P.U. (A) 259/2024]",
            "kesalahan_ringkas": "Pada 18/11/2026, didapati menghisap rokok di kawasan larangan merokok tempat makan.",
            "amaun_kompaun_rm": "RM 250.00",
            "tempoh_bayaran": "30 hari dari tarikh tawaran kompaun",
            "pegawai_pengeluar": "PPKP Amirul",
            "no_kad_kuasa": "KKM-001",
        },
    )
    assert comp_bad_ic.status_code == 200
    comp_bad_body = comp_bad_ic.json()
    k02 = next(c for c in comp_bad_body["checks"] if c["code"] == "K02")
    k06 = next(c for c in comp_bad_body["checks"] if c["code"] == "K06")
    assert k02["status"] != "LULUS"
    assert k06["status"] == "LULUS"
    assert not comp_bad_body["suggested_offense_text"].lower().startswith("pada 18/11/2026, pada")

    comp_13a = client.post(
        "/api/check-compound",
        headers=headers,
        json={
            "no_notis": "KKM/KOM/281/2026/902",
            "nama_penerima": "Syarikat Makanan Maju",
            "no_kp": "880512-11-5211",
            "nama_premis": "Restoran Maju",
            "alamat_kejadian": "No. 1, Jalan Maju, Kuala Nerus",
            "tarikh_masa": "18/11/2026, 10.30 pagi",
            "peruntukan_undang": "Seksyen 13A(2) Akta Makanan 1983 (PPKM 2009)",
            "peruntukan_kompaun": "Seksyen 33 Akta Makanan 1983",
            "kesalahan_ringkas": "Menjual makanan mengandungi bangkai lipas di dalam mee goreng.",
            "amaun_kompaun_rm": "RM 500.00",
            "tempoh_bayaran": "14 hari dari tarikh serahan notis",
            "pegawai_pengeluar": "PPKP Amirul",
            "no_kad_kuasa": "KKM-001",
        },
    )
    assert comp_13a.status_code == 200
    k06_13a = next(c for c in comp_13a.json()["checks"] if c["code"] == "K06")
    assert k06_13a["status"] == "GAGAL"


def test_v2_33_sops_structured_and_p0_p1_fixes() -> None:
    """Sahkan kesemua penambahbaikan menyeluruh v2:
    1. 33 SOP aktif berstruktur (8 Akta 852 UIP-AKPMDKA-01..08 + 3 UMUM 04/05/06 + 22 KKM Feb 2024), 0 PPKHT.
    2. Pekeliling KPK Bil 18/2024 (#09) dengan amaran imbasan halaman ganjil tidak lengkap.
    3. P0 Fix: CompoundNoticeChecker tidak lagi ranap HTTP 500 (TypeError) apabila repealed_hits memulangkan dict;
       Notis S.32B bagi makanan (PPKM 2009) kekal LULUS manakala S.32B bagi rokok/PPKHT GAGAL.
    4. P0 Fix: Pintu gerbang [KRITIKAL] SOP Pra-TPR dalam IPAuditorService kini aktif menyekat K/S & menyuntik SOP-K01.
    5. P1 Fix: HybridModelRouter menguatkuasakan temperature=0.0 merentas semua model Gemini (2.5, 3.x, 4.x).
    """
    from backend.core.model_router import UIPModelRouter
    from backend.services.sop_brain import get_sop_brain

    headers = _get_auth_headers()
    brain = get_sop_brain()

    # 1. Semak 8 SOP Akta 852 + 3 SOP UMUM 2024 diindeks & berstruktur v2
    expected_new = [
        "UIP-AKPMDKA-01-24",
        "UIP-AKPMDKA-02-24",
        "UIP-AKPMDKA-03-24",
        "UIP-AKPMDKA-04-24",
        "UIP-AKPMDKA-05-24",
        "UIP-AKPMDKA-06-24",
        "UIP-AKPMDKA-07-24",
        "UIP-AKPMDKA-08-24",
        "UIP-UMUM-04-24",
        "UIP-UMUM-05-24",
        "UIP-UMUM-06-24",
    ]
    for stem in expected_new:
        detail_resp = client.get(f"/api/legal/sops/{stem}", headers=headers)
        assert detail_resp.status_code == 200, f"SOP aktif baharu hilang: {stem}"
        body = detail_resp.json()
        struct = body.get("structured")
        assert isinstance(struct, dict) and struct.get("schema_version") == "2.0"
        total_steps = sum(len(ph.get("langkah") or []) for ph in (struct.get("fasa_kerja") or []))
        assert total_steps >= 3, f"{stem} langkah terlalu sedikit: {total_steps}"
        assert body.get("cleaned_markdown")

    # Semak [NOTA PINDAAN] Akta A1742 / P.U.(A) 139/2025 pada UIP-APPPB-01-21
    apppb_detail = client.get("/api/legal/sops/UIP-APPPB-01-21", headers=headers).json()
    assert apppb_detail.get("has_nota_pindaan") is True
    assert any("A1742" in str(n.get("tajuk", "")) for n in (apppb_detail["structured"]["nota_pindaan"] or []))

    # Semak penghalaan deterministik bagi 8 SOP Akta 852 & 3 SOP UMUM 2024
    assert "UIP-AKPMDKA-01-24" in brain.route_question_deterministic(
        "Keluarkan Notis Seksyen 47 dan kompaun S.48 Akta 852 bagi lelaki merokok di kedai makan"
    ).selected_sop_ids
    assert "UIP-AKPMDKA-02-24" in brain.route_question_deterministic(
        "Mohon waran geledah Majistret Seksyen 32 Akta 852 untuk stor vape haram"
    ).selected_sop_ids
    assert "UIP-AKPMDKA-03-24" in brain.route_question_deterministic(
        "Geledah tanpa waran Seksyen 33 Akta 852 di kedai vape"
    ).selected_sop_ids
    assert "UIP-AKPMDKA-04-24" in brain.route_question_deterministic(
        "Prosedur persampelan produk merokok Seksyen 28(2) Akta 852"
    ).selected_sop_ids
    assert "UIP-AKPMDKA-05-24" in brain.route_question_deterministic(
        "Kedai runcit jual rokok sebatang-sebatang dan pamer vape terbuka di bawah Akta 852"
    ).selected_sop_ids
    assert "UIP-AKPMDKA-06-24" in brain.route_question_deterministic(
        "Prosedur penyitaan barang kes vape Seksyen 35 Akta 852"
    ).selected_sop_ids
    assert "UIP-AKPMDKA-07-24" in brain.route_question_deterministic(
        "Pemilik mohon pemulangan sementara barang kes vape yang disita Akta 852"
    ).selected_sop_ids
    assert "UIP-AKPMDKA-08-24" in brain.route_question_deterministic(
        "Tatacara penghantaran barang kes cecair vape Akta 852 ke Jabatan Kimia makmal"
    ).selected_sop_ids
    assert "UIP-UMUM-04-24" in brain.route_question_deterministic(
        "Cara keluarkan notis kompaun Seksyen 32B Akta Makanan 1983 bagi pekerja restoran tiada suntikan tifoid PPKM 2009"
    ).selected_sop_ids
    assert "UIP-UMUM-05-24" in brain.route_question_deterministic(
        "Prosedur pengurusan eksibit dan daftar stor barang kes UIP"
    ).selected_sop_ids
    assert "UIP-UMUM-06-24" in brain.route_question_deterministic(
        "Prosedur risikan undang-undang kesihatan awam sebelum serbuan"
    ).selected_sop_ids

    # 2. Semak Pekeliling KPK Bil 18/2024 (#09) dengan amaran imbasan tidak lengkap
    sops_list = client.get("/api/legal/sops?akta=Akta%20852", headers=headers).json()
    assert sops_list["total"] >= 8
    pek = sops_list.get("pekeliling_rujukan") or []
    assert any("18/2024" in str(p.get("kod", "")) and "ganjil" in str(p.get("amaran_ketidaklengkapan", "")).lower() for p in pek)

    # 3. P0 Fix: CompoundChecker repealed_hits dict (PPKHT 2004 / tobacco S.32B) tidak ranap HTTP 500
    comp_repealed = client.post(
        "/api/check-compound",
        headers=headers,
        json={
            "no_notis": "KKM/KOM/TEST/2026/991",
            "nama_penerima": "Ahmad bin Ali",
            "no_kp": "900512-11-5211",
            "nama_premis": "Kedai Kopi Sentosa",
            "alamat_kejadian": "No. 10, Jalan Sultan, Kuala Nerus",
            "tarikh_masa": "18/11/2026, 10.30 pagi",
            "peruntukan_undang": "Peraturan 11(1)(d) PPKHT 2004 / Seksyen 32B Akta Makanan 1983",
            "peruntukan_kompaun": "Borang 4 PPKHT 2004",
            "kesalahan_ringkas": "Didapati menghisap rokok dan vape di kawasan kedai makan larangan merokok.",
            "amaun_kompaun_rm": "RM 250.00",
            "tempoh_bayaran": "14 hari dari tarikh serahan notis",
            "pegawai_pengeluar": "PPKP Amirul",
            "no_kad_kuasa": "KKM-001",
        },
    )
    assert comp_repealed.status_code == 200
    k06_rep = next(c for c in comp_repealed.json()["checks"] if c["code"] == "K06")
    assert k06_rep["status"] == "GAGAL"
    assert "852" in k06_rep["note"]

    # S.32B Akta Makanan 1983 bagi keselamatan makanan (PPKM 2009) kekal 100% SAH (LULUS)
    comp_food_32b = client.post(
        "/api/check-compound",
        headers=headers,
        json={
            "no_notis": "KKM/KOM/281/2026/992",
            "nama_penerima": "Siti binti Hassan",
            "no_kp": "920415-11-5222",
            "nama_premis": "Restoran Selera Pantai",
            "alamat_kejadian": "No. 5, Jalan Gong Badak, Kuala Nerus",
            "tarikh_masa": "18/11/2026, 11.00 pagi",
            "peruntukan_undang": "Peraturan 31(1) PPKM 2009 (Notis Seksyen 32B Akta Makanan 1983)",
            "peruntukan_kompaun": "Seksyen 33 Akta Makanan 1983",
            "kesalahan_ringkas": "Pengendali makanan didapati tidak mempunyai rekod suntikan vaksin antitifoid yang sah semasa pemeriksaan premis.",
            "amaun_kompaun_rm": "RM 250.00",
            "tempoh_bayaran": "14 hari dari tarikh serahan notis",
            "pegawai_pengeluar": "PPKP Amirul",
            "no_kad_kuasa": "KKM-001",
        },
    )
    assert comp_food_32b.status_code == 200
    k06_food = next(c for c in comp_food_32b.json()["checks"] if c["code"] == "K06")
    assert k06_food["status"] == "LULUS"

    # 4. P0 Fix: Pre-TPR [KRITIKAL] SOP gate menolak K/S dan menyuntik kuiri SOP-K01
    resp_crit_audit = client.post(
        "/api/audit-ip",
        headers=headers,
        data={
            "text": (
                "Kertas Siasatan lengkap dengan Borang 114, Saman, Diari Siasatan, Rakaman Percakapan S.112 KTJ. "
                "Kes remaja hisap vape di kedai makan, dikeluarkan Notis Seksyen 32B Akta Makanan 1983 dan Borang 4 PPKHT 2004. "
                "Tiada sijil Seksyen 90A dilampirkan."
            ),
            "akta_utama": "Akta 852",
            "use_ollama": "false",
            "fast_mode": "true",
        },
    )
    assert resp_crit_audit.status_code == 200
    crit_body = resp_crit_audit.json()
    assert crit_body["readiness_status"] == "DITOLAK / ADA KUIRI KRITIKAL"
    assert any(str(q.get("code", "")).startswith("SOP-K") for q in (crit_body.get("kuiri_tpr") or []))

    # 5. Model Gemini 4 / Helium menggugurkan temperature deprecated; gemini-3.5-flash-lite mengekalkan temperature=0.0
    for model_id in ("gemini-helium", "gemini-4-hydrogen", "gemini-4-argon"):
        cfg = UIPModelRouter._build_generate_content_config(
            model_name=model_id,
            temperature=0.0,
            schema={"type": "object", "properties": {}},
            prefer_flash=False,
        )
        assert getattr(cfg, "temperature", None) is None
    cfg_lite = UIPModelRouter._build_generate_content_config(
        model_name="gemini-3.5-flash-lite",
        temperature=0.0,
        schema={"type": "object", "properties": {}},
        prefer_flash=True,
    )
    assert getattr(cfg_lite, "temperature", None) == 0.0

    # 6. /healthz probe DB berjaya
    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json().get("status") == "ok"


def test_route_advisor_query_decisions_api_single_call(monkeypatch) -> None:
    """Sahkan route_advisor_query() memanggil gemini-decision-1 sekali untuk 3 keputusan serentak."""
    from types import SimpleNamespace
    from backend.core.model_router import UIPModelRouter

    router = UIPModelRouter()
    router._advisor_route_cache.clear()
    calls: list[dict[str, object]] = []

    class _FakeDecisions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                answers={
                    "akta_utama": SimpleNamespace(
                        choice="Akta 281",
                        confidence=0.94,
                        probabilities={"Akta 852": 0.02, "Akta 281": 0.94},
                    ),
                    "is_followup": SimpleNamespace(noul=0.08),
                    "need_deep_ai": SimpleNamespace(noul=0.77),
                }
            )

    monkeypatch.setattr(
        router,
        "_resolve_decision_client",
        lambda: SimpleNamespace(decisions=_FakeDecisions()),
    )

    out = router.route_advisor_query(
        question="kedai runcit jual makanan borong dari thailand tanpa label bahasa melayu",
        conversation_history=[
            {"role": "user", "content": "Pelajar hisap vape di tandas sekolah"},
            {"role": "assistant", "content": "Seksyen 17(1) Akta 852"},
        ],
        akta_hint="Semua",
    )

    assert len(calls) == 1
    assert calls[0]["model"] == "gemini-decision-1"
    assert out["used_cloud_decision"] is True
    assert out["akta_utama"] == "Akta 281"
    assert out["akta_confidence"] >= 0.9
    assert out["is_followup"] is False
    assert out["need_deep_ai"] is True


def test_topic_switch_drops_stale_history_to_akta_281() -> None:
    """Pertukaran topik dari Akta 852 ke kes makanan import mesti memutus sejarah dan ke Akta 281."""
    headers = _get_auth_headers()
    resp = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "kedai runcit jual makanan borong dari thailand tanpa label bahasa melayu",
            "akta_hint": "Semua",
            "use_ai": False,
            "conversation_history": [
                {"role": "user", "content": "Kedai pamer vape secara terbuka di kaunter."},
                {"role": "assistant", "content": "Seksyen 10 Akta 852 — Larangan pameran produk merokok."},
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["akta_disyorkan"] == "Akta 281"
    assert body["is_followup"] is False
    assert body["scenario_id"] != "ak852_pamer_vape"
    assert body.get("route_decision", {}).get("akta_utama") == "Akta 281"


def test_anti_force_guess_blocks_ak852_pamer_vape_on_non_smoking_retail_queries() -> None:
    """Kata umum seperti 'kedai runcit', 'jual', 'premis' tidak boleh dipaksa padan ak852_pamer_vape."""
    headers = _get_auth_headers()
    for q in (
        "kedai runcit jual sos cili import tanpa alamat pengimport di label",
        "premis kedai runcit jual barangan borong makanan tanpa tarikh luput pada tin",
    ):
        resp = client.post(
            "/api/advisor/consult",
            headers=headers,
            json={"question": q, "akta_hint": "Semua", "use_ai": False},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["scenario_id"] != "ak852_pamer_vape"
        assert body["akta_disyorkan"] == "Akta 281"


def test_smart_auto_escalation_saves_ai_custom_query_and_reuses_qa_collection(monkeypatch) -> None:
    """Eskalasi automatik menukar rag_custom_query -> ai_custom_query, simpan ke qa_collection dan diguna semula."""
    import uuid
    from types import SimpleNamespace
    from backend.main import advisor_service
    from backend.rag.legal_engine import get_legal_library

    headers = _get_auth_headers()
    lib = get_legal_library()
    ak281_off = next(
        m
        for m in lib.master_offences_matrix
        if str(m.get("statute_id") or "") == "AKTA_281"
        and ("15" in str(m.get("offence_section") or "") or "13" in str(m.get("offence_section") or ""))
    )
    off_sec = str(ak281_off["offence_section"])
    pun_sec = str(ak281_off.get("penalty_section") or f"{off_sec} Akta Makanan 1983 [Akta 281]")

    advisor_service.clear_cache()
    advisor_service.router._advisor_route_cache.clear()

    ai_calls: list[str] = []

    class _FakeEscDecisions:
        def create(self, **kwargs):
            return SimpleNamespace(
                answers={
                    "akta_utama": SimpleNamespace(choice="Akta 281", confidence=0.95, probabilities={}),
                    "is_followup": SimpleNamespace(noul=0.05),
                    "need_deep_ai": SimpleNamespace(noul=0.90),
                }
            )

    monkeypatch.setattr(
        advisor_service.router,
        "_resolve_decision_client",
        lambda: SimpleNamespace(decisions=_FakeEscDecisions()),
    )
    monkeypatch.setattr(advisor_service.router, "_genai_client", object())

    def _fake_structured_ai(**kwargs):
        ai_calls.append("called")
        return (
            {
                "status_kesalahan": "ADA_KESALAHAN",
                "akta_disyorkan": "Akta 281",
                "tajuk_nasihat": f"Kesalahan Pelabelan Makanan Import ({off_sec} Akta Makanan 1983)",
                "ringkasan_keputusan": f"Ambil tindakan di bawah {off_sec} Akta Makanan 1983.",
                "keputusan_tindakan": f"Buka siasatan dan ambil sampel rasmi di bawah {off_sec} Akta 281.",
                "sesuai_buka_ip": True,
                "alasan_keputusan": (
                    f"Produk makanan yang dilabel atau dijual menyalahi keperluan "
                    f"{off_sec} Akta Makanan 1983 [Akta 281]."
                ),
                "sebab_tidak_menyalahi": "",
                "langkah_susulan_ppkp": ["Sita atau ambil sampel makanan import mengikut SOP BKKM."],
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Melanggar peruntukan makanan/pelabelan import",
                        "seksyen_kesalahan": f"{off_sec} Akta Makanan 1983",
                        "seksyen_hukuman": pun_sec,
                        "hukuman_maksimum": "Denda atau penjara mengikut Akta Makanan 1983",
                        "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Buka Kertas Siasatan (IP).",
                    }
                ],
                "sop_lapangan": [
                    "Periksa label pembungkusan makanan import dan rekod butiran pengimport.",
                    "Ambil gambar pembungkusan makanan dan keluarkan notis pemeriksaan premis.",
                ],
                "eksibit_wajib": ["Sampel bungkusan asal makanan bercetak label", "Resit belian rasmi"],
                "perangkap_kesilapan": ["Pastikan rujukan tepat kepada Akta Makanan 1983 [Akta 281]."],
                "templat_ringkas": f"Pelanggaran {off_sec} Akta Makanan 1983 terhadap bungkusan makanan import.",
                "nota_pindaan": None,
                "jawapan_4_lapisan_sop": None,
            },
            "gemini-4-hydrogen",
        )

    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _fake_structured_ai)

    unique_tag = uuid.uuid4().hex[:6]
    unique_q = f"Pengilang mi kuning basah {unique_tag} mencampurkan bahan pewarna tiruan amaranth E123 melebihi had standard makmal"

    r1 = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={"question": unique_q, "akta_hint": "Semua", "use_ai": False},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["auto_escalated"] is True
    assert b1["ai_succeeded"] is True
    assert b1["scenario_id"] == "ai_custom_query"
    assert b1["legal_validation"]["passed"] is True
    assert len(ai_calls) == 1

    # Panggilan kedua dengan soalan sama mesti memetik Koleksi Q&A Pakar tanpa memanggil AI lagi
    def _fail_if_ai_called(**kwargs):
        raise AssertionError("AI tidak sepatutnya dipanggil semula apabila jawapan telah disimpan dalam qa_collection!")

    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _fail_if_ai_called)

    r2 = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={"question": unique_q, "akta_hint": "Semua", "use_ai": False},
    )
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["from_qa_collection"] is True
    assert b2["scenario_id"] == "ai_custom_query"
    assert len(ai_calls) == 1


def test_runtime_settings_auto_migrates_legacy_gemini_25_models(tmp_path) -> None:
    """Tetapan DB lama gemini-2.5-* mesti bermigrasi automatik kepada gemini-4-* semasa permulaan."""
    from backend.core.config import DEFAULT_MULTIMODAL_MODEL, DEFAULT_REASONING_MODEL, settings
    from backend.core.database import UIPDatabase

    prev_vals = {
        "standard_fallback_model": settings.standard_fallback_model,
        "multimodal_model": settings.multimodal_model,
        "reasoning_model": settings.reasoning_model,
        "sop_brain_router_model": settings.sop_brain_router_model,
        "sop_brain_answer_model": settings.sop_brain_answer_model,
    }
    try:
        db = UIPDatabase(db_path=tmp_path / "legacy_models.db")
        with db._connect() as conn:
            for k, v in (
                ("standard_fallback_model", "gemini-2.5-flash"),
                ("multimodal_model", "gemini-2.5-flash"),
                ("reasoning_model", "gemini-2.5-pro"),
                ("sop_brain_router_model", "gemini-2.5-flash"),
                ("sop_brain_answer_model", "gemini-2.5-pro"),
            ):
                conn.execute(
                    """
                    INSERT INTO runtime_settings (key, value, updated_at)
                    VALUES (?, ?, '2025-01-01T00:00:00Z')
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """,
                    (k, v),
                )
            conn.commit()
        loaded = db.load_runtime_settings_into_config()
        assert loaded["standard_fallback_model"] == DEFAULT_MULTIMODAL_MODEL
        assert loaded["multimodal_model"] == DEFAULT_MULTIMODAL_MODEL
        assert loaded["reasoning_model"] == DEFAULT_REASONING_MODEL
        assert loaded["sop_brain_router_model"] == DEFAULT_MULTIMODAL_MODEL
        assert loaded["sop_brain_answer_model"] == DEFAULT_REASONING_MODEL
        assert "gemini-2.5" not in "".join(loaded.values())
    finally:
        settings.apply_overrides(prev_vals)


def test_seed_prewarmed_qa_bank_preserves_records_on_restart_and_fast_cache(tmp_path) -> None:
    """Mulakan semula _init_schema() TIDAK boleh memadam rekod qa-pw-* dan carian cache mesti < 50ms."""
    import time
    from backend.core.database import UIPDatabase

    db = UIPDatabase(db_path=tmp_path / "qa_restart_cache.db")
    seed_res = db.seed_prewarmed_qa_bank()
    assert seed_res["inserted"] >= 450

    with db._connect() as conn:
        count_before = int(
            conn.execute("SELECT COUNT(*) FROM dev_archive_records WHERE id LIKE 'qa-pw-%'").fetchone()[0]
        )
    assert count_before >= 450

    # Simulasi pelayan mula semula (_init_schema())
    db._init_schema()
    with db._connect() as conn:
        count_after = int(
            conn.execute("SELECT COUNT(*) FROM dev_archive_records WHERE id LIKE 'qa-pw-%'").fetchone()[0]
        )
    assert count_after == count_before

    # Panaskan cache sekali, kemudian ukur kelajuan carian padanan (< 50ms)
    _ = db.find_similar_answered_question("pelajar menghisap vape di kawasan sekolah", akta_hint="Akta 852")
    t0 = time.perf_counter()
    hit = db.find_similar_answered_question("remaja hisap vape dalam tandas sekolah", akta_hint="Akta 852")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0
    assert hit is None or isinstance(hit, dict)


def test_free_typed_water_vending_machine_uses_ai_first_and_never_returns_expiry_template(monkeypatch) -> None:
    """
    Soalan taip bebas mengenai Mesin Jual Air tumpang sewa tapak (is_scenario_click=False, use_ai=True)
    mesti masuk laluan AI + Agent Search dan DILARANG memulangkan templat Peraturan 14(9)(b) tarikh luput.
    """
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import backend.rag.agent_search_client as as_mod
    from backend.main import advisor_service
    from backend.rag.agent_search_client import GroundingCheckResult, SearchCitationResult

    headers = _get_auth_headers()
    advisor_service.clear_cache()
    advisor_service.router._advisor_route_cache.clear()

    class _FakeMjaDecisions:
        def create(self, **kwargs):
            return SimpleNamespace(
                answers={
                    "akta_utama": SimpleNamespace(choice="Akta 281", confidence=0.96, probabilities={}),
                    "is_followup": SimpleNamespace(noul=0.05),
                    "need_deep_ai": SimpleNamespace(noul=0.92),
                }
            )

    monkeypatch.setattr(
        advisor_service.router,
        "_resolve_decision_client",
        lambda: SimpleNamespace(decisions=_FakeMjaDecisions()),
    )
    monkeypatch.setattr(advisor_service.router, "_genai_client", object())

    fake_as = MagicMock()
    fake_as.is_active = True
    fake_as._last_search_summary = (
        "Panduan BKKM/PUU: Sitaan Mesin Jual Air tidak berlesen dijalankan terhadap pengendali/pemilik mesin "
        "mengikut Peraturan 360C(4) PPM 1985, Peraturan 55 PPKM 2009 & Seksyen 4(1)(f) Akta Makanan 1983."
    )
    fake_as.search_bkkm_and_puu.return_value = [
        SearchCitationResult(
            document_id="bkkm_mja_360c_01",
            title="Panduan Penguatkuasaan Mesin Jual Air (MJA) BKKM & PUU KKM",
            uri="",
            snippet="Pemilik mesin jual air (bukan tuan kedai dobi penyewa tapak) ialah pihak bertanggungjawab di bawah Peraturan 55 PPKM 2009.",
            authority_tier="2",
            data_store_id="uip-rujukan-bkkm-v1",
            relevance_score=0.94,
        )
    ]
    fake_as.check_grounding.return_value = GroundingCheckResult(
        enabled=True,
        fallback_used=False,
        support_score=0.93,
        threshold=0.80,
        passed=True,
        status="LULUS",
        context_label="Tanya Pakar UIP",
    )
    fake_as.rerank_candidates.side_effect = lambda query, candidates, top_n=5, **kwargs: list(candidates)[:top_n]
    monkeypatch.setattr(as_mod, "get_agent_search_client", lambda reset=False: fake_as)

    captured_prompts: list[str] = []

    def _fake_mja_ai(**kwargs):
        captured_prompts.append(str(kwargs.get("input_payload") or ""))
        return (
            {
                "status_kesalahan": "ADA_KESALAHAN",
                "akta_disyorkan": "Akta 281",
                "tajuk_nasihat": "Mesin Jual Air (MJA) Tumpang Tapak Tidak Berlesen & Muncung Berlumut",
                "ringkasan_keputusan": (
                    "Boleh lak atau sita mesin di bawah Seksyen 4(1)(f) Akta Makanan 1983 sekiranya air/keadaan muncung tidak suci "
                    "memudaratkan kesihatan, tetapi notis kesalahan dan pendakwaan mesti ditujukan kepada pemilik sebenar MJA."
                ),
                "keputusan_tindakan": "LAK / SITA SEMENTARA S.4(1)(f) & KESAN PEMILIK MJA (P.55 PPKM 2009)",
                "sesuai_buka_ip": True,
                "alasan_keputusan": (
                    "Walaupun MJA menumpang sewa tapak di hadapan kedai dobi, liabiliti utama terletak pada pengendali/pemilik MJA "
                    "di bawah Peraturan 55 Peraturan-Peraturan Kebersihan Makanan 2009 dan Peraturan 360C PPM 1985. "
                    "PPKP boleh melak/sita sementara di bawah Seksyen 4(1)(f) Akta Makanan 1983 bagi mencegah bahaya kesihatan serta "
                    "menjejak pemilik melalui rekod sewaan tapak tuan kedai dobi dan pelekat syarikat pada mesin."
                ),
                "sebab_tidak_menyalahi": "",
                "langkah_susulan_ppkp": [
                    "Ambil keterangan S.112 KTJ daripada tuan kedai dobi mengenai perjanjian sewa tapak pemilik MJA."
                ],
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Mengendali atau menyenggara mesin jual air tidak bersih dan tidak mematuhi standard",
                        "seksyen_kesalahan": "Peraturan 55 Peraturan-Peraturan Kebersihan Makanan 2009",
                        "seksyen_hukuman": "Peraturan 55 Peraturan-Peraturan Kebersihan Makanan 2009 dibaca bersama Akta Makanan 1983",
                        "hukuman_maksimum": "Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun",
                        "boleh_kompaun": "Sita/lak mesin S.4(1)(f) Akta 281 jika risiko pencemaran serius & buka siasatan pemilik MJA.",
                    }
                ],
                "sop_lapangan": [
                    "Gambar muncung berlumut & keseluruhan MJA termasuk pelekat nombor siri/syarikat.",
                    "Rakaman S.112 KTJ tuan kedai dobi untuk mendapatkan identiti pemilik MJA penyewa tapak.",
                    "Keluarkan Borang Senarai Benda Disita / Notis Lak S.4(1)(f) Akta 281 dan serahkan salinan kepada pemilik MJA.",
                ],
                "eksibit_wajib": [
                    "Gambar muncung berlumut + Sijil S.90A(2)",
                    "Resit / perjanjian sewaan tapak antara kedai dobi dan pemilik MJA",
                ],
                "perangkap_kesilapan": [
                    "Jangan keluarkan pertuduhan PPKM atas tuan kedai dobi sebagai pengendali jika terbukti hanya menyewa tapak kepada pemilik MJA berasingan."
                ],
                "templat_ringkas": "Siasatan Mesin Jual Air tidak berlesen dan muncung berlumut tumpang tapak di hadapan kedai dobi.",
                "nota_pindaan": None,
                "jawapan_4_lapisan_sop": None,
            },
            "gemini-4-hydrogen (Gemini API)",
        )

    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _fake_mja_ai)

    q_mja = (
        "mesin jual air depan kedai dobi ni tak ada lesen KKM dan muncung air dia berlumut, "
        "tapi pemilik mesin tu bukan tuan kedai dobi, dia cuma tumpang sewa tapak. "
        "Boleh ke kalau saya keluarkan notis atau sita terus mesin tu tanpa cari pemilik mesin dulu"
    )
    resp = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": q_mja,
            "akta_hint": "Semua",
            "use_ai": True,
            "is_scenario_click": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    dumped = json.dumps(body, ensure_ascii=False)
    assert body["ai_attempted"] is True
    assert body["ai_succeeded"] is True
    assert body["from_qa_collection"] is False
    assert body["scenario_id"] == "ai_custom_query"
    assert body["akta_disyorkan"] == "Akta 281"
    assert "14(9)(b)" not in dumped
    assert "RUJUKAN TEMPLAT SOP UMUM" not in (captured_prompts[0] if captured_prompts else "")
    assert fake_as.search_bkkm_and_puu.call_count >= 1
    assert fake_as.check_grounding.call_count >= 1
    assert len(body.get("bkkm_puu_citations") or []) >= 1


def test_bank_qa_strict_92_percent_match_returns_fast_without_calling_llm(monkeypatch) -> None:
    """
    Soalan hampir seiras (>= 92%) dalam qa_collection terus memulangkan jawapan Bank Q&A tanpa LLM,
    manakala soalan dengan fakta undang-undang baharu (< 92%) wajib masuk ke laluan AI.
    """
    import uuid
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import backend.rag.agent_search_client as as_mod
    from backend.main import advisor_service
    from backend.rag.legal_engine import get_legal_library

    headers = _get_auth_headers()
    lib = get_legal_library()
    ak281_off = next(
        m
        for m in lib.master_offences_matrix
        if str(m.get("statute_id") or "") == "AKTA_281"
        and ("13" in str(m.get("offence_section") or "") or "15" in str(m.get("offence_section") or ""))
    )
    off_sec = str(ak281_off["offence_section"])
    pun_sec = str(ak281_off.get("penalty_section") or f"{off_sec} Akta Makanan 1983 [Akta 281]")

    advisor_service.clear_cache()
    advisor_service.router._advisor_route_cache.clear()
    fake_as = MagicMock()
    fake_as.is_active = True
    fake_as.search_bkkm_and_puu.return_value = []
    fake_as.check_grounding.return_value = None
    fake_as.rerank_candidates.side_effect = lambda query, candidates, top_n=5, **kwargs: list(candidates)[:top_n]
    monkeypatch.setattr(as_mod, "get_agent_search_client", lambda reset=False: fake_as)

    class _Fake281Decisions:
        def create(self, **kwargs):
            return SimpleNamespace(
                answers={
                    "akta_utama": SimpleNamespace(choice="Akta 281", confidence=0.95, probabilities={}),
                    "is_followup": SimpleNamespace(noul=0.05),
                    "need_deep_ai": SimpleNamespace(noul=0.80),
                    "is_same_legal_question": SimpleNamespace(noul=0.95),
                }
            )

    monkeypatch.setattr(
        advisor_service.router,
        "_resolve_decision_client",
        lambda: SimpleNamespace(decisions=_Fake281Decisions()),
    )
    monkeypatch.setattr(advisor_service.router, "_genai_client", object())

    ai_invocations: list[str] = []

    def _seed_ai(**kwargs):
        ai_invocations.append("seed")
        return (
            {
                "status_kesalahan": "ADA_KESALAHAN",
                "akta_disyorkan": "Akta 281",
                "tajuk_nasihat": f"Ujian Bank QA 92% ({off_sec} Akta Makanan 1983)",
                "ringkasan_keputusan": f"Ambil tindakan tegas di bawah {off_sec} Akta Makanan 1983.",
                "keputusan_tindakan": f"Buka IP dan ambil sampel di bawah {off_sec} Akta 281.",
                "sesuai_buka_ip": True,
                "alasan_keputusan": f"Kesalahan di bawah {off_sec} Akta Makanan 1983 [Akta 281].",
                "sebab_tidak_menyalahi": "",
                "langkah_susulan_ppkp": ["Sita stok terlibat mengikut prosedur BKKM."],
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Kesalahan makanan di bawah Akta 281",
                        "seksyen_kesalahan": f"{off_sec} Akta Makanan 1983",
                        "seksyen_hukuman": pun_sec,
                        "hukuman_maksimum": "Denda atau penjara mengikut Akta Makanan 1983",
                        "boleh_kompaun": "Buka IP dan sitaan S.4(1)(f).",
                    }
                ],
                "sop_lapangan": ["Sita bahan bukti dan rekod keterangan."],
                "eksibit_wajib": ["Sampel produk makanan & Sijil S.90A(2)"],
                "perangkap_kesilapan": ["Sahkan seksyen mengikut Akta 281."],
                "templat_ringkas": f"Pelanggaran {off_sec} Akta Makanan 1983.",
                "nota_pindaan": None,
                "jawapan_4_lapisan_sop": None,
            },
            "gemini-4-hydrogen (Gemini API)",
        )

    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _seed_ai)

    tag = uuid.uuid4().hex[:6]
    q_base = f"Kilang pemprosesan belacan {tag} didapati menggunakan pewarna merah rhodamine B terlarang dalam produk"
    r_seed = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={"question": q_base, "akta_hint": "Semua", "use_ai": True, "is_scenario_click": False},
    )
    assert r_seed.status_code == 200
    assert r_seed.json()["ai_succeeded"] is True
    assert len(ai_invocations) == 1

    # Soalan hampir seiras (>= 92%) -> mesti pulang dari Bank Q&A TANPA panggil LLM atau Agent Search
    fake_as.search_bkkm_and_puu.reset_mock()

    def _forbidden_ai(**kwargs):
        raise AssertionError("LLM tidak boleh dipanggil apabila padanan Bank Q&A >= 92% ditemui!")

    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _forbidden_ai)

    q_match_92 = f"Kilang pemprosesan belacan {tag} didapati menggunakan pewarna merah rhodamine B terlarang di dalam produk"
    r_hit = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": q_match_92,
            "akta_hint": "Semua",
            "use_ai": True,
            "is_scenario_click": False,
            "force_ai": False,
        },
    )
    assert r_hit.status_code == 200
    hit_body = r_hit.json()
    assert hit_body["from_qa_collection"] is True
    assert hit_body["matched_collection_similarity"] >= 92
    assert hit_body["ai_attempted"] is False
    fake_as.search_bkkm_and_puu.assert_not_called()

    # Tambah fakta undang-undang baharu -> tidak boleh padan >= 92%, mesti masuk laluan AI
    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _seed_ai)
    q_new_fact = (
        f"Kilang pemprosesan belacan {tag} menggunakan pewarna merah rhodamine B terlarang "
        "tetapi pemilik sudah menjual perniagaan kepada syarikat penyewa lain bulan lalu"
    )
    r_miss = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": q_new_fact,
            "akta_hint": "Semua",
            "use_ai": True,
            "is_scenario_click": False,
        },
    )
    assert r_miss.status_code == 200
    miss_body = r_miss.json()
    assert miss_body["from_qa_collection"] is False
    assert miss_body["ai_attempted"] is True
    assert len(ai_invocations) == 2


def test_is_scenario_click_true_returns_preset_template_immediately_without_ai(monkeypatch) -> None:
    """Klik Contoh Situasi (is_scenario_click=True) mesti memulangkan kad pratetap tanpa memanggil router atau LLM."""
    from backend.main import advisor_service

    headers = _get_auth_headers()
    advisor_service.clear_cache()

    def _forbidden(*args, **kwargs):
        raise AssertionError("Klik Contoh Situasi tidak boleh memanggil router atau LLM!")

    monkeypatch.setattr(advisor_service.router, "_genai_client", object())
    monkeypatch.setattr(advisor_service.router, "route_advisor_query", _forbidden)
    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _forbidden)

    resp = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": "Tapak pembinaan membiak Aedes, boleh kompaun atau buka IP?",
            "akta_hint": "Akta 154",
            "scenario_id": "ak154_aedes_tapak_bina",
            "use_ai": False,
            "is_scenario_click": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["scenario_id"] == "ak154_aedes_tapak_bina"
    assert body["akta_disyorkan"] == "Akta 154"
    assert body["ai_attempted"] is False
    assert body["from_qa_collection"] is False


def test_all_33_active_sops_api_payload_clean_and_modal_safe() -> None:
    """Mengesahkan kesemua 33 SOP aktif (termasuk UIP-AKPMDKA-05-24, UIP-UMUM-04-07, UIP-UMUM-02-07) selamat dirender modal SOP."""
    headers = _get_auth_headers()
    list_resp = client.get("/api/legal/sops", headers=headers)
    assert list_resp.status_code == 200
    sops = list_resp.json().get("sops") or []
    assert len(sops) == 33

    codes_to_test = [
        "UIP-AKPMDKA-05-24",
        "UIP-UMUM-04-07",
        "UIP-UMUM-04-07 (PINDAAN 2024)",
        "UIP-UMUM-02-07",
        "UIP-UMUM-02-07 (PINDAAN 2024)",
    ] + [str(item["file_stem"]) for item in sops]

    seen: set[str] = set()
    for code in codes_to_test:
        if code in seen:
            continue
        seen.add(code)
        detail_resp = client.get(f"/api/legal/sops/{code}", headers=headers)
        assert detail_resp.status_code == 200, f"Gagal muat SOP {code}"
        body = detail_resp.json()

        cleaned_md = str(body.get("cleaned_markdown") or "")
        assert cleaned_md, f"{code}: cleaned_markdown kosong"
        assert not cleaned_md.lstrip().startswith("---"), f"{code}: YAML frontmatter masih wujud"
        assert "sop_id:" not in cleaned_md[:120].lower(), f"{code}: sop_id YAML bocor ke cleaned_markdown"

        struct = body.get("structured")
        assert isinstance(struct, dict), f"{code}: structured mesti dict"
        assert struct.get("schema_version") == "2.0"
        assert isinstance(struct.get("fasa_kerja"), list)
        assert isinstance(struct.get("lampiran"), list)
        assert isinstance(struct.get("punca_kuasa"), list)

        for ph in struct.get("fasa_kerja") or []:
            assert isinstance(ph, dict)
            for st in ph.get("langkah") or []:
                assert isinstance(st, dict)
                kep = st.get("keputusan")
                assert kep is None or isinstance(kep, (str, dict)), (
                    f"{code}: jenis keputusan tidak sah {type(kep)}"
                )
                if isinstance(kep, dict):
                    assert set(kep.keys()).issubset({"soalan", "cabang_ya", "cabang_tidak"})


def test_parallel_retrieval_runs_agent_search_statutes_and_sop_router_concurrently(monkeypatch) -> None:
    """
    Laluan AI-First mesti menjalankan Agent Search (`search_bkkm_and_puu`),
    Pustaka Statut AGC (`search_statutes`), dan SOP Brain (`route_question`)
    secara selari melalui `ThreadPoolExecutor(max_workers=3)` dan menyertakan arahan Direct-Answer First.
    """
    import threading
    import uuid
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import backend.rag.agent_search_client as as_mod
    from backend.main import advisor_service
    from backend.rag.agent_search_client import GroundingCheckResult, SearchCitationResult
    from backend.services.sop_brain import get_sop_brain

    headers = _get_auth_headers()
    advisor_service.clear_cache()
    advisor_service.router._advisor_route_cache.clear()

    class _FakeParallelDecisions:
        def create(self, **kwargs):
            return SimpleNamespace(
                answers={
                    "akta_utama": SimpleNamespace(choice="Akta 281", confidence=0.95, probabilities={}),
                    "is_followup": SimpleNamespace(noul=0.05),
                    "need_deep_ai": SimpleNamespace(noul=0.90),
                }
            )

    monkeypatch.setattr(
        advisor_service.router,
        "_resolve_decision_client",
        lambda: SimpleNamespace(decisions=_FakeParallelDecisions()),
    )
    monkeypatch.setattr(advisor_service.router, "_genai_client", object())

    barrier = threading.Barrier(3, timeout=3.0)
    thread_ids: dict[str, int] = {}

    orig_search_statutes = advisor_service.router.rag_store.search_statutes

    def _concurrent_search_statutes(*args, **kwargs):
        thread_ids["statutes"] = threading.get_ident()
        barrier.wait()
        return orig_search_statutes(*args, **kwargs)

    monkeypatch.setattr(advisor_service.router.rag_store, "search_statutes", _concurrent_search_statutes)

    sop_brain = get_sop_brain()
    orig_route_det = sop_brain.route_question_deterministic

    def _concurrent_route_question(question: str, allow_local_fallback: bool = True):
        thread_ids["sop"] = threading.get_ident()
        barrier.wait()
        return orig_route_det(question)

    monkeypatch.setattr(sop_brain, "route_question", _concurrent_route_question)

    fake_as = MagicMock()
    fake_as.is_active = True
    fake_as._last_search_summary = "Ringkasan BKKM: Mesin jual air perlu lesen dan pemunya sebenar bertanggungjawab."

    def _concurrent_search_bkkm(*args, **kwargs):
        thread_ids["agent_search"] = threading.get_ident()
        barrier.wait()
        return [
            SearchCitationResult(
                document_id="bkkm_parallel_01",
                title="Panduan MJA BKKM",
                uri="",
                snippet="Peraturan 55 PPKM 2009 dan Peraturan 360C PPM 1985.",
                authority_tier="2",
                data_store_id="uip-rujukan-bkkm-v1",
                relevance_score=0.93,
            )
        ]

    fake_as.search_bkkm_and_puu.side_effect = _concurrent_search_bkkm
    fake_as.check_grounding.return_value = GroundingCheckResult(
        enabled=True,
        fallback_used=False,
        support_score=0.92,
        threshold=0.80,
        passed=True,
        status="LULUS",
        context_label="Tanya Pakar UIP",
    )
    fake_as.rerank_candidates.side_effect = lambda query, candidates, top_n=5, **kwargs: list(candidates)[:top_n]
    monkeypatch.setattr(as_mod, "get_agent_search_client", lambda reset=False: fake_as)

    captured_prompts: list[str] = []

    def _fake_llm(**kwargs):
        captured_prompts.append(str(kwargs.get("input_payload") or ""))
        return (
            {
                "status_kesalahan": "ADA_KESALAHAN",
                "akta_disyorkan": "Akta 281",
                "tajuk_nasihat": "Ujian Selarian Penguatkuasaan Mesin Jual Air",
                "ringkasan_keputusan": "BOLEH sita/lak mesin S.4(1)(f) Akta Makanan 1983 jika memudaratkan kesihatan, dan kompaun pemilik MJA di bawah Peraturan 55 PPKM 2009.",
                "keputusan_tindakan": "BOLEH sita S.4(1)(f) dan dakwa pemilik di bawah Peraturan 55 PPKM 2009.",
                "sesuai_buka_ip": True,
                "alasan_keputusan": "WAJIB siasat pemilik sebenar MJA mengikut Peraturan 55 PPKM 2009 sebelum notis kesalahan dikeluarkan.",
                "sebab_tidak_menyalahi": "",
                "langkah_susulan_ppkp": ["Rakam keterangan S.112 KTJ tuan kedai dobi."],
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Mengendali mesin jual air tidak mematuhi kebersihan",
                        "seksyen_kesalahan": "Peraturan 55 Peraturan-Peraturan Kebersihan Makanan 2009",
                        "seksyen_hukuman": "Peraturan 55 Peraturan-Peraturan Kebersihan Makanan 2009",
                        "hukuman_maksimum": "Denda maks RM10,000 atau penjara 2 tahun",
                        "boleh_kompaun": "Boleh dikompaun / buka IP jika serius",
                    }
                ],
                "sop_lapangan": ["Sita/lak muncung tercemar dan ambil gambar S.90A."],
                "eksibit_wajib": ["Gambar mesin + Perakuan S.90A(2)"],
                "perangkap_kesilapan": ["Jangan pertuduh penyewa tapak tanpa bukti pemilikan mesin."],
                "templat_ringkas": "Siasatan selarian MJA Akta 281.",
                "nota_pindaan": None,
                "jawapan_4_lapisan_sop": None,
            },
            "gemini-4-hydrogen (Gemini API)",
        )

    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _fake_llm)

    tag = uuid.uuid4().hex[:6]
    resp = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": f"Kilang air tumpang tapak kedai dobi {tag} tidak berlesen, boleh sita terus?",
            "akta_hint": "Semua",
            "use_ai": True,
            "is_scenario_click": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ai_succeeded"] is True
    assert len(body.get("bkkm_puu_citations") or []) == 1
    assert set(thread_ids.keys()) == {"statutes", "agent_search", "sop"}
    assert len(set(thread_ids.values())) == 3
    prompt_text = captured_prompts[0]
    assert "DIRECT-ANSWER FIRST" in prompt_text.upper()
    assert "BOLEH ..." in prompt_text and "TIDAK BOLEH ..." in prompt_text and "WAJIB ..." in prompt_text


def test_qa_collection_quality_gate_blocks_low_grounding_and_ppkht_and_force_ai_updates(monkeypatch) -> None:
    """
    Gerbang kualiti `qa_collection` mesti:
    (a) Menolak jawapan dengan `support_score < 0.70` daripada disimpan ke `qa_collection`;
    (b) Menolak jawapan yang memetik PPKHT 2004 mansuh tanpa menyekat amaran nota pindaan Akta 852;
    (c) Menyimpan jawapan AI sah (`support_score >= 0.70`) dan membenarkan `force_ai: true` mengemas kini rekod tersebut.
    """
    import uuid
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import backend.rag.agent_search_client as as_mod
    from backend.core.database import is_qa_collection_eligible
    from backend.main import advisor_service
    from backend.rag.agent_search_client import GroundingCheckResult

    # (b) Semakan unit PPKHT 2004 vs Akta 852 [NOTA PINDAAN]
    assert (
        is_qa_collection_eligible(
            {
                "scenario_id": "ai_custom_query",
                "akta_disyorkan": "Akta 852",
                "tajuk_nasihat": "Kesalahan Merokok PPKHT",
                "keputusan_tindakan": "KELUARKAN KOMPAUN PPKHT 2004",
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Merokok di kawasan larangan",
                        "seksyen_kesalahan": "Peraturan 11(1)(d) PPKHT 2004",
                        "seksyen_hukuman": "Peraturan 11(2) PPKHT 2004",
                    }
                ],
                "is_fallback_response": False,
                "is_followup": False,
            }
        )
        is False
    )
    assert (
        is_qa_collection_eligible(
            {
                "scenario_id": "ai_custom_query",
                "akta_disyorkan": "Akta 852",
                "tajuk_nasihat": "Merokok di Premis Makan (Akta 852)",
                "ringkasan_keputusan": "BOLEH kompaun di bawah Seksyen 16(2) Akta 852.",
                "keputusan_tindakan": "KELUARKAN NOTIS S.47 AKTA 852",
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Merokok di tempat makan larangan",
                        "seksyen_kesalahan": "Seksyen 16(2) Akta 852",
                        "seksyen_hukuman": "Seksyen 16(2) Akta 852",
                    }
                ],
                "nota_pindaan": "[NOTA PINDAAN] PPKHT 2004 telah dimansuhkan mulai 1 Oktober 2024 dan digantikan oleh Akta 852.",
                "is_fallback_response": False,
                "is_followup": False,
            }
        )
        is True
    )

    headers = _get_auth_headers()
    advisor_service.clear_cache()
    advisor_service.router._advisor_route_cache.clear()

    class _Fake281Decisions:
        def create(self, **kwargs):
            return SimpleNamespace(
                answers={
                    "akta_utama": SimpleNamespace(choice="Akta 281", confidence=0.95, probabilities={}),
                    "is_followup": SimpleNamespace(noul=0.05),
                    "need_deep_ai": SimpleNamespace(noul=0.88),
                }
            )

    monkeypatch.setattr(
        advisor_service.router,
        "_resolve_decision_client",
        lambda: SimpleNamespace(decisions=_Fake281Decisions()),
    )
    monkeypatch.setattr(advisor_service.router, "_genai_client", object())

    fake_as = MagicMock()
    fake_as.is_active = True
    fake_as._last_search_summary = ""
    fake_as.search_bkkm_and_puu.return_value = []
    fake_as.rerank_candidates.side_effect = lambda query, candidates, top_n=5, **kwargs: list(candidates)[:top_n]
    monkeypatch.setattr(as_mod, "get_agent_search_client", lambda reset=False: fake_as)

    current_payload: dict[str, object] = {"title": "", "score": 0.62, "passed": False}

    def _dynamic_ai(**kwargs):
        title_str = str(current_payload["title"])
        return (
            {
                "status_kesalahan": "ADA_KESALAHAN",
                "akta_disyorkan": "Akta 281",
                "tajuk_nasihat": title_str,
                "ringkasan_keputusan": f"BOLEH tindakan segera di bawah Peraturan 55 PPKM 2009 ({title_str}).",
                "keputusan_tindakan": "BUKA IP & SITA S.4(1)(f) AKTA 281",
                "sesuai_buka_ip": True,
                "alasan_keputusan": "Kesalahan pengendalian makanan di bawah Peraturan 55 PPKM 2009.",
                "sebab_tidak_menyalahi": "",
                "langkah_susulan_ppkp": ["Sita mesin dan ambil sampel."],
                "cadangan_pertuduhan": [
                    {
                        "perihal": "Kesalahan premis/mesin jual air makanan",
                        "seksyen_kesalahan": "Peraturan 55 Peraturan-Peraturan Kebersihan Makanan 2009",
                        "seksyen_hukuman": "Peraturan 55 Peraturan-Peraturan Kebersihan Makanan 2009",
                        "hukuman_maksimum": "Denda maks RM10,000 atau penjara 2 tahun",
                        "boleh_kompaun": "Boleh dikompaun / buka IP",
                    }
                ],
                "sop_lapangan": ["Sediakan gambar & borang sitaan."],
                "eksibit_wajib": ["Gambar eksibit & S.90A(2)"],
                "perangkap_kesilapan": ["Sahkan pemilik premis."],
                "templat_ringkas": f"Siasatan {title_str}.",
                "nota_pindaan": None,
                "jawapan_4_lapisan_sop": None,
            },
            "gemini-4-hydrogen (Gemini API)",
        )

    def _dynamic_grounding(**kwargs):
        return GroundingCheckResult(
            enabled=True,
            fallback_used=False,
            support_score=float(current_payload["score"]),  # type: ignore[arg-type]
            threshold=0.80,
            passed=bool(current_payload["passed"]),
            status="LULUS" if current_payload["passed"] else "PERLU SEMAKAN",
            context_label="Tanya Pakar UIP",
        )

    fake_as.check_grounding.side_effect = _dynamic_grounding
    monkeypatch.setattr(advisor_service.router, "_call_gemini_structured_json", _dynamic_ai)

    # (a) support_score = 0.62 < 0.70 -> TIDAK BOLEH masuk ke qa_collection
    tag_low = uuid.uuid4().hex[:6]
    current_payload.update({"title": f"Low Grounding {tag_low}", "score": 0.62, "passed": False})
    r_low = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": f"Ujian gerbang kualiti skor rendah {tag_low} mesin jual air kotor",
            "akta_hint": "Semua",
            "use_ai": True,
            "is_scenario_click": False,
        },
    )
    assert r_low.status_code == 200
    assert r_low.json()["agent_search_grounding"]["support_score"] == 0.62
    assert advisor_service.passes_qa_collection_quality_gate(r_low.json()) is False

    qa_low = client.get("/api/advisor/answered", headers=headers, params={"q": tag_low})
    assert qa_low.status_code == 200
    assert qa_low.json()["items"] == []

    # (c) support_score = 0.88 >= 0.70 -> DISIMPAN ke qa_collection sebagai v1, kemudian force_ai mengemas kini kepada v2
    tag_ok = uuid.uuid4().hex[:6]
    q_ok = f"Kilang memproses makanan {tag_ok} beroperasi tanpa penutup saluran pembetungan bersih"
    current_payload.update({"title": f"Rekod Sah V1 {tag_ok}", "score": 0.88, "passed": True})
    r_v1 = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={"question": q_ok, "akta_hint": "Semua", "use_ai": True, "is_scenario_click": False},
    )
    assert r_v1.status_code == 200
    assert advisor_service.passes_qa_collection_quality_gate(r_v1.json()) is True

    qa_v1 = client.get("/api/advisor/answered", headers=headers, params={"q": tag_ok})
    assert qa_v1.status_code == 200
    assert len(qa_v1.json()["items"]) == 1
    assert qa_v1.json()["items"][0]["tajuk_nasihat"] == f"Rekod Sah V1 {tag_ok}"

    # Klik 'Semak Semula dengan AI' (force_ai=True) -> jana v2 & kemas kini rekod QA
    current_payload.update({"title": f"Rekod Sah V2 {tag_ok}", "score": 0.94, "passed": True})
    r_v2 = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={
            "question": q_ok,
            "akta_hint": "Semua",
            "use_ai": True,
            "is_scenario_click": False,
            "force_ai": True,
        },
    )
    assert r_v2.status_code == 200
    assert r_v2.json()["from_qa_collection"] is False
    assert r_v2.json()["tajuk_nasihat"] == f"Rekod Sah V2 {tag_ok}"

    qa_v2 = client.get("/api/advisor/answered", headers=headers, params={"q": tag_ok})
    assert qa_v2.status_code == 200
    items_v2 = qa_v2.json()["items"]
    assert len(items_v2) == 1
    assert items_v2[0]["tajuk_nasihat"] == f"Rekod Sah V2 {tag_ok}"
    assert items_v2[0]["ask_count"] >= 2

    # Semakan susulan tanpa force_ai mesti memetik rekod V2 terkini daripada qa_collection
    r_cached = client.post(
        "/api/advisor/consult",
        headers=headers,
        json={"question": q_ok, "akta_hint": "Semua", "use_ai": True, "is_scenario_click": False, "force_ai": False},
    )
    assert r_cached.status_code == 200
    assert r_cached.json()["from_qa_collection"] is True
    assert r_cached.json()["tajuk_nasihat"] == f"Rekod Sah V2 {tag_ok}"


def test_fasa6_legal_validator_blocks_s2_s36_s16_old_akta342_and_handles_lookbehind() -> None:
    """
    Sahkan pengesahan akta Fasa 2 menolak Seksyen 1/2 (kecuali Akta 388/P.2 Akta 852),
    Seksyen 36 Akta 281 (mansuh A1702), Seksyen 16(1) Akta 852 sebagai pertuduhan,
    tuntutan denda lama RM1,000 Akta 342, mengesan corak look-behind, dan mengabaikan MMEF Part 4 Section 8A.
    """
    from backend.rag.legal_engine import (
        extract_legal_citations_from_text,
        get_legal_library,
        validate_legal_output,
    )

    lib_snap = get_legal_library().to_snapshot_dict()

    # 1. Seksyen 2 Akta 852 (Tafsiran) ditolak sebagai seksyen kesalahan aktif
    res_s2 = validate_legal_output(
        {
            "akta_disyorkan": "Akta 852",
            "keputusan_tindakan": "Tindakan di bawah Seksyen 2 Akta 852.",
            "cadangan_pertuduhan": [
                {
                    "perihal": "Kesalahan tafsiran",
                    "seksyen_kesalahan": "Seksyen 2 Akta 852",
                    "seksyen_hukuman": "Seksyen 2 Akta 852",
                    "hukuman_maksimum": "-",
                    "boleh_kompaun": "Tidak",
                }
            ],
        },
        legal_library=lib_snap,
    )
    assert res_s2["passed"] is False
    assert any("Seksyen/Peraturan 2" in msg or "Seksyen 2" in msg for msg in res_s2["invalid_citations"])

    # Seksyen 2 Akta 388 dan Peraturan 2 P.U.(A) 258/2024 dibenarkan
    res_s2_ok = validate_legal_output(
        {
            "akta_disyorkan": "Akta 388",
            "keputusan_tindakan": "Kiraan tempoh di bawah Seksyen 2 Akta 388 serta Peraturan 2 P.U.(A) 258/2024.",
            "cadangan_pertuduhan": [],
        },
        legal_library=lib_snap,
    )
    assert not any("bukan seksyen kesalahan aktif" in msg for msg in res_s2_ok["invalid_citations"])

    # 2. Seksyen 36 Akta 281 (mansuh Akta A1702 pada 1 Okt 2024) disekat
    res_s36 = validate_legal_output(
        {
            "akta_disyorkan": "Akta 281",
            "keputusan_tindakan": "Buka IP di bawah Seksyen 36 Akta 281.",
            "cadangan_pertuduhan": [
                {
                    "perihal": "Merokok",
                    "seksyen_kesalahan": "Seksyen 36 Akta 281",
                    "seksyen_hukuman": "Seksyen 36 Akta 281",
                    "hukuman_maksimum": "RM10,000",
                    "boleh_kompaun": "Tidak",
                }
            ],
        },
        legal_library=lib_snap,
    )
    assert res_s36["passed"] is False

    # 3. Seksyen 16(1) Akta 852 ditolak sebagai seksyen pertuduhan aktif
    res_s16 = validate_legal_output(
        {
            "akta_disyorkan": "Akta 852",
            "keputusan_tindakan": "Tuduh pemilik di bawah Seksyen 16(1) Akta 852.",
            "cadangan_pertuduhan": [
                {
                    "perihal": "Merokok di tempat awam",
                    "seksyen_kesalahan": "Seksyen 16(1) Akta 852",
                    "seksyen_hukuman": "Seksyen 16(2) Akta 852",
                    "hukuman_maksimum": "RM5,000",
                    "boleh_kompaun": "Boleh Kompaun",
                }
            ],
        },
        legal_library=lib_snap,
    )
    assert res_s16["passed"] is False

    # 4. Had kompaun lama Akta 342 RM1,000 disekat
    res_342_old = validate_legal_output(
        {
            "akta_disyorkan": "Akta 342",
            "keputusan_tindakan": "Had kompaun maksimum Seksyen 25 Akta 342 ialah RM1,000 bagi kesalahan Seksyen 22.",
            "cadangan_pertuduhan": [],
        },
        legal_library=lib_snap,
    )
    assert res_342_old["passed"] is False
    assert len(res_342_old["penalty_mismatches"]) >= 1

    # 5. Look-behind & senarai seksyen berkongsi serta abaikan kaedah makmal MMEF Part 4 Section 8A
    sample_text = (
        "Gunakan kuasa Akta 852 (S.43), Akta 154 (S.23A) & Akta 342 (S.24A). "
        "Kaedah makmal MMEF Part 4 Section 8A tidak boleh dianggap seksyen."
    )
    cits = extract_legal_citations_from_text(sample_text)
    pairs = {(c["base_number"], c["act_ref"]) for c in cits}
    assert any(num == "43" and "852" in act for num, act in pairs)
    assert any(num == "23A" and "154" in act for num, act in pairs)
    assert any(num == "24A" and "342" in act for num, act in pairs)
    assert not any(num == "8A" for num, _ in pairs)


def test_fasa6_database_postgres_snapshot_sql_and_utc_microseconds() -> None:
    """Sahkan `_utc_now_iso` ada mikrosaat, `logger` wujud, dan snapshot Postgres tidak guna `rowid`."""
    import contextlib
    import re
    import threading
    import backend.core.database as db_mod

    ts = db_mod._utc_now_iso()
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{6}$", ts), f"Format UTC tidak sah: {ts}"
    assert hasattr(db_mod, "logger")

    executed_sql: list[str] = []

    class _FakeCursor:
        def fetchall(self):
            return []

    class _FakeConn:
        def execute(self, sql, params=None):
            executed_sql.append(str(sql))
            return _FakeCursor()

    inst = object.__new__(db_mod.UIPDatabase)
    inst.use_postgres = True
    inst._qa_cache_lock = threading.RLock()
    inst._qa_cache_payload = None
    inst._qa_cache_ts = 0.0
    inst._qa_cache_ttl_sec = 30.0
    inst._connect = lambda: contextlib.nullcontext(_FakeConn())  # type: ignore[method-assign]

    snap = inst._get_cached_advisor_qa_snapshot()
    assert isinstance(snap, dict)
    assert len(executed_sql) == 1
    assert "ORDER BY created_at DESC, id DESC" in executed_sql[0]
    assert "rowid" not in executed_sql[0].lower()


def test_fasa6_uip_brain_skips_cache_on_gemini4_and_routes_once_in_audit(monkeypatch) -> None:
    """Sahkan `ensure_context_cache` langkau cache Gemini 4 & `audit_kertas_siasatan_structured` panggil router 1x."""
    from types import SimpleNamespace
    from backend.services.sop_brain.uip_brain import IUIPNerusBrain, RouteDecision

    brain = IUIPNerusBrain(api_key="test-key-fasa6", answer_model="gemini-4-hydrogen")
    assert brain.answer_model == "gemini-4-hydrogen"

    fake_client = SimpleNamespace(
        caches=SimpleNamespace(
            create=lambda **kwargs: (_ for _ in ()).throw(
                AssertionError("caches.create tidak boleh dipanggil pada model gemini-4-*")
            )
        ),
        models=SimpleNamespace(
            generate_content=lambda **kwargs: SimpleNamespace(text="ULASAN AUDIT PRA-TPR LENGKAP")
        ),
    )
    brain._client = fake_client
    brain._client_key_used = "test-key-fasa6"
    assert brain.ensure_context_cache() is None

    route_calls = 0

    def _fake_route(question: str) -> RouteDecision:
        nonlocal route_calls
        route_calls += 1
        return RouteDecision(
            akta_terlibat=["Akta 852"],
            selected_sop_ids=["UIP-AKPMDKA-05-24"],
            melibatkan_akta_852=True,
            sebab_pilihan="Ujian router sekali",
            amaran_statut_mansuh=None,
        )

    monkeypatch.setattr(brain, "route_question", _fake_route)
    res = brain.audit_kertas_siasatan_structured(
        teks_draf_ks_redacted="Draf K/S Akta 852 dengan Sijil Seksyen 90A(2) lengkap.",
        akta_kes="Akta 852",
        use_ai=True,
    )
    assert route_calls == 1
    assert res["mod"] == "audit_pra_tpr_gemini_temp_0"
    assert res["ulasan_pra_tpr"] == "ULASAN AUDIT PRA-TPR LENGKAP"


def test_fasa6_post_settings_returns_full_system_status() -> None:
    """Sahkan `POST /api/settings` oleh admin memulangkan `system_status` lengkap termasuk `qa_collection_count` & `sop_brain`."""
    dev_headers = _get_dev_admin_headers()
    cur = client.get("/api/settings", headers=dev_headers)
    assert cur.status_code == 200
    cur_model = cur.json().get("ollama_model") or "gemma3:12b"

    resp = client.post("/api/settings", headers=dev_headers, json={"ollama_model": cur_model})
    assert resp.status_code == 200
    body = resp.json()
    st = body.get("system_status")
    assert isinstance(st, dict)
    assert isinstance(st.get("qa_collection_count"), int)
    assert isinstance(st.get("sop_brain"), dict)


def test_fasa6_all_prewarmed_qa_bank_records_pass_legal_validator() -> None:
    """Sahkan semua rekod dalam `data/rujukan/prewarmed_qa_bank.json` lulus `validate_legal_output()` (0 gagal)."""
    from pathlib import Path
    from backend.rag.legal_engine import get_legal_library, validate_legal_output

    bank_path = Path("data/rujukan/prewarmed_qa_bank.json")
    assert bank_path.exists()
    payload = json.loads(bank_path.read_text(encoding="utf-8"))
    records = payload.get("qa_collection") or []
    assert len(records) >= 400

    lib_snap = get_legal_library().to_snapshot_dict()
    failed = []
    for rec in records:
        ans = rec.get("answer") or {}
        res = validate_legal_output(
            ans,
            legal_library=lib_snap,
            question_context=str(rec.get("question") or ""),
        )
        if not res["passed"]:
            failed.append((rec.get("id"), res["invalid_citations"], res["repealed_hits"], res["penalty_mismatches"]))
    assert not failed, f"Rekod prewarmed_qa_bank gagal pengesahan: {failed[:5]}"


def test_anti_mismatch_production_cases_and_lab_analyte_guard() -> None:
    """Sahkan kes anti-salah padan produksi & penapisan konflik parameter makmal berbeza."""
    from backend.core.database import _has_legal_fact_conflict
    from backend.rag.legal_engine import (
        evaluate_offence_elements_against_facts,
        get_legal_library,
    )

    # 1. Konflik parameter makmal (Adenovirus vs Rotavirus A) mesti ditolak daripada cache QA
    assert (
        _has_legal_fact_conflict(
            "makmal mkkm atau mka manakah akreditasi parameter adenovirus kod moh?",
            "makmal mkkm atau mka manakah akreditasi parameter rotavirus a kod moh?",
            {"akta_group": "Akta 281"},
        )
        is True
    )
    assert (
        _has_legal_fact_conflict(
            "makmal mkkm atau mka manakah akreditasi parameter adenovirus kod moh?",
            "makmal mkkm manakah menguji parameter adenovirus akreditasi samm?",
            {"akta_group": "Akta 281"},
        )
        is False
    )

    lib = get_legal_library()
    # 2. Makanan import Thailand -> Akta 281 / PPM 1985 (BUKAN Akta 852)
    q_th = "kedai borong menjual makanan import thailand sos dan keropok tanpa label bahasa melayu"
    gr_th = lib.search_closed_book_grounding(q_th, top_k=3)
    top_acts_th = {o.get("statute_id") for o in (gr_th.get("candidate_offences") or [])}
    assert any(sid in top_acts_th for sid in ("AKTA_281", "PPM_1985", "PPKM_2009"))
    assert "AKTA_852_S16_2" not in {o.get("offence_id") for o in (gr_th.get("candidate_offences") or [])}

    # 3. Pengawal keselamatan dewasa merokok di sekolah -> S.16(2) Akta 852, BUKAN S.17(1) OBD
    q_guard = "seorang pengawal keselamatan dewasa merokok di pondok pengawal sekolah"
    gr_guard = lib.search_closed_book_grounding(q_guard, akta_hint="Akta 852", top_k=4)
    guard_oids = [o.get("offence_id") for o in (gr_guard.get("candidate_offences") or [])]
    assert guard_oids and guard_oids[0] == "AKTA_852_S16_2"

    # 4. Makanan siap dimakan terdedah dihurungi lalat -> PPKM_2009_P37_1
    q_flies = "lauk makanan masak siap dimakan terdedah tanpa penutup dihurungi lalat di gerai"
    gr_flies = lib.search_closed_book_grounding(q_flies, top_k=4)
    flies_oids = [o.get("offence_id") for o in (gr_flies.get("candidate_offences") or [])]
    assert "PPKM_2009_P37_1" in flies_oids

    # 5. Perangkap statutori: OBD juruwang, luar pagar 3 meter, kedai khas P.6
    off_map = {o["offence_id"]: o for o in lib.master_offences_matrix}
    ev_worker = evaluate_offence_elements_against_facts(
        "remaja 17 tahun bekerja juruwang menjual rokok kepada dewasa di kaunter",
        off_map["AKTA_852_S17_1"],
    )
    assert ev_worker["action_blocked"] is True

    ev_3m = evaluate_offence_elements_against_facts(
        "lelaki dewasa merokok di tepi jalan luar pagar 3 meter dari bangunan masjid",
        off_map["AKTA_852_S16_2"],
    )
    assert ev_3m["action_blocked"] is True

    ev_khas = evaluate_offence_elements_against_facts(
        "kedai khas vape specialty shop mempamer vape di rak dalam premis tidak nampak dari luar",
        off_map["AKTA_852_S10_1"],
    )
    assert ev_khas["action_blocked"] is True


def test_fail_closed_is_same_legal_question_and_402_circuit_breaker(monkeypatch) -> None:
    """Sahkan gerbang fail-closed is_same_legal_question dan pemutus litar HTTP 402."""
    from types import SimpleNamespace
    from backend.core.model_router import (
        UIPModelRouter,
        classify_gemini_exception,
        get_gemini_circuit_status,
        reset_gemini_circuit,
        trip_gemini_circuit,
    )

    assert classify_gemini_exception(Exception("402 RESOURCE_EXHAUSTED: Your prepayment credits are depleted")) == "billing_402"
    assert classify_gemini_exception(Exception("429 TOO_MANY_REQUESTS quota")) == "rate_limit_429"

    router = UIPModelRouter()

    class _RejectSameDecisions:
        def create(self, **kwargs):
            return SimpleNamespace(
                answers={
                    "akta_utama": SimpleNamespace(choice="Akta 852", confidence=0.95, probabilities={}),
                    "is_followup": SimpleNamespace(noul=0.05),
                    "need_deep_ai": SimpleNamespace(noul=0.80),
                    "is_same_legal_question": SimpleNamespace(noul=0.12),
                }
            )

    monkeypatch.setattr(router, "_resolve_decision_client", lambda: SimpleNamespace(decisions=_RejectSameDecisions()))
    reset_gemini_circuit()
    route_res = router.route_advisor_query(
        question="pengawal keselamatan sekolah merokok di pondok pengawal",
        candidate_qa_question="pelajar sekolah merokok dalam tandas",
    )
    assert route_res["used_cloud_decision"] is True
    assert route_res["is_same_legal_question"] is False

    # Pemutus litar 402 melompat ke luar talian serta-merta tanpa memanggil client
    called = []
    monkeypatch.setattr(
        router,
        "_resolve_decision_client",
        lambda: SimpleNamespace(decisions=SimpleNamespace(create=lambda **kw: called.append(kw))),
    )
    trip_gemini_circuit("billing_402", "Prepayment credits depleted")
    try:
        st = get_gemini_circuit_status()
        assert st["open"] is True
        assert st["kind"] == "billing_402"
        fast_offline = router.route_advisor_query(question="soalan ujian pemutus litar")
        assert fast_offline["used_cloud_decision"] is False
        assert called == []
    finally:
        reset_gemini_circuit()
        assert get_gemini_circuit_status()["open"] is False


def test_compound_checker_rob_03_cap_and_akta_281_pp_consent() -> None:
    """Sahkan ROB (kod SSM 03) dihadkan RM5,000 di bawah Akta 342 S.25 & nota izin PP S.33(1) Akta 281."""
    headers = _get_auth_headers()
    base = {
        "no_notis": "KKM/KOM/2026/001",
        "no_kp": "202003123456",
        "nama_premis": "Kedai Runcit Harmoni Enterprise",
        "alamat_kejadian": "No. 12, Jalan Gong Badak, Kuala Nerus",
        "tarikh_masa": "18/11/2026, 10.00 pagi",
        "kesalahan_ringkas": "Enggan memberi kerjasama dan maklumat tepat kepada pegawai diberi kuasa semasa siasatan.",
        "pegawai_pengeluar": "PPKP Ahmad Fauzi",
        "no_kad_kuasa": "KKM-UIP-8891",
    }

    # Kod entiti 03 (ROB Milikan Tunggal) RM6,000 -> GAGAL (had RM5,000 bukan syarikat perbadanan RM50,000)
    r_rob = client.post(
        "/api/check-compound",
        headers=headers,
        json={
            **base,
            "nama_penerima": "Kedai Runcit Harmoni Enterprise",
            "peruntukan_undang": "Seksyen 22(c) Akta 342",
            "amaun_kompaun_rm": "RM 6,000.00",
            "tempoh_bayaran": "14 hari",
        },
    ).json()
    k08_rob = next(c for c in r_rob["checks"] if c["code"] == "K08")
    assert k08_rob["status"] == "GAGAL"

    # Kompaun PPKM 2009 / Akta 281 sah RM300 -> LULUS + peringatan keizinan bertulis PP Seksyen 33(1)
    r_281 = client.post(
        "/api/check-compound",
        headers=headers,
        json={
            **base,
            "nama_penerima": "Siti binti Ali",
            "no_kp": "900512-11-5212",
            "peruntukan_undang": "Peraturan 31(1) PPKM 2009",
            "kesalahan_ringkas": "Mengendalikan makanan masak di restoran tanpa suntikan anti-tifoid yang sah.",
            "amaun_kompaun_rm": "RM 300.00",
            "tempoh_bayaran": "14 hari",
        },
    ).json()
    k08_281 = next(c for c in r_281["checks"] if c["code"] == "K08")
    assert k08_281["status"] == "LULUS"
    assert "33(1)" in k08_281["note"]


def test_session_microsecond_token_startup_empty_secret_and_orphan_stale(tmp_path) -> None:
    """Sahkan huraian masa sesi mikrosaat, perlindungan google_client_id='' pada permulaan, & kuarantin rekod yatim STALE."""
    from datetime import datetime, timedelta, timezone
    from backend.core.config import settings
    from backend.core.database import UIPDatabase, _hash_session_token

    test_db = UIPDatabase(db_path=tmp_path / "sys_hardening.db")
    reg = test_db.register_user(
        {
            "email": "ppkp.session@kkm.gov.my",
            "password": "TestPassword123!",
            "full_name": "PPKP Sesi Mikrosaat",
            "kkm_authority_card_no": "KKM-UIP-1234",
            "grade": "U6",
        },
        create_session_token=False,
    )
    tok = "raw-microsecond-session-token-test"
    future_us = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with test_db._connect() as conn:
        conn.execute(
            "INSERT INTO user_sessions (token, user_id, created_at, last_seen_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            (_hash_session_token(tok), reg["user"]["id"], future_us, future_us, future_us),
        )
        conn.commit()
    loaded_user = test_db.get_user_by_token(tok)
    assert loaded_user is not None
    assert loaded_user["email"] == "ppkp.session@kkm.gov.my"

    # apply_overrides pada startup (allow_empty_secrets=False) tidak boleh mengosongkan google_client_id
    prev_gid = settings.google_client_id
    try:
        settings.google_client_id = "configured-client-id.apps.googleusercontent.com"
        settings.apply_overrides({"google_client_id": ""}, allow_empty_secrets=False)
        assert settings.google_client_id == "configured-client-id.apps.googleusercontent.com"
        settings.apply_overrides({"google_client_id": ""}, allow_empty_secrets=True)
        assert settings.google_client_id == ""
    finally:
        settings.google_client_id = prev_gid

    # seed_prewarmed_qa_bank (lalai) menandakan rekod yatim qa-pw-orphan999 sebagai TANYA_PAKAR_UIP_STALE tanpa DELETE
    with test_db._connect() as conn:
        conn.execute(
            """
            INSERT INTO dev_archive_records (
                id, category, action_type, endpoint, akta_utama, title, preview_text,
                raw_input_text, redacted_input_text, raw_response_text, redacted_response_text,
                request_json, response_json, redacted_analysis_json, model_used, is_cloud_api,
                latency_ms, status_summary, created_at
            ) VALUES (?, 'ADVISOR_QA', 'TANYA_PAKAR_UIP', '/api/advisor/consult', 'Akta 852', 'Orphan QA', 'Orphan',
                      'Soalan yatim', 'Soalan yatim', 'Jawapan yatim', 'Jawapan yatim', '{}', '{}', ?, 'Prewarm', 1, 0, 'OK', ?)
            """,
            ("qa-pw-orphan999", json.dumps({"cache_status": "ACTIVE", "statute_library_version": "1.0"}), future_us),
        )
        conn.commit()
    res_seed = test_db.seed_prewarmed_qa_bank()
    assert res_seed["inserted"] >= 450
    with test_db._connect() as conn:
        row_orphan = conn.execute(
            "SELECT action_type FROM dev_archive_records WHERE id = ?",
            ("qa-pw-orphan999",),
        ).fetchone()
    assert row_orphan is not None
    assert row_orphan["action_type"] == "TANYA_PAKAR_UIP_STALE"


def test_helium_migration_cost_and_thinking_config() -> None:
    """Sahkan migrasi gemini-helium, deprecation gemini-4-argon, thinking_level & kadar kos Dis 2026."""
    from backend.core.config import sanitize_gemini_model_id
    from backend.core.database import UIPDatabase
    from backend.core.model_router import UIPModelRouter

    assert sanitize_gemini_model_id("reasoning_model", "gemini-4-argon") == "gemini-helium"
    assert sanitize_gemini_model_id("multimodal_model", "gemini-helium") == "gemini-helium"
    assert sanitize_gemini_model_id("standard_fallback_model", "gemini-3.5-flash-lite") == "gemini-3.5-flash-lite"

    cfg_min = UIPModelRouter._build_generate_content_config(
        model_name="gemini-helium",
        temperature=0.0,
        schema={"type": "object", "properties": {}},
        prefer_flash=True,
        thinking_level="minimal",
    )
    assert getattr(cfg_min, "temperature", None) is None
    tc = getattr(cfg_min, "thinking_config", None)
    assert tc is not None and "minimal" in str(getattr(tc, "thinking_level", "")).lower()

    is_c_h, usd_h, _ = UIPDatabase._estimate_api_cost("gemini-helium", 1_000_000, 1_000_000)
    assert is_c_h and abs(usd_h - 9.0) < 0.01  # $1.50 in + $7.50 out
    _, usd_n, _ = UIPDatabase._estimate_api_cost("gemini-4-neon", 1_000_000, 1_000_000)
    assert abs(usd_n - 18.0) < 0.01  # $3.00 + $15.00
    _, usd_cb, _ = UIPDatabase._estimate_api_cost("gemini-4-carbon", 1_000_000, 1_000_000)
    assert abs(usd_cb - 24.0) < 0.01  # $4.00 + $20.00
    _, usd_d, _ = UIPDatabase._estimate_api_cost("gemini-decision-1", 1_000_000, 500_000)
    assert abs(usd_d - 0.10) < 0.01  # $0.10 in + $0.00 out


def test_legal_accuracy_a1742_ak388_compound_qa_and_auditor_fixes() -> None:
    """Ujian regresi bagi S.24(a) Akta 342, S.40(1)/S.37 Akta 388, kompaun, konflik Q&A & auditor C01/C11/C14/C20."""
    import json
    from pathlib import Path
    from backend.core.database import _has_legal_fact_conflict
    from backend.rag.legal_engine import get_legal_library, validate_legal_output
    from backend.services.compound_checker import CompoundNoticeChecker
    from backend.services.ip_auditor import IPTechnicalAuditor
    from backend.services.uip_advisor import UIP_SCENARIO_LIBRARY

    snap = get_legal_library().to_snapshot_dict()
    bad_342 = validate_legal_output(
        {
            "akta_disyorkan": "Akta 342",
            "alasan_keputusan": "Penalti Seksyen 24(a) Akta 342 ialah denda RM100,000 atau penjara 7 tahun.",
        },
        snap,
        question_context="penalti seksyen 24(a) akta 342",
    )
    assert not bad_342["passed"]
    assert any("24(a)" in m for m in bad_342["penalty_mismatches"])

    ak388_scen = next(s for s in UIP_SCENARIO_LIBRARY if s["id"] == "ak388_tafsiran_had_masa_serahan_pemansuhan")
    assert "S.40(1)" in ak388_scen["tajuk"]
    assert "Batal Perintah (S.47)" not in ak388_scen["tajuk"]

    # CompoundChecker: Seksyen 13(1) Akta Makanan tanpa 1983/281, PPKM 4 & 15 berdiri sendiri, K04 SSM dalam no_kp
    checker = CompoundNoticeChecker()
    r_281 = checker.check_notice(
        {
            "no_notis": "KM-2026-001",
            "nama_penerima": "Syarikat Test Sdn Bhd",
            "no_kp": "202101034892",
            "no_ssm": "",
            "nama_premis": "Restoran Test Sdn Bhd",
            "alamat_kejadian": "Jalan Sultan Ismail, 20200 Kuala Terengganu",
            "tarikh_masa": "10/10/2026 10.00 pagi",
            "peruntukan_undang": "Seksyen 13(1) Akta Makanan",
            "butiran_kesalahan": "Makanan memudaratkan kesihatan",
            "amaun_kompaun_rm": "RM 2,500.00",
            "tempoh_bayaran_hari": "14 hari",
            "nama_pegawai": "PPKP Test",
            "no_kad_kuasa": "KKM-1234",
        }
    )
    by_code_281 = {c["code"]: c["status"] for c in r_281["checks"]}
    assert by_code_281["K04"] == "LULUS"
    assert by_code_281["K06"] == "GAGAL"

    r_ppkm4 = checker.check_notice(
        {
            "peruntukan_undang": "Peraturan 4 PPKM 2009",
            "butiran_kesalahan": "Kesalahan am",
            "amaun_kompaun_rm": "RM 500.00",
        }
    )
    assert {c["code"]: c["status"] for c in r_ppkm4["checks"]}["K06"] == "GAGAL"

    r_ppkm15 = checker.check_notice(
        {
            "peruntukan_undang": "Peraturan 15 PPKM 2009",
            "butiran_kesalahan": "Keadaan lantai premis",
            "amaun_kompaun_rm": "RM 500.00",
        }
    )
    assert {c["code"]: c["status"] for c in r_ppkm15["checks"]}["K06"] == "GAGAL"

    # _has_legal_fact_conflict guards
    assert _has_legal_fact_conflict("merokok 2 meter dari pagar sekolah seksyen 16(2)", "merokok 6 meter dari pagar sekolah seksyen 16(2)", {})
    assert _has_legal_fact_conflict("perintah tutup premis 14 hari seksyen 11", "perintah tutup premis 21 hari seksyen 11", {})
    assert _has_legal_fact_conflict("umur 17 tahun merokok seksyen 16(2)", "umur 18 tahun merokok seksyen 16(2)", {})
    assert _has_legal_fact_conflict(
        "kedai vape orang belum dewasa cermin jelas kelihatan dari luar",
        "kedai vape orang belum dewasa cermin legap tidak nampak dari luar",
        {},
    )
    assert _has_legal_fact_conflict("pamer vape di kedai runcit", "pamer vape di kedai khas", {})
    assert _has_legal_fact_conflict("makanan tamat tempoh di rak jualan", "makanan masih elok di rak jualan", {})

    # IPTechnicalAuditor C01, C11, C14, C20
    from backend.services.ip_auditor import IP_AUDIT_CRITERIA

    auditor = IPTechnicalAuditor()
    assert auditor._check_date_conflict("Tarikh Kejadian: 10/01/2026\nDiari Siasatan: 12/01/2026") is None
    assert auditor._check_date_conflict("Tarikh Kejadian: 10/01/2026\nDiari Siasatan: 08/01/2026") is not None

    # C14 membaca MyKad OKT (48 tahun), bukan saksi pelajar (16 tahun)
    raw_ic_okt = (
        "Saksi Pelajar: Ali bin Abu 100101-11-1234\n"
        "OKT: Ahmad bin Bakar 780512-11-5678\n"
        "Tarikh Kejadian: 10/06/2026\n"
        "Kesalahan di bawah Seksyen 16(2) Akta 852"
    )
    m_okt = auditor._extract_okt_ic(raw_ic_okt)
    assert m_okt is not None and m_okt.group(0) == "780512-11-5678"

    # C11 mengira 90 hari daripada tarikh sampel dihantar (88 hari = LULUS, bukan 92 hari dari tarikh ambil)
    spec_c11 = next(c for c in IP_AUDIT_CRITERIA if c["code"] == "C11")
    res_c11 = auditor._evaluate_criterion_local(
        spec_c11,
        "Tarikh Sampel Diambil: 01/01/2026\nTarikh Sampel Dihantar: 05/01/2026\nTarikh Perakuan Juruanalisis: 03/04/2026\nAkta Makanan 1983",
        "tarikh sampel diambil: 01/01/2026\ntarikh sampel dihantar: 05/01/2026\ntarikh perakuan juruanalisis: 03/04/2026\nakta makanan 1983",
        "Akta 281",
        {},
    )
    assert res_c11["status"] != "GAGAL"

    # C20 mengesan kebocoran No. K/P mentah dalam redacted_text
    spec_c20 = next(c for c in IP_AUDIT_CRITERIA if c["code"] == "C20")
    res_c20 = auditor._evaluate_criterion_local(
        spec_c20,
        "OKT: Ahmad 850512-11-5123",
        "OKT: Ahmad 850512-11-5123",
        "Akta 852",
        {},
    )
    assert res_c20["status"] == "GAGAL"

    # prewarmed_qa_bank.json bebas S.24(a) RM100,000 / 7 tahun dan bebas Peraturan 6(2)/(3)
    bank_path = Path(__file__).resolve().parents[2] / "data" / "rujukan" / "prewarmed_qa_bank.json"
    bank_data = json.loads(bank_path.read_text(encoding="utf-8"))
    for rec in bank_data.get("qa_collection", []):
        blob_low = json.dumps(rec, ensure_ascii=False).lower()
        assert "6(2)/(3)" not in blob_low, f"Peraturan 6(2)/(3) ditemui dalam {rec.get('id')}"
        if rec.get("id") in ("qa-pw-2f82faaefa6d", "qa-pw-6c9e346e3c30", "qa-pw-780c67f40374", "qa-pw-543e3dd81b9f"):
            assert "penjara 7 tahun" not in blob_low and "penjara tidak melebihi 7 tahun" not in blob_low, (
                f"Penalti palsu 7 tahun ditemui dalam {rec.get('id')}"
            )


def test_advisor_402_credit_depleted_answers_fully_via_local_rag() -> None:
    """Apabila kredit AI/GCP habis (402), Tanya Pakar TETAP menjawab penuh guna RAG tempatan (bukan kad kosong)."""
    from backend.core.model_router import reset_gemini_circuit, trip_gemini_circuit
    from backend.rag.agent_search_client import (
        AgentSearchClient,
        AgentSearchConfig,
        is_agent_search_circuit_open,
        reset_agent_search_circuit,
    )

    headers = _get_auth_headers()
    trip_gemini_circuit("billing_402", "Prepayment credits are depleted")
    try:
        # (a) Kes kesalahan lapangan (Akta 852 pamer vape terbuka) — mesti pulangkan pertuduhan + hukuman + SOP + verbatim
        resp_err = client.post(
            "/api/advisor/consult",
            headers=headers,
            json={
                "question": "Kedai runcit mempamerkan produk vape dan pod secara terbuka di kaunter jualan depan pelanggan, apa seksyen dan boleh kompaun ke?",
                "akta_hint": "Semua",
                "use_ai": True,
                "is_scenario_click": False,
            },
        )
        assert resp_err.status_code == 200
        body_a = resp_err.json()
        assert body_a["is_fallback_response"] is True
        assert body_a["ai_succeeded"] is False
        assert body_a["fallback_reason"]
        assert "Mod Rujukan Asas — Analisis AI Tidak Tersedia" not in body_a["tajuk_nasihat"]
        assert len(body_a["cadangan_pertuduhan"]) >= 1
        assert len(body_a["sop_lapangan"]) >= 1
        assert len(body_a["statutory_citations"]) >= 1
        assert "852" in body_a["akta_disyorkan"]

        # (b) Kes TIADA_KESALAHAN (vape dalam beg pelajar tanpa menghisap/membeli) — kekal TIADA_KESALAHAN walaupun AI 402
        resp_no = client.post(
            "/api/advisor/consult",
            headers=headers,
            json={
                "question": "Jumpa vape dalam beg pelajar sekolah tetapi tiada bukti menghisap atau membeli",
                "akta_hint": "Semua",
                "use_ai": True,
                "is_scenario_click": False,
            },
        )
        assert resp_no.status_code == 200
        body_no = resp_no.json()
        assert body_no["status_kesalahan"] == "TIADA_KESALAHAN"
        assert body_no["cadangan_pertuduhan"] == []
    finally:
        reset_gemini_circuit()

    # (c) Circuit breaker GCP AgentSearchClient terbuka pada ralat 403/BILLING_DISABLED & pulih selepas reset
    reset_agent_search_circuit()
    try:
        class _FailGcpSearch:
            def search(self, **kwargs):
                raise RuntimeError("403 PERMISSION_DENIED: BILLING_DISABLED on project")

        cfg = AgentSearchConfig(enabled=True, project_id="test-proj", location="global")
        as_client = AgentSearchClient(config=cfg, search_client=_FailGcpSearch())
        assert as_client.is_active is True
        out = as_client.search_engine_with_summary("uji billing")
        assert out.results == []
        assert is_agent_search_circuit_open() is True
        assert as_client.is_active is False
    finally:
        reset_agent_search_circuit()
    assert is_agent_search_circuit_open() is False


def test_strict_gemini_exception_classification_and_isolated_decision_circuit(monkeypatch) -> None:
    """Pastikan ralat 429/403/400 yang menyebut 'billing' TIDAK disalah label sebagai billing_402 dan Decisions API tidak menyekat gemini-helium."""
    from types import SimpleNamespace
    from backend.core.model_router import (
        UIPModelRouter,
        classify_gemini_exception,
        get_decision_circuit_status,
        get_gemini_circuit_status,
        reset_gemini_circuit,
    )

    class _HttpErr(Exception):
        def __init__(self, msg: str, code: int | None = None, status: str = "") -> None:
            super().__init__(msg)
            self.code = code
            self.status = status

    assert (
        classify_gemini_exception(
            _HttpErr(
                "You exceeded your current quota, please check your plan and billing details.",
                code=429,
                status="RESOURCE_EXHAUSTED",
            )
        )
        == "rate_limit_429"
    )
    assert (
        classify_gemini_exception(
            _HttpErr("Billing account restricted", code=403, status="PERMISSION_DENIED")
        )
        == "auth_401_403"
    )
    assert (
        classify_gemini_exception(
            _HttpErr("Please enable billing for this project", code=400, status="FAILED_PRECONDITION")
        )
        == "other"
    )
    assert (
        classify_gemini_exception(
            _HttpErr("Your prepayment credits are depleted", code=402, status="PAYMENT_REQUIRED")
        )
        == "billing_402"
    )
    assert (
        classify_gemini_exception(
            Exception("402 RESOURCE_EXHAUSTED: Your prepayment credits are depleted")
        )
        == "billing_402"
    )
    assert classify_gemini_exception(Exception("Request id 40299 failed")) == "other"

    router = UIPModelRouter()

    class _FailDecisions:
        def create(self, **kwargs):
            raise _HttpErr("Permission denied for decision model", code=403, status="PERMISSION_DENIED")

    reset_gemini_circuit()
    monkeypatch.setattr(router, "_resolve_decision_client", lambda: SimpleNamespace(decisions=_FailDecisions()))
    try:
        out = router.route_advisor_query(question="premis makanan kotor ada tikus di dapur")
        assert out["used_cloud_decision"] is False
        assert get_decision_circuit_status()["open"] is True
        assert get_gemini_circuit_status()["open"] is False
    finally:
        reset_gemini_circuit()
        assert get_decision_circuit_status()["open"] is False


def test_admin_status_circuit_detail_test_gemini_and_reset_to_env(monkeypatch) -> None:
    """Sahkan circuit_detail disembunyikan daripada awam, /api/settings/test-gemini berfungsi & reset_gemini_key_to_env memulihkan kunci env."""
    from types import SimpleNamespace
    from backend.core.config import settings
    from backend.core.model_router import reset_gemini_circuit, trip_gemini_circuit
    from backend.main import db_service, router_service

    user_headers = _get_auth_headers()
    admin_headers = _get_dev_admin_headers()

    orig_key = settings.gemini_api_key
    orig_env_key = settings._env_gemini_api_key
    orig_source = settings.gemini_api_key_source
    orig_client = router_service._genai_client

    try:
        # 1. Status menyembunyikan circuit_detail daripada awam & pengguna biasa, memaparkannya kepada admin
        trip_gemini_circuit("billing_402", "Prepayment credits depleted AIzaSySecretKey1234567890", source="test:gemini-helium")
        pub = client.get("/api/status")
        assert pub.status_code == 200
        pub_gem = pub.json()["gemini"]
        assert pub_gem["circuit_open"] is True
        assert pub_gem["circuit_detail"] == ""
        assert pub_gem["circuit_source"] == ""
        assert "key_source" not in pub_gem

        usr = client.get("/api/status", headers=user_headers)
        assert usr.status_code == 200
        assert usr.json()["gemini"]["circuit_detail"] == ""

        adm = client.get("/api/status", headers=admin_headers)
        assert adm.status_code == 200
        adm_gem = adm.json()["gemini"]
        assert "AIza***REDACTED***" in adm_gem["circuit_detail"]
        assert "AIzaSySecretKey1234567890" not in adm_gem["circuit_detail"]
        assert adm_gem["circuit_source"] == "test:gemini-helium"
        assert "key_source" in adm_gem

        # 2. Pengguna biasa disekat daripada /api/settings/test-gemini
        deny = client.post("/api/settings/test-gemini", headers=user_headers)
        assert deny.status_code == 403

        # 3. test-gemini ok=True menetapkan semula pemutus litar
        settings.gemini_api_key = "AIzaSyTestLiveKey1234567890"
        settings.gemini_api_key_source = "database_override"
        mock_ok = SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(text="OK"))
        )
        monkeypatch.setattr(router_service, "_genai_client", mock_ok)
        ok_resp = client.post("/api/settings/test-gemini", headers=admin_headers)
        assert ok_resp.status_code == 200
        ok_body = ok_resp.json()
        assert ok_body["ok"] is True
        assert ok_body["http_status"] == 200
        assert ok_body["latency_ms"] >= 1
        assert ok_body["system_status"]["gemini"]["circuit_open"] is False

        # 4. test-gemini 402 memulangkan error_kind=billing_402, menapis kunci AIza, & memberi diagnosis BM
        class _Err402(Exception):
            code = 402
            status = "PAYMENT_REQUIRED"

        def _fail_402(**kw):
            raise _Err402("Your prepayment credits are depleted for key AIzaSyLeakAttempt987654321")

        mock_402 = SimpleNamespace(models=SimpleNamespace(generate_content=_fail_402))
        monkeypatch.setattr(router_service, "_genai_client", mock_402)
        err_resp = client.post("/api/settings/test-gemini", headers=admin_headers)
        assert err_resp.status_code == 200
        err_body = err_resp.json()
        assert err_body["ok"] is False
        assert err_body["error_kind"] == "billing_402"
        assert err_body["http_status"] == 402
        assert "AIzaSyLeakAttempt987654321" not in err_body["raw_error"]
        assert "AIza***REDACTED***" in err_body["raw_error"]
        assert "RM37" in err_body["diagnosis_bm"]
        assert err_body["system_status"]["gemini"]["circuit_open"] is True

        # 5. reset_gemini_key_to_env memadam override DB dan memulihkan kunci env
        settings._env_gemini_api_key = "AIzaSyEnvCloudRunKey00001111"
        db_service.save_runtime_settings({"gemini_api_key": "AIzaSyOldDbOverrideKey9999"})
        assert settings.gemini_api_key == "AIzaSyOldDbOverrideKey9999"
        assert settings.gemini_api_key_source == "database_override"

        rst_resp = client.post(
            "/api/settings",
            headers=admin_headers,
            json={"reset_gemini_key_to_env": True},
        )
        assert rst_resp.status_code == 200
        rst_body = rst_resp.json()
        assert rst_body["settings"]["gemini_api_key_source"] == "environment_var"
        assert settings.gemini_api_key == "AIzaSyEnvCloudRunKey00001111"
        assert rst_body["system_status"]["gemini"]["circuit_open"] is False
    finally:
        reset_gemini_circuit()
        db_service.clear_runtime_setting("gemini_api_key")
        settings._env_gemini_api_key = orig_env_key
        settings.gemini_api_key = orig_key
        settings.gemini_api_key_source = orig_source
        router_service._genai_client = orig_client
        router_service.refresh_clients()


def test_vertex_ai_config_model_mapping():
    """Sahkan resolve_vertex_model memetakan model disekat Vertex (helium/carbon/neon/decision) ke model GCP aktif."""
    from backend.core.config import settings

    assert settings.resolve_vertex_model("gemini-helium") == "gemini-4-hydrogen"
    assert settings.resolve_vertex_model("gemini-helium", prefer_lite=True) == "gemini-3.5-flash-lite"
    assert settings.resolve_vertex_model("gemini-4-carbon") == "gemini-4-hydrogen"
    assert settings.resolve_vertex_model("gemini-4-neon") == "gemini-4-hydrogen"
    assert settings.resolve_vertex_model("gemini-decision-1", prefer_lite=True) == "gemini-3.5-flash-lite"
    assert settings.resolve_vertex_model("gemini-4-hydrogen") == "gemini-4-hydrogen"
    assert settings.resolve_vertex_model("gemini-3.5-flash") == "gemini-3.5-flash"
    assert settings.resolve_vertex_model("gemini-3.5-flash-lite") == "gemini-3.5-flash-lite"


def test_vertex_ai_router_client_skips_interactions_and_maps_models(monkeypatch):
    """Sahkan UIPModelRouter.refresh_clients membina klien Vertex AI, melangkau Interactions API, dan memetakan model."""
    from types import SimpleNamespace
    from backend.core import model_router as mr
    from backend.core.config import settings

    created_kwargs = []
    generate_calls = []
    interactions_called = []

    class _FakeClient:
        def __init__(self, **kwargs):
            created_kwargs.append(kwargs)
            self.models = SimpleNamespace(generate_content=self._gen)
            self.interactions = SimpleNamespace(create=self._inter)

        def _gen(self, **kw):
            generate_calls.append(kw)
            return SimpleNamespace(text='{"ok": true, "akta": "Akta 281"}', candidates=[])

        def _inter(self, **kw):
            interactions_called.append(kw)
            raise AssertionError("Interactions API tidak boleh dipanggil dalam mod Vertex AI!")

    monkeypatch.setattr(mr, "genai", SimpleNamespace(Client=_FakeClient))
    monkeypatch.setattr(settings, "use_vertex_ai", True)
    monkeypatch.setattr(settings, "gcp_project_id", "gen-lang-client-0742709224")
    monkeypatch.setattr(settings, "vertex_ai_location", "global")
    monkeypatch.setattr(settings, "gemini_api_key", "")

    router = mr.UIPModelRouter()
    assert router._genai_provider == "vertex_ai"
    assert router._decision_client is None
    assert created_kwargs[0]["vertexai"] is True
    assert created_kwargs[0]["project"] == "gen-lang-client-0742709224"
    assert created_kwargs[0]["location"] == "global"
    assert "api_version" not in created_kwargs[0].get("http_options", {})

    parsed, label = router._call_gemini_structured_json(
        model_candidates=["gemini-helium"],
        input_payload="Kedai makan kotor ada lipas.",
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "akta": {"type": "string"}}},
        prefer_flash=False,
        prefer_fast_gc=False,
    )
    assert parsed == {"ok": True, "akta": "Akta 281"}
    assert label == "gemini-4-hydrogen (Vertex AI)"
    assert interactions_called == []
    assert generate_calls[0]["model"] == "gemini-4-hydrogen"


def test_vertex_ai_advisor_router_uses_flash_lite(monkeypatch):
    """Sahkan route_advisor_query() dalam mod Vertex AI menggunakan gemini-3.5-flash-lite & memulangkan used_cloud_decision=True."""
    from types import SimpleNamespace
    from backend.core import model_router as mr
    from backend.core.config import settings

    calls = []

    class _FakeVertexClient:
        def __init__(self):
            self.models = SimpleNamespace(generate_content=self._gen)

        def _gen(self, **kw):
            calls.append(kw)
            return SimpleNamespace(
                text=(
                    '{"akta_utama":"Akta 281","akta_confidence":0.96,"is_followup":false,'
                    '"is_followup_score":0.04,"need_deep_ai":true,"need_deep_ai_score":0.82,'
                    '"is_same_legal_question":false,"is_same_legal_question_score":0.05}'
                )
            )

    monkeypatch.setattr(settings, "use_vertex_ai", True)
    monkeypatch.setattr(settings, "gcp_project_id", "gen-lang-client-0742709224")
    monkeypatch.setattr(settings, "vertex_ai_lite_model", "gemini-3.5-flash-lite")

    router = mr.UIPModelRouter()
    fake = _FakeVertexClient()
    router._genai_client = fake
    router._real_genai_client = fake
    router._decision_client = None
    router._genai_provider = "vertex_ai"

    routed = router.route_advisor_query(
        question="Bolehkah makanan borong dari Thailand dijual tanpa label Bahasa Melayu?",
        conversation_history=[{"role": "user", "content": "Remaja hisap vape di kedai"}],
    )
    assert routed["used_cloud_decision"] is True
    assert routed["akta_utama"] == "Akta 281"
    assert routed["is_followup"] is False
    assert "gemini-3.5-flash-lite" in routed["model_used"]
    assert calls[0]["model"] == "gemini-3.5-flash-lite"


def test_vertex_ai_connection_probe_without_api_key(monkeypatch):
    """Sahkan test_gemini_connection() berfungsi dalam mod Vertex AI walaupun GEMINI_API_KEY kosong."""
    from types import SimpleNamespace
    from backend.core import model_router as mr
    from backend.core.config import settings

    monkeypatch.setattr(settings, "use_vertex_ai", True)
    monkeypatch.setattr(settings, "gcp_project_id", "gen-lang-client-0742709224")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "multimodal_model", "gemini-helium")

    router = mr.UIPModelRouter()
    fake = SimpleNamespace(
        models=SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(text="OK"))
    )
    router._genai_client = fake
    router._genai_provider = "vertex_ai"

    probe = router.test_gemini_connection()
    assert probe["ok"] is True
    assert probe["provider"] == "vertex_ai"
    assert probe["key_source"] == "vertex_ai_gcp_billing"
    assert probe["model"] == "gemini-4-hydrogen"
    assert "Vertex AI" in probe["diagnosis_bm"]


def test_sop_brain_vertex_ai_candidate_models(monkeypatch):
    """Sahkan IUIPNerusBrain memetakan calon model Vertex AI tanpa gemini-helium."""
    from backend.core.config import settings
    from backend.services.sop_brain import uip_brain

    monkeypatch.setattr(settings, "use_vertex_ai", True)
    monkeypatch.setattr(settings, "gcp_project_id", "gen-lang-client-0742709224")
    monkeypatch.setattr(settings, "vertex_ai_model", "gemini-4-hydrogen")
    monkeypatch.setattr(settings, "vertex_ai_fallback_model", "gemini-3.5-flash")
    monkeypatch.setattr(settings, "vertex_ai_lite_model", "gemini-3.5-flash-lite")

    brain = uip_brain.IUIPNerusBrain()
    ans_cands = brain._candidate_models("gemini-helium", role="answer")
    rtr_cands = brain._candidate_models("gemini-helium", role="router")
    assert "gemini-helium" not in ans_cands
    assert "gemini-helium" not in rtr_cands
    assert ans_cands[0] == "gemini-4-hydrogen"
    assert "gemini-3.5-flash" in ans_cands
    assert rtr_cands[0] == "gemini-3.5-flash-lite"


def test_gp_tibi_2026_offences_and_pu_a_139_2025_truth():
    """Sahkan 3 kesalahan baharu GP Tibi 2026 wujud dalam master_offences_matrix dengan status kompaun tepat P.U.(A) 139/2025."""
    from backend.rag.legal_engine import get_legal_library

    lib = get_legal_library()
    by_id = {x["offence_id"]: x for x in lib.master_offences_matrix}

    for oid in ("AKTA_342_S22_B_KONTAK_S15", "AKTA_342_S22_C", "AKTA_342_S22_D", "AKTA_342_S22_A"):
        assert oid in by_id, f"{oid} tiada dalam master_offences_matrix"

    assert by_id["AKTA_342_S22_B_KONTAK_S15"]["compound_info"]["is_compoundable"] is True
    assert by_id["AKTA_342_S22_C"]["compound_info"]["is_compoundable"] is True
    # Warta AGC Jadual Pertama (f) P.U.(A) 139/2025 menyenaraikan perenggan 22(d)
    assert by_id["AKTA_342_S22_D"]["compound_info"]["is_compoundable"] is True
    assert "Izin Dakwa" in by_id["AKTA_342_S22_D"]["compound_info"]["compound_amount_or_limit"]
    assert by_id["AKTA_342_S22_A"]["compound_info"]["is_compoundable"] is False


def test_gp_tibi_2026_advisor_answers_offline():
    """Sahkan Tanya Pakar memulangkan panduan tepat GP Tibi 2026 bagi kes kontak S.15, S.21C/S.22(c), dan cicir rawatan S.14."""
    from backend.main import advisor_service

    r_s15 = advisor_service.consult(
        question="Kontak rapat Tibi enggan hadir saringan selepas TBIS 10C-1 dan Perintah Pemerhatian Seksyen 15 Akta 342",
        akta_hint="Akta 342",
        use_ai=False,
    )
    blob_s15 = str(r_s15).lower()
    assert r_s15["akta_disyorkan"] == "Akta 342"
    assert "seksyen 15" in blob_s15 or "s.15" in blob_s15
    assert "ppkht" not in blob_s15
    assert "seksyen 22(b) akta 514" not in blob_s15

    r_s22 = advisor_service.consult(
        question="Majikan enggan memberi senarai kontak pekerja Tibi di bawah Seksyen 21C dan seorang lagi menipu alamat kontak",
        akta_hint="Akta 342",
        use_ai=False,
    )
    blob_s22 = str(r_s22).lower()
    assert r_s22["akta_disyorkan"] == "Akta 342"
    assert "22(c)" in blob_s22
    assert "22(d)" in blob_s22

    r_s14 = advisor_service.consult(
        question="Pesakit Tibi cicir rawatan 1 dos ubat — bagaimana aliran TBIS 10D dan Perintah Hadir Stesen Kuarantin Seksyen 14 Akta 342?",
        akta_hint="Akta 342",
        use_ai=False,
    )
    blob_s14 = str(r_s14).lower()
    assert r_s14["akta_disyorkan"] == "Akta 342"
    assert "stesen kuarantin" in blob_s14
    assert "seksyen 14" in blob_s14 or "s.14" in blob_s14


def test_tb_unit_endpoints_and_all_docx_generators():
    """Sahkan kesemua 5 endpoint /api/tb-unit/* berfungsi termasuk janaan 4 borang Word (.docx) rasmi."""
    import io
    import zipfile

    headers = _get_auth_headers()

    ref_resp = client.get("/api/tb-unit/reference")
    assert ref_resp.status_code == 200
    ref = ref_resp.json()
    assert "28/2026" in ref["metadata"]["pekeliling_rujukan"]
    assert len(ref["borang_kaunseling_12_klausa"]) == 12
    assert len(ref["senarai_semak_lampiran_17"]["s15_kontak"]["items"]) == 7

    sla_resp = client.post(
        "/api/tb-unit/calculate-sla",
        json={"mode": "kontak_serumah_21_hari", "start_date": "2026-06-01"},
    )
    assert sla_resp.status_code == 200
    sla = sla_resp.json()
    assert sla["jumlah_hari"] == 21
    assert sla["tarikh_tamat_keseluruhan"] == "2026-06-22"
    assert len(sla["jadual_susulan_2_tahun"]) == 4

    risk_resp = client.post(
        "/api/tb-unit/assess-contact",
        json={
            "kategori_kontak": "SERUMAH",
            "bergejala": True,
            "faktor_hos": ["umur_bawah_5"],
            "faktor_indeks": ["smear_positif"],
            "faktor_persekitaran": ["serumah_intim"],
        },
    )
    assert risk_resp.status_code == 200
    risk = risk_resp.json()
    assert risk["tahap_keutamaan"] == "KEUTAMAAN TINGGI"
    assert risk["tempoh_serahan_tbis10c1"] == "24 jam"
    assert risk["tempoh_hadir_pr"] == "3 hari"

    zone_resp = client.post(
        "/api/tb-unit/calculate-zone",
        json={"cases_3y": [100, 120, 140], "population": 100000, "setting_cases_12m": 3, "epi_linked": True},
    )
    assert zone_resp.status_code == 200
    zone = zone_resp.json()
    assert zone["zon"] == "Zon 2"
    assert zone["matriks_b_setting"]["kategori"] == "Kawalan Intensif Setting Khusus"

    # Unauthenticated docx denied
    unauth = client.post("/api/tb-unit/generate-docx", json={"doc_type": "perintah_s15"})
    assert unauth.status_code == 401

    expected_markers = {
        "perintah_s15": "SEKSYEN 15",
        "perintah_s14": "STESEN KUARANTIN",
        "borang_kaunseling": "KAUNSELING PENYAKIT TIBI",
        "flow_paper_uipd": "Lampiran 17",
    }
    for doc_type, marker in expected_markers.items():
        resp = client.post(
            "/api/tb-unit/generate-docx",
            headers=headers,
            json={
                "doc_type": doc_type,
                "no_siri": "PKD/TB/01/2026",
                "ruj_kami": "NTBR-2026-0099",
                "tarikh_keluar": "2026-12-25",
                "nama_penama": "Ahmad Bin Ali",
                "no_kp": "900101-11-5521",
                "alamat": "No 1 Jalan Sihat",
                "fasiliti_kesihatan": "Klinik Kesihatan Nerus",
                "jenis_senarai_semak": "s15_kontak",
                "checked_items": [0, 1, 2, 3],
                "catatan": "Ujian janaan GP Tibi 2026",
            },
        )
        assert resp.status_code == 200, f"Gagal jana {doc_type}: {resp.text}"
        assert resp.content[:2] == b"PK"
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            xml_text = zf.read("word/document.xml").decode("utf-8")
            assert marker in xml_text, f"Penanda '{marker}' tidak dijumpai dalam {doc_type}"










