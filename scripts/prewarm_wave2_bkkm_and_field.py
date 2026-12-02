#!/usr/bin/env python3
"""Skrip Pecutan Bank Q&A Gelombang 2 — BKKM, PUU & Variasi Lapangan PPKP (i-UIP-PKDKN).

Sumber soalan Gelombang 2:
  (a) Baki kesalahan `data/legal_library/master_offences_matrix.json` yang belum wujud dalam
      `data/rujukan/prewarmed_qa_bank.json`.
  (b) Dokumen Rujukan BKKM & Pandangan PUU KKM dalam `data/rujukan/drive_inventory_report.json`
      (`index_in_manifest=True`, `target_data_store="uip-rujukan-bkkm-v1"` dalam 8 subfolder sasaran),
      2 soalan PPKP praktikal bagi setiap dokumen.
  (c) 96 variasi soalan bahasa pasar / harian pegawai lapangan PPKP merentasi Akta 342, 852, 281,
      154, PPKM 2009, PPM 1985, BKKM/PUU dan rujukan silang Akta 574/593/344/388/92/56/611.

Ciri keselamatan & kebolehpercayaan:
  - Menyokong `--grounding-threshold` (lalai `0.68`, menimpa lalai `0.80` dalam `check_grounding`).
  - Menyokong `--workers` (lalai `2`) dengan backoff/retry automatik bagi ralat HTTP `429`.
  - Penolakan keras PPKHT 2004 (`0` kebocoran dalam soalan, jawapan, dan `agent_search_summary`).
  - `--merge-into` menggabungkan rekod baharu secara atomik (melalui fail `.tmp` + `os.replace`)
    sambil mengekalkan 100% rekod sedia ada dalam `qa_collection`.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import random
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

_SCRIPT_ROOT = Path(__file__).resolve().parents[1]
if str(_SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_ROOT))

from backend.rag.agent_search_client import (
    AgentSearchClient,
    SearchCitationResult,
    get_agent_search_client,
    is_deprecated_ppkht_source,
    is_rate_limit_error,
)
from scripts.prewarm_qa_bank_agent_search import (
    DEFAULT_MATRIX_PATH,
    PrewarmScenario,
    _resolve_statute_library_version,
    _scenario_to_qa_record,
    has_ppkht_2004_citation,
    load_matrix_scenarios,
)

logger = logging.getLogger("uip.prewarm_wave2")

DEFAULT_EXISTING_BANK_PATH = Path("data/rujukan/prewarmed_qa_bank.json")
DEFAULT_INVENTORY_PATH = Path("data/rujukan/drive_inventory_report.json")
DEFAULT_GROUNDING_THRESHOLD = 0.68
DEFAULT_WORKERS = 2

TARGET_BKKM_SUBFOLDERS = (
    "Pandangan PUU KKM",
    "Standard Makanan",
    "Iklan & Label",
    "Alkohol _Surat PKKM",
    "Surat dari HQ",
    "SOP Import",
    "SOP & GP Penguatkuasaan Domestik",
    "KPI/Kamus KPI",
)

_BKKM_SUBFOLDER_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "Pandangan PUU KKM": {
        "akta": "Akta 281",
        "include_sop": True,
        "topic": "pandangan perundangan PUU KKM",
        "exhibit": "Surat pandangan PUU KKM, kertas siasatan & bukti dokumen berkaitan.",
    },
    "Standard Makanan": {
        "akta": "PPM 1985",
        "include_sop": False,
        "topic": "standard komposisi & piawaian makanan di bawah PPM 1985",
        "exhibit": "Sampel makanan bertutup lak, Borang Persampelan PPM 1985 & laporan juruanalisis.",
    },
    "Iklan & Label": {
        "akta": "PPM 1985",
        "include_sop": False,
        "topic": "pematuhan label & larangan tuntutan iklan makanan",
        "exhibit": "Sampel bungkusan/label asal, tangkap layar iklan & Sijil S.90A Akta 56.",
    },
    "Alkohol _Surat PKKM": {
        "akta": "PPM 1985",
        "include_sop": False,
        "topic": "pematuhan label, amaran kesihatan & pameran minuman beralkohol",
        "exhibit": "Gambar rak jualan/label botol, resit pembelian & Sijil S.90A Akta 56.",
    },
    "Surat dari HQ": {
        "akta": "Akta 281",
        "include_sop": True,
        "topic": "arahan dasar penguatkuasaan Ibu Pejabat KKM/BKKM",
        "exhibit": "Salinan surat arahan HQ, laporan pemeriksaan premis & rekod pematuhan.",
    },
    "SOP Import": {
        "akta": "Akta 281",
        "include_sop": True,
        "topic": "prosedur pemeriksaan, tahan uji lepas & pemprosesan semula makanan import",
        "exhibit": "Dokumen import FoSIM, bil muatan, borang pensampelan & notis tahanan.",
    },
    "SOP & GP Penguatkuasaan Domestik": {
        "akta": "Akta 281",
        "include_sop": True,
        "topic": "tatacara penguatkuasaan domestik, penyitaan & penutupan premis",
        "exhibit": "Diari Siasatan (DS), rakaman S.112 KTJ, notis/perintah & Sijil S.90A Akta 56.",
    },
    "KPI/Kamus KPI": {
        "akta": "Akta 281",
        "include_sop": False,
        "topic": "definisi operasi, sasaran pematuhan & pelaporan KPI penguatkuasaan BKKM",
        "exhibit": "Rekod pemeriksaan berkala, lesen/PJKM premis & laporan reten KPI PKD.",
    },
}

# 96 variasi soalan bahasa pasar / harian pegawai lapangan PPKP
FIELD_SLANG_SPECS: List[Tuple[str, str, str, bool]] = [
    # --- Tibi & Akta 342 / Pindaan A1742 ---
    ("pesakit tibi smear positive tak makan ubat dan lari dari wad hospital, boleh dakwa terus ke?", "Akta 342", "Seksyen 22(b) & 24(a) Akta 342", True),
    ("pesakit ptb afb positif degil taknak sambung dot klinik walaupun dah bagi notis arahan rawatan, nak buat apa?", "Akta 342", "Seksyen 22(b) Akta 342 (APPPB 1988)", True),
    ("tibi smear negatif afb negatif tolak taknak mula ubat tibi, boleh buka ip atau kompaun tak?", "Akta 342", "Seksyen 15(1) Akta 342 (Perintah Pemerhatian)", True),
    ("kontak rapat serumah kes tibi aktif enggan datang saringan x-ray dan mantoux kat klinik kesihatan, apa tindakan ppkp?", "Akta 342", "Seksyen 15(1) Akta 342", True),
    ("majikan mengadu pekerja covid positif tetap datang kerja di kilang, unit cdc boleh kompaun tak sekarang?", "Akta 342", "Akta 342 & P.U.(A) 139/2025 (pasca 15 Julai 2024)", True),
    ("kalau kes covid positif tak ada perintah bertulis s.14a atau s.15(1) dari pkp, sah ke kompaun?", "Akta 342", "Seksyen 14A / 15(1) Akta 342 [A1742]", True),
    ("tadika ada kes hfmd banyak budak kena jangkit tapi pengusaha taknak tutup sementara untuk sanitasi, guna seksyen mana?", "Akta 342", "Seksyen 18(1)(f) Akta 342", True),
    ("klinik swasta lambat atau tak lapor kes denggi dan tibi dalam e-notifikasi melebihi tempoh, salah seksyen apa?", "Akta 342", "Seksyen 10(2) Akta 342", True),
    ("orang awam potong gelang atau ingkar perintah pengawasan rumah yang ditandatangani pegawai diberi kuasa di bawah a1742?", "Akta 342", "Seksyen 15(1) & 24 Akta 342 [Pindaan A1742 2025]", True),
    ("adakah kesalahan akta 342 selepas pindaan 2025 boleh dikompaun sehingga rm5000 dan apa peraturan kompaun terbaharu?", "Akta 342", "Seksyen 25 Akta 342 & Peraturan Kompaun 2025 [P.U.(A) 139/2025]", True),
    ("jenazah pesakit penyakit berjangkit nak diurus ahli keluarga tanpa ikut arahan pegawai kesihatan, apa kuasa pkd?", "Akta 342", "Seksyen 17 Akta 342", True),
    ("pengendali bas ekspres atau premis tak patuh arahan pembasmian kuman selepas kes berjangkit dikesan?", "Akta 342", "Seksyen 18(1) Akta 342", True),
    # --- Akta 852 & Peraturan-Peraturan 2024 ---
    ("kedai vape jual cecair e-rokok berperisa manis buah-buahan macam gula-gula kat remaja, salah seksyen mana?", "Akta 852", "Seksyen 10 & Peraturan Pembungkusan/Jualan 2024", True),
    ("kedai serbaneka susun pod dan kotak rokok terbuka atas kaunter juruwang boleh nampak dari luar, boleh kompaun ke wajib sita?", "Akta 852", "Seksyen 10(1) Akta 852 (Tidak Boleh Kompaun; Sita S.35/S.36)", True),
    ("kalau kedai letak vape dalam kabinet bertutup legap tapi pintu kabinet terbuka masa staf ambil stok sekejap, salah tak?", "Akta 852", "Peraturan 6 P.U.(A) 260/2024 & Seksyen 10(1) Akta 852", True),
    ("peniaga jual rokok atau vape kepada budak sekolah umur 16 tahun pakai baju sukan, berapa kompaun atau wajib buka ip?", "Akta 852", "Seksyen 13(1) Akta 852", True),
    ("jumpa pod vape dalam beg sekolah masa pemeriksaan bersama guru disiplin, tapi budak tak hisap dan tak nampak beli, boleh saman?", "Akta 852", "Unsur S.17(1) Akta 852 tidak terpenuhi", True),
    ("pelajar umur 15 tahun ditangkap memang tengah sedut vape di hentian bas luar sekolah, tindakan apa yang betul?", "Akta 852", "Seksyen 17(1) & 47 Akta 852 (Boleh Kompaun RM50 / RM250; Akta 611)", True),
    ("orang dewasa hisap vape atau rokok dalam restoran berhawa dingin atau meja makan kaki lima, seksyen mana?", "Akta 852", "Seksyen 16(2) Akta 852 & P.U.(A) 257/2024", True),
    ("orang hisap rokok di tempat letak kereta awam terbuka kawasan r&r bukan parkir bertingkat, kawasan larangan ke bukan?", "Akta 852", "Jadual Pertama Bil. 24 P.U.(A) 257/2024 (Pengecualian Terbuka)", True),
    ("kalau merokok dalam kawasan parkir bertingkat dalam pusat membeli-belah berbumbung, masih pengecualian ke?", "Akta 852", "Seksyen 16(2) Akta 852 (Dalam Bangunan / Kompleks Beli-belah)", True),
    ("restoran guna pelekat larangan merokok lama yang tak ikut saiz dan format kod qr terbaharu 2024, salah ke?", "Akta 852", "Seksyen 18(1)(a) & P.U.(A) 258/2024", True),
    ("tuan kedai makan sediakan tin sardin dan cawan kaca buat tempat abu rokok atas meja pelanggan walaupun ada tanda larangan?", "Akta 852", "Seksyen 18(1)(b) Akta 852", True),
    ("pengusaha restoran dakwa penyewa lama tak pasang tanda larangan merokok dan dia baru berniaga dua hari, alasan sah ke?", "Akta 852", "Seksyen 18(1)(a) & 18(2) Akta 852 (Kewajipan Pemunya/Penghuni)", True),
    ("jualan vape atas talian melalui tiktok shop dan media sosial atau mesin layan diri vending machine?", "Akta 852", "Seksyen 10 & Peraturan P.U.(A) 260/2024", True),
    ("pekerja kedai makan merokok di belakang dapur premis makanan, salah Seksyen 16(2) Akta 852 atau PPKM 2009?", "Akta 852", "Seksyen 16(2) Akta 852 & Peraturan 32 PPKM 2009", True),
    ("masa sitaan vape di bawah Akta 852, borang senarai benda disita kena tulis Seksyen 36 atau Seksyen 38?", "Akta 852", "Seksyen 35 & 36 Akta 852 (Seksyen 38 ialah kos pegangan)", True),
    ("kuasa tawar kompaun kes Akta 852 dalam notis S.47 kena rujuk Seksyen 44 ke Seksyen 48?", "Akta 852", "Seksyen 47 & 48 Akta 852 + P.U.(A) 259/2024", True),
    ("peniaga guna perisa vape tak berdaftar dengan KKM yang tak ada notis pendaftaran s.3, seksyen kesalahan apa?", "Akta 852", "Seksyen 3(1) Akta 852 & P.U.(A) 262/2024", True),
    ("kedai runcit jual rokok secara batang tunggal longgar bawah 20 batang sepek kepada pelanggan dewasa?", "Akta 852", "Seksyen 14 & Peraturan Pembungkusan P.U.(A) 261/2024", True),
    ("syarikat sdn bhd langgar akta 852, siapa yang boleh dituduh sama ada syarikat atau pengarah urusan?", "Akta 852", "Seksyen 49 Akta 852", True),
    ("pekedai enggan serah rekod jualan atau enggan beri sampel produk merokok bila diminta ppkp masa pemeriksaan?", "Akta 852", "Seksyen 29 & 32 Akta 852", True),
    # --- Akta 281, PPKM 2009 & PPM 1985 ---
    ("kilang ais beroperasi senyap-senyap di kawasan industri tanpa lesen pembekalan ais berbungkus KKM?", "PPKM 2009", "Peraturan 57 PPKM 2009 (Lesen Kilang Ais)", True),
    ("restoran kotor sangat ada najis tikus atas rak pinggan dan lipas berkeliaran dalam stor bahan kering, boleh tutup premis?", "Akta 281", "Seksyen 11 Akta Makanan 1983 (Perintah Tutup 14 Hari)", True),
    ("kalau premis dah kena perintah tutup S.11 Akta 281 tapi pemilik curi-curi masuk buka kedai berniaga sebelum 14 hari?", "Akta 281", "Seksyen 11 Akta 281 (Ingkar Perintah Penutupan)", True),
    ("pemilik kedai buka premis masa tempoh perintah tutup S.11 semata-mata untuk menyental lantai dan bersihkan dapur, salah ke?", "Akta 281", "Unsur jual/sedia makanan S.11 Akta 281", True),
    ("pekerja restoran tak ada kad atau suntikan anti-tifoid ty2 sebab baru kerja tiga hari, boleh kompaun tak?", "PPKM 2009", "Peraturan 31(1) PPKM 2009", True),
    ("tukang masak warga asing tak pernah pergi kursus latihan pengendali makanan slpm, tindakan apa?", "PPKM 2009", "Peraturan 30(1) PPKM 2009", True),
    ("juruwang kedai makan pakai selipar dan berkuku panjang tapi dia tak sentuh atau masak makanan langsung, kena PPKM 2009 ke?", "PPKM 2009", "Tafsiran Pengendali Makanan PPKM 2009", True),
    ("kedai makanan tiada lesen atau perakuan pendaftaran premis makanan FoSIM di dinding premis?", "PPKM 2009", "Peraturan 3 & 8 PPKM 2009", True),
    ("peniaga guna tandas premis yang pintu buka terus ke ruang dapur penyediaan makanan tanpa ruang antara?", "PPKM 2009", "Peraturan 19 PPKM 2009", True),
    ("pekerja gerai makanan pakai cincin batu besar, jam tangan dan merokok sambil menggoreng nasi?", "PPKM 2009", "Peraturan 32 PPKM 2009", True),
    ("ais batu untuk minuman pelanggan disimpan bercampur dengan ayam mentah dan ikan dalam peti sejuk beku sama?", "PPKM 2009", "Peraturan 35 & 38 PPKM 2009", True),
    ("makanan siap masak di kantin atau bufet dibiarkan sejuk suam atas meja berjam-jam tanpa penutup dan pemanas suhu selamat?", "PPKM 2009", "Peraturan 38 PPKM 2009", True),
    ("premis pengilangan makanan IKS langsung tiada Program Jaminan Keselamatan Makanan PJKM atau MeSTI?", "PPKM 2009", "Peraturan 9 PPKM 2009", True),
    ("kantin sekolah dan dapur asrama pelajar kotor ada aduan keracunan makanan muntah cirit-birit, SOP apa kena ikut?", "Akta 281", "Seksyen 10/11 Akta 281 & SOP Keracunan Makanan", True),
    ("jumpa tin makanan kemek berkarat dan sos tamat tarikh luput dalam stor premis tapi diasingkan dalam bakul bertanda untuk pelupusan?", "PPM 1985", "Pengecualian Makanan Diasing Untuk Pelupusan", True),
    ("susu tin dan mi segera tarikh luput dah lepas enam bulan masih disusun atas rak jualan harga diskaun kat pasar raya?", "PPM 1985", "Peraturan 14(9) PPM 1985 & Seksyen 4 Akta 281 (Sitaan)", True),
    ("penjual tepi jalan potong tarikh luput pada pek makanan dengan gunting supaya pembeli tak nampak?", "PPM 1985", "Peraturan 14(9)(b) PPM 1985", True),
    ("produk air kosong bertapis dijual di mesin air layan diri vending machine tanpa lesen atau sanitasi kotor?", "PPM 1985", "Peraturan 360C PPM 1985 (Mesin Jual Air)", True),
    # --- Iklan, Label & Standard Makanan BKKM ---
    ("iklan produk kopi atau jus campuran kat facebook kata boleh sembuh kanser dan kencing manis dalam 7 hari?", "Akta 281", "Seksyen 17 Akta 281 & Peraturan 18 PPM 1985", False),
    ("iklan makanan buat tuntutan perubatan turun berat badan drastik rupa-rupanya sampel positif sibutramin?", "Akta 281", "Seksyen 13 & 17 Akta Makanan 1983", False),
    ("makanan kesihatan atau suplemen bentuk serbuk jual di kedai jamu guna label bahasa cina atau inggeris sepenuhnya tanpa Bahasa Melayu?", "PPM 1985", "Peraturan 10 PPM 1985 (Bahasa Pada Label)", False),
    ("sayur petai, sawi dan buah import dikesan melebihi paras maksimum residu racun perosak MRL dalam ujian makmal MKKM?", "PPM 1985", "Peraturan 41 PPM 1985 (Residu Racun Perosak)", False),
    ("pengilang label produk sebagai krimer sejat tapi kandungan lemak dan pepejal susu tak ikut standard PPM 1985?", "PPM 1985", "Peraturan Standard Susu / Krimer PPM 1985", False),
    ("keju diproses di pasaran ada asid benzoik melebihi had pengawet dibenarkan dalam Peraturan Makanan 1985?", "PPM 1985", "Peraturan 20 & Jadual Keenam PPM 1985 (Bahan Pengawet)", False),
    ("kedai runcit jual jeli konfeksi mini yang mengandungi konjak bersaiz kecil berisiko tercekik kepada kanak-kanak?", "PPM 1985", "Peraturan 139A PPM 1985 (Jeli Konfeksi Terkawal)", False),
    ("pasar raya jual arak botol dan tin tanpa label amaran meminum arak boleh membahayakan kesihatan serta diletak bercampur dengan air tin biasa?", "PPM 1985", "Peraturan 361 PPM 1985 (Minuman Beralkohol & Pameran)", False),
    ("minuman alkohol tiruan seperti likeur atau spirit disyaki ada metanol tinggi di kedai tanpa cukai atau premis haram?", "Akta 281", "Seksyen 13 Akta 281 & Peraturan 361-386 PPM 1985", False),
    ("kilang roti dakwa produk dia bebas gula dan tinggi vitamin tapi tak letak panel maklumat pemakanan NIP pada label?", "PPM 1985", "Peraturan 18B PPM 1985 (Pelabelan Pemakanan)", False),
    ("peniaga guna pewarna haram rhodamine b atau bahan kimia bukan makanan dalam kuih raya dan keropok?", "Akta 281", "Seksyen 13B / Peraturan 21 PPM 1985", False),
    ("makanan import ditahan kat pelabuhan sebab label tak patuh atau rosak fizikal, bolehkah pengimport mohon pemprosesan semula?", "Akta 281", "Seksyen 29 Akta 281 & SOP Pemprosesan Semula Import", True),
    ("macam mana ppkp nak tentukan makmal MKKM atau MKA mana yang ada akreditasi SAMM untuk hantar sampel makanan bagi tujuan mahkamah?", "Akta 281", "Jadual Keupayaan Makmal BKKM & Seksyen 121 Akta 281", False),
    ("pemilik produk makanan ubah kandungan sebenar berat bersih dan alamat pengilang palsu pada bungkusan produk?", "Akta 281", "Seksyen 16 Akta 281 (Pelabelan Palsu/Mengelirukan)", False),
    # --- Akta 154 (Aedes / Denggi) ---
    ("pemeriksaan tapak pembinaan projek perumahan jumpa berpuluh bekas takungan air bertakung penuh jentik-jentik aedes, boleh kompaun ke?", "Akta 154", "Seksyen 13(1) Akta 154 & SOP Tapak Bina (Wajib Buka IP / Sekatan Kompaun)", True),
    ("rumah teres kosong berbulan ditinggal penyewa bersemak ada tayar lama berjentik, tuan rumah tinggal negeri lain, prosedur S.8 atau S.21?", "Akta 154", "Seksyen 8, 13 & 21 Akta 154 (Premis Berkunci)", True),
    ("masa lawatan pemeriksaan rumah kampung jumpa pasu dan tong tadahan air kotor tapi kosong tak ada air dan tak ada satu pun larva nyamuk?", "Akta 154", "Unsur S.13(1) Akta 154 & Notis S.8 Pembersihan", True),
    ("pemilik kedai tayar dah pernah kena kompaun aedes sekali sebelum ni, sekarang ulang lagi ada pembiakan aedes, boleh kompaun RM500 lagi ke?", "Akta 154", "Seksyen 23(b) & 25 Akta 154 (Kesalahan Ulangan)", True),
    ("syarat nak lantik dan rekod rantaian jagaan spesimen larva aedes dari rumah suspek sampai ahli entomologi sahkan spesis?", "Akta 154", "Seksyen 13(1) Akta 154 & Eksibit Botol Spesimen Berlak", True),
    ("kalau tuan rumah tak datang mahkamah selepas notis kompaun RM500 tamat tempoh 14 hari tanpa bayar, apa langkah pegawai penyiasat?", "Akta 154", "Seksyen 25 Akta 154 & Penyediaan Kertas Siasatan Saman", True),
    ("pintu pagar rumah berkunci dengan mangga masa operasi cari dan musnah, bolehkah ppkp pecah kunci masuk terus tanpa notis?", "Akta 154", "Seksyen 21 Akta 154 (Kuasa Masuk Premis Berkunci)", True),
    ("tuan punya premis guna alasan penyewa yang duduk rumah sewa sepatutnya tanggung salah pembiakan aedes, siapa yang kena tuduh?", "Akta 154", "Seksyen 13(1) & 14 Akta 154 (Pemunya vs Penghuni)", True),
    # --- Rujukan Silang: Akta 574, 593, 344, 388, 92, 56, 611 ---
    ("peniaga vape tarik balik kotak barang dari tangan pegawai dan tolak ppkp masa sitaan akta 852, seksyen halang mana kena guna?", "Akta 574", "Seksyen 186 / 183 Kanun Keseksaan & Laporan Polis S.107 KTJ", True),
    ("pemilik kilang makanan maki hamun ugut nak pukul atau pecahkan cermin kereta pegawai kesihatan masa serah perintah tutup premis?", "Akta 574", "Seksyen 189 / 506 Kanun Keseksaan & S.107 KTJ", True),
    ("peniaga sengaja halang dan kunci pintu kedai dari dalam supaya ppkp tak boleh masuk periksa di bawah Akta 342 atau Akta 154?", "Akta 342", "Seksyen 22(a) Akta 342 / Seksyen 15 Akta 154", True),
    ("ada orang menyamar pakai vest KKM dan tunjuk kad kuasa palsu minta duit peniaga restoran kononnya kompaun?", "Akta 574", "Seksyen 170 & 420 Kanun Keseksaan [Akta 574]", True),
    ("pegawai jumpa kad suntikan tifoid atau sijil slpm yang nampak diubah tarikh dan nama dengan perisian suntingan palsu?", "Akta 574", "Seksyen 465 / 468 / 471 Kanun Keseksaan & Laporan Polis S.107 KTJ", True),
    ("bolehkah ppkp sendiri tawarkan kompaun atau jalankan siasatan sendiri untuk kesalahan Seksyen 186 Kanun Keseksaan?", "Akta 574", "Had Kuasa PPKP vs PDRM (S.107 & S.108(2) KTJ OTI)", True),
    ("macam mana nak kira tempoh 10 hari bersih sebelum hari perbicaraan untuk serah salinan Sijil Juruanalisis di bawah Seksyen 21 Akta 281 dan Akta 388?", "Akta 388", "Seksyen 54 Akta Tafsiran 1948 dan 1967 [Akta 388]", True),
    ("kalau hari terakhir tempoh bayar kompaun atau serahan notis jatuh pada hari kelepasan am atau hujung minggu negeri terengganu, macam mana kiraan?", "Akta 388", "Seksyen 54(1)(b) & (2) Akta 388", True),
    ("notis arahan atau sijil analisis dihantar melalui pos berdaftar selepas oks enggan terima secara serahan tangan, bila dikira sempurna serah?", "Akta 388", "Seksyen 12 Akta Tafsiran 1948 dan 1967 [Akta 388]", True),
    ("orang kena tuduh atau peguam bela persoal kes pameran vape kononnya PPKHT 2004 dah mansuh, apa asas peralihan atau pemansuhan dalam Akta 388?", "Akta 388", "Seksyen 30 Akta 388 & Pemansuhan Oleh Akta 852", False),
    ("perlu ke rakam percakapan saksi bebas dan saksi pengiring secara bertulis di bawah Seksyen 112 KTJ dan apa amaran wajib yang mesti dibaca?", "Akta 593", "Seksyen 112(2), (3), (4) & (5) Kanun Tatacara Jenayah [Akta 593]", True),
    ("adakah dokumen cetakan gambar digital kamera, cctv dan resit pdf e-perolehan atau fospim sah di mahkamah tanpa sijil seksyen 90a?", "Akta 56", "Seksyen 90A(2) Akta Keterangan 1950 [Akta 56]", True),
    ("boleh tak gambar telefon bimbit kes kotor restoran dicetak atas kertas a4 biasa tanpa tandatangan sijil 90a orang yang mengendalikan komputer?", "Akta 56", "Seksyen 90A Akta Keterangan 1950 [Akta 56]", True),
    ("kes melibatkan pesalah remaja umur 16 tahun hisap vape bawah Seksyen 17(1) Akta 852, boleh ke pegawai kesihatan atau media dedah gambar dan nama murid?", "Akta 611", "Seksyen 15 Akta Kanak-Kanak 2001 [Akta 611]", True),
    ("operasi bersepadu pemusnahan tempat pembiakan aedes atau tutup premis berisiko tinggi perlukan iringan anggota PDRM, rujuk punca kuasa mana?", "Akta 344", "Seksyen 20(3)(c) Akta Polis 1967 [Akta 344]", True),
    ("kesalahan Akta Makanan 1983 bawa denda sehingga RM100,000 atau penjara 10 tahun boleh dibicara di Mahkamah Majistret ke kena ke Sesyen?", "Akta 92", "Seksyen 85, 87 & 63 Akta Mahkamah Rendah 1948 [Akta 92]", True),
    ("dalam Borang 114 kertas pertuduhan, bolehkah IO gabungkan dua kesalahan berbeza tarikh atau dua akta berasingan dalam satu perenggan pertuduhan?", "Akta 593", "Seksyen 152, 153 & 163 Kanun Tatacara Jenayah [Akta 593]", True),
    ("macam mana cara pelupusan barang kes rokok atau makanan sitaan selepas kes mahkamah selesai atau apabila oks bayar kompaun?", "Akta 593", "Seksyen 407 / 407A KTJ & Perintah Majistret / Akta Berkaitan", True),
    ("sebelum hantar kertas siasatan kepada TPR untuk izin mendakwa, apakah susunan dokumen wajib mengikut Folio A hingga D dan Minit IP Am 6?", "Akta 593", "SOP UIP-UMUM-02-07 & Borang 143 / Izin Mendakwa", True),
    ("pemilik syarikat kata kompaun terlalu mahal dan minta pengurangan rayuan nilai kompaun selepas notis dikeluarkan, pegawai mana ada kuasa?", "Akta 852", "Peraturan Pengkompaunan & SOP Bayaran Kompaun PKD", True),
    ("kalau barang makanan rosak dan berulat yang disita di bawah Seksyen 4 Akta 281 cepat busuk sebelum tarikh bicara, bolehkah dilupus segera dengan persetujuan atau perintah?", "Akta 281", "Seksyen 4 Akta 281 & Seksyen 407A KTJ", True),
    ("apakah elemen wajib yang perlu dibuktikan oleh Pegawai Pengesan dalam Diari Siasatan Seksyen 119 KTJ supaya tidak ditolak mahkamah?", "Akta 593", "Seksyen 119 Kanun Tatacara Jenayah [Akta 593]", True),
    ("pekerja pengendali makanan enggan beri kerjasama pemeriksaan kesihatan atau sampel najis masa siasatan wabak kepialu atau keracunan?", "Akta 342", "Seksyen 15 / 18 Akta 342 & Akta 281", True),
    ("peniaga pamer poster promosi harga murah vape dan rokok dengan logo jenama di cermin depan kedai menghadap jalan raya awam?", "Akta 852", "Seksyen 7 Akta 852 (Larangan Pengiklanan & Promosi)", True),
]


def _normalize_question_key(text: str) -> str:
    cleaned = re.sub(r"[^\w]+", " ", (text or "").lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


def record_or_question_has_ppkht_2004(item: Dict[str, Any]) -> bool:
    """Semakan keras 0-kebocoran PPKHT 2004 meliputi soalan, jawapan & `agent_search_summary`."""
    q_txt = str(item.get("question") or "")
    if q_txt and is_deprecated_ppkht_source(text=q_txt, check_text_strict=True):
        return True
    return has_ppkht_2004_citation(item)


def load_existing_bank_keys(existing_bank_path: Optional[Path]) -> Tuple[set[str], set[str], set[str]]:
    """Membaca ID, scenario_id (`MATRIX_*`) & kunci soalan ternormal daripada bank sedia ada."""
    if existing_bank_path is None or not existing_bank_path.exists():
        return set(), set(), set()
    raw = json.loads(existing_bank_path.read_text(encoding="utf-8"))
    items = raw.get("qa_collection") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])

    ids: set[str] = set()
    scenario_ids: set[str] = set()
    norm_qs: set[str] = set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        rid = str(it.get("id") or "").strip()
        if rid:
            ids.add(rid)
        nq = _normalize_question_key(str(it.get("question") or ""))
        if nq:
            norm_qs.add(nq)
        ans = it.get("answer")
        if isinstance(ans, dict):
            sid = str(ans.get("scenario_id") or "").strip()
            if sid:
                scenario_ids.add(sid)
    return ids, scenario_ids, norm_qs


def load_missing_matrix_scenarios(
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    existing_bank_path: Optional[Path] = DEFAULT_EXISTING_BANK_PATH,
    *,
    limit: Optional[int] = None,
) -> List[PrewarmScenario]:
    """Memuatkan baki kesalahan `master_offences_matrix.json` yang belum masuk ke `prewarmed_qa_bank.json`."""
    _, existing_sids, existing_norm_qs = load_existing_bank_keys(existing_bank_path)
    all_matrix = load_matrix_scenarios(matrix_path, limit=None)
    missing: List[PrewarmScenario] = []
    for sc in all_matrix:
        if sc.scenario_id in existing_sids:
            continue
        if _normalize_question_key(sc.question) in existing_norm_qs:
            continue
        if is_deprecated_ppkht_source(
            source_ref=sc.scenario_id,
            title_or_section=f"{sc.akta_disyorkan} {sc.seksyen_utama}",
            text=sc.question,
            check_text_strict=True,
        ):
            continue
        missing.append(sc)
        if limit is not None and len(missing) >= limit:
            break
    return missing


def _clean_drive_doc_title(raw_title: str) -> str:
    t = re.sub(r"\.(?:pdf|docx?|xlsx?|pptx?)(?:\.pdf)?$", "", (raw_title or "").strip(), flags=re.IGNORECASE)
    t = re.sub(r"[_\s]+", " ", t).strip(" -_.")
    return t or raw_title.strip()


def _infer_doc_akta_code(title: str, top_subfolder: str) -> str:
    low = f"{title} {top_subfolder}".lower()
    if re.search(r"\b852\b|merokok|vape|akpmdka", low):
        return "Akta 852"
    if re.search(r"\b342\b|apppb|tibi|covid|hfmd|berjangkit", low):
        return "Akta 342"
    if re.search(r"\b154\b|aedes|denggi|serangga", low):
        return "Akta 154"
    if re.search(r"\b(?:peraturan(?:-peraturan)?\s+)?ppkm|2009|kilang ais|slpm|ty2|tifoid|pematuhan premis", low):
        return "PPKM 2009"
    if re.search(r"\bppm\s*1985\b|1985|per\.\s*\d+|standard|krimer|alkohol|arak|sake|gin|tequila|iklan|label|benzoik|konjak|jeli|residu|mrl", low):
        return "PPM 1985"
    default_meta = _BKKM_SUBFOLDER_DEFAULTS.get(top_subfolder) or {}
    return str(default_meta.get("akta") or "Akta 281")


def load_bkkm_puu_drive_scenarios(
    inventory_path: Path = DEFAULT_INVENTORY_PATH,
    *,
    limit: Optional[int] = None,
) -> List[PrewarmScenario]:
    """Menjana 2 soalan PPKP praktikal bagi setiap dokumen BKKM/PUU terpilih dalam `drive_inventory_report.json`."""
    if not inventory_path.exists():
        logger.warning("Fail drive_inventory_report tidak ditemui: %s", inventory_path)
        return []
    raw = json.loads(inventory_path.read_text(encoding="utf-8"))
    drive_files = raw.get("drive_files") or []

    allowed_set = set(TARGET_BKKM_SUBFOLDERS)
    scenarios: List[PrewarmScenario] = []
    seen_norm_qs: set[str] = set()

    for idx, entry in enumerate(drive_files):
        if limit is not None and len(scenarios) >= limit:
            break
        if not isinstance(entry, dict):
            continue
        if entry.get("index_in_manifest") is not True:
            continue
        if entry.get("target_data_store") != "uip-rujukan-bkkm-v1":
            continue
        subfolder = str(entry.get("top_subfolder") or "").strip()
        if subfolder not in allowed_set:
            continue

        raw_title = str(entry.get("title") or "").strip()
        folder_path = str(entry.get("folder_path") or "").strip()
        drive_id = str(entry.get("drive_id") or f"drv_{idx}").strip()
        if not raw_title:
            continue
        if is_deprecated_ppkht_source(
            source_ref=f"{drive_id} {folder_path}",
            title_or_section=raw_title,
            text=raw_title,
            check_text_strict=True,
        ):
            continue

        clean_title = _clean_drive_doc_title(raw_title)
        akta_code = _infer_doc_akta_code(clean_title, subfolder)
        sf_cfg = _BKKM_SUBFOLDER_DEFAULTS.get(subfolder) or _BKKM_SUBFOLDER_DEFAULTS["Surat dari HQ"]
        topic = str(sf_cfg["topic"])
        include_sop = bool(sf_cfg["include_sop"])
        exhibit_default = str(sf_cfg["exhibit"])

        q_pair = [
            (
                "dasar",
                f"Berdasarkan dokumen rujukan BKKM '{clean_title}' ({subfolder}), apakah prinsip, tafsiran perundangan dan had pematuhan utama bagi {topic}?",
            ),
            (
                "lapangan",
                f"Semasa penguatkuasaan lapangan berkaitan '{clean_title}' ({subfolder}), apakah tindakan serta-merta PPKP, notis/peruntukan berkaitan dan bukti wajib yang perlu direkodkan?",
            ),
        ]

        for kind, q_text in q_pair:
            if limit is not None and len(scenarios) >= limit:
                break
            nq = _normalize_question_key(q_text)
            if not nq or nq in seen_norm_qs:
                continue
            seen_norm_qs.add(nq)

            sc_id = f"BKKM_{drive_id}_{kind}"
            alasan = (
                f"Rujukan BKKM/PUU '{clean_title}' di bawah kategori {subfolder} ({akta_code}). "
                f"Menjelaskan {topic} untuk panduan seragam PPKP di lapangan dan pengesahan fakta siasatan."
            )
            scenarios.append(
                PrewarmScenario(
                    scenario_id=sc_id,
                    source_dataset="bkkm_puu_drive",
                    question=q_text,
                    akta_group=akta_code,
                    akta_disyorkan=akta_code,
                    tajuk_nasihat=f"{subfolder}: {clean_title[:100]}",
                    status_kesalahan="ADA_KESALAHAN",
                    keputusan_tindakan=f"RUJUK PANDUAN BKKM/PUU — {clean_title[:90]} ({akta_code})",
                    alasan_keputusan=alasan,
                    seksyen_utama=f"{subfolder} · {clean_title[:80]}",
                    sesuai_buka_ip=False,
                    cadangan_pertuduhan=[],
                    sop_lapangan=[
                        f"Sahkan pematuhan dokumen rujukan '{clean_title}' sebelum mengambil tindakan notis, sitaan atau penutupan premis.",
                        "Rekodkan fakta pemeriksaan, gambar bukti dan rujukan silang peruntukan statut aktif berkaitan.",
                    ],
                    eksibit_wajib=[exhibit_default],
                    perangkap_kesilapan=[
                        "Elakkan salah tafsir arahan pentadbiran sebagai seksyen kesalahan tanpa menyemak teks verbatim akta berkaitan."
                    ],
                    templat_ringkas=alasan,
                    facts=[
                        {
                            "fact_text": alasan,
                            "attributes": {
                                "source": clean_title,
                                "drive_id": drive_id,
                                "subfolder": subfolder,
                                "folder_path": folder_path,
                            },
                        }
                    ],
                    include_sop_store=include_sop,
                )
            )
    return scenarios


def load_field_slang_scenarios(*, limit: Optional[int] = None) -> List[PrewarmScenario]:
    """Membina senario daripada 96 variasi bahasa pasar harian pegawai lapangan PPKP."""
    scenarios: List[PrewarmScenario] = []
    for idx, (raw_q, akta_code, sec_focus, include_sop) in enumerate(FIELD_SLANG_SPECS, start=1):
        if limit is not None and len(scenarios) >= limit:
            break
        q_clean = raw_q.strip()
        if is_deprecated_ppkht_source(
            source_ref=f"FIELD_{idx}",
            title_or_section=sec_focus,
            text=q_clean,
            check_text_strict=True,
        ):
            continue

        is_no_off = "tidak terpenuhi" in sec_focus.lower() or "pengecualian" in sec_focus.lower()
        sc_id = f"FIELD_PPKP_{idx:03d}"
        alasan = (
            f"Panduan lapangan PPKP bagi situasi: '{q_clean}'. "
            f"Tumpuan peruntukan: {sec_focus} ({akta_code})."
        )
        scenarios.append(
            PrewarmScenario(
                scenario_id=sc_id,
                source_dataset="field_slang_ppkp",
                question=q_clean,
                akta_group=akta_code,
                akta_disyorkan=akta_code,
                tajuk_nasihat=f"Situasi Lapangan PPKP #{idx:02d}: {sec_focus}",
                status_kesalahan="TIADA_KESALAHAN" if is_no_off else "ADA_KESALAHAN",
                keputusan_tindakan=f"RUJUK {sec_focus} ({akta_code})",
                alasan_keputusan=alasan,
                seksyen_utama=sec_focus,
                sesuai_buka_ip=not is_no_off,
                cadangan_pertuduhan=[],
                sop_lapangan=[
                    "Tunjukkan Kad Kuasa rasmi KKM dan rekodkan fakta kejadian, masa, tempat serta identiti pihak terlibat dengan tepat.",
                    "Pastikan semua unsur kesalahan dipenuhi dan eksibit wajib serta Sijil S.90A Akta 56 disempurnakan.",
                ],
                eksibit_wajib=[
                    "Gambar lokasi/barang kes bertarikh, Diari Siasatan (DS), rakaman S.112 KTJ dan Sijil S.90A Akta 56."
                ],
                perangkap_kesilapan=[],
                templat_ringkas=alasan,
                facts=[
                    {
                        "fact_text": alasan,
                        "attributes": {"source": sc_id, "akta": akta_code, "seksyen": sec_focus},
                    }
                ],
                include_sop_store=include_sop,
            )
        )
    return scenarios


def collect_wave2_scenarios(
    *,
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    existing_bank_path: Optional[Path] = DEFAULT_EXISTING_BANK_PATH,
    inventory_path: Path = DEFAULT_INVENTORY_PATH,
    limit_per_source: Optional[int] = None,
) -> List[PrewarmScenario]:
    """Menggabungkan ketiga-tiga sumber Gelombang 2 dengan penyahduplikasian soalan ternormal."""
    raw_combined = (
        load_missing_matrix_scenarios(
            matrix_path=matrix_path,
            existing_bank_path=existing_bank_path,
            limit=limit_per_source,
        )
        + load_bkkm_puu_drive_scenarios(
            inventory_path=inventory_path,
            limit=limit_per_source,
        )
        + load_field_slang_scenarios(limit=limit_per_source)
    )

    deduped: List[PrewarmScenario] = []
    seen_norm: set[str] = set()
    for sc in raw_combined:
        nq = _normalize_question_key(sc.question)
        if not nq or nq in seen_norm:
            continue
        seen_norm.add(nq)
        deduped.append(sc)
    return deduped


T = TypeVar("T")


def _call_with_429_backoff(
    fn: Callable[[], T],
    *,
    max_retries: int = 5,
    base_delay: float = 2.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Tuple[T, int]:
    """Menjalankan panggilan API dengan *exponential backoff* + jitter apabila HTTP 429 berlaku."""
    retries = 0
    while True:
        try:
            res = fn()
            # Semak kes GroundingCheckResult fallback disebabkan ralat 429 yang ditelan lebih awal
            reason_up = str(getattr(res, "reason", "") or "").upper()
            if getattr(res, "fallback_used", False) and (
                "429" in reason_up or "RATE_LIMIT_EXCEEDED" in reason_up or "RESOURCE_EXHAUSTED" in reason_up
            ):
                raise RuntimeError(str(getattr(res, "reason", "429 RATE_LIMIT_EXCEEDED")))
            return res, retries
        except Exception as exc:
            if not is_rate_limit_error(exc) or retries >= max_retries:
                raise
            retries += 1
            delay = (base_delay * (2 ** (retries - 1))) + random.uniform(0.1, 0.6)
            logger.warning(
                "Kadar API 429 dikesan (%s); cuba semula %d/%d selepas %.2fs...",
                exc,
                retries,
                max_retries,
                delay,
            )
            sleep_fn(delay)


def _process_wave2_scenario(
    sc: PrewarmScenario,
    *,
    statute_lib_ver: str,
    client: Optional[AgentSearchClient],
    grounding_threshold: float,
    dry_run: bool,
    max_retries: int,
    retry_base_delay: float,
    sleep_fn: Callable[[float], None],
) -> Tuple[str, Optional[Dict[str, Any]], int]:
    """Memproses satu senario Gelombang 2 dengan retry 429 & saringan PPKHT 2004."""
    if dry_run:
        grounding_dict = {
            "enabled": False,
            "fallback_used": True,
            "support_score": None,
            "threshold": grounding_threshold,
            "passed": True,
            "status": "DILANGKAU",
            "reason": "Mod --dry-run luar talian; tiada panggilan rangkaian.",
            "context_label": "Prewarm Gelombang 2 UIP",
        }
        record = _scenario_to_qa_record(
            sc,
            statute_lib_ver=statute_lib_ver,
            bkkm_hits=[],
            grounding_dict=grounding_dict,
            grounding_score=None,
            dry_run=True,
        )
        if record_or_question_has_ppkht_2004(record):
            return "rejected_ppkht", None, 0
        return "exported", record, 0

    assert client is not None
    retry_total = 0
    try:
        search_resp, s_retries = _call_with_429_backoff(
            lambda: client.search_engine_with_summary(
                query=sc.question,
                include_sop_store=True,
                authority_tier=None,
                page_size=5,
                filter_deprecated=True,
                raise_on_rate_limit=True,
            ),
            max_retries=max_retries,
            base_delay=retry_base_delay,
            sleep_fn=sleep_fn,
        )
        retry_total += s_retries
        bkkm_hits = list(search_resp.results)
        summary_text = str(search_resp.summary_text or "").strip()

        combined_facts: List[Dict[str, Any]] = []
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
        # Sertakan fakta berstruktur untuk matriks kesalahan atau fallback jika tiada chunk tambahan
        if sc.source_dataset == "master_offences_matrix" or not combined_facts:
            combined_facts.extend(sc.facts)

        if sc.source_dataset in ("bkkm_puu_drive", "field_slang_ppkp"):
            if not summary_text:
                return "rejected_grounding", None, retry_total
            answer_candidate = summary_text
        else:
            answer_candidate = summary_text or "\n".join([sc.keputusan_tindakan, sc.alasan_keputusan]).strip()

        g_res, g_retries = _call_with_429_backoff(
            lambda: client.check_grounding(
                answer_candidate=answer_candidate,
                facts=combined_facts,
                threshold=grounding_threshold,
                context_label="Prewarm Gelombang 2 UIP",
                raise_on_rate_limit=True,
            ),
            max_retries=max_retries,
            base_delay=retry_base_delay,
            sleep_fn=sleep_fn,
        )
        retry_total += g_retries

        score = g_res.support_score
        if g_res.fallback_used or score is None or score < grounding_threshold or not g_res.passed:
            return "rejected_grounding", None, retry_total

        record = _scenario_to_qa_record(
            sc,
            statute_lib_ver=statute_lib_ver,
            bkkm_hits=bkkm_hits,
            grounding_dict=g_res.to_dict(),
            grounding_score=score,
            dry_run=False,
            agent_search_summary=summary_text,
        )
        # Bagi soalan BKKM/lapangan, gunakan ringkasan Engine bertapis grounding sebagai alasan utama supaya tepat menjawab soalan
        if summary_text and sc.source_dataset in ("bkkm_puu_drive", "field_slang_ppkp"):
            record["answer"]["alasan_keputusan"] = summary_text
            summary_short = re.sub(r"\s+", " ", summary_text).strip()
            record["alasan_ringkas"] = (
                summary_short if len(summary_short) <= 190 else f"{summary_short[:187]}..."
            )
            record["answer"]["templat_ringkas"] = summary_text

        if record_or_question_has_ppkht_2004(record):
            return "rejected_ppkht", None, retry_total
        return "exported", record, retry_total
    except Exception as exc:
        logger.warning("Ralat memproses senario Gelombang 2 %s: %s", sc.scenario_id, exc)
        return "rejected_grounding", None, retry_total


def merge_into_qa_bank(
    target_path: Path,
    new_records: Sequence[Dict[str, Any]],
    *,
    grounding_threshold: float = DEFAULT_GROUNDING_THRESHOLD,
    statute_lib_ver: Optional[str] = None,
) -> Dict[str, Any]:
    """Menggabungkan rekod baharu ke `prewarmed_qa_bank.json` secara atomik & kalis rosak.

    Mengekalkan 100% semua rekod sedia ada dalam `qa_collection` dan hanya menambah rekod baharu
    yang tidak bertindih (`id` atau soalan ternormal) serta bebas sitasi PPKHT 2004.
    """
    existing_payload: Dict[str, Any] = {}
    existing_items: List[Dict[str, Any]] = []

    if target_path.exists():
        raw_text = target_path.read_text(encoding="utf-8")
        parsed = json.loads(raw_text)
        if isinstance(parsed, dict):
            existing_payload = parsed
            raw_list = parsed.get("qa_collection")
            if not isinstance(raw_list, list):
                raise ValueError(f"Struktur qa_collection tidak sah dalam {target_path}")
            existing_items = [x for x in raw_list if isinstance(x, dict)]
        elif isinstance(parsed, list):
            existing_items = [x for x in parsed if isinstance(x, dict)]
        else:
            raise ValueError(f"Format JSON tidak sah dalam {target_path}")

    initial_count = len(existing_items)
    seen_ids: set[str] = set()
    seen_norm_qs: set[str] = set()
    for ex in existing_items:
        eid = str(ex.get("id") or "").strip()
        if eid:
            seen_ids.add(eid)
        enq = _normalize_question_key(str(ex.get("question") or ""))
        if enq:
            seen_norm_qs.add(enq)

    merged_items: List[Dict[str, Any]] = list(existing_items)
    added_count = 0
    skipped_duplicates = 0
    skipped_ppkht = 0

    for rec in new_records:
        if not isinstance(rec, dict):
            continue
        if record_or_question_has_ppkht_2004(rec):
            skipped_ppkht += 1
            continue
        rid = str(rec.get("id") or "").strip()
        nq = _normalize_question_key(str(rec.get("question") or ""))
        if not nq or (rid and rid in seen_ids) or nq in seen_norm_qs:
            skipped_duplicates += 1
            continue
        if rid:
            seen_ids.add(rid)
        seen_norm_qs.add(nq)
        merged_items.append(rec)
        added_count += 1

    if len(merged_items) < initial_count:
        raise RuntimeError(
            f"Pengamanan gagal: bilangan rekod ({len(merged_items)}) kurang daripada asal ({initial_count})."
        )

    counts_by_source: Dict[str, int] = {}
    for item in merged_items:
        src = str(item.get("source_dataset") or "unknown")
        counts_by_source[src] = counts_by_source.get(src, 0) + 1

    prev_summary = existing_payload.get("summary") if isinstance(existing_payload.get("summary"), dict) else {}
    merged_payload: Dict[str, Any] = {
        "schema_version": str(existing_payload.get("schema_version") or "qa_collection_prewarm_v1"),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": False,
        "grounding_threshold": grounding_threshold,
        "statute_library_version": statute_lib_ver
        or str(existing_payload.get("statute_library_version") or _resolve_statute_library_version()),
        "summary": {
            **prev_summary,
            "previous_exported_count": initial_count,
            "wave2_added_count": added_count,
            "wave2_skipped_duplicates": skipped_duplicates,
            "exported_count": len(merged_items),
            "counts_by_source": counts_by_source,
            "ppkht_2004_leaks": sum(1 for x in merged_items if record_or_question_has_ppkht_2004(x)),
        },
        "qa_collection": merged_items,
    }

    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f"{target_path.name}.tmp")
    tmp_path.write_text(json.dumps(merged_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # Sahkan fail sementara boleh dibaca semula dan tidak kehilangan sebarang rekod asal
    verified = json.loads(tmp_path.read_text(encoding="utf-8"))
    if len(verified.get("qa_collection") or []) < initial_count:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError("Pengesahan fail sementara gagal: rekod tidak lengkap.")

    os.replace(tmp_path, target_path)
    return {
        "target_path": str(target_path),
        "initial_count": initial_count,
        "added_count": added_count,
        "skipped_duplicates": skipped_duplicates,
        "skipped_ppkht": skipped_ppkht,
        "final_count": len(merged_items),
    }


def run_wave2_prewarm(
    *,
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    existing_bank_path: Optional[Path] = DEFAULT_EXISTING_BANK_PATH,
    inventory_path: Path = DEFAULT_INVENTORY_PATH,
    output_path: Optional[Path] = None,
    merge_into_path: Optional[Path] = None,
    client: Optional[AgentSearchClient] = None,
    grounding_threshold: float = DEFAULT_GROUNDING_THRESHOLD,
    workers: int = DEFAULT_WORKERS,
    limit_per_source: Optional[int] = None,
    dry_run: bool = False,
    max_retries: int = 5,
    retry_base_delay: float = 2.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """Menjalankan penjana Gelombang 2 BKKM/PUU, baki matriks & bahasa pasar PPKP."""
    scenarios = collect_wave2_scenarios(
        matrix_path=matrix_path,
        existing_bank_path=existing_bank_path,
        inventory_path=inventory_path,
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
    total_retries_429 = 0
    completed = 0

    def _record_outcome(idx: int, status: str, rec: Optional[Dict[str, Any]], retries: int) -> None:
        nonlocal exported_count, rejected_grounding, rejected_ppkht, total_retries_429, completed
        completed += 1
        total_retries_429 += retries
        if status == "exported" and rec is not None:
            ordered_records[idx] = rec
            exported_count += 1
        elif status == "rejected_ppkht":
            rejected_ppkht += 1
        else:
            rejected_grounding += 1

        if completed % 10 == 0 or completed == total_scenarios:
            logger.info(
                "[%d/%d] dieksport=%d | tolak_grounding=%d | tolak_ppkht=%d | retry_429=%d",
                completed,
                total_scenarios,
                exported_count,
                rejected_grounding,
                rejected_ppkht,
                total_retries_429,
            )

    if effective_workers == 1 or total_scenarios <= 1:
        for idx, sc in enumerate(scenarios):
            status, rec, retries = _process_wave2_scenario(
                sc,
                statute_lib_ver=statute_lib_ver,
                client=client,
                grounding_threshold=grounding_threshold,
                dry_run=dry_run,
                max_retries=max_retries,
                retry_base_delay=retry_base_delay,
                sleep_fn=sleep_fn,
            )
            _record_outcome(idx, status, rec, retries)
    else:
        with ThreadPoolExecutor(max_workers=effective_workers) as pool:
            future_to_idx = {
                pool.submit(
                    _process_wave2_scenario,
                    sc,
                    statute_lib_ver=statute_lib_ver,
                    client=client,
                    grounding_threshold=grounding_threshold,
                    dry_run=dry_run,
                    max_retries=max_retries,
                    retry_base_delay=retry_base_delay,
                    sleep_fn=sleep_fn,
                ): idx
                for idx, sc in enumerate(scenarios)
            }
            for fut in as_completed(future_to_idx):
                idx = future_to_idx[fut]
                status, rec, retries = fut.result()
                _record_outcome(idx, status, rec, retries)

    exported = [ordered_records[i] for i in range(total_scenarios) if i in ordered_records]
    leaks = sum(1 for item in exported if record_or_question_has_ppkht_2004(item))

    payload: Dict[str, Any] = {
        "schema_version": "qa_collection_prewarm_v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "wave": "wave2_bkkm_and_field",
        "workers": effective_workers,
        "grounding_threshold": grounding_threshold,
        "statute_library_version": statute_lib_ver,
        "summary": {
            "total_scenarios_loaded": total_scenarios,
            "counts_by_source": counts_by_source,
            "exported_count": len(exported),
            "rejected_grounding_count": rejected_grounding,
            "ppkht_2004_rejected_count": rejected_ppkht,
            "retries_429_count": total_retries_429,
            "ppkht_2004_leaks": leaks,
        },
        "qa_collection": exported,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = output_path.with_name(f"{output_path.name}.tmp")
        tmp_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_out, output_path)

    if not dry_run and merge_into_path is not None:
        payload["merge_summary"] = merge_into_qa_bank(
            merge_into_path,
            exported,
            grounding_threshold=grounding_threshold,
            statute_lib_ver=statute_lib_ver,
        )

    return payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Penjanaan kelompok Bank Q&A Gelombang 2 (baki matriks, BKKM/PUU & bahasa pasar PPKP)."
    )
    parser.add_argument("--matrix-path", type=Path, default=DEFAULT_MATRIX_PATH)
    parser.add_argument("--existing-bank", type=Path, default=DEFAULT_EXISTING_BANK_PATH)
    parser.add_argument("--inventory-path", type=Path, default=DEFAULT_INVENTORY_PATH)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Fail JSON output khusus Gelombang 2 sahaja (opsyenal)",
    )
    parser.add_argument(
        "--merge-into",
        type=Path,
        default=None,
        help="Fail qa_collection sasaran untuk gabungan selamat atomik (cth. data/rujukan/prewarmed_qa_bank.json)",
    )
    parser.add_argument(
        "--grounding-threshold",
        type=float,
        default=DEFAULT_GROUNDING_THRESHOLD,
        help="Ambang CheckGrounding (lalai: 0.68 — menimpa lalai 0.80)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help="Bilangan pekerja selari kalis 429 (lalai: 2)",
    )
    parser.add_argument("--max-retries", type=int, default=5)
    parser.add_argument("--retry-base-delay", type=float, default=2.0)
    parser.add_argument("--limit-per-source", type=int, default=None)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Sahkan 3 sumber Gelombang 2 & 0 kebocoran PPKHT 2004 tanpa panggilan rangkaian atau ubah --merge-into",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = run_wave2_prewarm(
        matrix_path=args.matrix_path,
        existing_bank_path=args.existing_bank,
        inventory_path=args.inventory_path,
        output_path=args.output,
        merge_into_path=args.merge_into,
        grounding_threshold=args.grounding_threshold,
        workers=args.workers,
        limit_per_source=args.limit_per_source,
        dry_run=args.dry_run,
        max_retries=args.max_retries,
        retry_base_delay=args.retry_base_delay,
    )
    print(
        json.dumps(
            {
                "schema_version": result["schema_version"],
                "wave": result["wave"],
                "dry_run": result["dry_run"],
                "workers": result["workers"],
                "grounding_threshold": result["grounding_threshold"],
                "statute_library_version": result["statute_library_version"],
                "summary": result["summary"],
                "merge_summary": result.get("merge_summary"),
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
