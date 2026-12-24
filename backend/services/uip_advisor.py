"""Modul Tanya Pakar UIP (Penasihat Kes, Seksyen Pertuduhan & SOP Lapangan KKM).

Membantu PPKP / IO / Pegawai Pendakwa menjawab soalan sebenar di lapangan:
- Kesalahan ini nak caj seksyen apa (Kesalahan & Hukuman tepat)?
- Boleh kompaun dahulu, perintah tutup premis, atau wajib buka IP terus?
- Apa prosedur lapangan langkah demi langkah & apa dokumen/eksibit wajib?
- Apa perangkap kesilapan biasa yang sering kena kuiri TPR?
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import logging
import re
import threading
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.malaysia_offices import normalize_malaysia_health_office
from backend.core.model_router import (
    UIPModelRouter,
    get_gemini_circuit_status,
    maybe_allow_circuit_probe,
    reset_gemini_circuit,
)

logger = logging.getLogger("uip.advisor")

UIP_SCENARIO_LIBRARY: List[Dict[str, Any]] = [
    {
        "id": "ak852_pamer_vape",
        "akta_utama": "Akta 852",
        "tajuk": "Kedai Serbaneka Pamer Rokok / Vape Secara Terbuka di Kaunter",
        "keywords": [
            "pamer rokok", "pamer vape", "pameran rokok", "pameran vape", "pamer terbuka", "pamer secara terbuka",
            "vape di kaunter", "rokok di kaunter", "kabinet rokok",
            "pod", "rokok elektronik", "260/2024",
        ],
        "negative_keywords": ["hisap rokok", "merokok tepi jalan", "iklan papan", "kabinet bertutup", "kabinet legap", "opaque"],
        "keputusan_tindakan": "SITA BARANG PAMERAN (S.35/S.36) & BUKA IP TERUS (S.10(1) TIDAK BOLEH KOMPAUN di bawah P.U.(A) 259/2024)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Pameran terbuka vape atau rokok di kaunter jualan melanggar Seksyen 10(1) Akta 852 dibaca bersama Peraturan 6 P.U. (A) 260/2024. "
            "Kesalahan Seksyen 10(1) tidak tersenarai sebagai kesalahan boleh kompaun di bawah Jadual Pertama P.U. (A) 259/2024; "
            "barang pameran wajib disita di bawah Seksyen 35 & 36 Akta 852 dan dibuka Kertas Siasatan (IP) untuk pendakwaan mahkamah."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Pameran produk merokok / vape secara terbuka di tempat jualan",
                "seksyen_kesalahan": "Seksyen 10(1) Akta 852 dibaca bersama Peraturan 6 P.U. (A) 260/2024 (jika syarikat baca bersama S.49)",
                "seksyen_hukuman": "Seksyen 10(2)(a) [Bukan Pertubuhan Perbadanan] atau Seksyen 10(2)(b) [Pertubuhan Perbadanan] Akta 852",
                "hukuman_maksimum": "Individu: Denda maks RM20,000 / penjara maks 1 tahun | Syarikat: Denda RM20,000 – RM100,000 / penjara 2 tahun",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN (Seksyen 10(1) tiada dalam Jadual Pertama P.U. (A) 259/2024) — Wajib Sita (S.35/S.36) & Buka IP Terus.",
            }
        ],
        "sop_lapangan": [
            "Tunjukkan Kad Kuasa Rasmi KKM (Seksyen 24(2) Akta 852) kepada pemilik atau penjaga premis.",
            "Ambil gambar sudut jauh dan dekat menunjukkan pod/rokok dipamer secara terbuka sebelum disentuh.",
            "Jalankan pemeriksaan (Seksyen 26/30) dan sita semua unit yang dipamerkan secara salah di bawah Seksyen 35 Akta 852.",
            "Isi Borang Senarai Benda Disita di bawah Seksyen 36 Akta 852 di tempat kejadian, dapatkan tandatangan terima pemilik dan serahkan satu salinan.",
            "Lak barang kes dengan nombor siri lak KKM, lukis Pelan Lakar premis dan rekod masuk ke Stor Barang Kes PKD.",
        ],
        "eksibit_wajib": [
            "Produk vape/rokok yang disita & dilak (P1–Pn)",
            "Borang Senarai Benda Disita Seksyen 36 Akta 852 bertandatangan terima",
            "Gambar foto berwarna bertarikh + Sijil Seksyen 90A(2) Akta Keterangan 1950",
            "Cetakan Carian Rasmi SSM (e-Info/MyData) + Sijil S.90A & Lesen PBT",
            "Pelan Lakar kedudukan rak/kaunter pameran bertandatangan IO",
        ],
        "perangkap_kesilapan": [
            "JANGAN tulis 'Borang Sitaan Seksyen 38' — Seksyen 38 ialah kos memegang barang; senarai sitaan ialah Seksyen 36 Akta 852!",
            "Jangan hanya tuduh pekerja kaunter warga asing tanpa menyemak pemilik syarikat/pengarah dalam SSM (Seksyen 49 Akta 852).",
            "Jangan lupa Sijil Seksyen 90A(2) untuk gambar digital & cetakan SSM.",
        ],
        "templat_ringkas": (
            "Kesalahan: Mempamerkan secara terbuka produk merokok / rokok elektronik (vape) di kaunter bayaran yang boleh dilihat pelanggan "
            "yang melanggar Seksyen 10(1) Akta 852 dibaca bersama Peraturan 6 P.U. (A) 260/2024. "
            "Penyitaan dibuat di bawah Seksyen 35 dan Borang Senarai Benda Disita Seksyen 36 Akta 852 telah diserahkan."
        ),
    },
    {
        "id": "ak852_obd_merokok_tepi_jalan",
        "akta_utama": "Akta 852",
        "tajuk": "Pelajar / Bawah 18 Tahun (OBD) Merokok atau Hisap Vape (Sekolah / Tandas / Tempat Awam)",
        "keywords": [
            "budak sekolah", "pelajar sekolah", "pelajar merokok", "pelajar hisap", "pelajar sedang hisap",
            "pelajar menghisap", "tangkap pelajar", "tandas sekolah", "kawasan sekolah",
            "seragam sekolah", "seksyen 17", "17(1)",
            "obd merokok", "obd hisap", "remaja merokok", "bawah umur hisap", "bawah 18 merokok",
        ],
        "negative_keywords": [
            "jual kepada", "menjual rokok", "kedai jual", "tanda larangan", "dewasa", "orang dewasa",
            "lelaki dewasa", "pekerja dewasa", "pemandu lori", "r&r", "taman awam",
            "pengawal keselamatan", "pak guard", "guru merokok", "cikgu merokok", "pengetua merokok",
            "kakitangan merokok", "pekerja merokok", "kerani merokok",
        ],
        "incompatible_with": ["ak852_larangan_merokok"],
        "keputusan_tindakan": "Keluarkan Notis S.47 & tawarkan kompaun S.48(2) di bawah Seksyen 17(1) Akta 852 (patuhi perlindungan Akta 611 & maklumkan ibu bapa/penjaga); siasat kedai penjual di bawah S.13(1).",
        "ringkasan_keputusan": "Keluarkan Notis S.47 & tawarkan kompaun S.48(2) (dengan keizinan bertulis Pendakwa Raya) bagi kesalahan Seksyen 17(1) Akta 852 serta maklumkan ibu bapa/penjaga (Akta 611), dan siasat kedai penjual di bawah Seksyen 13(1).",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Pelajar atau individu bawah 18 tahun (OBD) yang ditangkap sedang menghisap vape atau rokok (termasuk di tandas sekolah, kawasan sekolah atau tempat awam) "
            "melakukan kesalahan di bawah Seksyen 17(1) Akta 852. Kesalahan ini boleh dikompaun di bawah Seksyen 48(2) [Borang 1 & Borang 2 P.U. (A) 259/2024] berserta Notis Hadir Mahkamah S.47 "
            "dengan pemakluman wajib kepada ibu bapa/penjaga serta pematuhan perlindungan kanak-kanak di bawah Akta Kanak-Kanak 2001 [Akta 611]. "
            "Buka IP terhadap OBD hanya jika gagal jelas kompaun dalam 30 hari, tetapi wajib siasat kedai/penjual di bawah Seksyen 13(1) Akta 852."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Bawah 18 Tahun (OBD) merokok, mengunyah atau menggunakan produk tembakau / vape",
                "seksyen_kesalahan": "Seksyen 17(1) Akta 852",
                "seksyen_hukuman": "Seksyen 17(2) Akta 852",
                "hukuman_maksimum": "Denda tidak melebihi RM500 atau Perintah Khidmat Masyarakat (Akta 852)",
                "boleh_kompaun": "Boleh kompaun RM50 di bawah Seksyen 48(2) Akta 852 [Borang P.U. (A) 259/2024] dengan keizinan bertulis Pendakwa Raya (tempoh 30 hari; maklumkan ibu bapa/penjaga).",
            },
            {
                "perihal": "Penjual / Pekedai (Jika dikenal pasti menjual rokok/vape kepada pelajar tersebut)",
                "seksyen_kesalahan": "Seksyen 13(1) Akta 852",
                "seksyen_hukuman": "Seksyen 13(2)(a) [Individu] / Seksyen 13(2)(b) [Syarikat] Akta 852",
                "hukuman_maksimum": "Individu: Denda maks RM20,000 / penjara 1 tahun | Syarikat: RM20,000 – RM100,000",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Terus Buka IP terhadap penjual jika transaksi jualan kepada OBD dibuktikan.",
            },
        ],
        "sop_lapangan": [
            "Tunjukkan Kad Kuasa Rasmi KKM (Seksyen 24(2) & Seksyen 25 Akta 852) kepada pihak pentadbiran sekolah / guru saksi dan pelajar secara berhemah.",
            "Sahkan identiti serta umur pelajar (bawah 18 tahun pada tarikh kejadian) melalui MyKad atau Kad Pelajar, dan rekodkan butiran penuh ibu bapa/penjaga.",
            "Rakam bukti kejadian dengan segera: ambil keterangan awal guru/saksi yang menangkap pelajar sedang menghisap vape (rakaman S.112 KTJ jika ke mahkamah), gambar lokasi/peranti vape (+ Sijil S.90A(2)), dan rantaian serahan peranti daripada guru kepada PPKP.",
            "Keluarkan Notis Hadir Mahkamah Seksyen 47 dan tawaran kompaun Seksyen 48(2) [Borang 1 & 2 P.U.(A) 259/2024] (tempoh 30 hari), maklumkan kepada ibu bapa/penjaga, dan patuhi perlindungan identiti/privasi kanak-kanak di bawah Akta Kanak-Kanak 2001 [Akta 611] (Seksyen 15 & Seksyen 83).",
            "Dapatkan maklumat kedai/pembekal vape daripada pelajar secara berhemah untuk tindakan pemeriksaan dan siasatan susulan terhadap penjual di bawah Seksyen 13(1) Akta 852.",
        ],
        "eksibit_wajib": [
            "Salinan MyKad / Kad Pelajar / Pengesahan JPN (membuktikan umur di bawah 18 tahun pada tarikh kejadian)",
            "Keterangan saksi mata guru/pengawas yang melihat pelajar sedang menghisap vape (S.112 KTJ jika buka IP) + laporan disiplin sekolah",
            "Salinan pendua Tawaran Kompaun / Notis Seksyen 47 bertandatangan terima / saksi + rekod pemakluman ibu bapa/penjaga",
            "Peranti vape / pod yang dirampas berserta rekod rantaian serahan daripada guru kepada PPKP (Borang S.36 jika disita)",
            "Gambar foto peranti vape & lokasi kejadian (tandas/kawasan sekolah) + Sijil Seksyen 90A(2) Akta Keterangan 1950",
        ],
        "perangkap_kesilapan": [
            "PEMILIKAN SEMATA-MATA BUKAN KESALAHAN S.17(1): Kesalahan S.17(1) hanya sah jika ada bukti jelas pelajar sedang menghisap, mengunyah atau menggunakan — bukan sekadar jumpa dalam beg!",
            "PERLINDUNGAN KANAK-KANAK (AKTA 611): JANGAN siarkan gambar/nama pelajar di media sosial atau soal siasat secara kasar tanpa kehadiran guru/penjaga — patuhi Seksyen 15 (sekatan penyiaran identiti) & Seksyen 83 Akta Kanak-Kanak 2001 [Akta 611].",
            "RANTAIAN SERAHAN BARANG KES: Jika guru yang merampas vape terlebih dahulu di tandas sekolah, rekodkan tarikh/masa dan tandatangan serahan daripada guru kepada PPKP supaya rantaian barang kes tidak terputus.",
            "Pastikan salinan bukti tarikh lahir (MyKad/JPN) dilampirkan untuk membuktikan status bawah 18 tahun (OBD).",
        ],
        "templat_ringkas": (
            "Kesalahan: Orang Belum Dewasa (< 18 tahun) didapati sedang menghisap produk pengganti tembakau / rokok elektronik (vape) "
            "yang melanggar Seksyen 17(1) Akta 852 dan boleh dihukum di bawah Seksyen 17(2) Akta 852. "
            "Notis Seksyen 47, pemakluman kepada ibu bapa/penjaga dan pematuhan tatacara Akta Kanak-Kanak 2001 [Akta 611] telah dilaksanakan."
        ),
    },
    {
        "id": "ak852_jual_obd",
        "akta_utama": "Akta 852",
        "tajuk": "Pekedai Menjual Rokok / Vape kepada Orang Belum Dewasa (OBD < 18 Tahun)",
        "keywords": [
            "jual kepada", "jual rokok kepada", "menjual rokok kepada", "jual vape kepada", "menjual vape kepada",
            "pekedai jual", "resit belian", "jual kepada obd", "membeli rokok", "pelajar beli", "remaja beli",
            "obd beli", "seksyen 13 akta 852", "18 tahun", "bawah umur",
        ],
        "negative_keywords": [
            "makanan tercemar", "keracunan", "najis tikus", "pamer secara terbuka",
            "online", "dalam talian", "tiktok", "shopee", "lazada", "facebook", "whatsapp",
            "vending", "mesin layan diri", "tidak berdaftar", "tanpa pendaftaran", "pendaftaran produk",
            "seksyen 3", "s.3(1)", "seksyen 10", "s.10(1)", "260/2024", "262/2024",
            "mengimport", "mengilang", "mengedar", "pembungkusan", "amaran bergambar",
            "kedai runcit bapanya", "kedai bapanya", "jaga kedai", "membantu jual", "pekerja kaunter",
            "dewasa", "orang dewasa", "lelaki dewasa", "wanita dewasa", "berumur 2", "berumur 3",
        ],
        "keputusan_tindakan": "PENJUAL: BUKA IP TERUS (S.13(1) Tidak Boleh Kompaun) | OBD MEMBELI/MEROKOK: KOMPAUN S.48(2) / KHIDMAT MASYARAKAT",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Menjual produk merokok kepada kanak-kanak/remaja di bawah 18 tahun tidak tersenarai untuk kompaun di bawah Jadual Pertama P.U. (A) 259/2024 "
            "dengan penalti berat sehingga RM100,000 bagi syarikat. Penjual wajib dibuka IP dan disita bukti transaksi, "
            "manakala OBD yang membeli (S.13(3)) atau merokok (S.17(1)) boleh ditawarkan kompaun S.48(2) dengan pemakluman penjaga."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Penjual: Menjual produk merokok / rokok elektronik kepada Orang Belum Dewasa (< 18 tahun)",
                "seksyen_kesalahan": "Seksyen 13(1) Akta 852 (dibaca bersama Seksyen 49 jika syarikat)",
                "seksyen_hukuman": "Seksyen 13(2)(a) [Individu] / Seksyen 13(2)(b) [Syarikat] Akta 852",
                "hukuman_maksimum": "Individu: Denda maks RM20,000 / penjara maks 1 tahun | Syarikat: Denda RM20,000 – RM100,000",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Wajib Buka IP terus untuk pendakwaan.",
            },
            {
                "perihal": "OBD: Membeli / Merokok / Menggunakan produk merokok di bawah umur 18 tahun",
                "seksyen_kesalahan": "Seksyen 13(3) [Membeli] atau Seksyen 17(1) [Merokok/Mengunyah/Menggunakan] Akta 852",
                "seksyen_hukuman": "Seksyen 13(4) / Seksyen 17(2) Akta 852",
                "hukuman_maksimum": "Denda tidak melebihi RM500 atau Perintah Khidmat Masyarakat",
                "boleh_kompaun": "Boleh dikompaun di bawah Seksyen 48(2) Akta 852 (Borang P.U. (A) 259/2024) (keizinan bertulis Pendakwa Raya & maklumkan ibu bapa/penjaga).",
            },
        ],
        "sop_lapangan": [
            "Tunjukkan Kad Kuasa KKM sebaik sahaja transaksi jualan kepada OBD atau perbuatan OBD menghisap vape/rokok disaksikan.",
            "Semak MyKad atau Sijil Lahir OBD untuk sahkan umur di bawah 18 tahun pada tarikh kejadian.",
            "Sita produk yang dibeli/dihisap berserta resit bayaran menggunakan Borang Senarai Benda Disita Seksyen 36 Akta 852.",
            "Rakam percakapan Seksyen 112 KTJ OBD (dengan kehadiran ibu bapa/penjaga jika perlu) sebagai saksi utama jualan oleh pekedai.",
        ],
        "eksibit_wajib": [
            "Salinan MyKad / Pengesahan JPN OBD (membuktikan umur di bawah 18 tahun pada tarikh kejadian)",
            "Produk rokok/vape yang dibeli & resit pembelian berlak KKM + Borang S.36",
            "Rakaman percakapan S.112 OBD dan PPKP saksi kejadian",
            "Gambar premis / kaunter jualan + Sijil Seksyen 90A(2)",
        ],
        "perangkap_kesilapan": [
            "Gagal melampirkan bukti sah tarikh lahir (salinan MyKad/JPN OBD) di mahkamah.",
            "Mengambil keterangan OBD tanpa kehadiran penjaga atau tanpa nota amaran S.112(2)&(3) KTJ.",
        ],
        "templat_ringkas": (
            "Kesalahan: Menjual produk merokok kepada seorang Orang Belum Dewasa berumur di bawah 18 tahun "
            "yang melanggar Seksyen 13(1) Akta 852 dan boleh dihukum di bawah Seksyen 13(2)(a)/(b) Akta 852. "
            "Barang kes telah disita di bawah Seksyen 35/36 Akta 852 dan salinan MyKad OBD dilampirkan."
        ),
    },
    {
        "id": "ak852_larangan_merokok",
        "akta_utama": "Akta 852",
        "tajuk": "Merokok / Vape di Tempat Larangan (Restoran / Sekolah / Masjid / Hospital) & Pemilik Sedia Bekas Abu Rokok",
        "keywords": [
            "kawasan larangan merokok", "tempat makan", "rokok dalam restoran",
            "merokok di restoran", "hisap rokok di restoran", "hisap vape di restoran",
            "pondok pengawal", "institusi pendidikan", "kawasan sekolah", "masjid", "surau",
            "pagar masjid", "rumah ibadat", "hospital", "klinik", "premis kerajaan",
            "taman awam", "r&r", "dobi", "seksyen 16", "257/2024",
        ],
        "negative_keywords": ["tepi jalan", "budak sekolah", "pelajar merokok", "pelajar hisap", "murid", "najis tikus", "suntikan tifoid", "tiada tanda", "tanda larangan", "papan tanda", "kod qr", "258/2024", "luar pagar", "melebihi 3 meter", "5 meter", "6 meter"],
        "incompatible_with": ["ak852_obd_merokok_tepi_jalan"],
        "keputusan_tindakan": "KOMPAUN DAHULU (Tawaran Kompaun S.48(2) & Notis S.47 — 30 Hari); BUKA IP HANYA JIKA GAGAL BAYAR",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Individu dewasa yang merokok di kawasan/bangunan larangan di bawah Jadual Pertama P.U.(A) 257/2024 — termasuk tempat makan (Bil. 4), "
            "kawasan institusi pendidikan seperti pondok pengawal dalam sempadan pagar sekolah (Bil. 12, Perenggan 1(a)), serta bangunan atau tempat awam "
            "tujuan keagamaan seperti masjid/surau termasuk jarak 3 meter dari garisan bangunan (Bil. 19, Perenggan 1(b)) — melakukan kesalahan Seksyen 16(2) Akta 852 "
            "(BUKAN S.17(1) OBD). Kesalahan ini boleh dikompaun RM250 di bawah Seksyen 48(2) [P.U.(A) 259/2024] berserta Notis S.47 (tempoh 30 hari). "
            "Nota masjid/bangunan keagamaan: jika berada di luar pagar melebihi 3m dari garisan bangunan dan bukan tempat aktiviti keagamaan, tiada kesalahan S.16(2) terbentuk."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Individu merokok / hisap vape di kawasan tempat makan / larangan",
                "seksyen_kesalahan": "Seksyen 16(2) Akta 852 dibaca bersama P.U. (A) 257/2024",
                "seksyen_hukuman": "Seksyen 16(3) Akta 852",
                "hukuman_maksimum": "Denda tidak melebihi RM5,000",
                "boleh_kompaun": "Boleh dikompaun RM250.00 di bawah Seksyen 48(2) Akta 852 [Borang P.U. (A) 259/2024] — tempoh bayaran 30 hari.",
            },
            {
                "perihal": "Pemilik premis gagal pamer tanda amaran Kod QR atau sediakan bekas abu rokok",
                "seksyen_kesalahan": "Seksyen 18(1)(a) [Tiada tanda/P.U.(A) 258/2024] atau Seksyen 18(1)(b) [Bekas abu rokok] Akta 852",
                "seksyen_hukuman": "Seksyen 18(2) Akta 852",
                "hukuman_maksimum": "Denda tidak melebihi RM5,000",
                "boleh_kompaun": "Boleh dikompaun di bawah Seksyen 48(2) Akta 852 [Borang P.U. (A) 259/2024] — tempoh bayaran 30 hari.",
            },
        ],
        "sop_lapangan": [
            "Ambil gambar perokok sedang memegang/menghembus asap atau wap vape di dalam premis (termasuk jarak 3 meter dari meja makan luar).",
            "Ambil gambar keadaan dinding premis (jika tiada tanda larangan Kod QR) atau gambar bekas abu rokok di atas meja.",
            "Tunjukkan Kad Kuasa, periksa MyKad dan serahkan Tawaran Kompaun / Notis Seksyen 47 (tandatangan terima; jika enggan tandatangan, catat 'Enggan Tandatangan' berserta saksi PPKP).",
            "Jika kompaun tidak dibayar selepas 30 hari (rujuk pengesahan Unit Hasil PKD), barulah buka Fail IP dan sediakan Borang 114.",
        ],
        "eksibit_wajib": [
            "Salinan pendua Tawaran Kompaun / Notis Seksyen 47 bertandatangan terima / catatan saksi enggan tandatangan",
            "Gambar foto bukti (puntung rokok/vape/papan tanda/bekas abu rokok) + Sijil Seksyen 90A(2)",
            "Sijil / Pengesahan Unit Hasil PKD bahawa kompaun tidak dibayar selepas tamat 30 hari (jika dibawa ke mahkamah)",
        ],
        "perangkap_kesilapan": [
            "JANGAN tulis 'melanggar Seksyen 16(1)' — Seksyen 16(1) ialah kuasa Menteri mengisytiharkan tempat larangan; kesalahan perokok ialah Seksyen 16(2)!",
            "Jangan hantar kes ke mahkamah sebelum tempoh kompaun 30 hari Akta 852 tamat sepenuhnya.",
        ],
        "templat_ringkas": (
            "Kesalahan: Menghisap rokok / rokok elektronik di tempat makan yang diisytiharkan sebagai kawasan larangan merokok di bawah P.U. (A) 257/2024 "
            "yang melanggar Seksyen 16(2) Akta 852 dan boleh dihukum di bawah Seksyen 16(3) Akta 852. "
            "Notis Seksyen 47 dan tawaran kompaun Seksyen 48(2) [30 hari] telah diserahkan."
        ),
    },
    {
        "id": "ak852_tanda_larangan_premis",
        "akta_utama": "Akta 852",
        "tajuk": "Pemilik / Penghuni Premis (Restoran / Kafeteria / Kedai) Gagal Pamer Tanda Amaran Larangan Merokok Kod QR atau Sedia Bekas Abu Rokok",
        "keywords": [
            "tiada tanda larangan", "tanda larangan merokok", "tanda amaran", "papan tanda",
            "kod qr", "258/2024", "seksyen 18", "ashtray", "bekas abu",
            "cafetaria", "kafeteria", "peniaga cafe", "tidak pasang tanda", "tak pasang tanda",
        ],
        "negative_keywords": ["pelajar hisap", "budak sekolah", "najis tikus", "suntikan tifoid"],
        "status_kesalahan": "ADA_KESALAHAN",
        "ringkasan_keputusan": (
            "ADA KESALAHAN & BOLEH KOMPAUN di bawah Seksyen 18(1)(a) Akta 852 dibaca bersama Peraturan 2(1) & 2(2) P.U. (A) 258/2024 "
            "— keluarkan Notis S.47 & tawarkan kompaun S.48(2) (RM250–RM2,500, tempoh 30 hari). Alasan tanda sudah dipasang di pintu pagar utama universiti/kompleks TIDAK membebaskan penghuni tempat makan."
        ),
        "keputusan_tindakan": "BOLEH KOMPAUN — KELUARKAN NOTIS S.47 & TAWARAN KOMPAUN S.48(2) AKTA 852 (RM250–RM2,500; 30 HARI) DI BAWAH SEKSYEN 18(1)(a)",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Di bawah Seksyen 18(1)(a) Akta 852 dibaca bersama Peraturan 2(1) & 2(2) P.U. (A) 258/2024, 'Tuan punya atau penghuni' mana-mana kawasan atau tempat "
            "larangan merokok wajib pada setiap masa mempamerkan tanda amaran larangan merokok berspesifikasi Jadual Pertama (min 40 sm x 50 sm di dalam bangunan dengan Kod QR 10 sm x 10 sm, "
            "atau 60 sm x 90 sm di laluan masuk) di bahagian yang mudah dilihat. "
            "Kafeteria / kafe ialah suatu 'tempat makan' tersendiri (Bil. 4 Jadual Pertama & Perenggan 2 P.U. (A) 257/2024), berasingan daripada kategori kawasan institusi pendidikan tinggi (Bil. 12). "
            "Oleh itu, pengusaha/penyewa kafeteria ialah 'penghuni' yang memikul kewajipan statutori tersendiri dan alasan bahawa pihak universiti/kompleks sudah memasang papan tanda di pintu pagar utama TIDAK sah untuk mengecualikan kompaun."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Tuan punya atau penghuni tempat makan / premis larangan merokok gagal mempamerkan tanda amaran larangan merokok mengikut spesifikasi Kod QR",
                "seksyen_kesalahan": "Seksyen 18(1)(a) Akta 852 dibaca bersama Peraturan 2(1) & 2(2), Jadual Pertama & Kedua P.U. (A) 258/2024 serta Bil. 4 Jadual Pertama P.U. (A) 257/2024",
                "seksyen_hukuman": "Seksyen 18(2) Akta 852",
                "hukuman_maksimum": "Denda tidak melebihi RM5,000",
                "boleh_kompaun": "Boleh dikompaun RM250.00 – RM2,500.00 di bawah Seksyen 48(2) & Jadual Pertama(d) P.U. (A) 259/2024 (tempoh bayaran 30 hari).",
            },
        ],
        "sop_lapangan": [
            "Tunjukkan Kad Kuasa KKM (Seksyen 24(2) Akta 852) kepada pengusaha / peniaga / pengurus premis makan secara berhemah.",
            "Sahkan status OKT sebagai 'tuan punya atau penghuni' premis makan tersebut (semak perjanjian sewaan/tender kafeteria, lesen PBT atau Carian SSM) dan sahkan premis memang beroperasi menghidang/menjual makanan (takrif 'tempat makan' Perenggan 2 & Bil. 4 P.U. (A) 257/2024).",
            "Periksa seluruh bahagian dinding mudah dilihat di dalam bangunan dan laluan masuk kafeteria; ambil gambar foto menyeluruh sudut jauh & dekat membuktikan tiada tanda amaran larangan merokok Kod QR (min 40 sm x 50 sm di dalam bangunan, Bil. 1 Jadual Pertama P.U. (A) 258/2024) berserta Sijil Seksyen 90A(2).",
            "Jelaskan kepada peniaga bahawa kewajipan di bawah Seksyen 18(1)(a) & Peraturan 2(1) P.U. (A) 258/2024 terletak terus ke atas 'penghuni' tempat makan tersebut, dan papan tanda universiti/kompleks di pintu masuk utama tidak melepaskan kewajipan di dalam kafeteria.",
            "Serahkan Tawaran Kompaun Borang 2 P.U. (A) 259/2024 (Seksyen 48(2), tempoh bayaran 30 hari) berserta Notis Hadir Mahkamah Seksyen 47; hanya buka Fail IP jika kompaun gagal dibayar selepas tamat 30 hari.",
        ],
        "eksibit_wajib": [
            "Gambar foto sudut jauh & dekat bahagian dalam dan laluan masuk kafeteria/premis membuktikan ketiadaan tanda amaran larangan merokok Kod QR + Sijil Seksyen 90A(2)",
            "Bukti status 'penghuni / tuan punya' premis (salinan perjanjian sewaan/tender kafeteria universiti, Carian SSM atau lesen PBT)",
            "Salinan pendua Tawaran Kompaun Borang 2 P.U. (A) 259/2024 & Notis Seksyen 47 bertandatangan terima / catatan saksi PPKP",
            "Sijil Unit Hasil PKD bahawa kompaun tidak dijelaskan selepas tamat 30 hari (jika kes dibawa ke mahkamah)",
        ],
        "perangkap_kesilapan": [
            "JANGAN salah petik Seksyen 16(2) Akta 852 (kesalahan individu merokok) bagi kes ketiadaan papan tanda — kesalahan tuan punya/penghuni premis ialah Seksyen 18(1)(a) Akta 852!",
            "JANGAN petik 'Peraturan 3 P.U. (A) 258/2024' (tidak wujud — P.U. (A) 258/2024 hanya mempunyai Peraturan 1, Peraturan 2, Jadual Pertama & Jadual Kedua) dan jangan anggap kes ini tidak boleh kompaun.",
            "Pastikan OKT dinamakan betul sebagai 'penghuni' (peniaga/pengendali kafeteria yang sah melalui surat tawaran/sewaan) dan bukan pekerja biasa tanpa kuasa pengurusan.",
        ],
        "templat_ringkas": (
            "Kesalahan: Tuan punya atau penghuni tempat makan (kafeteria) gagal pada setiap masa mempamerkan tanda amaran larangan merokok mengikut spesifikasi "
            "Jadual Pertama & Kedua Peraturan-Peraturan Kawalan Produk Merokok Demi Kesihatan Awam (Tanda Amaran Larangan Merokok) 2024 [P.U. (A) 258/2024], "
            "melanggar Seksyen 18(1)(a) Akta 852 dan boleh dihukum di bawah Seksyen 18(2) Akta 852. Notis S.47 & Tawaran Kompaun S.48(2) [30 hari] telah diserahkan."
        ),
    },
    {
        "id": "ak852_larangan_merokok_bangunan_mall_parkir",
        "akta_utama": "Akta 852",
        "tajuk": "Merokok / Vape Di Dalam Kompleks Membeli-Belah, Parkir Bertingkat Mall atau Bangunan Larangan (Termasuk Dalam Kereta)",
        "keywords": [
            "parking bertingkat", "parkir bertingkat", "tempat letak kereta bertingkat",
            "merokok dalam kereta", "hisap rokok dalam kereta", "hisap vape dalam kereta",
            "mall", "kompleks membeli-belah", "pusat beli-belah", "pusat membeli-belah",
            "parking mall", "parkir mall", "letak kereta", "dalam bangunan",
            "kenderaan awam", "bas sekolah", "stesen minyak", "tandas awam", "lif",
            "kedai berhawa dingin", "bangunan dobi", "bangunan tempat kerja",
        ],
        "negative_keywords": ["pelajar", "murid", "budak sekolah", "najis tikus", "suntikan tifoid", "parkir terbuka", "letak kereta terbuka", "open air", "r&r"],
        "incompatible_with": ["ak852_obd_merokok_tepi_jalan"],
        "status_kesalahan": "ADA_KESALAHAN",
        "ringkasan_keputusan": (
            "ADA KESALAHAN di bawah Seksyen 16(2) Akta 852 jika parkir bertingkat tersebut sebahagian daripada struktur bangunan / "
            "bumbung kekal kompleks membeli-belah (Bil. 15 & Perenggan 1(b), Jadual Pertama P.U. (A) 257/2024) — keluarkan Notis S.47 & tawarkan kompaun S.48(2) (RM250, 30 hari)."
        ),
        "keputusan_tindakan": "KELUARKAN NOTIS S.47 & TAWARKAN KOMPAUN S.48(2) (RM250 — 30 HARI) JIKA DALAM STRUKTUR BANGUNAN / BUMBUNG KEKAL MALL",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Di bawah Seksyen 16(2) Akta 852 dibaca bersama Perenggan 3 dan Jadual Pertama (Bil. 15 — Kompleks membeli-belah & Perenggan 1(b) takrif 'bangunan') "
            "Perintah P.U. (A) 257/2024, keseluruhan kawasan di dalam struktur bangunan kompleks membeli-belah — termasuk tempat letak kereta bertingkat berbumbung, "
            "bumbung kekal bersambung dan lingkungan jarak 3 meter dari garisan bangunan — adalah KAWASAN LARANGAN MEROKOK. "
            "Walaupun individu merokok di dalam kereta persendirian, kesalahan tetap terpakai kerana kenderaan itu berada di dalam bangunan larangan merokok "
            "(pengecualian 'tempat letak kereta awam terbuka' hanya disebut bagi R&R [Bil. 24] dan Taman Awam [Bil. 25], bukannya bangunan kompleks membeli-belah). "
            "Sebaliknya, jika kereta berada di tempat letak kereta awam terbuka (open-air) di luar jarak 3 meter dari garisan bangunan mall dan bukan kenderaan awam/bas sekolah, ia TIDAK menjadi kesalahan."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Individu merokok / menggunakan produk pengganti tembakau (vape) di dalam bangunan kompleks membeli-belah (termasuk ruang parkir bertingkat berbumbung)",
                "seksyen_kesalahan": "Seksyen 16(2) Akta 852 dibaca bersama Perenggan 3 & Jadual Pertama (Perenggan 1(b) & Bil. 15) P.U. (A) 257/2024",
                "seksyen_hukuman": "Seksyen 16(3) Akta 852",
                "hukuman_maksimum": "Denda tidak melebihi RM5,000",
                "boleh_kompaun": "Boleh dikompaun RM250.00 di bawah Seksyen 48(2) Akta 852 [P.U. (A) 259/2024] — tempoh bayaran 30 hari.",
            },
        ],
        "sop_lapangan": [
            "Sahkan lokasi kejadian secara fizikal: pastikan tempat letak kereta bertingkat itu benar-benar berada di dalam struktur bangunan / di bawah bumbung kekal bersambungan kompleks membeli-belah (atau dalam jarak 3 meter dari garisan bangunan mall), BUKAN parkir terbuka (open-air) luar bangunan.",
            "Saksikan sendiri perbuatan suspek sedang merokok atau menghembus asap/wap rokok/vape dengan jelas (contohnya melalui tingkap kereta terbuka). Ambil gambar kedudukan kereta, asap/rokok, papan tanda aras parkir dan sambungan ke bangunan mall.",
            "Tunjukkan Kad Kuasa KKM (Seksyen 24(2) Akta 852) dengan berhemah dari luar kenderaan — JANGAN sekali-kali membuka pintu kereta persendirian atau merampas barang secara paksa tanpa punca kuasa.",
            "Semak pengenalan diri (MyKad) suspek, jelaskan kesalahan di bawah Seksyen 16(2) Akta 852 & Bil. 15 Jadual Pertama P.U. (A) 257/2024, dan serahkan Tawaran Kompaun S.48(2) (Borang 2 P.U. (A) 259/2024) serta Notis Hadir Mahkamah S.47 (tempoh bayaran 30 hari).",
            "Jika suspek enggan menandatangani notis, catatkan 'Enggan Tandatangan' berserta tandatangan saksi PPKP. Hanya buka Fail IP jika kompaun gagal dibayar selepas tamat tempoh 30 hari.",
        ],
        "eksibit_wajib": [
            "Gambar foto sudut jauh & dekat menunjukkan kereta berada di dalam struktur parkir bertingkat / berbumbung kompleks membeli-belah (berserta papan tanda aras/nama mall) + Sijil Seksyen 90A(2)",
            "Gambar foto atau catatan pemerhatian langsung PPKP saksi bahawa suspek benar-benar sedang merokok/memegang rokok bernyala atau vape",
            "Salinan pendua Tawaran Kompaun Borang 2 P.U. (A) 259/2024 & Notis Seksyen 47 bertandatangan terima / catatan saksi",
            "Sijil pengesahan Unit Hasil PKD bahawa kompaun tidak dijelaskan selepas tamat 30 hari (hanya jika dibawa ke mahkamah)",
        ],
        "perangkap_kesilapan": [
            "BEZA PARKIR BERTINGKAT VS PARKIR TERBUKA: Jangan keluarkan kompaun jika kereta berada di tempat letak kereta awam terbuka (open-air) yang terletak lebih 3 meter dari garisan bangunan kompleks membeli-belah.",
            "HAD KUASA PEMERIKSAAN KERETA PERSENDIRIAN: Jangan membuka pintu kenderaan persendirian secara paksa atau bertindak jika tingkap gelap/tertutup rapat tanpa pengesahan visual jelas perbuatan merokok.",
            "JANGAN salah petik Seksyen 16(1) (kuasa Menteri mengisytihar) atau Seksyen 3(1) (produk tidak berdaftar) — seksyen kesalahan individu merokok ialah Seksyen 16(2) Akta 852.",
        ],
        "templat_ringkas": (
            "Kesalahan: Menghisap rokok / rokok elektronik di dalam ruang tempat letak kereta bertingkat bangunan kompleks membeli-belah "
            "yang diisytiharkan sebagai kawasan larangan merokok di bawah Bil. 15 & Perenggan 1(b), Jadual Pertama P.U. (A) 257/2024, "
            "melanggar Seksyen 16(2) Akta 852 dan boleh dihukum di bawah Seksyen 16(3) Akta 852. "
            "Notis Seksyen 47 dan tawaran kompaun Seksyen 48(2) [RM250, 30 hari] telah diserahkan."
        ),
    },
    {
        "id": "ak852_iklan_vape",
        "akta_utama": "Akta 852",
        "tajuk": "Iklan, Poster, Gegantung atau Promosi Produk Vape / Rokok (Fizikal atau Skrin Digital)",
        "keywords": [
            "iklan rokok", "iklan vape", "papan iklan", "poster iklan", "bunting", "promosi vape",
            "tajaan", "skrin digital", "media sosial", "seksyen 7 akta 852", "seksyen 9 akta 852",
        ],
        "keputusan_tindakan": "SITA POSTER/IKLAN (S.35/S.36) & BUKA IP TERUS (S.7(1) TIDAK BOLEH KOMPAUN di bawah P.U.(A) 259/2024)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Kes iklan dan promosi vape melanggar Seksyen 7(1) / Seksyen 9(1) Akta 852. "
            "Seksyen 7(1) tidak disenaraikan sebagai kesalahan boleh kompaun di bawah Jadual Pertama P.U. (A) 259/2024; "
            "bahan iklan fizikal wajib disita di bawah S.35/36, atau tangkapan skrin digital dicetak dengan Sijil Seksyen 90A(2) & anggapan Seksyen 114A Akta 56 untuk membuka IP."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Menyiarkan / mempamerkan iklan produk merokok atau rokok elektronik [atau promosi/tajaan]",
                "seksyen_kesalahan": "Seksyen 7(1) Akta 852 [Iklan] atau Seksyen 9(1) Akta 852 [Promosi/Tajaan; dibaca bersama S.49 jika syarikat]",
                "seksyen_hukuman": "Seksyen 7(2)(a)/(b) [bagi S.7(1)] atau Seksyen 9(3)(a)/(b) [bagi S.9(1)] Akta 852",
                "hukuman_maksimum": "Individu: Denda maks RM20,000 / penjara 1 tahun | Syarikat: Denda RM20,000 – RM100,000",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN di bawah Jadual Pertama P.U. (A) 259/2024 bagi S.7(1) & S.9(1) — wajib buka IP untuk pendakwaan.",
            }
        ],
        "sop_lapangan": [
            "Ambil gambar keseluruhan kedai serta gambar jelas poster/gegantung/skrin LED iklan vape sebelum menyentuh bahan.",
            "Sita poster atau papan iklan fizikal di bawah Seksyen 35 dan keluarkan Borang Senarai Sitaan Seksyen 36 Akta 852.",
            "Jika iklan di skrin LED/media sosial rasmi kedai, ambil gambar skrin serta cetak paparan tersebut bersama Sijil Seksyen 90A(2) & rujukan Seksyen 114A Akta Keterangan 1950.",
        ],
        "eksibit_wajib": [
            "Bahan iklan/poster fizikal yang disita & dilak KKM + Borang S.36",
            "Gambar foto bukti & cetakan paparan iklan digital + Sijil Seksyen 90A(2)",
            "Carian Rasmi SSM + Sijil S.90A bagi membuktikan entiti yang menyiarkan iklan",
        ],
        "perangkap_kesilapan": [
            "PERTINDIHAN PERTUDUHAN (S.163 KTJ): Jangan campur Seksyen 7(1) [Iklan], Seksyen 9(1) [Promosi/Tajaan — hukuman S.9(3)(a)/(b)] dan Seksyen 10(1) [Pameran produk] dalam satu Borang 114 yang sama — wajib asingkan!",
        ],
        "templat_ringkas": (
            "Kesalahan: Menyiarkan atau menyebabkan disiarkan iklan promosi rokok elektronik (vape) di premis perniagaan "
            "yang melanggar Seksyen 7(1) Akta 852 dan boleh dihukum di bawah Seksyen 7(2)(a)/(b) Akta 852."
        ),
    },
    {
        "id": "ak281_premis_kotor",
        "akta_utama": "Akta 281",
        "tajuk": "Restoran / Premis Makanan Kotor (Markah < 70%, Najis Tikus, Lipas, LILATI)",
        "keywords": [
            "premis kotor", "dapur kotor", "najis tikus", "lipas", "lalat", "lilati", "perangkap minyak",
            "makanan terdedah", "tanpa penutup", "tidak bertutup", "hinggap", "peraturan 37", "peraturan 35", "peraturan 36",
            "tutup premis makanan", "seksyen 11 akta 281", "peraturan 11", "peraturan 34", "70%",
            "kotor", "tikus",
        ],
        "negative_keywords": ["taska", "tadika", "hfmd", "kolam renang"],
        "keputusan_tindakan": "DUA TINDAKAN SERENTAK: Perintah Tutup S.11 Akta 281 + Notis Kompaun S.32B (P.11/16, P.34 atau P.37 PPKM 2009)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Premis makanan yang berada dalam keadaan tidak suci (< 70% atau penemuan tikus/lipas hidup di kawasan penyediaan) "
            "wajib dikeluarkan Perintah Penutupan Premis Seksyen 11 Akta Makanan 1983 serta-merta (maksimum 14 hari), "
            "DAN dikenakan Notis Seksyen 32B / Kompaun S.33 bagi pelanggaran Peraturan 11(1)(a) dibaca bersama Peraturan 15/16 PPKM 2009 (terhadap tuan punya/pemunya premis) "
            "atau Peraturan 34(1) PPKM 2009 (terhadap pengendali makanan). Jika lalat hinggap pada makanan sedia dimakan yang terdedah tanpa penutup, "
            "tindakan khusus ke atas pengendali ialah Peraturan 37(1)(b) & 37(2) PPKM 2009 (boleh kompaun Jadual Keempat Bil. 13). "
            "Jika pemilik ingkar tutup atau tidak membayar kompaun, terus Buka IP untuk dakwa di mahkamah."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Tuan punya/pemunya premis makanan gagal menyelenggara premis bersih & bebas perosak [Pengendali makanan: Peraturan 34(1)]",
                "seksyen_kesalahan": "Peraturan 11(1)(a) dibaca bersama Peraturan 15 / 16 PPKM 2009 [Pengendali makanan: Peraturan 34(1) PPKM 2009]",
                "seksyen_hukuman": "Peraturan 11(2) PPKM 2009 [Pengendali makanan: Peraturan 34(2) PPKM 2009]",
                "hukuman_maksimum": "Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun",
                "boleh_kompaun": "Boleh dikompaun melalui Notis S.32B & S.33 Akta Makanan 1983 (14 hari). Buka IP jika gagal bayar.",
            },
            {
                "perihal": "HANYA JIKA PEMILIK INGKAR PERINTAH TUTUP SEK. 11 (Masih buka niaga selepas notis tutup)",
                "seksyen_kesalahan": "Seksyen 11 Akta Makanan 1983 [Seksyen 11 tiada subseksyen (1)/(2)]",
                "seksyen_hukuman": "Seksyen 11 Akta Makanan 1983",
                "hukuman_maksimum": "Penjara tidak melebihi 5 tahun atau denda atau kedua-duanya",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Wajib Buka IP Terus & Izin Mendakwa TPR S.32A jika ingkar perintah tutup S.11!",
            },
        ],
        "sop_lapangan": [
            "Lakukan penilaian mengikut Borang Pemeriksaan Premis Makanan (KMM) bersama PPKP saksi.",
            "Ambil gambar jelas penemuan najis tikus, lipas hidup, lantai berlumut atau perangkap minyak tersumbat sebelum pekerja membersihkannya.",
            "Serahkan Perintah Penutupan Premis Seksyen 11 kepada pemilik/penjaga (dapatkan tandatangan terima), tampal Notis Tutup di pintu hadapan & ambil gambar.",
            "Keluarkan Notis Seksyen 32B Akta 281 bagi kesalahan Peraturan 11(1)(a)/15/16 PPKM 2009 (terhadap tuan punya) atau Peraturan 34(1) (terhadap pengendali) secara berasingan.",
        ],
        "eksibit_wajib": [
            "Borang Pemeriksaan Premis Makanan (KMM) bertandatangan pemeriksa",
            "Salinan Perintah Penutupan Seksyen 11 bertandatangan terima + gambar tampalan notis",
            "Gambar foto bukti kekotoran/perosak + Sijil Seksyen 90A(2)",
            "Pelan Lakar kawasan dapur & stor premis bertandatangan IO",
            "Salinan Notis Seksyen 32B & pengesahan Unit Hasil (jika buka IP kerana gagal bayar)",
        ],
        "perangkap_kesilapan": [
            "JANGAN hantar najis tikus ke makmal MKAK untuk diuji (najis tikus dibuktikan dengan gambar foto + keterangan pegawai, bukan laporan makmal!).",
            "JANGAN tulis 'Seksyen 11(2)' — Seksyen 11 Akta Makanan 1983 tiada subseksyen! Dan JANGAN tuduh Seksyen 11 jika pemilik patuh menutup premis — kesalahan kekotoran didakwa di bawah Peraturan 11(1)(a) dibaca bersama Peraturan 15/16 PPKM 2009.",
        ],
        "templat_ringkas": (
            "Kesalahan: Menjalankan premis makanan dalam keadaan tidak bersih dengan penemuan najis tikus dan lipas hidup di kawasan penyediaan makanan "
            "yang melanggar Peraturan 11(1)(a) dibaca bersama Peraturan 15 PPKM 2009 [P.U. (A) 95/2009] dan boleh dihukum di bawah Peraturan 11(2) peraturan yang sama. "
            "Perintah Penutupan Premis Tidak Suci di bawah Seksyen 11 Akta Makanan 1983 dan Notis Seksyen 32B telah diserahkan."
        ),
    },
    {
        "id": "ak281_pengendali_tifoid",
        "akta_utama": "Akta 281",
        "tajuk": "Pengendali Makanan Tiada Suntikan Anti-Tifoid, Tiada Sijil Latihan (LPM) atau Tidak Pakai Apron",
        "keywords": [
            "suntikan tifoid", "tiada tifoid", "tifoid", "typhoid", "suntikan", "sijil lpm", "slpm", "tiada slpm", "tanpa slpm",
            "latihan pengendali", "gerai tepi jalan", "tanpa lesen premis",
            "apron", "penutup kepala", "kasut bertutup", "kuku panjang", "cincin", "peraturan 30", "peraturan 31", "peraturan 32", "peraturan 33",
        ],
        "keputusan_tindakan": "KOMPAUN DAHULU (Notis Seksyen 32B Akta 281); BUKA IP JIKA GAGAL BAYAR KOMPAUN",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Kesalahan di bawah Peraturan 30, 31, 32 dan 33 PPKM 2009 tersenarai sebagai kesalahan boleh dikompaun di bawah Seksyen 33 "
            "melalui Notis Seksyen 32B Akta Makanan 1983. Keluarkan kompaun dahulu dan hanya buka IP jika pesalah gagal membayar selepas tamat tempoh."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Tiada Sijil Latihan Pengendali Makanan (SLPM)",
                "seksyen_kesalahan": "Peraturan 30(1) PPKM 2009 [atau Peraturan 11(1)(b) jika menuduh tuan punya premis]",
                "seksyen_hukuman": "Peraturan 30(3) PPKM 2009 [atau Peraturan 11(2) bagi tuan punya]",
                "hukuman_maksimum": "Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun",
                "boleh_kompaun": "Boleh kompaun melalui Notis Seksyen 32B Akta Makanan 1983.",
            },
            {
                "perihal": "Tiada Suntikan Vaksin Anti-Tifoid / Pemeriksaan Perubatan Sah",
                "seksyen_kesalahan": "Peraturan 31(1) PPKM 2009 [JANGAN keliru dengan Peraturan 30!]",
                "seksyen_hukuman": "Peraturan 31(3) PPKM 2009",
                "hukuman_maksimum": "Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun",
                "boleh_kompaun": "Boleh kompaun melalui Notis Seksyen 32B Akta Makanan 1983.",
            },
            {
                "perihal": "Tidak memakai pakaian bersih / apron cerah / penutup kepala / kasut bertutup",
                "seksyen_kesalahan": "Peraturan 32(1) PPKM 2009 [Kebersihan diri / kuku / cincin: Peraturan 33(1)]",
                "seksyen_hukuman": "Peraturan 32(3) PPKM 2009 [Peraturan 33(2) bagi P.33]",
                "hukuman_maksimum": "Peraturan 32(3): Denda tidak melebihi RM1,000 sahaja | Peraturan 33(2): Denda maks RM10,000 atau penjara 2 tahun",
                "boleh_kompaun": "Boleh kompaun melalui Notis Seksyen 32B Akta Makanan 1983.",
            },
        ],
        "sop_lapangan": [
            "Ambil gambar menunjukkan pekerja sedang aktif mengendalikan makanan (memasak/membungkus/menghidang) — membuktikan status 'pengendali makanan'.",
            "Semak Kad Pengenalan / Pasport pekerja, Kad Suntikan Anti-Tifoid, dan Sijil LPM.",
            "Keluarkan Notis Seksyen 32B secara berasingan bagi setiap peraturan yang dilanggar.",
        ],
        "eksibit_wajib": [
            "Gambar pekerja sedang aktif mengendalikan makanan + Sijil Seksyen 90A(2)",
            "Salinan Notis Seksyen 32B bertandatangan terima / saksi enggan tandatangan",
            "Salinan MyKad / Pasport pekerja & rekod semakan sijil LPM/Tifoid",
        ],
        "perangkap_kesilapan": [
            "PERANGKAP NOMBOR PERATURAN: Peraturan 30 = Latihan LPM | Peraturan 31 = Suntikan Anti-Tifoid | Peraturan 32 = Pakaian | Peraturan 33 = Kuku/Cincin!",
            "Pastikan gambar menunjukkan pekerja menyentuh atau mengendalikan makanan (bukan sekadar duduk berehat atau mencuci kereta).",
        ],
        "templat_ringkas": (
            "Kesalahan: Bekerja sebagai pengendali makanan di premis makanan tanpa mendapatkan suntikan vaksin anti-tifoid yang sah di bawah Peraturan 31(1) "
            "yang boleh dihukum di bawah Peraturan 31(3) PPKM 2009 [serta tanpa Sijil Latihan Pengendali Makanan di bawah Peraturan 30(1)]. "
            "Notis Seksyen 32B Akta Makanan 1983 telah diserahkan."
        ),
    },
    {
        "id": "ak281_makanan_tercemar",
        "akta_utama": "Akta 281",
        "tajuk": "Makanan Tercemar Benda Asing (Lipas/Paku/Logam), Bahan Beracun atau Punca Keracunan Makanan",
        "keywords": [
            "keracunan makanan", "keracunan", "benda asing", "paku dalam makanan", "serpihan kaca", "bangkai",
            "bahan beracun", "bahan kimia", "persampelan makanan", "sampel makanan", "juruanalisis",
            "mkak", "seksyen 13 akta 281", "seksyen 13a", "seksyen 13b", "seksyen 19", "seksyen 20",
        ],
        "negative_keywords": ["jual rokok", "obd", "tamat tempoh", "expired"],
        "keputusan_tindakan": "WAJIB BUKA IP TERUS TANPA KOMPAUN (Kes Tidak Boleh Dikompaun — Izin Dakwa TPR S.32A)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Kesalahan melibatkan makanan beracun/berbahaya (Seksyen 13(1)), makanan kotor/busuk/mengandungi jirim atau benda asing (Seksyen 13A(1)/(2)), "
            "atau makanan diaduk/bahan tambah terlarang (Seksyen 13B(1)) di bawah Akta Makanan 1983 adalah KES SERIUS YANG TIDAK BOLEH DIKOMPAUN. "
            "Wajib buka IP serta-merta, jalankan persampelan rasmi ke Juruanalisis Makanan, patuhi had masa 90/150 hari (Seksyen 19(1A) & 19(2)) "
            "serta serahan Perakuan Juruanalisis >= 10 hari genap sebelum bicara (Seksyen 20(ii)), dan dapatkan Izin Mendakwa TPR (Seksyen 32A Akta 281)."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Menyediakan atau menjual makanan mengandungi jirim/benda asing (bangkai lipas/paku/kaca) [S.13A(2)] atau bahan kotor/busuk/reput [S.13A(1)]",
                "seksyen_kesalahan": "Seksyen 13A(2) [Benda Asing] atau Seksyen 13A(1) [Kotor/Busuk/Reput] Akta Makanan 1983 (baca bersama S.33A jika syarikat)",
                "seksyen_hukuman": "Seksyen 13A(2) [maks RM30,000 / 5 tahun] atau Seksyen 13A(1) [maks RM50,000 / 8 tahun] Akta Makanan 1983",
                "hukuman_maksimum": "S.13A(2): Denda maks RM30,000 atau penjara 5 tahun atau kedua-duanya | S.13A(1): Denda maks RM50,000 atau penjara 8 tahun atau kedua-duanya",
                "boleh_kompaun": "TIDAK BOLEH DIKOMPAUN — Wajib Buka IP Terus (Izin Mendakwa TPR Seksyen 32A).",
            },
            {
                "perihal": "Menyediakan atau menjual makanan mengandungi bahan beracun / memudaratkan kesihatan [atau makanan diaduk S.13B(1)]",
                "seksyen_kesalahan": "Seksyen 13(1) Akta Makanan 1983 [Bahan Beracun/Memudaratkan] atau Seksyen 13B(1) [Makanan Diaduk/Piawaian]",
                "seksyen_hukuman": "Seksyen 13(1) [RM100,000 / 10 tahun] atau Seksyen 13B(4) [RM20,000 / 5 tahun] Akta Makanan 1983",
                "hukuman_maksimum": "S.13(1): Denda maks RM100,000 atau penjara 10 tahun | S.13B(4): Denda maks RM20,000 atau penjara 5 tahun",
                "boleh_kompaun": "TIDAK BOLEH DIKOMPAUN — Pendakwaan di Mahkamah Sesyen (S.63/64 Akta 92; Akta 281 tiada klausa kuasa hukuman penuh melebihi had Majistret) dengan Izin Mendakwa TPR Seksyen 32A.",
            },
        ],
        "sop_lapangan": [
            "Terima laporan pengadu (FIR), rakam percakapan Seksyen 112 pengadu/mangsa & resit pembelian.",
            "Jalankan persampelan rasmi mengikut Seksyen 4, 5 & 6 Akta Makanan 1983 dan lak sampel dengan meterai rasmi KKM.",
            "Hantar sampel kepada Juruanalisis Makanan yang diwartakan (Jabatan Kimia / MKAK) berserta Borang Permintaan Analisis (pastikan Perakuan S.19 dikeluarkan dalam 90 hari mengikut Seksyen 19(1A)).",
            "PENTING (HAD MASA AKTA 281): Mulakan pendakwaan dalam tempoh 150 hari dari tarikh sampel diambil [Seksyen 19(2)] DAN serahkan satu salinan Perakuan Juruanalisis kepada OKS SEKURANG-KURANGNYA 10 HARI GENAP sebelum tarikh perbicaraan [Seksyen 20(ii) Akta 281].",
        ],
        "eksibit_wajib": [
            "Sampel makanan / bahan bukti fizikal yang dilak KKM + rekod rantaian stor",
            "Perakuan Juruanalisis Makanan di bawah Seksyen 19 Akta Makanan 1983 + bukti serahan >= 10 hari genap S.20(ii) kepada OKS",
            "Resit pembelian, Laporan Pengadu (FIR), Rekod perubatan mangsa (jika keracunan)",
            "Rakaman S.112 Pengadu, Pegawai Perubatan, PPKP & OKS + Izin Mendakwa TPR S.32A",
        ],
        "perangkap_kesilapan": [
            "KESALAHAN PROSEDUR S.20(ii) & S.19(2): Gagal memulakan pendakwaan dalam 150 hari [S.19(2)] atau gagal menyerahkan salinan Perakuan Juruanalisis kepada OKS >= 10 hari genap sebelum bicara [S.20(ii)] menyebabkan kes/laporan makmal ditolak mahkamah!",
            "BEZAKAN S.13A vs S.13B: Benda asing (lipas/paku/kaca) ialah S.13A(2), makanan busuk/kotor ialah S.13A(1), manakala makanan diaduk/bahan tambah terlarang ialah S.13B(1).",
            "Membenarkan kes Seksyen 13 / 13A / 13B ditawarkan kompaun (semua kesalahan ini tidak boleh dikompaun).",
        ],
        "templat_ringkas": (
            "Kesalahan: Menjual atau menyediakan makanan yang mengandungi jirim/benda asing dan tidak layak dimakan oleh manusia "
            "di bawah Seksyen 13A(2) Akta Makanan 1983 [atau Seksyen 13(1) bagi bahan memudaratkan kesihatan / Seksyen 13B(1) bagi makanan diaduk]. "
            "Sampel telah dihantar ke MKAK/Jabatan Kimia bagi Perakuan Juruanalisis Seksyen 19 (patuhi S.19(1A) 90 hari, S.19(2) 150 hari & S.20(ii) serahan 10 hari genap)."
        ),
    },
    {
        "id": "ak154_aedes_premis",
        "akta_utama": "Akta 154",
        "tajuk": "Pembiakan Larva Nyamuk Aedes di Rumah Kediaman / Premis Perniagaan",
        "keywords": [
            "aedes", "larva", "jentik-jentik", "jentik", "denggi", "takungan air", "takungan",
            "nyamuk", "entomologi", "seksyen 13 akta 154", "ak 154", "pembiakan nyamuk",
        ],
        "negative_keywords": [
            "tapak bina", "tapak pembinaan", "kontraktor", "cidb", "fogging", "halang semburan",
            "e-notifikasi", "klinik swasta",
            "berapa ekor", "minimum larva", "sampul kecil", "pecah masuk", "seksyen 5(5)",
            "s.5(5)", "seksyen 5(4)", "s.5(4)", "perintah seksyen 8", "notis seksyen 8",
            "seksyen 8(1)", "seksyen 8(8)", "s.8(1)", "s.8(8)", "ingkar perintah",
            "perintah tutup", "tutup premis", "waran geledah",
        ],
        "keputusan_tindakan": "KOMPAUN S.25 DAHULU (Maksimum RM500 — 14 Hari); BUKA IP JIKA GAGAL BAYAR",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Bagi rumah kediaman atau premis perniagaan biasa (bukan tapak pembinaan), Seksyen 25 Akta 154 membenarkan tawaran kompaun "
            "maksimum RM500 dengan tempoh bayaran 14 hari. Jika gagal bayar selepas tamat tempoh (dan laporan entomologi positif Aedes), buka IP."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Membiak / membenarkan pembiakan serangga pembawa penyakit (larva nyamuk Aedes)",
                "seksyen_kesalahan": "Seksyen 13(1) dibaca bersama Seksyen 13(2) Akta 154",
                "seksyen_hukuman": "Seksyen 23(a) [Kesalahan Pertama] / Seksyen 23(b) [Ulangan] Akta 154",
                "hukuman_maksimum": "Pertama: Denda maks RM10,000 / penjara maks 2 tahun | Kedua: Denda maks RM50,000 / penjara 5 tahun",
                "boleh_kompaun": "Boleh kompaun RM500.00 (had statutori mutlak S.25 Akta 154 — tempoh 14 hari) untuk kes premis biasa.",
            }
        ],
        "sop_lapangan": [
            "Tunjukkan Kad Kuasa (S.3/S.5 Akta 154) dan periksa bersama pemunya/penghuni premis.",
            "Apabila menemui takungan berjentik-jentik, tunjukkan larva hidup kepada penghuni sebelum memungut sampel.",
            "Ambil gambar bekas (sudut jauh + dekat), pungut larva guna pipet ke dalam botol spesimen, dan terus pasang lak KKM bernombor siri.",
            "Lengkapkan Borang Mengambil Larva + Pelan Lakar premis dan minta tandatangan penghuni.",
            "Hantar botol ke Makmal Entomologi dan dapatkan Sijil Perakuan Pengecaman Spesies (Aedes aegypti / albopictus) sebelum mengkompaun/mendakwa.",
        ],
        "eksibit_wajib": [
            "Botol spesimen larva berlak KKM + Borang Kutipan Larva bertandatangan penghuni",
            "Sijil Perakuan Entomologi yang mengesahkan spesies Aedes aegypti / albopictus",
            "Gambar foto bukti bekas pembiakan & lokasi + Sijil Seksyen 90A(2)",
            "Pelan Lakar kedudukan bekas bertandatangan IO & bukti hakmilik/penghuni (bil air/api/SSM)",
        ],
        "perangkap_kesilapan": [
            "AMARAN HAD KOMPAUN S.25: Kompaun Akta 154 TIDAK BOLEH melebihi RM500.00!",
            "Nombor siri lak pada botol mesti SAMA 100% dengan nombor pada Borang Kutipan Larva dan Laporan Entomologi (jika berbeza, rantaian eksibit gagal).",
        ],
        "templat_ringkas": (
            "Kesalahan: Membiarkan air jernih bertakung dalam bekas di premis yang membiak larva nyamuk Aedes aegypti "
            "yang melanggar Seksyen 13(1) dibaca bersama Seksyen 13(2) dan boleh dihukum di bawah Seksyen 23(a) Akta 154. "
            "Spesimen larva dikutip, dilak rasmi dan disahkan oleh Makmal Entomologi."
        ),
    },
    {
        "id": "ak154_aedes_tapak_bina",
        "akta_utama": "Akta 154",
        "tajuk": "Pembiakan Larva Aedes di Tapak Pembinaan & Perintah Penutupan Tapak Binaan",
        "keywords": [
            "tapak bina", "tapak binaan", "tapak pembinaan", "construction site", "kontraktor utama", "kontraktor",
            "cidb", "perintah tutup tapak", "pemaju", "surat setuju terima", "seksyen 8 akta 154",
        ],
        "keputusan_tindakan": "WAJIB BUKA IP TERUS TANPA KOMPAUN + KELUARKAN PERINTAH SEKSYEN 8(1) & 8(3)(aa) AKTA 154",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Mengikut dasar penguatkuasaan KKM bagi tapak pembinaan yang berisiko tinggi mencetuskan wabak denggi maut, "
            "kes pembiakan Aedes di tapak pembinaan TIDAK ditawarkan kompaun RM500, sebaliknya mesti dikeluarkan "
            "Perintah Pemusnahan/Penutupan Tapak Binaan di bawah Seksyen 8(1) & Seksyen 8(3)(aa) Akta 154 dan terus dibuka IP terhadap syarikat kontraktor utama "
            "(dibaca bersama Seksyen 22(2) bagi liabiliti syarikat/pengarah dan Izin Mendakwa TPR di bawah Seksyen 22A Akta 154)."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Pembiakan larva nyamuk Aedes di kawasan tapak pembinaan",
                "seksyen_kesalahan": "Seksyen 13(1) dibaca bersama Seksyen 13(2) & Seksyen 22(2) Akta 154",
                "seksyen_hukuman": "Seksyen 23(a)/(b) Akta 154 (dengan Izin Mendakwa TPR Seksyen 22A)",
                "hukuman_maksimum": "Pertama: Denda maks RM10,000 / penjara 2 tahun | Ulangan: Denda maks RM50,000 / penjara 5 tahun",
                "boleh_kompaun": "TIADA KOMPAUN bagi tapak pembinaan mengikut dasar semasa KKM — Terus Buka IP untuk mahkamah.",
            },
            {
                "perihal": "Jika kontraktor ingkar Perintah Penutupan / Pemusnahan Seksyen 8(1) & Seksyen 8(3)(aa)",
                "seksyen_kesalahan": "Seksyen 8(8) Akta 154",
                "seksyen_hukuman": "Seksyen 23 Akta 154",
                "hukuman_maksimum": "Denda sehingga RM10,000 / RM50,000 atau penjara",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Buka IP Terus (Asingkan Borang 114 daripada pertuduhan Seksyen 13(1)!).",
            },
        ],
        "sop_lapangan": [
            "Jalankan pemeriksaan bersama Pengurus Projek / Safety Health Officer (SHO) kontraktor utama.",
            "Setiap bekas positif dikutip dalam botol spesimen berasingan dengan nombor siri lak KKM tersendiri dan gambar bertarikh.",
            "Serahkan Perintah Bertulis Seksyen 8(1) & Seksyen 8(3)(aa) Akta 154 (penghentian kerja / penutupan tapak & pembersihan wajib).",
            "Dapatkan carian rasmi SSM syarikat kontraktor utama (Seksyen 22(2)) berserta salinan Pendaftaran CIDB / Surat Setuju Terima (SST) / Papan Tanda Projek untuk membuktikan entiti pengawal tapak, dan pohon Izin Mendakwa TPR di bawah Seksyen 22A Akta 154.",
        ],
        "eksibit_wajib": [
            "Botol spesimen larva berlak KKM + Laporan Entomologi bagi setiap bekas positif",
            "Salinan Perintah Seksyen 8(1) & 8(3)(aa) bertandatangan terima SHO/Pengurus Tapak",
            "Cetakan SSM Syarikat Kontraktor Utama + Sijil S.90A, salinan CIDB/SST, lesen PBT & Izin Mendakwa TPR S.22A",
            "Pelan Lakar tapak pembinaan menunjukkan zon/aras pembiakan bertandatangan IO",
        ],
        "perangkap_kesilapan": [
            "JANGAN campurkan pertuduhan Seksyen 8(8) [Ingkar Perintah] dan Seksyen 13(1) [Pembiakan] dalam satu Borang 114 (Pertindihan Pertuduhan S.163 KTJ).",
            "Pastikan tarikh pada Laporan Entomologi, Borang Kutipan Larva dan Pelan Lakar 100% selari.",
        ],
        "templat_ringkas": (
            "Kesalahan: Membiarkan air bertakung dalam beberapa bekas/zon di tapak pembinaan yang membiak larva nyamuk Aedes aegypti "
            "yang melanggar Seksyen 13(1) dibaca bersama Seksyen 13(2) & Seksyen 22(2) dan boleh dihukum di bawah Seksyen 23(a) Akta 154. "
            "Perintah Penutupan Seksyen 8(1) & 8(3)(aa) telah diserahkan dan IP dibuka terus terhadap kontraktor utama (Izin TPR S.22A)."
        ),
    },
    {
        "id": "ak342_tibi_ingkar",
        "akta_utama": "Akta 342",
        "tajuk": "Pesakit Tibi (PTB Smear Positif) Cicir Rawatan / Ingkar Perintah Rawatan atau Halang Pegawai",
        "keywords": [
            "smear positif", "afb positif", "cicir rawatan", "cicir ubat", "mangkir rawatan",
            "defaulter", "tbis 10d", "mdr-tb", "tbis 10a-1", "sambung rawatan",
            "ingkar perintah rawatan", "seksyen 22(b)", "seksyen 22 akta 342", "arahan rawatan",
            "tibi", "tuberkulosis",
        ],
        "negative_keywords": [
            "smear negatif", "afb negatif", "ptb smear negatif", "disaring tibi", "saringan tibi",
            "belum mula rawatan", "taknak mulakan", "taknak mula", "enggan mulakan", "enggan mula",
            "mula rawatan", "mulakan rawatan", "presumptive",
        ],
        "incompatible_with": ["ak342_tibi_smear_negatif_enggan_mula", "ak342_tibi_kontak_ingkar_s15", "ak342_tibi_halang_enggan_maklumat_s22"],
        "keputusan_tindakan": "BUKA IP TERUS TANPA KOMPAUN (Seksyen 22(b) & Seksyen 24(a) Akta 342 Pindaan Akta A1742)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Pesakit Tibi PTB Smear Positif yang enggan menyambung rawatan berisiko menularkan penyakit maut serta mencipta kuman kebal ubat (MDR-TB). "
            "Kes di bawah Seksyen 22(b) Akta 342 perlu dibuka IP untuk mendapatkan Saman & Izin Mendakwa TPR bagi pendakwaan di Mahkamah Majistret."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Enggan mematuhi perintah sah Pegawai Diberi Kuasa untuk menjalani / menyambung rawatan penyakit berjangkit (Tibi)",
                "seksyen_kesalahan": "Seksyen 22(b) Akta 342 (APPPB 1988) [atau dibaca bersama S.15(1) bagi kontak enggan pemerhatian]",
                "seksyen_hukuman": "Seksyen 24(a) [Individu] / Seksyen 24(b) [Pertubuhan Perbadanan] Akta 342 (Pindaan Akta A1742)",
                "hukuman_maksimum": "Individu: Denda tidak melebihi RM10,000 atau penjara tidak melebihi dua (2) tahun atau kedua-duanya | Syarikat: Denda maks RM100,000",
                "boleh_kompaun": "TIDAK DISYORKAN KOMPAUN — Pendakwaan Terus di Mahkamah Majistret + Hujahan Pemberatan Hukuman.",
            }
        ],
        "sop_lapangan": [
            "Takrif cicir rawatan (GP Tibi 2026): gagal mengambil walaupun SATU DOS ubat anti-Tibi yang dijadualkan (DOT/VOT).",
            "Hari 1: PR telefon pesakit & rekod Buku Aduan Cicir. Hari 2: PR lawatan rumah. Hari 3: Lawatan ulangan & hantar TBIS 10D Pertama ke PKD.",
            "Hari 4–7: PPKP Unit Tibi kesan di rumah/tempat kerja, beri kaunseling (Lampiran 15) & serah Notis Peringatan Hadir Ke Pusat Rawatan; pulangkan keratan maklum balas TBIS 10D ke PR.",
            "Hari 7: Jika masih tidak hadir, PR hantar TBIS 10D Kedua ke PKD. Hari 7–10: PPKP kesan kali ke-2 & serah Perintah Hadir Ke Stesen Kuarantin Seksyen 14 Akta 342 (tempoh hadir 3 hari; bantuan polis Seksyen 5 jika enggan terima).",
            "Jika masih ingkar hadir dalam 3 hari: Stesen Kuarantin maklum PPKP Unit Tibi → PPKP serah Diari Siasatan & dokumen TBIS ke UIPD sebagai aduan Seksyen 22(b) Akta 342. Ulang pengesanan mingguan sehingga 8 minggu (TBIS 10D ke-3..8); jika PATI, maklum Imigresen (Akta 155).",
        ],
        "eksibit_wajib": [
            "Borang Notifikasi (e-Notifikasi / Peraturan Borang Notis 2005) + Sijil S.90A",
            "Salinan Keputusan Makmal Tibi TBIS 20C (mengesahkan kahak PTB Smear Positif)",
            "Notis Arahan Menjalani Rawatan Penyakit Berjangkit bertandatangan terima pesakit & saksi",
            "Borang TBIS 10A-1, Kad Rawatan TBIS 10-I, TBIS 10A-3, TBIS 10D & TBIS 10Da, dan Surat AOR (jika ada)",
            "Jadual Kronologi Kes, Diari Siasatan lengkap, dan 6 Perkara Hujahan Pemberatan Hukuman (risiko penularan awam & MDR-TB)",
        ],
        "perangkap_kesilapan": [
            "KESALAHAN AKTA BIASA: JANGAN sekali-kali tulis 'Seksyen 22(b) Akta 514' (Akta 514 ialah OSHA 1994!). Akta Tibi ialah Akta 342 [APPPB 1988]!",
            "Pastikan bukti serahan tangan Notis Arahan Rawatan asal wujud supaya OKT tidak mendakwa tidak pernah diberi notis.",
        ],
        "templat_ringkas": (
            "Kesalahan: Tidak mematuhi perintah sah yang dikeluarkan oleh pegawai diberi kuasa iaitu enggan menjalani dan menyambung semula rawatan penyakit Tuberkulosis (PTB Smear Positif) "
            "sejenis penyakit berjangkit sebagaimana diarahkan di bawah Notis Arahan Menjalani Rawatan Penyakit Berjangkit. "
            "Perbuatan ini melanggar Seksyen 22(b) Akta Pencegahan dan Pengawalan Penyakit Berjangkit 1988 [Akta 342] dan boleh dihukum di bawah Seksyen 24(a) akta yang sama (Pindaan Akta A1742)."
        ),
    },
    {
        "id": "ak342_tibi_smear_negatif_enggan_mula",
        "akta_utama": "Akta 342",
        "tajuk": "Kes Disaring Tibi / PTB Smear Negatif (AFB Negatif) Enggan Memulakan Rawatan",
        "keywords": [
            "smear negatif", "afb negatif", "ptb smear negatif", "disaring tibi", "saringan tibi",
            "mula rawatan", "mulakan rawatan", "belum mula rawatan", "taknak mulakan", "taknak mula",
            "enggan mulakan", "enggan mula", "genexpert", "kultur tibi", "presumptive tb", "aor tibi",
            "seksyen 14 akta 342", "seksyen 15(1)", "tibi", "ptb",
        ],
        "negative_keywords": ["smear positif", "afb positif", "cicir rawatan", "cicir ubat", "tbis 10d", "defaulter"],
        "incompatible_with": ["ak342_tibi_ingkar"],
        "keputusan_tindakan": "SAHKAN DIAGNOSIS KLINIKAL DAHULU (MO/FMS — X-Ray Dada/GeneXpert/Kultur TBIS 20C) & SERAH NOTIS ARAHAN SAH — JANGAN TERUS BUKA IP S.22(b)",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Kes disaring Tibi atau PTB Smear Negatif (AFB Negatif) yang enggan memulakan rawatan TIDAK sama dengan kes PTB Smear Positif cicir rawatan (TBIS 10D). "
            "Jika kes masih peringkat saringan atau keputusan kahak AFB negatif tanpa pengesahan klinikal MO/FMS (X-Ray Dada/GeneXpert MTB/kultur TBIS 20C) serta tanpa Notis Arahan bertulis yang diserahkan secara tangan, "
            "pembukaan IP Seksyen 22(b) berisiko tinggi ditolak TPR/Mahkamah kerana gagal membuktikan pesakit disahkan menghidap penyakit berjangkit aktif dan tiada perintah bertulis sah yang diingkari. "
            "Sahkan diagnosis klinikal & e-Notifikasi S.10 dahulu; guna Seksyen 14A(1) (Pindaan Akta A1742 bagi orang yang dijangkiti/disyaki dijangkiti) atau Seksyen 15(1) (bagi kontak) / S.18(1)(a) untuk ujian lanjut, atau S.14/Notis Arahan Rawatan bertulis — hanya buka IP S.22(b) & S.24 jika pesakit masih ingkar selepas serahan tangan notis sah."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Fasa 1 (Saringan / Belum Disahkan Aktif): Perintah Pemerhatian, Pengawasan & Ujian Lanjutan",
                "seksyen_kesalahan": "Seksyen 14A(1) [Orang disyaki/dijangkiti — Akta A1742] / Seksyen 15(1) [Kontak] & Seksyen 18(1)(a) Akta 342 + kaunseling & Borang Enggan Rawatan (AOR)",
                "seksyen_hukuman": "Seksyen 22(b) dibaca bersama Seksyen 24(a) Akta 342 (hanya jika ingkar Perintah bertulis S.14A(1)/S.15(1) yang diserahkan)",
                "hukuman_maksimum": "Pindaan Akta A1742 (kuat kuasa 1 Mei 2025): Individu denda maks RM10,000 atau penjara maks 2 tahun atau kedua-duanya.",
                "boleh_kompaun": "JANGAN buka IP S.22(b) atau tuduh MDR-TB selagi ujian pengesahan (GeneXpert/Kultur/MO) & notis bertulis belum lengkap.",
            },
            {
                "perihal": "Fasa 2 (Selepas Disahkan PTB Aktif oleh MO/FMS & Dinotifikasi S.10): Ingkar Notis Arahan Rawatan / Pengasingan S.14",
                "seksyen_kesalahan": "Seksyen 22(b) Akta 342 [ingkar Notis Arahan Menjalani Rawatan / Perintah Pengasingan Seksyen 14 bertulis]",
                "seksyen_hukuman": "Seksyen 24(a) Akta 342 [APPPB 1988] (Pindaan Akta A1742)",
                "hukuman_maksimum": "Denda maks RM10,000 atau penjara tidak melebihi 2 tahun atau kedua-duanya.",
                "boleh_kompaun": "Buka IP terus HANYA selepas bukti diagnosis aktif MO/FMS & bukti serahan tangan Notis Arahan bertulis lengkap.",
            },
        ],
        "sop_lapangan": [
            "Semak status klinikal dengan Pegawai Perubatan (MO) / FMS / Pakar Klinik Tibi: adakah kes masih disyaki Tibi (saringan awal) atau telah disahkan PTB Smear Negatif aktif berdasarkan X-Ray Dada (CXR), GeneXpert MTB/RIF atau ujian Kultur pada Borang Makmal TBIS 20C.",
            "Pastikan kes telah didaftarkan dalam e-Notifikasi (Seksyen 10 Akta 342 / Peraturan Borang Notis 2005) sekiranya disahkan menghidap Tibi aktif.",
            "Jika keputusan pengesahan masih belum muktamad (tunggu GeneXpert/kultur): jalankan kaunseling bersemuka (MO + PPKP), rekod Borang Enggan Rawatan / AOR bertandatangan pesakit & saksi, dan pertimbangkan Perintah Pemerhatian/Pengawasan bertulis di bawah Seksyen 14A(1) (Akta A1742 — orang disyaki dijangkiti) / Seksyen 15(1) (kontak) Akta 342 untuk hadir ujian pengesahan.",
            "Hanya apabila MO/FMS mengesahkan PTB aktif dan rawatan wajib dimulakan: keluarkan Notis Arahan Menjalani Rawatan Penyakit Berjangkit / Perintah Seksyen 14 secara bertulis dan buat SERAHAN TANGAN RASMI (tandatangan terima pesakit + saksi PPKP, atau catatan 'Enggan Tandatangan' + saksi + Pos Berdaftar AR).",
            "Sekiranya pesakit masih ingkar tarikh dalam notis bertulis tersebut, barulah buka Fail IP Seksyen 22(b) dengan melampirkan Laporan Pengesahan MO/FMS (wajib sebagai saksi mahkamah), keputusan GeneXpert/Kultur/X-Ray, notis asal, S.112 KTJ dan Diari Siasatan.",
        ],
        "eksibit_wajib": [
            "Laporan Pengesahan Klinikal Bertulis MO / FMS / Pakar Perubatan (mengesahkan PTB Smear Negatif aktif melalui X-Ray Dada / GeneXpert MTB / Kultur)",
            "Keputusan Makmal TBIS 20C (AFB Smear Negatif serta keputusan GeneXpert MTB/RIF atau Ujian Kultur)",
            "Cetakan e-Notifikasi Seksyen 10 Akta 342 + Sijil Seksyen 90A(2) Akta Keterangan 1950",
            "Borang Kaunseling & Borang Enggan Rawatan / Surat AOR (bagi fasa penolakan awal klinik)",
            "Notis Arahan Menjalani Rawatan / Perintah S.14 atau S.14A(1)/S.15(1) bertandatangan terima pesakit & saksi PPKP (WAJIB wujud sebelum IP S.22(b) dibuka)",
        ],
        "perangkap_kesilapan": [
            "JANGAN paksa pakai templat 'PTB Smear Positif Cicir Rawatan' atau nyatakan pesakit telah 'mula & cicir ubat / TBIS 10D' sedangkan rawatan belum pernah dimulakan dan AFB negatif — TPR akan menolak dakwaan kerana percanggahan fakta material (S.152–154 KTJ)!",
            "Arahan lisan doktor/jururawat di klinik BUKAN perintah bertulis di bawah Seksyen 22(b) — notis/perintah bertulis Akta 342 wajib diserahkan dahulu sebelum kesalahan ingkar terbentuk.",
            "Jangan tulis 'Akta 514' (OSHA 1994); semua tindakan kawalan Tibi ialah di bawah Akta 342 [APPPB 1988].",
        ],
        "templat_ringkas": (
            "Kesalahan / Siasatan: Pengendalian kes disaring Tibi / PTB Smear Negatif (AFB Negatif) yang enggan memulakan rawatan di klinik kesihatan. "
            "Tindakan undang-undang dijalankan mengikut Seksyen 14A(1) / Seksyen 14 Akta Pencegahan dan Pengawalan Penyakit Berjangkit 1988 [Akta 342] (Pindaan Akta A1742) selepas pengesahan diagnosis oleh Pegawai Perubatan melalui X-Ray/GeneXpert/Kultur TBIS 20C serta e-Notifikasi Seksyen 10, "
            "sebelum pertimbangan pendakwaan Seksyen 22(b) & Seksyen 24(a) Akta 342 sekiranya notis perintah bertulis serahan tangan diingkari."
        ),
    },
    {
        "id": "ak342_tibi_kontak_ingkar_s15",
        "akta_utama": "Akta 342",
        "tajuk": "Kontak Rapat Tibi Enggan Hadir Saringan Selepas TBIS 10C-1 & Perintah Pemerhatian Seksyen 15 (GP Tibi 2026)",
        "keywords": [
            "kontak tibi", "kontak rapat tibi", "tbis 10c-1", "tbis 10c", "perintah pemerhatian",
            "seksyen 15", "s.15", "saringan kontak", "gagal hadir saringan", "lampiran 14",
            "lampiran 17(i)", "flow paper", "kontak serumah", "pekeliling 28/2026", "gp tibi 2026",
            "seksyen 87", "mahkamah majistret kelas pertama",
        ],
        "negative_keywords": ["cicir rawatan", "cicir ubat", "stesen kuarantin", "seksyen 14", "smear negatif", "hfmd", "covid"],
        "incompatible_with": ["ak342_tibi_ingkar", "ak342_tibi_cicir_kuarantin_s14", "ak342_tibi_smear_negatif_enggan_mula"],
        "keputusan_tindakan": "BOLEH KOMPAUN (IZIN KOMPAUN TPR) — Seksyen 22(b) dibaca bersama Seksyen 15(1) Akta 342 [P.U.(A) 139/2025]; jika masih enggan saringan, keluar Perintah S.15 ke-2 → Izin Dakwa S.23",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Mengikut SP KPK Bil. 28/2026 & GP Tibi 2026 (Lampiran B / m.s. 129), kontak rapat Tibi (berkongsi ruang udara ≥8 jam/minggu kumulatif dalam 3 bulan) "
            "yang gagal hadir saringan selepas TBIS 10C-1, TBIS 10D pertama dan Perintah Pemerhatian Seksyen 15(1) Akta 342 (tempoh hadir 3 hari) melakukan kesalahan "
            "di bawah Seksyen 22(b) Akta 342. Unit Tibi PKD sedia & serah Flow Paper (Lampiran 17(i) — 7 item) ke UIPD dalam tempoh 3 hari; UIPD sedia IP Izin Kompaun dalam tempoh 7 hari "
            "(jumlah 21 hari kontak serumah / 27 hari lain-lain kontak). Jika kontak masih tidak menjalani saringan semasa bayaran kompaun, keluarkan Perintah S.15 kedua — ingkar kali ke-2 diteruskan dengan Izin Dakwa TPR (Seksyen 23). "
            "Peringatan Seksyen 87 Akta Mahkamah Rendah 1948: mahkamah tidak akan mengeluarkan perintah saringan kontak kepada kontak yang dibicarakan di mahkamah."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Kontak rapat Tibi gagal hadir pemeriksaan saringan selepas Perintah Pemerhatian S.15(1) Akta 342",
                "seksyen_kesalahan": "Seksyen 22(b) (dibaca bersama Seksyen 15(1)) Akta 342",
                "seksyen_hukuman": "Seksyen 24(a) [Individu] / Seksyen 24(b) [Syarikat] Akta 342 (Pindaan Akta A1742)",
                "hukuman_maksimum": "Individu: Denda maks RM10,000 atau penjara maks 2 tahun atau kedua-duanya | Syarikat: Denda maks RM100,000",
                "boleh_kompaun": "BOLEH KOMPAUN DENGAN IZIN BERTULIS TPR (S.25 / Jadual Pertama (d) P.U.(A) 139/2025, maks RM5,000 individu). Ingkar Perintah S.15 ke-2 → Izin Dakwa S.23.",
            }
        ],
        "sop_lapangan": [
            "Serah TBIS 10C-1 dalam 24 jam (kontak serumah — hadir PR dalam 3 hari) atau 5 hari (lain-lain kontak rapat — hadir PR dalam 5 hari).",
            "Jika gagal hadir, PR telefon hari pertama (3 cubaan berbeza) & hantar TBIS 10D pertama ke PKD dalam 24 jam.",
            "Dalam 2 hari, PPKP Unit Tibi kesan di lapangan, beri kaunseling (Lampiran 15) & serah Perintah Pemerhatian Seksyen 15(1) Akta 342 (Lampiran 14, tempoh hadir 3 hari). Jika agresif, mohon bantuan polis S.5 Akta 342.",
            "Jika masih ingkar selepas TBIS 10D kedua: Unit Tibi serah Flow Paper lengkap (Lampiran 17(i) — 7 item) ke UIPD dalam 3 hari; UIPD buka IP Izin Kompaun TPR dalam 7 hari.",
            "Jika kontak masih enggan saringan semasa bayar kompaun: keluar Perintah S.15 kedua; ingkar kedua → Izin Dakwa TPR (S.23) di Mahkamah Majistret Kelas Pertama (S.24A).",
        ],
        "eksibit_wajib": [
            "1. Borang Notifikasi Penyakit Berjangkit CDCIS (+ Sijil S.90A(2))",
            "2. Salinan Borang TBIS 10C-1 (Notis Menjalani Pengesahan Penyakit Tibi)",
            "3. Salinan TBIS 10D (Pertama & Kedua) serta Maklumbalas Pengesanan",
            "4. Salinan asal Perintah Pemerhatian S.15 Akta 342 (Lampiran 14) bertandatangan akuan terima",
            "5. Diari Siasatan lengkap & 6. Rekod Bantuan Lanjutan (+ Borang Kaunseling Lampiran 15)",
            "7. Laporan Polis (jika berkaitan / bantuan polis S.5)",
        ],
        "perangkap_kesilapan": [
            "JANGAN terus buka IP pendakwaan tanpa melalui TBIS 10C-1 → TBIS 10D → Perintah S.15 bertulis serahan tangan.",
            "Ingat S.87 Akta Mahkamah Rendah 1948: perbicaraan di Mahkamah Majistret Kelas Pertama (S.24A Akta 342) TIDAK membolehkan mahkamah mengeluarkan perintah saringan kontak.",
            "Jangan petik Akta 514 (OSHA 1994); tindakan kontak Tibi ialah di bawah Akta 342.",
        ],
        "templat_ringkas": (
            "Kesalahan: Kontak rapat penyakit Tuberkulosis di bawah Seksyen 2 Akta 342 gagal hadir menjalani saringan penyakit Tibi sebagaimana diarahkan di bawah "
            "Perintah Pemerhatian Seksyen 15(1) Akta 342 (Lampiran 14) — melanggar Seksyen 22(b) & boleh dihukum di bawah Seksyen 24(a) Akta 342 (Pindaan Akta A1742). "
            "Tindakan UIPD mengikut SP KPK Bil. 28/2026: Izin Kompaun TPR (7 hari) di bawah S.25 & P.U.(A) 139/2025."
        ),
    },
    {
        "id": "ak342_tibi_halang_enggan_maklumat_s22",
        "akta_utama": "Akta 342",
        "tajuk": "Enggan Beri Maklumat Kontak (S.21C & S.22(c)), Maklumat Palsu (S.22(d)) atau Halang PPKP Unit Tibi (S.22(a) / S.186 KK)",
        "keywords": [
            "seksyen 21c", "s.21c", "seksyen 22(c)", "22(c)", "seksyen 22(d)", "22(d)",
            "seksyen 22(a)", "22(a)", "enggan beri maklumat", "enggan memberi maklumat",
            "maklumat palsu", "tipu alamat", "halang ppkp", "menghalang tugas", "ugut ppkp",
            "lampiran 16", "lampiran 17(ii)", "sebut awal", "seksyen 186", "uip-umum-01-24",
            "majikan enggan", "senarai kontak pekerja",
        ],
        "negative_keywords": ["hfmd", "covid", "aedes", "restoran", "vape", "rokok"],
        "incompatible_with": ["ak342_tibi_ingkar", "ak342_tibi_kontak_ingkar_s15"],
        "keputusan_tindakan": "BEZAKAN 3 KESALAHAN: S.22(c) Enggan Maklumat → Izin Kompaun TPR | S.22(d) Maklumat Palsu → Syor IP Izin Dakwa (tersenarai P.U.(A) 139/2025) | S.22(a) Halang Tanpa Kekerasan → WAJIB Buka IP Izin Dakwa + Surat Sebut Awal (S.186 KK ke PDRM jika kasar/cedera)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Mengikut GP Tibi 2026 (Bahagian 5.2, 8.6, Rajah 11 m.s. 63–64 & Lampiran 16 UIP-UMUM-01-24), kuasa menghendaki maklumat di bawah Seksyen 21C Akta A1742 "
            "dan kuasa siasatan di bawah Seksyen 21B (mengikut KTJ Akta 593) melindungi PPKP Unit Tibi di lapangan. "
            "Tindakan berbeza mengikut perbuatan: (1) Enggan memberi maklumat kontak/identiti/alamat → Subseksyen 22(c) (Permohonan Izin Kompaun TPR, P.U.(A) 139/2025); "
            "(2) Memberi maklumat palsu → Subseksyen 22(d) (tersenarai item (f) P.U.(A) 139/2025, namun amalan UIP mengesyorkan Buka IP Izin Dakwa TPR bagi pemalsuan serius); "
            "(3) Menghalang tugas/enggan benarkan masuk tanpa kekerasan → Subseksyen 22(a) (TIDAK boleh kompaun, wajib Buka IP Izin Dakwa S.23 + Surat Permohonan Sebut Awal mahkamah); "
            "(4) Kekasaran fizikal atau kecederaan → serahkan kepada PDRM untuk Seksyen 186 Kanun Keseksaan [Akta 574] berserta laporan perubatan."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Enggan memberi maklumat yang dikehendaki PPKP (senarai kontak/alamat/identiti)",
                "seksyen_kesalahan": "Seksyen 22(c) (dibaca bersama Seksyen 21C) Akta 342",
                "seksyen_hukuman": "Seksyen 24(a)/(b) Akta 342 (Akta A1742)",
                "hukuman_maksimum": "Individu: RM10,000 / 2 tahun | Syarikat: RM100,000",
                "boleh_kompaun": "BOLEH KOMPAUN DENGAN IZIN BERTULIS TPR (Jadual Pertama (e) P.U.(A) 139/2025).",
            },
            {
                "perihal": "Memberi maklumat palsu semasa siasatan Tibi",
                "seksyen_kesalahan": "Seksyen 22(d) (dibaca bersama Seksyen 21C) Akta 342",
                "seksyen_hukuman": "Seksyen 24(a)/(b) Akta 342 (Akta A1742)",
                "hukuman_maksimum": "Individu: RM10,000 / 2 tahun | Syarikat: RM100,000",
                "boleh_kompaun": "Jadual Pertama (f) P.U.(A) 139/2025 (dengan izin bertulis TPR); amalan UIP syor Buka IP Izin Dakwa S.23.",
            },
            {
                "perihal": "Menghalang tugas tanpa kekerasan (enggan benarkan masuk / tidak bekerjasama)",
                "seksyen_kesalahan": "Seksyen 22(a) Akta 342 [atau S.186 KK oleh PDRM jika kasar/cedera]",
                "seksyen_hukuman": "Seksyen 24(a)/(b) Akta 342 (Akta A1742)",
                "hukuman_maksimum": "Individu: RM10,000 / 2 tahun | Syarikat: RM100,000",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Wajib Buka IP Izin Dakwa S.23 + Surat Permohonan Sebut Awal.",
            },
        ],
        "sop_lapangan": [
            "Tunjukkan Kad Kuasa KKM dan terangkan dengan jelas sifat serta akibat perundangan menghalang tugas / enggan memberi maklumat (S.22, S.24 & S.25 Akta 342).",
            "Jika masih enggan bekerjasama atau agresif, mohon bantuan polis di bawah Seksyen 5 Akta 342 dan buat laporan polis (dapatkan salinan laporan).",
            "Jika berlaku kekasaran fizikal atau kecederaan, dapatkan laporan perubatan & serahkan kes kepada PDRM untuk siasatan/pendakwaan Seksyen 186 Kanun Keseksaan.",
            "Sediakan laporan bertulis, Diari Siasatan dan Senarai Semak Lampiran 17(ii) (4 item) untuk semakan PKP/KPPKP/PPKPK sebelum dimajukan ke UIPD (UIP-UMUM-01-24).",
            "Bagi kes S.22(a) yang mendapat Izin Dakwa dan didaftarkan di mahkamah, UIPD boleh memohon tarikh sebutan awal melalui 'Surat Permohonan Sebut Awal'.",
        ],
        "eksibit_wajib": [
            "1. Borang Notifikasi Penyakit Berjangkit CDCIS (+ Sijil S.90A(2))",
            "2. Diari Siasatan lengkap merekodkan permintaan S.21C, amaran & perbuatan halangan",
            "3. Salinan Borang TBIS 10C-1 (Notis Menjalani Pengesahan Penyakit Tibi)",
            "4. Laporan Polis (+ laporan perubatan jika ada kekasaran/kecederaan)",
        ],
        "perangkap_kesilapan": [
            "JANGAN tawarkan kompaun bagi Seksyen 22(a) — tiada dalam Jadual Pertama P.U.(A) 139/2025!",
            "Jangan petik Seksyen 90 Akta Polis 1967 bagi halangan terhadap PPKP; S.90 hanya melindungi pegawai polis.",
        ],
        "templat_ringkas": (
            "Kesalahan: Individu/pemunya/majikan menghalang tugas PPKP Unit Tibi atau enggan/memalsukan maklumat kontak di bawah Seksyen 21C & Seksyen 22(a)/(c)/(d) "
            "Akta 342 (Pindaan Akta A1742) mengikut GP Tibi 2026 Rajah 11 & Prosedur UIP-UMUM-01-24 (Pindaan 2024)."
        ),
    },
    {
        "id": "ak342_tibi_cicir_kuarantin_s14",
        "akta_utama": "Akta 342",
        "tajuk": "Pesakit Tibi Cicir Rawatan (≥1 Dos) — Perintah Hadir Stesen Kuarantin Seksyen 14 & Pengesanan 8 Minggu (GP Tibi 2026)",
        "keywords": [
            "stesen kuarantin", "seksyen 14", "s.14", "1 dos", "satu dos", "tbis 10f",
            "notis peringatan hadir", "tbis 10d kedua", "8 minggu", "terhenti rawatan",
            "pati tibi", "imigresen", "akta 155", "lampiran 10",
        ],
        "negative_keywords": ["smear negatif", "belum mula rawatan", "hfmd", "covid", "kontak rapat"],
        "incompatible_with": ["ak342_tibi_kontak_ingkar_s15", "ak342_tibi_smear_negatif_enggan_mula"],
        "keputusan_tindakan": "ALIRAN 3-PERINGKAT S.14 → JIKA INGKAR BUKA IP S.22(b) TANPA KOMPAUN (GP Tibi 2026 Bahagian 7.7 & Lampiran 10)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Di bawah GP Tibi 2026 (Bahagian 7.7 & Lampiran 10), 'cicir rawatan' ialah gagal mengambil walaupun SATU DOS ubat anti-Tibi yang dijadualkan (DOT/VOT). "
            "PPKP Unit Tibi melaksanakan pengesanan selepas TBIS 10D pertama (Notis Peringatan Hadir), dan selepas TBIS 10D kedua (Hari ke-7) mengeluarkan Perintah Hadir Ke Stesen Kuarantin di bawah Seksyen 14 Akta 342 (tempoh hadir 3 hari; bantuan polis S.5 jika enggan terima). "
            "Jika pesakit masih tidak hadir dalam 3 hari, Stesen Kuarantin memaklumkan PPKP Unit Tibi untuk penyerahan Diari Siasatan & dokumen TBIS ke UIPD bagi tindakan Seksyen 22(b) Akta 342. "
            "Pengesanan diteruskan setiap minggu sehingga 8 minggu (TBIS 10D ke-3 hingga ke-8) sebelum dikategorikan 'terhenti rawatan'; bagi PATI, maklumkan Jabatan Imigresen Malaysia di bawah Akta 155."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Pesakit Tibi cicir rawatan ingkar Perintah Hadir Ke Stesen Kuarantin Seksyen 14 Akta 342",
                "seksyen_kesalahan": "Seksyen 22(b) (dibaca bersama Seksyen 14) Akta 342",
                "seksyen_hukuman": "Seksyen 24(a) Akta 342 (Pindaan Akta A1742)",
                "hukuman_maksimum": "Individu: Denda maks RM10,000 atau penjara maks 2 tahun atau kedua-duanya",
                "boleh_kompaun": "TIDAK DISYORKAN KOMPAUN — Buka IP Izin Dakwa TPR (risiko penularan & MDR-TB).",
            }
        ],
        "sop_lapangan": [
            "Hari 1: PR telefon pesakit (rekod Buku Aduan Cicir). Hari 2: PR lawatan rumah. Hari 3: Lawatan ulangan & hantar TBIS 10D pertama ke PKD.",
            "Hari 4–7: PPKP kesan pesakit, beri kaunseling (Lampiran 15) & serah Notis Peringatan Hadir Ke Pusat Rawatan; pulangkan keratan TBIS 10D ke PR.",
            "Hari 7–10: Selepas TBIS 10D kedua, PPKP kesan kali ke-2 & serah Perintah Hadir Ke Stesen Kuarantin S.14 Akta 342 (tempoh hadir 3 hari; bantuan polis S.5 jika enggan terima). Hantar salinan ke Stesen Kuarantin.",
            "Jika pesakit dimasukkan ke wad kuarantin: Pakar/MO wajib berbincang dengan PKD sebelum discaj & hantar TBIS 10F ke PR1/PR2 asal.",
            "Jika tidak hadir dalam 3 hari: Stesen Kuarantin maklum PPKP → PPKP serah Diari Siasatan & memo dokumen TBIS ke UIPD (S.22(b)). Teruskan carian mingguan 8 minggu (TBIS 10D ke-3..8) + LHDN/JPN/JPJ/Imigresen + laporan polis; PATI rujuk Imigresen (Akta 155).",
        ],
        "eksibit_wajib": [
            "Borang Notifikasi CDCIS (+ Sijil S.90A(2)) & Keputusan Makmal TBIS 20C",
            "TBIS 10I / 101D (rekod kehadiran DOT/VOT), TBIS 10D Pertama & Kedua",
            "Notis Peringatan Hadir & Perintah Hadir Ke Stesen Kuarantin S.14 Akta 342 bertandatangan terima",
            "Diari Siasatan lengkap, laporan polis (jika bantuan S.5) & maklum balas Stesen Kuarantin / TBIS 10F",
        ],
        "perangkap_kesilapan": [
            "Jangan terus buka IP tanpa membuktikan serahan Notis Peringatan & Perintah S.14 bertulis yang sah.",
            "Pastikan semakan LHDN/JPN/JPJ/Imigresen direkodkan sebelum menghentikan pengesanan selepas 2 bulan (8 minggu).",
        ],
        "templat_ringkas": (
            "Kesalahan: Pesakit Tibi cicir rawatan (gagal ≥1 dos ubat) enggan mematuhi Perintah Hadir Ke Stesen Kuarantin di bawah Seksyen 14 Akta 342 — "
            "melanggar Seksyen 22(b) & boleh dihukum di bawah Seksyen 24(a) Akta 342 (Pindaan Akta A1742), selaras GP Tibi 2026 Lampiran 10."
        ),
    },
    {
        "id": "ak342_wabak_tutup_premis_hfmd",
        "akta_utama": "Akta 342",
        "tajuk": "Wabak Penyakit Berjangkit di Taska / Tadika / Sekolah / Kolam Rekreasi (HFMD / Leptospirosis) & Saringan Kontak",
        "keywords": [
            "hfmd", "taska", "tadika", "wabak", "kolam renang", "leptospirosis", "kencing tikus",
            "measles", "campak", "difteria", "kolera", "kontak rapat", "tutup taska", "seksyen 18(1)(d)",
            "seksyen 18 akta 342", "enggan saringan", "e-notifikasi", "klinik swasta gagal notifikasi",
        ],
        "negative_keywords": ["dapur restoran", "lemak grease trap", "lilati", "covid", "covid-19", "hso", "influenza"],
        "keputusan_tindakan": "PERINTAH TUTUP & DISINFEKSI S.18(1)(d)&(c) AKTA 342 (atau S.15(1) Pengawasan Kontak; S.10(2) jika klinik gagal notifikasi)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Premis bukan makanan seperti taska, tadika, sekolah, pusat rekreasi atau kem yang menjadi kluster wabak HFMD, Leptospirosis atau Measles "
            "ditutup dan diarahkan kerja pembasmian kuman (disinfeksi) menggunakan Seksyen 18(1)(d) & Seksyen 18(1)(c) Akta 342 (BUKAN Seksyen 11 Akta 281 yang khusus untuk premis makanan!). "
            "Kontak rapat berisiko yang enggan menjalani pemeriksaan/pengawasan boleh diarahkan melalui Perintah Seksyen 15(1)."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Ingkar perintah penutupan premis wabak / halang kerja disinfeksi atau langkah kawalan wabak",
                "seksyen_kesalahan": "Seksyen 22(b) / Seksyen 22(a) Akta 342 (ingkar Perintah Seksyen 18(1)(d) & 18(1)(c) / halang pegawai)",
                "seksyen_hukuman": "Seksyen 24(a) [Individu] / Seksyen 24(b) [Syarikat] Akta 342 (Pindaan Akta A1742)",
                "hukuman_maksimum": "Individu: Denda maks RM10,000 / penjara maks 2 tahun | Syarikat: Denda maks RM100,000 (Akta A1742).",
                "boleh_kompaun": "Perintah Tutup S.18(1)(d) dikuatkuasa serta-merta; jika diingkari, terus buka IP S.22(b) tanpa kompromi keselamatan kanak-kanak/awam.",
            }
        ],
        "sop_lapangan": [
            "Sahkan kes kluster wabak melalui semakan e-Notifikasi (Seksyen 10 Akta 342) dan siasatan epidemiologi lapangan.",
            "Serahkan Notis Perintah Penutupan Premis Sementara di bawah Seksyen 18(1)(d) Akta 342 kepada pengusaha taska/sekolah/pusat rekreasi berserta arahan pembersihan & disinfeksi di bawah Seksyen 18(1)(c).",
            "Jika terdapat kontak rapat yang enggan disaring atau diasingkan sementara, keluarkan Perintah Pemerhatian/Pengawasan bertulis di bawah Seksyen 15(1) Akta 342.",
            "Bagi pengamal perubatan/klinik swasta yang gagal membuat notifikasi penyakit berjangkit, dokumentasikan bukti rekod pesakit dan buka kertas siasatan Seksyen 10(2) Akta 342.",
        ],
        "eksibit_wajib": [
            "Notis Perintah Penutupan Premis Seksyen 18(1)(d) & Disinfeksi S.18(1)(c) / Seksyen 15(1) Akta 342 bertandatangan terima",
            "Rekod e-Notifikasi kes indeks & laporan siasatan wabak epidemiologi PKD",
            "Gambar foto lokasi kluster/tampalan notis penutupan + Sijil S.90A(2)",
        ],
        "perangkap_kesilapan": [
            "JANGAN guna Seksyen 11 Akta Makanan 1983 untuk menutup taska/tadika/kolam renang — gunakan Seksyen 18(1)(d) & S.18(1)(c) Akta 342!",
            "Pastikan tarikh kuat kuasa & syarat pembukaan semula (pemeriksaan disinfeksi lulus) dinyatakan jelas dalam perintah penutupan.",
        ],
        "templat_ringkas": (
            "Kesalahan / Tindakan: Penutupan premis bukan makanan dan arahan pembasmian kuman (disinfeksi) bagi membendung penularan wabak penyakit berjangkit "
            "di bawah Seksyen 18(1)(d) & Seksyen 18(1)(c) Akta Pencegahan dan Pengawalan Penyakit Berjangkit 1988 [Akta 342]. "
            "Sebarang keingkaran terhadap perintah tersebut merupakan kesalahan di bawah Seksyen 22(b) dan boleh dihukum di bawah Seksyen 24 akta yang sama."
        ),
    },
    {
        "id": "ak281_makanan_luput_label",
        "akta_utama": "Akta 281",
        "tajuk": "Makanan Tamat Tempoh (Expired), Pelabelan Tiada Bahasa Melayu atau Mesin Jual Air / Premis Tak Berdaftar",
        "keywords": [
            "tamat tempoh", "luput tarikh", "tarikh luput", "expired", "peraturan 14(9)",
            "label bahasa melayu", "tiada label", "peraturan 10", "mesin jual air", "mja",
            "360c", "tidak berdaftar fosim", "fosim", "peraturan 3", "ppm 1985",
        ],
        "negative_keywords": ["benda asing", "keracunan", "paku"],
        "keputusan_tindakan": "SITA STOK / LAK MESIN (S.4(1)(f) AKTA 281) & NOTIS S.32B / BUKA IP (ikut jenis kesalahan & nilai kes)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Menjual makanan tamat tarikh luput (Peraturan 14(9)(b) PPM 1985), mengubah/memadam tarikh luput (Peraturan 14(9)(a) PPM 1985), pelabelan tidak mematuhi Peraturan 10/11 PPM 1985, "
            "mengendali Mesin Jual Air (MJA) tanpa lesen sah KKM (Peraturan 360C(4) PPM 1985), kebersihan/muncung MJA tidak bertutup (Peraturan 55(1)/(2) PPKM 2009), atau pemasangan/label pemilik MJA tidak mematuhi Peraturan 53(1)/(2) PPKM 2009, "
            "serta menjalankan premis makanan tanpa pendaftaran FoSIM (Peraturan 3(1) PPKM 2009) wajib didokumentasikan dengan sitaan produk/mesin dan tindakan Notis S.32B atau buka IP sekiranya berskala besar/berulang/ingkar."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Menjual / mempamer untuk jualan makanan yang telah tamat tarikh luput [atau mengubah tarikh luput]",
                "seksyen_kesalahan": "Peraturan 14(9)(b) Peraturan-Peraturan Makanan 1985 [Ubah/padam tarikh luput: P.14(9)(a); tiada tarikh: P.14(7)]",
                "seksyen_hukuman": "Peraturan 397(2) Peraturan-Peraturan Makanan 1985 dibaca bersama Akta Makanan 1983 [Akta 281]",
                "hukuman_maksimum": "Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun.",
                "boleh_kompaun": "Sita semua stok tamat tempoh di bawah S.4(1)(f) Akta 281; boleh tawar kompaun S.32B atau buka IP bagi kesalahan besar/ubah tarikh/berulang.",
            },
            {
                "perihal": "Mengendali Mesin Jual Air (MJA) tanpa lesen KKM / kebersihan & penutup muncung MJA (P.55/P.53 PPKM 2009) / Premis tak daftar FoSIM",
                "seksyen_kesalahan": "Peraturan 360C(4) PPM 1985 [Lesen MJA] / Peraturan 55(1) & Peraturan 53(1) PPKM 2009 [Kebersihan & Label MJA] / Peraturan 3(1) PPKM 2009",
                "seksyen_hukuman": "Peraturan 397(2) PPM 1985 / Peraturan 55(2) & Peraturan 53(2) PPKM 2009 / Peraturan 3(2) PPKM 2009",
                "hukuman_maksimum": "Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun.",
                "boleh_kompaun": "Lak/tahan operasi MJA tanpa lesen; premis tak daftar FoSIM lazimnya boleh dikompaun S.32B berserta arahan daftar.",
            },
        ],
        "sop_lapangan": [
            "Ambil gambar produk di rak jualan menunjukkan dengan jelas tarikh luput (EXP/Best Before) atau keadaan label sebelum dialihkan.",
            "Sita kesemua unit makanan tamat tempoh atau tanpa label sah di bawah Seksyen 4(1)(f) Akta Makanan 1983, senaraikan kuantiti/jenama dan dapatkan tandatangan terima pemilik.",
            "Bagi Mesin Jual Air (MJA) tanpa lesen P.360C atau lesen tamat tempoh 2 tahun, rekod nombor siri mesin, pemilik syarikat pada pelekat mesin & SSM sebelum tindakan pengelakan/kompaun.",
        ],
        "eksibit_wajib": [
            "Sampel/stok produk makanan tamat tempoh atau berlabel salah yang disita & dilak (P1..Pn)",
            "Borang Senarai Barang Disita & resit pembelian (jika ujian beli) / gambar tarikh luput + Sijil S.90A(2)",
            "Carian SSM syarikat pengendali/peruncit berserta Sijil S.90A",
        ],
        "perangkap_kesilapan": [
            "Jangan campurkan tarikh luput (P.14(9)(b) PPM 1985) dengan makanan mengandungi benda asing (S.13A(2) Akta 281) atau makanan diaduk (S.13B(1)) pada Borang 114.",
            "Bagi produk tamat tempoh, pastikan tarikh tamat pada bungkusan jelas terbaca dalam gambar bukti sebelum kes dipertikai pembelaan.",
        ],
        "templat_ringkas": (
            "Kesalahan: Menjual atau mendedahkan untuk jualan makanan yang telah tamat tempoh tarikh akhir penggunaan yang melanggar "
            "Peraturan 14(9)(b) Peraturan-Peraturan Makanan 1985 di bawah Akta Makanan 1983 [Akta 281] dan boleh dihukum di bawah Peraturan 397(2). "
            "Semua produk terlibat telah disita di bawah Seksyen 4(1)(f) Akta Makanan 1983 bagi tujuan pembuktian."
        ),
    },
    {
        "id": "ak154_halang_fogging_ingkar_s8",
        "akta_utama": "Akta 154",
        "tajuk": "Menghalang Pegawai Semburan Kabus (Fogging) atau Ingkar Perintah Pembersihan Seksyen 8(1) Akta 154",
        "keywords": [
            "halang fogging", "halang semburan", "fogging", "semburan kabus", "seksyen 21 akta 154",
            "ingkar perintah seksyen 8", "seksyen 8(8)", "lot semak", "tanah terbiar", "enggan bagi masuk",
        ],
        "negative_keywords": ["tapak pembinaan", "cidb", "kontraktor utama"],
        "keputusan_tindakan": "BUKA IP TERUS TANPA KOMPAUN (Seksyen 21 / Seksyen 8(8) Akta 154) & BANTUAN POLIS S.24 JIKA PERLU",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Menghalang, menggertak atau enggan memberi akses kepada pegawai KKM menjalankan semburan kabus (fogging) dan kawalan denggi "
            "ialah kesalahan jenayah serius di bawah Seksyen 21 Akta 154 (yang mempunyai peruntukan hukumannya sendiri — bukan S.23). Begitu juga kegagalan mematuhi Notis/Perintah Pembersihan Seksyen 8(1) selepas tamat tempoh notis ialah kesalahan Seksyen 8(8) Akta 154. "
            "Kedua-duanya wajib dibuka IP untuk pendakwaan (Izin TPR S.22A) dan boleh memohon bantuan PDRM di bawah Seksyen 24 Akta 154 jika dihalang keras."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Menghalang / mengganggu pegawai diberi kuasa menjalankan tugas pemeriksaan atau semburan kabus (fogging)",
                "seksyen_kesalahan": "Seksyen 21 Akta Pemusnahan Serangga Pembawa Penyakit 1975 [Akta 154]",
                "seksyen_hukuman": "Seksyen 21 Akta 154 (hukuman diperuntukkan dalam seksyen yang sama)",
                "hukuman_maksimum": "Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun atau kedua-duanya.",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — BUKA IP TERUS (Izin TPR S.22A); kesalahan menghalang pegawai tidak boleh dikompaun.",
            },
            {
                "perihal": "Ingkar Perintah Pembersihan / Pemusnahan Tempat Pembiakan Seksyen 8(1)",
                "seksyen_kesalahan": "Seksyen 8(8) Akta Pemusnahan Serangga Pembawa Penyakit 1975 [Akta 154]",
                "seksyen_hukuman": "Seksyen 23(a) Akta 154",
                "hukuman_maksimum": "Kesalahan pertama: Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun atau kedua-duanya.",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Buka IP Terus (boleh disusuli kerja pembersihan oleh pihak berkuasa & tuntutan kos di bawah S.8(6)-(7)).",
            },
        ],
        "sop_lapangan": [
            "Tunjukkan Kad Kuasa Rasmi KKM serta terangkan tujuan semburan kabus/pemeriksaan secara berhemah dan rekodkan butiran penolakan dalam Diari Siasatan serta rakaman S.112 saksi PPKP/pasukan kawalan vektor.",
            "Jika diugut atau dihalang keras di lokasi wabak denggi, buat laporan polis dan mohon bantuan polis di bawah Seksyen 24 Akta 154.",
            "Bagi kes S.8(8), pastikan Notis Perintah Seksyen 8(1) asal mempunyai bukti serahan rasmi (tangan/tampal + gambar tarikh serah & tarikh tamat notis sebelum pemeriksaan ulangan).",
        ],
        "eksibit_wajib": [
            "Laporan Polis (jika ancaman/halangan keras) & Diari Siasatan pasukan fogging / vektor",
            "Notis Perintah Seksyen 8(1) bertandatangan terima / bukti tampalan premis (bagi kes S.8(8))",
            "Gambar foto sebelum dan selepas tamat tempoh notis + Sijil S.90A(2)",
            "Percakapan S.112 KTJ PPKP & pembantu kesihatan awam (saksi kejadian) + Izin TPR S.22A",
        ],
        "perangkap_kesilapan": [
            "Jangan rujuk Seksyen 23 bagi kesalahan menghalang Seksyen 21 — Seksyen 21 Akta 154 memperuntukkan hukumannya sendiri!",
            "Jangan lupa buktikan serahan sah Notis Seksyen 8(1) terlebih dahulu sebelum menuduh di bawah Seksyen 8(8), dan asingkan pertuduhan S.21 serta S.13(1) dalam Borang 114 berasingan.",
        ],
        "templat_ringkas": (
            "Kesalahan: Menghalang pegawai diberi kuasa daripada menjalankan pemeriksaan / semburan kabus kawalan vektor Aedes "
            "yang melanggar Seksyen 21 Akta Pemusnahan Serangga Pembawa Penyakit 1975 [Akta 154] dan boleh dihukum di bawah seksyen yang sama."
        ),
    },
    {
        "id": "ak_silang_agensi_kacau_ganggu_racun",
        "akta_utama": "Rujukan Silang Agensi (Akta 171 / Akta 366 / Akta 586 / Akta 260)",
        "tajuk": "Kes Kacau Ganggu PBT (Akta 171), Vape Dadah/Racun (Akta 366), Klinik Swasta (Akta 586) & Pengasapan (Akta 260)",
        "keywords": [
            "kacau ganggu", "bau busuk", "najis lembu", "ternakan", "parit tersumbat", "akta 171",
            "racun berjadual", "magic mushroom", "vape dadah", "akta 366", "akta 368", "farmasi",
            "ckaps", "klinik tak berdaftar", "akta 586", "hidrogen sianida", "pengasapan", "fumigation", "akta 260",
            "pencemaran sungai", "jas", "akta 127",
        ],
        "keputusan_tindakan": "SIASAT AWAL & RUJUK SILANG AGENSI BERKUASA (PBT / Farmasi JKN / PDRM / CKAPS / JAS)",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Kes seperti bau busuk/kumbahan bukan makanan (Seksyen 80–82 Akta Kerajaan Tempatan 1976 [Akta 171]), cecair vape disyaki mengandungi dadah/racun berjadual (Akta Racun 1952 [Akta 366] / Akta Jualan Dadah [Akta 368]), "
            "klinik swasta tidak berdaftar (Akta 586 CKAPS) atau pencemaran industri (Akta 127 JAS) berada di bawah akta khusus atau tindakan bersepadu. "
            "Rujuk silang agensi berkenaan supaya tindakan tidak dibatalkan atas alasan melebihi bidang kuasa."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Kacau ganggu kesihatan awam (bau busuk ternakan, longkang, sisa domestik bukan makanan)",
                "seksyen_kesalahan": "Seksyen 80, 81 & 82 Akta Kerajaan Tempatan 1976 [Akta 171] (Bidang kuasa PBT)",
                "seksyen_hukuman": "Peruntukan Notis Kacau Ganggu PBT di bawah Akta 171",
                "hukuman_maksimum": "Perintah menghentikan kacau ganggu PBT / denda & kos kerja pembetulan oleh PBT.",
                "boleh_kompaun": "PPKP siasat punca vektor/air; rujuk kes kacau ganggu bukan pembiakan Aedes kepada PBT.",
            },
            {
                "perihal": "Cecair vape disyaki mengandungi dadah sintetik / racun berjadual (atau pengasapan gas beracun Akta 260)",
                "seksyen_kesalahan": "Akta Racun 1952 [Akta 366] / Akta Dadah Berbahaya 1952 / Akta 260 [Pengasapan Hidrogen Sianida]",
                "seksyen_hukuman": "Disiasat Penguatkuasaan Farmasi JKN / JSJN PDRM (atau Unit Kesihatan Pekerjaan KKM bagi Akta 260)",
                "hukuman_maksimum": "Tertakluk penalti jenayah berat di bawah Akta Racun / Dadah / Akta 260.",
                "boleh_kompaun": "Serah/operasi bersepadu bersama Cawangan Penguatkuasaan Farmasi JKN / PDRM & ujian makmal Jabatan Kimia.",
            },
        ],
        "sop_lapangan": [
            "Jalankan siasatan awal di lokasi untuk mengesahkan fakta (adakah terdapat pembiakan Aedes di bawah Akta 154 atau pencemaran air KMAM/BAKAS).",
            "Jika kes sahih melibatkan kacau ganggu PBT (Akta 171), tulis minit rujukan rasmi berserta gambar bertarikh kepada Jabatan Kesihatan/Penguatkuasaan PBT.",
            "Jika menemui perisa vape disyaki racun/dadah atau ubat tanpa nombor MAL/NOT, JANGAN sita bersendirian tanpa koordinasi — hubungi segera Penguatkuasaan Farmasi JKN / PDRM (atau CKAPS JKN bagi klinik swasta Akta 586).",
        ],
        "eksibit_wajib": [
            "Laporan Siasatan Awal PPKP berserta koordinat lokasi & gambar bertarikh (+ Sijil S.90A(2))",
            "Surat / Memo Rujukan Rasmi Antara Agensi (PBT / Farmasi JKN / CKAPS / JAS / PDRM)",
        ],
        "perangkap_kesilapan": [
            "JANGAN paksa guna Akta 154 atau Akta 281 untuk aduan bau tahi lembu atau longkang tersumbat tanpa penemuan larva Aedes atau pengendalian makanan — kes berisiko dibatalkan kerana di luar bidang kuasa akta.",
        ],
        "templat_ringkas": (
            "Laporan Rujukan Silang Agensi: Siasatan awal mendapati isu terletak di bawah bidang kuasa / penguatkuasaan bersepadu "
            "(Akta 171 PBT / Akta 366 Farmasi / Akta 586 CKAPS / Akta 260 / Akta 127 JAS). "
            "Dokumen dan gambar lapangan dilampirkan untuk tindakan susulan pihak berkuasa berkaitan."
        ),
    },
    {
        "id": "ak342_covid_positif_tempat_kerja",
        "akta_utama": "Akta 342",
        "tajuk": "Pekerja Positif COVID-19 / Jangkitan Respiratori Hadir Bekerja & Aduan Majikan kepada Unit CDC",
        "keywords": [
            "covid positif", "positif covid", "kes covid", "covid-19", "covid",
            "datang kerja", "datng kerja", "hadir bekerja", "masuk kerja",
            "pekerja positif", "majikan adukan", "aduan majikan", "unit cdc",
            "hso", "mysejahtera", "influenza", "kluster tempat kerja",
            "seksyen 12", "12(1)", "seksyen 25 akta 342",
        ],
        "negative_keywords": [
            "tibi", "tuberkulosis", "ptb", "smear positif", "smear negatif", "afb negatif", "tbis",
            "hfmd", "taska", "tadika", "leptospirosis", "kencing tikus", "kolam renang",
            "keracunan makanan", "aedes", "vape", "rokok",
            "kotor", "dapur kotor", "premis kotor", "najis tikus", "lipas", "lilati",
        ],
        "incompatible_with": [
            "ak342_tibi_ingkar",
            "ak342_tibi_smear_negatif_enggan_mula",
            "ak342_tibi_kontak_ingkar_s15",
            "ak342_tibi_cicir_kuarantin_s14",
            "ak342_tibi_halang_enggan_maklumat_s22",
            "ak342_wabak_tutup_premis_hfmd",
        ],
        "keputusan_tindakan": (
            "TIDAK BOLEH KOMPAUN SERTA-MERTA (Tiada HSO Mandatori sejak 15 Julai 2024) — "
            "SIASAT RISIKO KLUSTER UNIT CDC & NASIHAT PENCEGAHAN; KOMPAUN S.25 / IP S.22(b) HANYA JIKA INGKAR PERINTAH BERTULIS S.14A(1)/S.15(1)/S.14"
        ),
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Bermula 15 Julai 2024 (dasar KKM 'Hidup Bersama COVID-19'), Perintah Pengawasan dan Pemerhatian di Rumah (HSO) mandatori MySejahtera telah dimansuhkan "
            "dan COVID-19 diurus seperti jangkitan saluran pernafasan akut (ARI) biasa melalui penilaian klinikal doktor/cuti sakit serta pemakaian pelitup muka. "
            "Tanpa Perintah Pengawasan Seksyen 14A(1) (orang dijangkiti — Akta A1742), Seksyen 15(1) (kontak) atau Pengasingan Seksyen 14 Akta 342 yang dikeluarkan dan diserahkan secara bertulis, TIADA kesalahan Seksyen 22(b) untuk dikompaun. "
            "Selain itu, Seksyen 12(1) Akta 342 BUKAN kesalahan boleh kompaun di bawah Jadual Pertama P.U. (A) 139/2025 (berkuat kuasa 1 Mei 2025) serta amat sukar dibuktikan tanpa perintah bertulis. "
            "Urusan cuti sakit (Seksyen 60F Akta Kerja 1955), arahan pulang/bekerja dari rumah dan tatatertib pekerja ialah tanggungjawab majikan di bawah dasar sumber manusia & OSHA 1994 [Akta 514] (S.15 & S.24), manakala Unit CDC PKD menumpukan siasatan risiko kluster tempat kerja."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Kes COVID-19 Biasa Tanpa Perintah Bertulis S.14A(1)/S.15(1)/S.14 (Dasar Semasa KKM Pasca 15 Julai 2024)",
                "seksyen_kesalahan": "TIADA KESALAHAN BOLEH KOMPAUN di bawah Akta 342 (Pengurusan majikan: S.60F Akta Kerja 1955 / S.15 & S.24 OSHA 1994 [Akta 514])",
                "seksyen_hukuman": "Tindakan Kesihatan Awam Unit CDC (nasihat pencegahan, pengesahan e-Notifikasi & penilaian risiko kluster tempat kerja)",
                "hukuman_maksimum": "Tiada kompaun Akta 342. Pertimbangan Perintah S.14A(1)/S.15(1) atau Penutupan/Disinfeksi S.18(1)(c)&(d) hanya jika wujud wabak/kluster serius.",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Jangan keluarkan notis kompaun tanpa perintah bertulis yang sah diingkari.",
            },
            {
                "perihal": "HANYA JIKA Pekerja Ingkar Perintah Bertulis Seksyen 14A(1) / Seksyen 15(1) / Seksyen 14 Akta 342 Yang Sah Diserahkan (Kes Kluster/Wabak Khas)",
                "seksyen_kesalahan": "Seksyen 22(b) Akta 342 [APPPB 1988] (ingkar perintah sah pegawai diberi kuasa)",
                "seksyen_hukuman": "Seksyen 24(a) [Individu] / Seksyen 24(b) [Syarikat] Akta 342 (Pindaan Akta A1742 berkuat kuasa 1 Mei 2025)",
                "hukuman_maksimum": "Individu: Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun atau kedua-duanya | Syarikat: Denda tidak melebihi RM100,000",
                "boleh_kompaun": (
                    "Boleh dikompaun di bawah Seksyen 25 Akta 342 (Pindaan Akta A1742) & P.U. (A) 139/2025 "
                    "HANYA DENGAN KEIZINAN BERTULIS PENDAKWA RAYA: maksimum RM5,000 (individu) / RM50,000 (syarikat), atau buka Fail IP jika ingkar berterusan."
                ),
            },
            {
                "perihal": "Rujukan Terhad: Sengaja Mendedahkan Orang Lain kepada Risiko Jangkitan (Kes Keterlaluan Sahaja — Bukan Rutin)",
                "seksyen_kesalahan": "Seksyen 12(1) dibaca bersama Seksyen 12(3) Akta 342 [APPPB 1988]",
                "seksyen_hukuman": "Seksyen 24(a) Akta 342 (Pindaan Akta A1742)",
                "hukuman_maksimum": "Individu: Denda tidak melebihi RM10,000 atau penjara tidak melebihi 2 tahun atau kedua-duanya",
                "boleh_kompaun": (
                    "TIDAK BOLEH DIKOMPAUN (Seksyen 12(1)/(3) tiada dalam Jadual Pertama P.U. (A) 139/2025) — "
                    "hanya melalui Fail IP dengan beban bukti tinggi (wajib bukti makmal rasmi, pengetahuan awal & pendedahan cuai/niat jahat)."
                ),
            },
        ],
        "sop_lapangan": [
            "Sahkan status kes melalui semakan e-Notifikasi (Seksyen 10 Akta 342) dan semak jenis ujian: ujian kendiri RTK-Ag di rumah bukan pengesahan rasmi kes di bawah garis panduan KKM sejak 15 Julai 2024.",
            "Semak rekod pejabat sama ada sebarang Perintah Pengawasan bertulis Seksyen 14A(1) / Seksyen 15(1) atau Pengasingan Seksyen 14 Akta 342 pernah dikeluarkan dan diserahkan secara tangan kepada pekerja tersebut.",
            "Jalankan penilaian risiko epidemiologi Unit CDC di tempat kerja: kenal pasti sama ada kes tunggal terpencil atau wujud kluster/wabak aktif (beberapa kes positif/bergejala serentak atau melibatkan golongan berisiko tinggi).",
            "Jika kes terpencil tanpa perintah bertulis: JANGAN tawarkan kompaun; beri nasihat kawalan jangkitan (pemeriksaan doktor/cuti sakit, pelitup muka, sanitasi & pengudaraan) dan jelaskan kepada majikan bahawa pengurusan cuti atau bekerja dari rumah adalah tanggungjawab majikan (Akta Kerja 1955 S.60F & OSHA 1994 Akta 514 S.15/S.24).",
            "HANYA jika siasatan Unit CDC mengesahkan kluster serius dan tiada kerjasama: pertimbangkan pengeluaran Perintah bertulis Seksyen 14A(1) / Seksyen 15(1) / Seksyen 14 (serahan tangan berserta tandatangan terima & saksi PPKP) dan/atau arahan pembasmian kuman/penutupan sementara premis di bawah Seksyen 18(1)(c) & (d). Tindakan S.22(b)/S.25 hanya diambil jika perintah bertulis sah itu diingkari.",
        ],
        "eksibit_wajib": [
            "Rekod Aduan Rasmi Majikan & Laporan Siasatan Epidemiologi Awal Unit CDC (menilai status kes terpencil berbanding kluster tempat kerja)",
            "Semakan Cetakan e-Notifikasi Seksyen 10 Akta 342 / keputusan ujian makmal fasiliti kesihatan + Sijil S.90A(2)",
            "Surat / Rekod Nasihat Pencegahan kepada Majikan dan Pekerja (bukti tindakan kesihatan awam yang teratur)",
            "HANYA JIKA TINDAKAN LANJUT S.22(b): Salinan asal Perintah S.14A(1) / S.15(1) / S.14 bertandatangan terima & saksi PPKP, bukti kehadiran mengingkari perintah (rekod kedatangan/CCTV + S.90A), percakapan S.112 KTJ saksi, dan Keizinan Bertulis Pendakwa Raya (jika tawar kompaun S.25)",
        ],
        "perangkap_kesilapan": [
            "PERANGKAP KOMPAUN TIDAK SAH #1: JANGAN tawarkan kompaun Seksyen 22(b) tanpa Perintah bertulis Seksyen 14A(1)/Seksyen 15(1)/Seksyen 14 yang diserahkan secara sah — Perintah Pengawasan Rumah (HSO) mandatori MySejahtera telah dimansuhkan sejak 15 Julai 2024.",
            "PERANGKAP KOMPAUN TIDAK SAH #2: JANGAN keluarkan notis kompaun di bawah Seksyen 12(1) Akta 342 — Seksyen 12(1)/(3) BUKAN kesalahan boleh kompaun dalam Jadual Pertama P.U. (A) 139/2025.",
            "PERANGKAP PINDAAN AKTA A1742 (1 MEI 2025): Di bawah Seksyen 25 baharu, had kompaun bukan lagi RM1,000 (kini maksimum RM5,000 individu / RM50,000 syarikat) DAN tertakluk kepada keizinan bertulis Pendakwa Raya hanya untuk seksyen dalam Jadual Pertama P.U. (A) 139/2025 (S.10(2), S.11(5), S.21A(3), S.22(b)/(c)/(d)).",
            "JANGAN jadikan Unit CDC/PPKP sebagai alat tatatertib majikan — arahan pulang kerja, cuti sakit (S.60F Akta Kerja 1955), bekerja dari rumah dan tatatertib pekerja ialah tanggungjawab majikan di bawah dasar syarikat & OSHA 1994 (Akta 514 S.15 & S.24).",
        ],
        "templat_ringkas": (
            "Laporan Siasatan Aduan Unit CDC (Akta 342): Aduan majikan berkaitan pekerja disyaki/positif COVID-19 hadir bekerja. "
            "Selaras dasar KKM 'Hidup Bersama COVID-19' (berkuat kuasa 15 Julai 2024), Perintah Pengawasan Rumah (HSO) mandatori telah dimansuhkan dan tiada perintah bertulis Seksyen 14A(1)/Seksyen 15(1)/Seksyen 14 Akta 342 dikeluarkan terhadap pekerja berkenaan; "
            "justeru tiada tindakan kompaun Seksyen 22(b) atau Seksyen 12(1) Akta 342 dikenakan. "
            "Unit CDC telah menjalankan penilaian risiko kluster tempat kerja, memberi nasihat kawalan jangkitan dan memaklumkan majikan mengenai pengurusan kehadiran serta cuti sakit di bawah Akta Kerja 1955 & OSHA 1994 [Akta 514]."
        ),
    },
    # =====================================================================
    # SENARIO RUJUKAN SILANG PERUNDANGAN (AKTA 574, 593, 344, 388 & 92)
    # =====================================================================
    {
        "id": "ak574_halang_ugut_serang_ppkp",
        "akta_utama": "Akta 574",
        "tajuk": "Menghalang, Mengugut atau Menyerang PPKP Semasa Operasi (Rujukan Silang Kanun Keseksaan [Akta 574] & S.107 KTJ)",
        "keywords": [
            "menghalang ppkp",
            "halang ppkp",
            "ugut ppkp",
            "mengugut ppkp",
            "serang ppkp",
            "menyerang ppkp",
            "pukul ppkp",
            "tumbuk ppkp",
            "tolak ppkp",
            "rampas balik ekshibit",
            "rampas semula barang",
            "ugut bunuh",
            "parang",
            "seksyen 186",
            "seksyen 189",
            "seksyen 353",
            "seksyen 506",
            "seksyen 183",
            "penal code",
            "akta 574",
            "halang tugas",
            "menghalang tugas",
        ],
        "negative_keywords": ["fogging", "semburan kabus", "aedes", "denggi", "akta 154", "halang polis", "pegawai polis", "akta 281", "dapur restoran", "premis makanan", "pemeriksaan restoran", "akta 342"],
        "incompatible_with": ["ak154_halang_fogging_ingkar_s8"],
        "keputusan_tindakan": "Rujuk PDRM Segera (Laporan Polis S.107 KTJ) — Kesalahan Kanun Keseksaan [Akta 574] (Tidak Boleh Dikompaun oleh PPKP)",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "PPKP yang bertindak secara sah dengan Kad Kuasa KKM disifatkan sebagai penjawat awam dalam pengertian Seksyen 21 Kanun Keseksaan [Akta 574] "
            "(melalui S.24(3) Akta 852, S.3 Akta 281, S.4 Akta 154 dan S.3(2) Akta 342). "
            "Khusus bagi Akta 852 (2024), tiada seksyen halangan am seperti Akta 281/154/342 (walaupun ada kesalahan khusus: S.27(3) enggan beri sampel, S.31(3) enggan henti/buka pengangkut, dan S.32(7) pecah/ganggu lak sitaan) — justeru halangan fizikal/kunci pintu dirujuk ke Seksyen 186 Akta 574 (Kesalahan Boleh Tangkap / Seizable), "
            "rampas balik barang sitaan ke Seksyen 183 Akta 574 (Tidak Boleh Tangkap / Non-Seizable, perlukan Perintah Untuk Menyiasat (OTI) S.108(2) KTJ), ugutan terhadap PPKP ke Seksyen 189 atau Seksyen 506 (ugutan bunuh/cedera/senjata, Kesalahan Boleh Tangkap / Seizable), "
            "dan serangan/kekerasan fizikal (tolak/pukul/ludah) ke Seksyen 353 Akta 574 (Kesalahan Boleh Tangkap / Seizable). "
            "PENTING: PPKP TIADA kuasa menyiasat, mengkompaun atau mendakwa di bawah Akta 574 — WAJIB buat Laporan Polis di bawah Seksyen 107 KTJ [Akta 593] untuk siasatan PDRM & pendakwaan TPR, "
            "manakala siasatan kesalahan asal KKM (cth: Akta 852 / Akta 281 / Akta 342) berjalan secara berasingan."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Dengan sengaja menghalang penjawat awam (PPKP) menjalankan fungsi awam [Rujukan PDRM / TPR]",
                "seksyen_kesalahan": "Seksyen 186 Kanun Keseksaan [Akta 574] (dibaca bersama S.21 Akta 574 & S.24(3) Akta 852 / S.3 Akta 281)",
                "seksyen_hukuman": "Seksyen 186 Kanun Keseksaan [Akta 574]",
                "hukuman_maksimum": "Penjara sehingga 2 tahun, atau denda sehingga RM10,000.00, atau kedua-duanya (Seizable, Non-Bailable)",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Kuasa siasatan PDRM & pendakwaan TPR (PPKP buat Laporan Polis S.107 KTJ)",
            },
            {
                "perihal": "Menyerang / menggunakan kekerasan jenayah terhadap PPKP (S.353) atau ugutan jenayah berat (S.506) [Rujukan PDRM / TPR]",
                "seksyen_kesalahan": "Seksyen 353 / Seksyen 506 Kanun Keseksaan [Akta 574]",
                "seksyen_hukuman": "Seksyen 353 / Seksyen 506 Kanun Keseksaan [Akta 574]",
                "hukuman_maksimum": "S.353: Penjara maks 2 tahun / denda | S.506 (ugutan bunuh/cedera parah/bakar): Penjara maks 7 tahun / denda (Seizable)",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — PDRM siasat & TPR dakwa selepas Laporan Polis S.107 KTJ",
            },
        ],
        "sop_lapangan": [
            "Utamakan keselamatan pasukan PPKP — JANGAN bertindak balas secara fizikal; undur ke lokasi selamat dan hubungi PDRM (999) serta-merta jika ada ancaman senjata atau serangan.",
            "Rakam kejadian menggunakan telefon bimbit/kamera rasmi jika selamat dilakukan, dan catat perkataan sebenar ugutan/tindakan suspek serta nama saksi pasukan dalam Diari Rasmi.",
            "Jika PPKP mengalami sebarang kecederaan atau sentuhan fizikal, segera dapatkan pemeriksaan perubatan di Hospital/Klinik Kerajaan bagi tujuan Laporan Perubatan rasmi.",
            "Buat Laporan Polis (FIR) segera di balai polis berhampiran di bawah Seksyen 107 Kanun Tatacara Jenayah [Akta 593] dengan melampirkan salinan Kad Kuasa KKM dan surat arahan operasi.",
            "Beri kerjasama penuh kepada Pegawai Penyiasat PDRM (rakaman percakapan saksi S.112 KTJ dan penyerahan video/gambar berserta Sijil Seksyen 90A Akta Keterangan 1950 [Akta 56]).",
            "Maklumkan Pegawai Kesihatan Daerah (PKD) dan teruskan tindakan penguatkuasaan KKM bagi kesalahan asal (Akta 852/281/154/342) secara berasingan dengan iringan polis (S.20(3)(c) Akta 344) jika perlu.",
        ],
        "eksibit_wajib": [
            "Salinan Laporan Polis (FIR Seksyen 107 KTJ) yang dibuat oleh PPKP",
            "Salinan Kad Kuasa Rasmi KKM & Surat Arahan Operasi PKD (membuktikan status penjawat awam yang sah)",
            "Rakaman Video/Audio/Gambar kejadian + Sijil Seksyen 90A(2) Akta Keterangan 1950 [Akta 56]",
            "Laporan Pemeriksaan Perubatan Hospital/Klinik Kerajaan (jika melibatkan serangan S.353)",
            "Senarai saksi anggota operasi KKM & catatan kronologi kejadian",
        ],
        "perangkap_kesilapan": [
            "BATASAN BIDANG KUASA: PPKP DILARANG mengeluarkan kompaun, menyiasat sendiri atau mendraf pertuduhan Kanun Keseksaan [Akta 574] — semua tindakan Akta 574 adalah bidang kuasa eksklusif PDRM & TPR.",
            "PERBEZAAN KESALAHAN BOLEH TANGKAP (SEIZABLE) vs TIDAK BOLEH TANGKAP (NON-SEIZABLE): S.186, S.353 & S.506 ialah Kesalahan Boleh Tangkap, manakala S.183 & S.189 ialah Tidak Boleh Tangkap (PDRM perlukan Perintah Untuk Menyiasat (OTI) daripada TPR di bawah S.108(2) KTJ).",
            "JANGAN guna Seksyen 90 Akta Polis 1967 [Akta 344] untuk halangan terhadap PPKP — S.90 Akta 344 hanya terpakai bagi halangan terhadap PEGAWAI POLIS.",
        ],
        "templat_ringkas": (
            "Laporan Insiden Halangan/Ugutan/Serangan Terhadap Penjawat Awam (PPKP): Semasa menjalankan operasi penguatkuasaan KKM yang sah, "
            "suspek telah menghalang/mengugut/menyerang PPKP. Laporan Polis di bawah Seksyen 107 KTJ telah dibuat untuk siasatan PDRM "
            "di bawah Seksyen 186 / S.189 / S.353 / S.506 Kanun Keseksaan [Akta 574]."
        ),
    },
    {
        "id": "ak574_dokumen_palsu_maklumat_palsu",
        "akta_utama": "Akta 574",
        "tajuk": "Sijil / Dokumen Kesihatan Palsu (Tifoid/SLPM/FoSIM), Maklumat Palsu & Penyamaran PPKP (Akta 574 + PPKM 2009)",
        "keywords": [
            "sijil palsu",
            "dokumen palsu",
            "tifoid palsu",
            "sijil tifoid palsu",
            "slpm palsu",
            "fosim palsu",
            "pemalsuan dokumen",
            "pemalsuan sijil",
            "maklumat palsu",
            "aduan palsu",
            "menyamar ppkp",
            "ppkp palsu",
            "pegawai palsu",
            "menyamar sebagai penjawat awam",
            "seksyen 465",
            "seksyen 468",
            "seksyen 471",
            "seksyen 170",
            "seksyen 177",
            "seksyen 182",
            "seksyen 420",
        ],
        "negative_keywords": [],
        "incompatible_with": [],
        "keputusan_tindakan": "TINDAKAN 2 LANDASAN: (1) Laporan Polis S.107 KTJ bagi Pemalsuan/Penyamaran (Akta 574 — PDRM/TPR) & (2) Tindakan KKM Berasingan (PPKM 2009 / Akta 281)",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Kesalahan pemalsuan dokumen (sijil suntikan tifoid palsu, sijil SLPM palsu, perakuan pendaftaran FoSIM palsu), memberi maklumat/aduan palsu, "
            "atau menyamar sebagai PPKP/pegawai KKM TIDAK wujud dalam Akta KKM tertentu dan tertakluk kepada Kanun Keseksaan [Akta 574]: "
            "Seksyen 465 (pemalsuan am), Seksyen 468 (pemalsuan bagi maksud menipu — maks 7 tahun + denda), Seksyen 471 (menggunakan dokumen palsu sebagai tulen), "
            "Seksyen 170 (menyamar penjawat awam — Seizable), Seksyen 420 (menipu wang/kutipan kompaun palsu — 1–10 tahun + sebatan), "
            "serta Seksyen 177 / S.182 (maklumat/aduan palsu kepada penjawat awam). "
            "Pada masa yang sama, bagi premis makanan yang mengemukakan sijil tifoid/SLPM palsu, sijil palsu dianggap TIADA sijil yang sah — maka PPKP tetap boleh mengambil tindakan KKM di bawah P.31(1) / P.30(1) / P.3 PPKM 2009!"
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Menggunakan dokumen/sijil palsu sebagai tulen atau pemalsuan bagi tujuan menipu [Rujukan PDRM / TPR]",
                "seksyen_kesalahan": "Seksyen 471 dibaca bersama Seksyen 465 / Seksyen 468 Kanun Keseksaan [Akta 574]",
                "seksyen_hukuman": "Seksyen 465 / Seksyen 468 Kanun Keseksaan [Akta 574]",
                "hukuman_maksimum": "S.465: Penjara maks 2 tahun / denda | S.468: Penjara maks 7 tahun dan denda (Non-Bailable)",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Kuasa siasatan PDRM & pendakwaan TPR melalui Laporan Polis S.107 KTJ",
            },
            {
                "perihal": "Menyamar sebagai PPKP / Penjawat Awam (S.170) atau menipu kutipan bayaran (S.420) / Maklumat Palsu (S.177/S.182) [Rujukan PDRM / TPR]",
                "seksyen_kesalahan": "Seksyen 170 / Seksyen 420 / Seksyen 177 / Seksyen 182 Kanun Keseksaan [Akta 574]",
                "seksyen_hukuman": "Seksyen 170 / Seksyen 420 / Seksyen 177 / Seksyen 182 Kanun Keseksaan [Akta 574]",
                "hukuman_maksimum": "S.170: 2 tahun / denda (Seizable) | S.420: 1–10 tahun + sebatan + denda | S.177/182: 6 bulan / RM2,000 (atau 2 tahun)",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Siasatan PDRM (S.177/182 perlukan OTI S.108(2) KTJ) & pendakwaan TPR",
            },
        ],
        "sop_lapangan": [
            "Semak ketulenan sijil/dokumen yang meragukan secara rasmi dengan pihak pengeluar asal (klinik/hospital bagi sijil tifoid, BKKM/institusi SLPM bagi sijil latihan, atau sistem FoSIM) dan dapatkan pengesahan BERTULIS bahawa dokumen tersebut palsu.",
            "Pelihara dokumen palsu asal (atau salinan diperakui jika dalam bentuk digital, disokong Sijil Seksyen 90A Akta 56) dengan rantaian jagaan (chain of custody) yang kemas.",
            "Buat Laporan Polis di bawah Seksyen 107 KTJ dan serahkan dokumen palsu bersama surat pengesahan kepalsuan kepada PDRM untuk siasatan di bawah S.465/468/471/170/177/182/420 Akta 574.",
            "Bagi kes sijil tifoid/SLPM/FoSIM palsu di premis makanan: teruskan tindakan KKM berasingan (Notis S.32B / IP PPKM 2009 P.31(1) / P.30(1) / P.3) kerana pengendali dianggap tiada sijil yang sah.",
            "Bagi kes penyamaran PPKP (S.170): dapatkan surat pengesahan rasmi Bahagian Sumber Manusia PKD/JKN bahawa suspek bukan kakitangan KKM untuk diserahkan kepada PDRM.",
        ],
        "eksibit_wajib": [
            "Dokumen / sijil palsu asal (atau paparan digital + Sijil Seksyen 90A Akta 56)",
            "Surat pengesahan bertulis daripada pengeluar rasmi (klinik/institusi SLPM/BKKM/PKD) bahawa dokumen palsu atau suspek bukan pegawai KKM",
            "Salinan Laporan Polis Seksyen 107 KTJ & borang serah terima barang kes kepada PDRM",
            "Percakapan S.112 saksi pemeriksaan & gambar premis",
        ],
        "perangkap_kesilapan": [
            "JANGAN menuduh sijil palsu tanpa pengesahan bertulis daripada klinik/institusi/BKKM — tuduhan tanpa pengesahan boleh menjejaskan siasatan polis dan reputasi jabatan.",
            "PPKP TIDAK BOLEH mengkompaun kesalahan pemalsuan/penyamaran Akta 574; hanya kesalahan KKM berasingan (cth: P.31(1) tiada suntikan tifoid sah di bawah PPKM 2009) boleh ditangani PPKP.",
            "Bagi maklumat palsu di bawah Akta 281 (S.4(6)) atau Akta 342 (S.22(d) — manakala S.22(c) ialah enggan memberi maklumat), semak dahulu sama ada seksyen khusus Akta KKM sudah memadai sebelum merujuk S.177 Akta 574.",
        ],
        "templat_ringkas": (
            "Laporan Rujukan PDRM (Pemalsuan Dokumen / Maklumat Palsu / Penyamaran): Semasa pemeriksaan KKM, dikesan penggunaan sijil/dokumen disyaki palsu "
            "(atau penyamaran sebagai pegawai KKM) yang telah disahkan tidak tulen secara bertulis. Laporan Polis S.107 KTJ dibuat bagi siasatan PDRM "
            "di bawah Seksyen 465/468/471/170/177/182 Akta 574, di samping tindakan KKM berasingan bagi ketiadaan sijil sah."
        ),
    },
    {
        "id": "ak574_jenayah_kesihatan_awam_s269_273",
        "akta_utama": "Akta 574",
        "tajuk": "Kesalahan Kesihatan Awam Kanun Keseksaan (S.269/270 Merebak Penyakit & S.272/273 Makanan Mudarat — Prinsip Undang-Undang Khusus)",
        "keywords": [
            "seksyen 269",
            "seksyen 270",
            "seksyen 272",
            "seksyen 273",
            "merebakkan jangkitan",
            "perbuatan cuai penyakit",
            "perbuatan jahat penyakit",
            "mencampuradukkan makanan",
            "makanan mudarat kanun keseksaan",
            "penal code food",
            "kanun keseksaan penyakit",
        ],
        "negative_keywords": [],
        "incompatible_with": [],
        "keputusan_tindakan": "UTAMAKAN AKTA KKM (AKTA 342 / AKTA 281) DAHULU — Guna S.269/270 Akta 574 hanya jika jenayah berat perlukan tangkapan PDRM; JANGAN turunkan kes S.13 Akta 281 ke S.272/273!",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Di bawah prinsip undang-undang khusus mengatasi undang-undang am (lex specialis), "
            "PPKP WAJIB mengutamakan Akta KKM terlebih dahulu:\n"
            "(1) MAKANAN MUDARAT / DIADUK: JANGAN sesekali merujuk kes kepada Seksyen 272/273 Kanun Keseksaan (penalti amat rendah: 6 bulan / RM2,000, Non-Seizable) "
            "kerana Akta Makanan 1983 [Akta 281] menyediakan penalti jauh lebih berat dan kuasa siasatan penuh PPKP: S.13(1) (RM100,000 / 10 tahun), S.13A(1) (RM50,000 / 8 tahun), S.13A(2) (RM30,000 / 5 tahun), S.13B (RM20,000 / 5 tahun).\n"
            "(2) MEREBAKKAN PENYAKIT BERJANGKIT: Utamakan Akta 342 (S.12(1) / S.22(b) / S.24 Pindaan Akta A1742 — RM10,000 / 2 tahun individu, RM100,000 korporat). "
            "Rujuk PDRM di bawah S.269 (cuai — 6 bulan) / S.270 (jahat/sengaja — 2 tahun, kedua-duanya Seizable) HANYA bagi perbuatan jenayah melampau (cth: sengaja meludah pesakit berjangkit ke muka orang awam) yang memerlukan tangkapan polis segera.\n"
            "(3) LARANGAN HUKUMAN BERGANDA: Ingat Seksyen 59 Akta Tafsiran [Akta 388] — seseorang tidak boleh dihukum dua kali atas perbuatan sama di bawah dua akta berbeza."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Perbuatan cuai (S.269) atau jahat/sengaja (S.270) yang mungkin merebakkan penyakit berbahaya kepada nyawa [Rujukan PDRM / TPR]",
                "seksyen_kesalahan": "Seksyen 269 / Seksyen 270 Kanun Keseksaan [Akta 574] (atau utamakan S.12(1)/S.22(b) Akta 342)",
                "seksyen_hukuman": "Seksyen 269 / Seksyen 270 Kanun Keseksaan [Akta 574]",
                "hukuman_maksimum": "S.269: Penjara maks 6 bulan / denda | S.270: Penjara maks 2 tahun / denda (Seizable)",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Rujuk PDRM (S.107 KTJ) hanya jika perlukan tangkapan jenayah segera",
            },
        ],
        "sop_lapangan": [
            "Semak prinsip undang-undang khusus (lex specialis): bagi kes makanan beracun/tercemar, WAJIB buka IP di bawah Akta Makanan 1983 [Akta 281] S.13(1)/13A/13B (bukan S.272/273 Akta 574).",
            "Bagi kes penyakit berjangkit, utamakan siasatan dan perintah bertulis di bawah Akta 342 (S.12(1)/S.14A(1)/S.15(1)/S.22(b)).",
            "Jika berlaku perbuatan jahat/cuai melampau yang mengancam nyawa awam serta-merta, buat Laporan Polis S.107 KTJ untuk tangkapan polis di bawah S.269/S.270 Akta 574.",
            "Selaraskan dengan TPR supaya tidak berlaku pertindihan hukuman berganda di bawah Seksyen 59 Akta Tafsiran 1948 dan 1967 [Akta 388].",
        ],
        "eksibit_wajib": [
            "Keputusan makmal sah (Sijil Juruanalisis S.20 Akta 281 bagi makanan / laporan makmal diagnostik bagi penyakit berjangkit)",
            "Laporan Polis S.107 KTJ (jika kes dirujuk kepada PDRM di bawah S.269/S.270 Akta 574)",
        ],
        "perangkap_kesilapan": [
            "JANGAN merendahkan kes keselamatan makanan kepada S.272/273 Akta 574 (had RM2,000 / 6 bulan) apabila Akta 281 S.13(1) memperuntukkan RM100,000 / 10 tahun.",
            "Seksyen 59 Akta 388 melarang penghukuman berganda atas perbuatan sama di bawah dua undang-undang bertulis — rujuk TPR untuk memilih pertuduhan terbaik.",
        ],
        "templat_ringkas": (
            "Penilaian Lex Specialis (Akta KKM vs Kanun Keseksaan Bab XIV): Utamakan tindakan penuh di bawah Akta 281 (S.13/13A/13B) bagi keselamatan makanan "
            "dan Akta 342 (S.12/22) bagi penyakit berjangkit; rujuk PDRM di bawah S.269/S.270 Akta 574 hanya bagi perbuatan jahat/cuai jenayah yang memerlukan tangkapan segera."
        ),
    },
    {
        "id": "ak593_kuasa_siasatan_tangkap_geledah_pelupusan",
        "akta_utama": "Akta 593",
        "tajuk": "Tatacara Siasatan, Laporan Polis (S.107/108), Rakaman S.112, Diari S.119, Penzahiran S.51A, Laporan Kimia S.399 & Pelupusan Barang Kes S.407/407A KTJ",
        "keywords": [
            "kanun tatacara jenayah",
            "criminal procedure code",
            "akta 593",
            "seksyen 107",
            "seksyen 108",
            "perintah untuk menyiasat",
            "oti",
            "seksyen 112",
            "rakaman percakapan",
            "seksyen 119",
            "diari siasatan",
            "seksyen 51a",
            "penzahiran dokumen",
            "seksyen 399",
            "seksyen 407",
            "seksyen 407a",
            "pelupusan barang kes",
            "pelupusan eksibit",
            "seksyen 163",
            "pertindihan pertuduhan",
            "waran geledah",
            "seksyen 54 ktj",
            "seksyen 56 ktj",
            "seksyen 376",
            "seksyen 377",
        ],
        "negative_keywords": ["gudang", "waktu malam"],
        "incompatible_with": [],
        "keputusan_tindakan": "PATUHI TATACARA KANUN TATACARA JENAYAH [AKTA 593] — Terpakai melalui S.3 KTJ & klausa rujukan dalam Akta 852 (S.25), Akta 281, Akta 154 & Akta 342",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Seksyen 3 Kanun Tatacara Jenayah [Akta 593] menetapkan bahawa semua kesalahan di bawah mana-mana undang-undang bertulis lain (termasuk Akta KKM) "
            "hendaklah disiasat dan dibicarakan mengikut KTJ tertakluk kepada peruntukan khusus dalam Akta KKM tersebut (cth: S.25 Akta 852 secara nyata memberi PPKP kuasa penyiasatan KTJ).\n"
            "Peruntukan teras KTJ untuk PPKP/IO:\n"
            "• S.107 (Laporan Polis/FIR) & S.108(2) (OTI daripada TPR wajib bagi kesalahan Non-Seizable);\n"
            "• S.112(2)–(5) (Rakaman percakapan saksi/OYDS: baca balik, peluang betulkan, tandatangan/cap jari & pengesahan IO) — JANGAN petik S.113 lama;\n"
            "• S.119 (Diari Siasatan harian bertarikh & bermasa);\n"
            "• S.54, S.56, S.62–65 (Waran geledah & senarai geledah/sitaan S.64);\n"
            "• S.51A (Penzahiran dokumen pendakwaan kepada OKT sebelum perbicaraan);\n"
            "• S.152–154 & S.163 (Format pertuduhan tepat & 1 pertuduhan bagi 1 kesalahan berasingan — elak duplicity);\n"
            "• S.399 (Kebolehterimaan laporan juruanalisis/ahli kimia — serah 10 hari bersih sebelum bicara);\n"
            "• S.407 & S.407A (Perintah Mahkamah bagi pelupusan/lucuthak barang kes selepas selesai kes atau pelupusan awal barang mudah rosak/berbahaya)."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Pematuhan Tatacara Siasatan, Pendakwaan & Pelupusan Barang Kes KKM di Mahkamah",
                "seksyen_kesalahan": "Seksyen 3, 51A, 107, 108, 112, 119, 152–154, 163, 376, 377, 399, 407 & 407A Akta 593",
                "seksyen_hukuman": "Tatacara Jenayah (bukan seksyen hukuman — kegagalan mematuhi boleh menyebabkan pertuduhan/eksibit ditolak mahkamah)",
                "hukuman_maksimum": "Kegagalan pematuhan tatacara mandatori boleh menyebabkan kes dilepaskan tanpa dibebaskan (DNAA) / dibebaskan (DNA) atau eksibit tidak boleh diterima",
                "boleh_kompaun": "TIDAK BERKENAAN (Akta Tatacara Jenayah)",
            },
        ],
        "sop_lapangan": [
            "Siasatan & Diari: Rekod setiap langkah siasatan secara kronologi dalam Diari Siasatan (S.119 KTJ) dan ambil percakapan saksi/OYDS mematuhi kesemua kehendak S.112(2)–(5) KTJ.",
            "Rujukan PDRM / OTI: Bagi kesalahan Kanun Keseksaan atau halangan agresif, buat Laporan Polis S.107 KTJ (dan maklum bahawa kesalahan Non-Seizable perlukan OTI daripada TPR di bawah S.108(2) KTJ).",
            "Pertuduhan & Izin Mendakwa: Pastikan setiap kesalahan diasingkan (S.163 KTJ), butiran tarikh/masa/tempat tepat (S.152–154 KTJ), dan dapatkan Izin Mendakwa TPR (S.376/377 KTJ + seksyen khusus Akta KKM).",
            "Pra-Perbicaraan: Serahkan dokumen S.51A KTJ dan Sijil Juruanalisis/Kimia (S.399 KTJ / S.20(ii) Akta 281) sekurang-kurangnya 10 hari bersih (S.54 Akta 388) sebelum tarikh bicara.",
            "Pelupusan Barang Kes: Mohon perintah mahkamah di bawah S.407 KTJ selepas selesai kes (atau S.407A KTJ bagi pelupusan awal barang mudah rosak/berbahaya seperti makanan busuk/vape tidak sah).",
        ],
        "eksibit_wajib": [
            "Diari Siasatan (DS) lengkap bertarikh & bermasa (S.119 KTJ)",
            "Percakapan S.112(2)–(5) KTJ bertandatangan pemberi kenyataan & perakuan dibaca balik oleh IO",
            "Borang Senarai Benda Disita (S.64 KTJ / S.36 Akta 852) & Rekod Rantaian Jagaan (Chain of Custody)",
            "Rekod serahan S.51A KTJ & bukti serahan 10 hari bersih Sijil Juruanalisis (S.399 KTJ / S.20(ii) Akta 281)",
            "Kebenaran / Izin Mendakwa TPR & Perintah Pelupusan Barang Kes (S.407/407A KTJ)",
        ],
        "perangkap_kesilapan": [
            "JANGAN rujuk 'Pernyataan Beramaran Seksyen 113 KTJ' (telah diganti sejak Akta A1274 / 2007) — gunakan Seksyen 112(2)–(5) KTJ.",
            "JANGAN gabungkan dua kesalahan berbeza dalam satu pertuduhan (pelanggaran S.163 KTJ — pertuduhan bertindih/cacat).",
            "JANGAN lupuskan barang kes yang disita sesuka hati tanpa perintah mahkamah S.407 / S.407A KTJ (kecuali diperuntukkan khusus dengan jelas dalam Akta KKM).",
        ],
        "templat_ringkas": (
            "Panduan Pematuhan Kanun Tatacara Jenayah [Akta 593]: Siasatan, rakaman percakapan (S.112), diari siasatan (S.119), penzahiran dokumen (S.51A), "
            "penggubalan pertuduhan (S.152–154 & S.163), serahan laporan kimia (S.399) dan pelupusan barang kes (S.407/407A) wajib mematuhi KTJ [Akta 593]."
        ),
    },
    {
        "id": "ak388_tafsiran_had_masa_serahan_pemansuhan",
        "akta_utama": "Akta 388",
        "tajuk": "Akta Tafsiran 1948 dan 1967 [Akta 388]: Kiraan 10 Hari Bersih (S.54), Pos Berdaftar (S.12), Kesan Pemansuhan (S.30), Kuasa Batal/Pinda Perintah (S.40(1)/S.37/S.22) & Hukuman Berganda (S.59)",
        "keywords": [
            "akta tafsiran",
            "akta tafsiran 1948",
            "akta tafsiran 1967",
            "akta 388",
            "interpretation acts",
            "10 hari bersih",
            "hari bersih",
            "kiraan hari",
            "hari kelepasan am",
            "cuti umum",
            "seksyen 54 akta 388",
            "seksyen 12 akta 388",
            "pos berdaftar",
            "a.r. berdaftar",
            "kesan pemansuhan",
            "seksyen 30 akta 388",
            "seksyen 17a",
            "seksyen 40 akta 388",
            "seksyen 37 akta 388",
            "batal perintah awal",
            "ubah perintah",
            "seksyen 59 akta 388",
            "hukuman berganda",
            "dihukum dua kali",
            "pertubuhan perbadanan",
        ],
        "negative_keywords": [],
        "incompatible_with": [],
        "keputusan_tindakan": "RUJUK AKTA TAFSIRAN 1948 DAN 1967 [AKTA 388] (SATU AKTA BERSEPADU) — Bahagian I (Akta 1967) terpakai kepada semua Akta KKM pasca-1967 (Akta 154, 281, 342, 852, 611)",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "NOTA PENTING PERUNDANGAN: 'Akta Tafsiran 1948' dan 'Akta 388' ialah SATU Akta bersepadu — iaitu Akta Tafsiran 1948 dan 1967 [Akta 388]. "
            "Bahagian I (S.2–65, teks 1967) terpakai kepada semua Akta Persekutuan yang digubal selepas 18 Mei 1967 (termasuk Akta 154, 281, 342, 852 & 611), manakala Bahagian II (S.66–95, Ordinan 1948) terpakai kepada undang-undang pra-1967.\n"
            "Peruntukan kritikal untuk PPKP:\n"
            "• S.54 (Kiraan Masa): Hari kejadian/serahan (Hari 0) TIDAK dikira; jika hari terakhir jatuh pada hari kelepasan mingguan atau cuti umum rasmi, tempoh dilanjutkan ke hari bekerja berikutnya; "
            "bagi '10 hari bersih' (clear days — S.20(ii) Akta 281 & S.399 KTJ), KEDUA-DUA hari serahan DAN hari perbicaraan dikecualikan (serah sekurang-kurangnya 11–12 hari sebelum bicara!).\n"
            "• S.12 (Serahan Melalui Pos): Pos berdaftar (A.R. Berdaftar) ke alamat terakhir diketahui disifatkan diterima dalam perjalanan biasa pos kecuali dibuktikan sebaliknya.\n"
            "• S.30 (Kesan Pemansuhan): Pemansuhan PPKHT 2004 pada 1 Okt 2024 TIDAK menjejaskan siasatan/kompaun/pendakwaan bagi kesalahan yang dilakukan SEBELUM 1 Okt 2024.\n"
            "• S.40(1) / S.37 / S.22 (Kuasa Tersirat & Pelaksanaan Kuasa): Kuasa tersirat di bawah S.40(1) dan pelaksanaan kuasa dari semasa ke semasa di bawah S.37 (serta S.22 bagi meminda/membatalkan perundangan subsidiari) membolehkan pembatalan atau pemendekan perintah penutupan premis apabila premis telah bersih/selamat. (Nota: S.47 Akta 388 ialah kuasa pelantikan/pemecatan pegawai, bukan kuasa pembatalan perintah.)\n"
            "• S.17A (Pendekatan Tujuan / Purposive) & S.3 ('person' merangkumi pertubuhan perbadanan/syarikat; 'month' ialah bulan kalendar Gregorian).\n"
            "• S.59 (Tiada Hukuman Berganda): Jika satu perbuatan menjadi kesalahan di bawah dua akta, pesalah boleh didakwa di bawah salah satu tetapi TIDAK boleh dihukum dua kali bagi perbuatan sama."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Kaedah Tafsiran Statutori, Kiraan Had Masa, Serahan Pos, Pemansuhan & Larangan Hukuman Berganda",
                "seksyen_kesalahan": "Seksyen 2, 3, 12, 17A, 22, 30, 37, 40(1), 54 & 59 Akta Tafsiran 1948 dan 1967 [Akta 388]",
                "seksyen_hukuman": "Akta Tafsiran (bukan seksyen kesalahan — terpakai merentasi semua Akta KKM)",
                "hukuman_maksimum": "Kegagalan mematuhi kiraan 10 hari bersih (S.54) atau tarikh luput 150 hari (S.19(2) Akta 281) boleh menyebabkan saman/sijil ditolak mahkamah",
                "boleh_kompaun": "TIDAK BERKENAAN (Akta Tafsiran Statutori)",
            },
        ],
        "sop_lapangan": [
            "Kiraan 10 Hari Bersih (S.54 Akta 388): Untuk serahan Sijil Juruanalisis (S.20(ii) Akta 281 / S.399 KTJ), jangan kira hari serahan DAN hari bicara — serah selewat-lewatnya 12 hari kalendar sebelum tarikh bicara sebagai langkah selamat.",
            "Tempoh Kompaun & Hari Kelepasan (S.54(1)(b)): Jika hari ke-14 atau ke-30 tempoh bayaran kompaun jatuh pada hari Ahad/Jumaat (ikut negeri) atau cuti umum, beri laluan bayaran sehingga hari bekerja berikutnya.",
            "Serahan Notis Pos Berdaftar (S.12): Jika serahan tangan gagal selepas usaha munasabah, guna Pos A.R. Berdaftar ke alamat berdaftar SSM/MyKad dan simpan resit pengeposan + kad akuan terima (A.R.).",
            "Buka Semula Premis Lebih Awal (S.40(1) / S.37): Apabila premis yang ditutup di bawah S.11 Akta 281 / S.18(1)(d) Akta 342 lulus pemeriksaan semula, keluarkan Notis Pembatalan Perintah Penutupan secara bertulis berdasarkan kuasa tersirat S.40(1) dan pelaksanaan kuasa dari semasa ke semasa S.37 Akta 388.",
            "Kes Lama Pra-1 Okt 2024 (S.30): Siasatan dan pendakwaan kes PPKHT 2004 yang berlaku sebelum 1 Oktober 2024 kekal sah diteruskan di bawah Seksyen 30 Akta 388.",
        ],
        "eksibit_wajib": [
            "Bukti serahan bertarikh (akuan terima serahan tangan atau resit Pos A.R. Berdaftar S.12 Akta 388)",
            "Kalendar kiraan tarikh serahan vs tarikh perbicaraan (mematuhi 10 hari bersih S.54 Akta 388 & had 150 hari S.19(2) Akta 281)",
            "Notis Pembatalan / Pindaan Perintah bertulis (jika membuka semula premis awal di bawah kuasa S.40(1)/S.37 Akta 388)",
        ],
        "perangkap_kesilapan": [
            "JANGAN anggap Akta Tafsiran 1948 dan Akta 388 sebagai dua akta berasingan — kedua-duanya telah disatukan dalam Akta Tafsiran 1948 dan 1967 [Akta 388].",
            "JANGAN petik Seksyen 47 Akta 388 untuk membatalkan perintah penutupan premis — Seksyen 47 ialah kuasa pelantikan/pemecatan pegawai; rujuk Seksyen 40(1), Seksyen 37 atau Seksyen 22.",
            "JANGAN kira '10 hari bersih' dengan memasukkan hari serahan atau hari bicara — di bawah S.54(1)(a) & prinsip clear days, kedua-duanya dikecualikan.",
            "JANGAN lupa semak Seksyen 59 Akta 388 apabila mendakwa kesalahan bertindih antara dua akta (cth: Akta 342 vs Akta 574).",
        ],
        "templat_ringkas": (
            "Rujukan Akta Tafsiran 1948 dan 1967 [Akta 388]: Kiraan tempoh masa & 10 hari bersih mematuhi S.54, serahan pos berdaftar mematuhi S.12, "
            "pembatalan/pindaan awal perintah merujuk kuasa S.40(1)/S.37 (serta S.22 bagi perundangan subsidiari), kes pra-pemansuhan terpelihara di bawah S.30, dan larangan hukuman berganda tertakluk kepada S.59 Akta 388."
        ),
    },
    {
        "id": "ak92_bidang_kuasa_mahkamah_majistret_sesyen",
        "akta_utama": "Akta 92",
        "tajuk": "Bidang Kuasa & Had Hukuman Mahkamah Majistret (S.85/87/88) vs Mahkamah Sesyen (S.63/64) di bawah Akta Mahkamah Rendah 1948 [Akta 92]",
        "keywords": [
            "akta 92",
            "akta mahkamah rendah",
            "subordinate courts act",
            "mahkamah majistret",
            "mahkamah sesyen",
            "majistret kelas pertama",
            "majistret kelas kedua",
            "had hukuman majistret",
            "bidang kuasa mahkamah",
            "seksyen 63",
            "seksyen 64",
            "seksyen 85",
            "seksyen 87",
            "seksyen 88",
            "denda melebihi 10000",
            "denda rm100000 majistret",
            "sesyen atau majistret",
        ],
        "negative_keywords": [],
        "incompatible_with": [],
        "keputusan_tindakan": "SEMAK KLAUSA NON-OBSTANTE AKTA KKM vs HAD S.87 AKTA 92 — Akta 852 (S.43), Akta 154 (S.23A) & Akta 342 (S.24A) beri kuasa penuh kepada Majistret Kelas Pertama; TETAPI AKTA 281 TIADA KLAUSA ITU (Rujuk Mahkamah Sesyen S.63/64 bagi kes S.13(1) > RM10,000)!",
        "sesuai_buka_ip": True,
        "alasan_keputusan": (
            "Di bawah Akta Mahkamah Rendah 1948 [Akta 92] (diperluaskan ke Sabah & Sarawak melalui P.U. (A) 357/1980 bagi Mahkamah Persekutuan):\n"
            "• MAHKAMAH MAJISTRET KELAS PERTAMA (S.85 & S.87(1) Akta 92): Boleh membicarakan kesalahan sehingga 10 tahun penjara, TETAPI had kuasa menjatuhkan hukuman biasa ialah penjara maks 5 tahun, denda maks RM10,000, sebatan maks 12 kali — MELAINKAN Akta khusus memberi peruntukan kuasa hukuman penuh (mengatasi had biasa Akta 92).\n"
            "• PERBANDINGAN KRITIKAL AKTA KKM:\n"
            "  (1) Akta 852 (S.43), Akta 154 (S.23A) & Akta 342 (S.24A pindaan Akta A1742): MEMPUNYAI peruntukan kuasa penuh tersebut — Mahkamah Majistret Kelas Pertama BOLEH menjatuhkan hukuman penuh melebihi RM10,000 (termasuk denda korporat RM100,000/RM300,000).\n"
            "  (2) Akta Makanan 1983 [Akta 281]: TIDAK MEMPUNYAI peruntukan kuasa penuh melebihi had Act 92! Oleh itu, bagi kesalahan berat Akta 281 (S.13(1) RM100k/10thn, S.13A(1) RM50k/8thn, S.13A(2) RM30k/5thn, S.13B(4) RM20k/5thn), jika pendakwaan memohon hukuman melebihi RM10,000 / 5 tahun (atau denda penuh S.13), IP WAJIB dirujuk kepada TPR untuk pendaftaran di MAHKAMAH SESYEN (S.63 & S.64 Akta 92 — boleh jatuhkan apa-apa hukuman sah selain hukuman mati) atau permohonan khas S.87(2) Akta 92!\n"
            "• MAHKAMAH MAJISTRET KELAS KEDUA (S.88 & S.89): Had amat terhad (penjara maks 6 bulan / denda maks RM1,000 sahaja) — elakkan mendaftar kes penguatkuasaan KKM utama di hadapan Majistret Kelas Kedua."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Penentuan Forum Mahkamah (Majistret Kelas Pertama vs Mahkamah Sesyen) bagi Kes Pendakwaan KKM",
                "seksyen_kesalahan": "Seksyen 63, 64 (Mahkamah Sesyen) & Seksyen 85, 87, 88 (Mahkamah Majistret) Akta 92",
                "seksyen_hukuman": "Bidang Kuasa Mahkamah Rendah (Akta 92 dibaca bersama S.43 Akta 852 / S.23A Akta 154 / S.24A Akta 342)",
                "hukuman_maksimum": "Majistret Kelas 1 (S.87(1)): 5 tahun / RM10,000 (kecuali ada klausa non-obstante) | Mahkamah Sesyen (S.64): Hukuman penuh statutori selain mati",
                "boleh_kompaun": "TIDAK BERKENAAN (Akta Bidang Kuasa Mahkamah)",
            },
        ],
        "sop_lapangan": [
            "Semak penalti maksimum kesalahan dalam draf Borang 114 sebelum memfailkan saman/pertuduhan di mahkamah.",
            "Bagi kes Akta 852 (S.43), Akta 154 (S.23A) & Akta 342 (S.24A): boleh difailkan di Mahkamah Majistret Kelas Pertama kerana akta memberi kuasa menjatuhkan hukuman penuh.",
            "Bagi kes berat Akta Makanan 1983 [Akta 281] (S.13(1), S.13A(1)/(2), S.13B(4)): rujuk IP kepada TPR (S.32A Akta 281) dengan syor pendaftaran di Mahkamah Sesyen (S.63 & S.64 Akta 92) supaya mahkamah tidak tersekat had RM10,000 / 5 tahun di bawah S.87(1) Akta 92.",
            "Bagi Sabah, Sarawak dan W.P. Labuan: pastikan tajuk Saman/Borang 114 menggunakan nama Mahkamah Majistret/Sesyen Persekutuan yang tepat (bukan 'Negeri-Negeri Tanah Melayu' dan bukan Mahkamah Anak Negeri).",
        ],
        "eksibit_wajib": [
            "Kertas Siasatan lengkap & Izin Mendakwa bertulis daripada TPR",
            "Draf Pertuduhan (Borang 114) & Saman (Borang 143 / S.111 KTJ) dengan nama forum mahkamah yang betul",
        ],
        "perangkap_kesilapan": [
            "JURANG BESAR AKTA 281: Mendaftarkan kes serius S.13(1) Akta 281 (RM100,000/10 tahun) di Mahkamah Majistret tanpa penyelarasan TPR/Mahkamah Sesyen menyebabkan Majistret tersekat pada had RM10,000 / 5 tahun di bawah S.87(1) Akta 92!",
            "JANGAN daftarkan kes penguatkuasaan KKM di hadapan Majistret Kelas Kedua (S.88/89 Akta 92 — had RM1,000 / 6 bulan sahaja).",
        ],
        "templat_ringkas": (
            "Semakan Bidang Kuasa Mahkamah [Akta 92]: Mahkamah Majistret Kelas Pertama (S.85/87) berkuasa penuh bagi Akta 852 (S.43), Akta 154 (S.23A) & Akta 342 (S.24A); "
            "manakala kes berat Akta 281 (S.13/13A/13B) yang memohon denda > RM10,000 hendaklah dirujuk kepada TPR untuk pendaftaran di Mahkamah Sesyen (S.63 & S.64 Akta 92)."
        ),
    },
    {
        "id": "ak344_bantuan_iringan_polis_operasi",
        "akta_utama": "Akta 344",
        "tajuk": "Permohonan Bantuan & Iringan Polis dalam Operasi KKM (S.20(3)(c) Akta Polis 1967 [Akta 344]) & Batasan S.90",
        "keywords": [
            "akta 344",
            "akta polis",
            "police act",
            "bantuan polis",
            "iringan polis",
            "iringi operasi",
            "operasi bersama polis",
            "polis wajib bantu",
            "seksyen 20(3)(c)",
            "seksyen 20 akta 344",
            "seksyen 90 akta 344",
            "halang polis",
            "kuasa polis",
        ],
        "negative_keywords": [],
        "incompatible_with": [],
        "keputusan_tindakan": "MOHON BANTUAN IRINGAN PDRM SECARA RASMI (S.20(3)(c) AKTA 344 & S.24 AKTA 154) — PPKP Tiada Kuasa Polis; S.90 Hanya Untuk Halangan Terhadap Pegawai Polis",
        "sesuai_buka_ip": False,
        "alasan_keputusan": (
            "Seksyen 20(3)(c) Akta Polis 1967 [Akta 344] secara nyata menetapkan antara tugas statutori pegawai polis adalah "
            "'membantu dalam melaksanakan mana-mana undang-undang berhubungan dengan hasil, eksais, KEBERSIHAN (sanitary), KUARANTIN (quarantine), imigresen dan pendaftaran'. "
            "Peruntukan ini menjadi jambatan undang-undang rasmi bagi PKD/PPKP memohon bantuan dan iringan keselamatan PDRM untuk operasi berisiko tinggi di bawah Akta 852, Akta 281, Akta 342 dan Akta 154 (melengkapi S.24 Akta 154).\n"
            "BATASAN KRITIKAL: PPKP TIDAK mempunyai kuasa pegawai polis di bawah Akta 344 (seperti kuasa tangkapan am, sekatan jalan raya S.26 atau menahan di bawah Akta Polis). "
            "Seksyen 90 Akta 344 (denda maks RM500 / 6 bulan) HANYA terpakai bagi perbuatan menghalang PEGAWAI POLIS, bukan PPKP — halangan terhadap PPKP sendiri tetap dirujuk ke seksyen halangan Akta KKM atau S.186/353 Kanun Keseksaan [Akta 574]."
        ),
        "cadangan_pertuduhan": [
            {
                "perihal": "Punca Kuasa Bantuan Polis dalam Operasi Kesihatan Awam (S.20(3)(c)) & Halangan Terhadap Pegawai Polis (S.90 — PDRM sahaja)",
                "seksyen_kesalahan": "Seksyen 20(3)(c) & Seksyen 90 Akta Polis 1967 [Akta 344]",
                "seksyen_hukuman": "Seksyen 90 Akta 344 (khusus halangan terhadap pegawai polis sahaja)",
                "hukuman_maksimum": "S.90 Akta 344: Denda tidak melebihi RM500.00 atau penjara tidak melebihi 6 bulan atau kedua-duanya (Bidang kuasa PDRM)",
                "boleh_kompaun": "TIDAK BOLEH KOMPAUN — Kuasa tindakan sepenuhnya oleh PDRM",
            },
        ],
        "sop_lapangan": [
            "Kenal pasti operasi berisiko tinggi lebih awal (cth: premis ingkar penutupan S.11/S.18, pesakit Tibi MDR agresif, sindiket vape/rokok haram, atau kawasan pernah berlaku halangan/ugutan).",
            "Keluarkan surat permohonan rasmi daripada Pegawai Kesihatan Daerah (PKD) kepada Ketua Polis Daerah (OCPD/KPD) memohon bantuan iringan anggota PDRM dengan memetik Seksyen 20(3)(c) Akta Polis 1967 [Akta 344] (serta S.24 Akta 154 jika operasi vektor).",
            "Adakan taklimat operasi bersama (joint briefing) sebelum gerak kerja bagi menyelaras peranan: PPKP mengendalikan pemeriksaan/sitaan/notis KKM, manakala PDRM mengawal keselamatan awam dan melaksanakan tangkapan jenayah jika berlaku kekecohan.",
            "Jika berlaku halangan semasa operasi bersama: halangan terhadap PPKP dirujuk ke S.186/S.353 Akta 574 (atau seksyen halangan Akta KKM), manakala halangan terhadap anggota polis ditangani PDRM di bawah S.90 Akta 344 / S.186 Akta 574.",
        ],
        "eksibit_wajib": [
            "Surat Permohonan Bantuan Iringan Polis daripada PKD kepada OCPD/KPD (memetik S.20(3)(c) Akta 344)",
            "Rekod kehadiran / nama & no. badan anggota PDRM yang mengiringi operasi dalam Diari Siasatan PPKP",
            "Laporan Polis S.107 KTJ (jika berlaku insiden kekecohan atau halangan semasa operasi)",
        ],
        "perangkap_kesilapan": [
            "JANGAN sesekali menyangka PPKP boleh menggunakan kuasa polis di bawah Akta 344 — Akta 344 hanya memberi kuasa kepada pegawai polis yang dilantik di bawahnya.",
            "JANGAN petik Seksyen 90 Akta 344 jika mangsa halangan ialah PPKP; S.90 hanya melindungi pegawai polis yang sedang bertugas.",
        ],
        "templat_ringkas": (
            "Permohonan Bantuan & Iringan PDRM (S.20(3)(c) Akta Polis 1967 [Akta 344]): PKD memohon bantuan anggota PDRM bagi mengiringi operasi penguatkuasaan "
            "undang-undang kebersihan/kuarantin/kesihatan awam KKM di lokasi berisiko tinggi selaras kewajipan statutori di bawah Seksyen 20(3)(c) Akta 344."
        ),
    },
]


class _AdvisorChargeItemSchema(BaseModel):
    perihal: str = Field(...)
    seksyen_kesalahan: str = Field(...)
    seksyen_hukuman: str = Field(...)
    hukuman_maksimum: str = Field(...)
    boleh_kompaun: str = Field(...)


class _AdvisorLLMSchema(BaseModel):
    status_kesalahan: Optional[str] = None
    akta_disyorkan: Optional[str] = None
    tajuk_nasihat: str = Field(...)
    ringkasan_keputusan: Optional[str] = Field(
        default=None,
        description=(
            "WAJIB Direct-Answer First: ayat pertama mesti terus menjawab soalan spesifik pegawai dengan kata putus "
            "'BOLEH ...' / 'TIDAK BOLEH ...' / 'WAJIB ...' / 'TIADA KESALAHAN ...' beserta seksyen tepat & syarat utama, tanpa syarahan umum."
        ),
    )
    keputusan_tindakan: str = Field(
        ...,
        description=(
            "Keputusan tegas 1-2 ayat terus menjawab soalan spesifik pegawai secara Direct-Answer First "
            "('BOLEH ...' / 'TIDAK BOLEH ...' / 'WAJIB ...' beserta seksyen tepat & syarat utama)."
        ),
    )
    sesuai_buka_ip: bool = Field(...)
    alasan_keputusan: str = Field(
        ...,
        description=(
            "Ayat pertama wajib menyokong terus jawapan langsung dengan seksyen/peraturan tepat dan syarat utama kes "
            "dalam Bahasa Melayu harian pejabat/lapangan KKM yang ringkas dan mudah difahami; elakkan pengenalan panjang, bahasa sastera/aras tinggi, atau istilah IT."
        ),
    )
    sebab_tidak_menyalahi: Optional[str] = None
    langkah_susulan_ppkp: List[str] = Field(default_factory=list)
    cadangan_pertuduhan: List[_AdvisorChargeItemSchema] = Field(default_factory=list)
    sop_lapangan: List[str] = Field(default_factory=list)
    eksibit_wajib: List[str] = Field(default_factory=list)
    perangkap_kesilapan: List[str] = Field(default_factory=list)
    templat_ringkas: str = Field(...)
    nota_pindaan: Optional[str] = None
    jawapan_4_lapisan_sop: Optional[str] = None


class UIPAdvisorService:
    """Enjin Penasihat Undang-Undang & Prosedur Lapangan UIP KKM."""

    MIN_SCENARIO_SCORE = 2.5

    _GENERIC_SCENARIO_STOPWORDS = {
        "kedai", "runcit", "serbaneka", "premis", "jual", "beli",
        "orang", "lelaki", "buat", "ada", "di", "dalam", "tidak", "tak",
    }

    _AKTA_852_SUBJECT_RE = re.compile(
        r"(?<!\w)(?:852|rokok|vape|pod|tembakau|nikotin|shisha|cerut|merokok|hisap|"
        r"kabinet|tanda\s+larangan|papan\s+tanda|kod\s+qr|ashtray|bekas\s+abu|"
        r"obd|bawah\s+18|bawah\s+umur|257/2024|258/2024|259/2024|260/2024)(?!\w)",
        re.IGNORECASE,
    )

    _NO_OFFENCE_SCENARIO_IDS = {
        "ak852_s17_unsur_tidak_terpenuhi",
        "ak852_obd_kerja_jual_rokok",
        "ak281_lesen_pbt_vs_fosim",
        "ak342_covid_positif_tempat_kerja",
        "ak342_tibi_smear_negatif_enggan_mula",
        "ak342_tibi_kontak_ingkar_s15",
        "ak342_tibi_halang_enggan_maklumat_s22",
        "ak342_tibi_cicir_kuarantin_s14",
        "ak_silang_agensi_kacau_ganggu_racun",
        "unindexed_statute_guard",
    }

    _gp_tibi_2026_cache: Optional[Dict[str, Any]] = None

    @classmethod
    def _get_gp_tibi_2026_context(cls, question: str) -> str:
        """Memuatkan rujukan rasmi GP Tibi 2026 (SP KPK Bil. 28/2026) apabila soalan menyentuh Tibi / TB / TBIS."""
        q_low = (question or "").lower()
        if not re.search(
            r"\b(?:tibi|tuberkulosis|tb|ptb|tbis|mdr-tb|dot|vot|ntbr|cicir\s+rawatan|stesen\s+kuarantin|"
            r"kontak\s+tibi|kontak\s+rapat|perintah\s+pemerhatian|flow\s+paper|pekeliling\s+28/2026|"
            r"s\.?21b|s\.?21c|21b|21c|22\(c\)|22\(d\)|seksyen\s+87|igra|tst|kluster\s+tibi)\b",
            q_low,
        ):
            return ""
        if cls._gp_tibi_2026_cache is None:
            try:
                p = Path(__file__).resolve().parents[2] / "data" / "rujukan" / "gp_tibi_2026_knowledge.json"
                cls._gp_tibi_2026_cache = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            except Exception:
                cls._gp_tibi_2026_cache = {}
        data = cls._gp_tibi_2026_cache or {}
        if not data:
            return ""
        meta = data.get("metadata") or {}
        return "\n".join([
            f"SUMBER RASMI: {meta.get('title', 'Garis Panduan Pengendalian Tibi 2026')} — {meta.get('pekeliling_rujukan', 'SP KPK Bil. 28/2026')} (ISBN {meta.get('isbn', '978-629-94358-5-3')})",
            "- NOTIFIKASI & PENDAFTARAN KES (8 HARI): Input notifikasi (CDCIS eNotifikasi / Borang Notis, S.10) 24 jam → Verifikasi & daftar notifikasi 3 hari (lokaliti: 1. alamat semasa, 2. pusat rawatan, 3. lokaliti pendedahan) → Siasatan lapangan (TBIS 10A-3 & Diari Siasatan) 3 hari → Sokong & lulus daftar kes 1 hari.",
            "- DEFINISI KONTAK RAPAT: Kongsi ruang udara ≥8 jam seminggu (kumulatif) dlm 3 bulan sebelum rawatan/onset (6 kategori: Serumah, Institusi, Tempat Kerja, Sosial, Keluarga, Perjalanan [2 baris depan/belakang atau radius 2m]).",
            "- SLA KONTAK SERUMAH (21 HARI) / LAIN-LAIN (27 HARI): TBIS 10C-1 (24 jam / 5 hari) → Hadir PR (3 hari / 5 hari) → TBIS 10D-1 (24 jam) → PPKP kesan & serah Perintah S.15 (Lampiran 14, tempoh hadir 3 hari) → TBIS 10D-2 → Flow Paper ke UIPD (3 hari, Lampiran 17(i) 7 item) → UIPD IP Izin Kompaun TPR (7 hari, S.25 / P.U.(A) 139/2025). Masih ingkar bayar kompaun → Perintah S.15 ke-2 → Izin Dakwa S.23. S.87 AMR 1948: mahkamah TIDAK mengeluarkan perintah saringan kontak.",
            "- SUSULAN KONTAK 2 TAHUN (4 KALI): 0, 3, 9, 21 bulan (TST negatif: teruskan 2 tahun; IGRA negatif: boleh didiscaj).",
            "- CICIR RAWATAN (≥1 DOS, LAMPIRAN 10): Hari 1 telefon → Hari 2 lawatan rumah → Hari 3 TBIS 10D-1 → Hari 4–7 Notis Peringatan Hadir → Hari 7 TBIS 10D-2 → Hari 7–10 Perintah Hadir Stesen Kuarantin S.14 (3 hari; bantuan polis S.5) → jika ingkar, aduan UIPD S.22(b). Discaj wad kuarantin wajib bincang PKD & hantar TBIS 10F. Pengesanan mingguan 8 minggu (TBIS 10D ke-3..8) + LHDN/JPN/JPJ/Imigresen + polis; PATI maklum Imigresen (Akta 155).",
            "- KUASA & KESALAHAN AKTA 342 (AKTA A1742): S.21B (kuasa siasatan KTJ Akta 593), S.21C (kuasa minta maklumat), S.22(a) halang tanpa kekerasan (TIDAK boleh kompaun → IP Izin Dakwa + Surat Sebut Awal; kasar/cedera → S.186 KK serah PDRM), S.22(b) ingkar perintah S.14/S.15 (kompaun dgn izin TPR di bawah P.U.(A) 139/2025; cicir S.14 disyor IP terus), S.22(c) enggan beri maklumat (Izin Kompaun TPR), S.22(d) maklumat palsu (item (f) P.U.(A) 139/2025 — amalan UIP syor IP Izin Dakwa S.23), S.24(a) maks RM10,000/2 tahun, S.24(b) syarikat RM100,000, S.24A Mahkamah Majistret Kelas Pertama.",
            "- STRATIFIKASI ZON BEBAN (BAB 11): Matriks A (Zon 1 ≥150, Zon 2 100–<150, Zon 3 50–<100, Zon 4 10–<50, Zon 5 <10 per 100,000) & Matriks B Setting Khusus (Rutin / Diperkukuh ≥2 kes dlm 12 bln / Intensif ≥2 kes berkait epidemiologi).",
        ])

    def __init__(self, router: UIPModelRouter, db: Optional[Any] = None) -> None:
        self.router = router
        self.db = db
        self._consult_cache: Dict[str, Dict[str, Any]] = {}
        self._consult_cache_lock = threading.RLock()

    def clear_cache(self) -> None:
        """Mengosongkan cache konsultasi apabila tetapan atau kunci API diubah."""
        with self._consult_cache_lock:
            self._consult_cache.clear()
        try:
            from backend.services.sop_brain import get_sop_brain

            get_sop_brain().refresh_client()
        except Exception:
            pass

    @staticmethod
    def _resolve_followup_question(
        question: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
    ) -> tuple[str, str]:
        """Gabungkan konteks pusingan terdahulu apabila soalan adalah susulan ringkas / merujuk kes tadi.

        Mengembalikan `(effective_search_question, compact_history_block)`.
        """
        q_clean = (question or "").strip()
        if not conversation_history or not isinstance(conversation_history, list):
            return q_clean, ""

        valid_turns: List[Dict[str, str]] = []
        for item in conversation_history[-6:]:
            if not isinstance(item, dict):
                continue
            q_turn = str(item.get("question") or "").strip()
            a_turn = str(item.get("answer") or "").strip()
            if q_turn or a_turn:
                if q_turn:
                    valid_turns.append({"role": "user", "content": q_turn[:500]})
                if a_turn:
                    valid_turns.append({"role": "assistant", "content": a_turn[:500]})
                continue
            role = str(item.get("role") or "user").strip().lower()
            content = str(item.get("content") or "").strip()
            if content:
                valid_turns.append({"role": role, "content": content[:500]})
        if not valid_turns:
            return q_clean, ""

        history_lines = [
            f"- {'PPKP' if t['role'] == 'user' else 'Pakar UIP'}: {t['content']}"
            for t in valid_turns[-4:]
        ]
        history_block = "KONTEKS PERBUALAN TERDAHULU (SUSULAN):\n" + "\n".join(history_lines)

        q_low = q_clean.lower()
        is_anaphoric_followup = (
            len(q_clean.split()) <= 14
            or bool(
                re.search(
                    r"\b(?:kalau|jika|macam\s+mana|bagaimana\s+pula|borang\s+apa|lampiran\s+apa|"
                    r"seksyen\s+mana|akta\s+mana|kes\s+tadi|kes\s+itu|kes\s+tu|situasi\s+tadi|"
                    r"oks\s+(?:tu|itu|tersebut|enggan|tak\s+bayar|tidak\s+bayar|mengaku)|"
                    r"kalau\s+dia|berapa\s+hari|tempohnya|kompaunnya|hukumannya)\b",
                    q_low,
                )
            )
        )
        if not is_anaphoric_followup:
            return q_clean, history_block

        last_user_turns = [t["content"] for t in valid_turns if t["role"] == "user"]
        last_assistant_turns = [t["content"] for t in valid_turns if t["role"] != "user"]
        ctx_parts: List[str] = []
        if last_user_turns:
            ctx_parts.append(f"Kes sebelum ini: {last_user_turns[-1][:260]}")
        if last_assistant_turns:
            ctx_parts.append(f"Ringkasan jawapan terdahulu: {last_assistant_turns[-1][:220]}")
        if ctx_parts:
            combined = f"{q_clean} ({' | '.join(ctx_parts)})"
            return combined, history_block
        return q_clean, history_block

    @staticmethod
    def _attach_sop_brain_metadata(
        result: Dict[str, Any],
        effective_question: str,
        grounding: Optional[Dict[str, Any]] = None,
        *,
        sop_brain: Any = None,
        sop_route: Any = None,
        sop_route_mode: str = "deterministic",
    ) -> None:
        """Memastikan sop_routing, sop_references & nota_pindaan sentiasa dilampirkan pada SEMUA laluan respons."""
        if sop_brain is None:
            try:
                from backend.services.sop_brain import get_sop_brain

                sop_brain = get_sop_brain()
            except Exception:
                sop_brain = None

        if sop_brain is None:
            result.setdefault("sop_routing", None)
            result.setdefault("sop_references", [])
            return

        if sop_route is None:
            try:
                sop_route = sop_brain.route_question_deterministic(effective_question)
                sop_route_mode = "deterministic"
            except Exception:
                result.setdefault("sop_routing", None)
                result.setdefault("sop_references", [])
                return

        sop_refs = sop_brain.get_sop_summaries(sop_route.selected_sop_ids)
        if not result.get("sop_routing"):
            result["sop_routing"] = {
                **sop_route.model_dump(),
                "mode": sop_route_mode,
            }
        if not result.get("sop_references"):
            result["sop_references"] = sop_refs

        if not result.get("nota_pindaan"):
            amend_dirs = (grounding or {}).get("amendment_directives") or []
            if sop_route.melibatkan_akta_852:
                result["nota_pindaan"] = (
                    "[NOTA PINDAAN] PPKHT 2004 dan Notis Seksyen 32B Akta Makanan 1983 bagi kes produk merokok/vape "
                    "telah DIMANSUHKAN mulai 1 Oktober 2024 dan digantikan oleh Akta 852. Sila rujuk teks Akta 852 terkini "
                    "serta SOP khusus Akta 852 (UIP-AKPMDKA-01-24 hingga 08-24) dan SOP UMUM yang berkaitan."
                )
            elif amend_dirs:
                result["nota_pindaan"] = f"[NOTA PINDAAN] {' | '.join(amend_dirs)}"
            elif sop_route.amaran_statut_mansuh:
                result["nota_pindaan"] = f"[NOTA PINDAAN] {sop_route.amaran_statut_mansuh}"

    def consult_sop_brain(
        self,
        question: str,
        akta_hint: str = "Semua",
        guna_cache: Optional[bool] = None,
        conversation_history: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """Laluan terus Dual Knowledge Store (Otak SOP KKM 2024 + Statut AGC Verbatim, `temperature=0.0`)."""
        from backend.services.sop_brain import (
            build_statutory_context_for_question,
            get_sop_brain,
        )

        brain = get_sop_brain()
        contextual_q, history_block = self._resolve_followup_question(question, conversation_history)
        redacted = self.router.redactor.redact(contextual_q, use_ollama=False)
        safe_q = redacted.redacted_text
        safe_history = (
            self.router.redactor.redact(history_block, use_ollama=False).redacted_text
            if history_block
            else ""
        )
        konteks_statut = build_statutory_context_for_question(safe_q, akta_hint=akta_hint)
        if safe_history:
            konteks_statut = f"{safe_history}\n\n{konteks_statut}".strip()

        if not brain.has_api_key:
            route = brain.route_question_deterministic(safe_q)
            return {
                "jawapan": (
                    "Bantuan Semakan Mendalam AI belum diaktifkan buat masa ini. "
                    "Rujukan SOP aktif di bawah dipadankan secara automatik daripada 33 SOP Penguatkuasaan KKM 2024 yang berkuat kuasa."
                ),
                "routing": route.model_dump(),
                "sop_references": brain.get_sop_summaries(route.selected_sop_ids),
                "mod": "deterministic_router_only",
                "model_used": "penghala-deterministik-sop-2024",
                "statut_disuntik": bool(konteks_statut),
            }

        hasil = brain.tanya_pakar_uip(
            soalan=safe_q,
            konteks_statut_tambahan=konteks_statut,
            guna_cache=guna_cache,
            akta_hint=akta_hint,
        )
        hasil["jawapan"] = self.router.redactor.rehydrate(
            str(hasil.get("jawapan") or ""),
            redacted.token_map,
        )
        return hasil

    def list_scenarios(self) -> List[Dict[str, Any]]:
        return [
            {
                "id": s["id"],
                "akta_utama": s["akta_utama"],
                "tajuk": s["tajuk"],
                "keputusan_tindakan": s["keputusan_tindakan"],
                "sesuai_buka_ip": s["sesuai_buka_ip"],
                "cadangan_pertuduhan": s["cadangan_pertuduhan"],
            }
            for s in UIP_SCENARIO_LIBRARY
        ]

    @staticmethod
    def _kw_in_text(kw: str, text_low: str) -> bool:
        """Padanan kata kunci bersempadan perkataan agar subkata seperti 'tb' tidak padan dalam 'ptb'."""
        if not kw:
            return False
        return bool(re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", text_low))

    @classmethod
    def _score_scenario(
        cls,
        scenario: Dict[str, Any],
        q_low: str,
        akta_hint: str = "Semua",
    ) -> tuple[float, float, int, List[str]]:
        """Mengira skor senario menggunakan padanan frasa terpanjang, tapis stop-word generik & penalti kata kunci negatif."""
        sc_id = str(scenario.get("id") or "")
        if sc_id.startswith("ak852_") and not cls._AKTA_852_SUBJECT_RE.search(q_low):
            return 0.0, 0.0, 0, []

        high_signal_short = {"slpm", "fosim", "lalat", "tikus", "lipas", "vape", "rokok", "obd", "tifoid", "aedes", "hfmd", "tibi", "covid", "mja", "pbt", "masjid", "surau"}
        matched_kws: List[str] = []
        kw_score = 0.0
        for kw in sorted(scenario.get("keywords", []), key=len, reverse=True):
            kw_low = kw.lower()
            kw_tokens = re.findall(r"[a-z0-9]+", kw_low)
            if kw_tokens and all(tok in cls._GENERIC_SCENARIO_STOPWORDS for tok in kw_tokens):
                continue
            if any(kw_low in prev for prev in matched_kws):
                continue
            if cls._kw_in_text(kw_low, q_low):
                matched_kws.append(kw_low)
                if " " in kw_low:
                    kw_score += 3.2
                elif len(kw_low) > 5 or kw_low in high_signal_short:
                    kw_score += 2.2
                else:
                    kw_score += 1.2

        neg_hits = sum(
            1 for nkw in scenario.get("negative_keywords", []) if cls._kw_in_text(nkw.lower(), q_low)
        )
        net_kw_score = kw_score - (neg_hits * 6.0)
        act_bonus = (
            0.8
            if (akta_hint and akta_hint != "Semua" and akta_hint in str(scenario.get("akta_utama", "")))
            else 0.0
        )
        return net_kw_score + act_bonus, net_kw_score, neg_hits, matched_kws

    @staticmethod
    def _canonicalize_akta_code(raw_act: str, fallback: str) -> str:
        low = (raw_act or "").strip().lower()
        if not low:
            return fallback
        if "342" in low or "penyakit berjangkit" in low or "apppb" in low:
            return "Akta 342"
        if "852" in low or "produk merokok" in low:
            return "Akta 852"
        if "281" in low or "akta makanan" in low or "ppkm" in low or "ppm 1985" in low:
            return "Akta 281"
        if "154" in low or "serangga pembawa penyakit" in low:
            return "Akta 154"
        if "593" in low or "tatacara jenayah" in low or "criminal procedure" in low or re.search(r"\b(?:ktj|cpc)\b", low):
            return "Akta 593"
        if "574" in low or "kanun keseksaan" in low or "penal code" in low:
            return "Akta 574"
        if "344" in low or "akta polis" in low or "police act" in low:
            return "Akta 344"
        if "388" in low or "akta tafsiran" in low or "tafsiran 1948" in low or "interpretation act" in low:
            return "Akta 388"
        if re.search(r"\b(?:akta|act)\s*92\b", low) or "mahkamah rendah" in low or "subordinate courts" in low:
            return "Akta 92"
        if re.search(r"\b(?:akta|act)\s*56\b", low) or "akta keterangan" in low or "evidence act" in low:
            return "Akta 56"
        if "611" in low or "kanak-kanak" in low or "child act" in low:
            return "Akta 611"
        m = re.search(r"akta\s+(\d+)", low)
        if m:
            return f"Akta {m.group(1)}"
        return raw_act.strip()

    @staticmethod
    def _format_section_label(section: str, akta_code: str) -> str:
        """Mengelakkan pengulangan seperti 'Seksyen 48 Akta 852 (Akta 852)'."""
        clean_sec = (section or "").strip()
        clean_act = (akta_code or "").strip()
        if not clean_act or clean_act.lower() in clean_sec.lower():
            return clean_sec or clean_act
        return f"{clean_sec} ({clean_act})"

    @staticmethod
    def _enforcement_power_for_act(akta_code: str) -> str:
        low = (akta_code or "").lower()
        if "852" in low:
            return "Kad Kuasa S.24(2), Pemeriksaan/Siasatan S.25–S.30, Sitaan S.35–S.36, Notis S.47 & Kompaun S.48 Akta 852"
        if "281" in low or "ppkm" in low or "ppm" in low:
            return "Kuasa Pemeriksaan & Sitaan S.4, Penutupan Premis S.11, Notis S.32B & Kompaun S.33 Akta Makanan 1983 [Akta 281]"
        if "154" in low:
            return "Kuasa Pemeriksaan S.3/S.5, Perintah Pembersihan/Penutupan S.8(1), Bantuan Polis S.24 & Kompaun S.25 Akta 154"
        if "342" in low or "apppb" in low:
            return "Kuasa Pemeriksaan S.14/S.14A(1)/S.15(1), Pembasmian Kuman & Penutupan S.18(1)(c)&(d), serta Kompaun S.25 (Pindaan Akta A1742)"
        if "593" in low or "ktj" in low:
            return "Tatacara Siasatan & Pendakwaan KTJ [Akta 593]: Laporan Polis S.107, OTI S.108(2), Rakaman S.112, Diari S.119, Penzahiran S.51A, Pertuduhan S.152–163, Kimia S.399 & Pelupusan S.407/407A"
        if "574" in low or "kanun keseksaan" in low:
            return "BIDANG KUASA PDRM & TPR SAHAJA — PPKP disifatkan penjawat awam (S.21 Akta 574) dan WAJIB buat Laporan Polis S.107 KTJ (TIADA kuasa kompaun/siasatan Akta 574 oleh PPKP)"
        if "344" in low or "polis" in low:
            return "Permohonan Bantuan & Iringan Polis Operasi Kesihatan Awam (S.20(3)(c) Akta Polis 1967 [Akta 344]) — Kuasa polis & S.90 adalah bidang kuasa PDRM sahaja"
        if "388" in low or "tafsiran" in low:
            return "Kaedah Tafsiran & Pengiraan Masa Statutori (S.3, S.12, S.17A, S.22, S.30, S.37, S.40(1), S.54 & S.59 Akta Tafsiran 1948 dan 1967 [Akta 388])"
        if re.search(r"\b(?:akta|act)\s*92\b", low) or "mahkamah rendah" in low:
            return "Bidang Kuasa Mahkamah Majistret (S.85/87/88) & Mahkamah Sesyen (S.63/64) di bawah Akta Mahkamah Rendah 1948 [Akta 92]"
        if re.search(r"\b(?:akta|act)\s*56\b", low) or "keterangan" in low:
            return "Kebolehterimaan Keterangan & Dokumen Digital S.90A–90C, S.73AA & S.114A Akta Keterangan 1950 [Akta 56]"
        if "611" in low or "kanak-kanak" in low:
            return "Perlindungan Identiti S.15 & Tatacara Mahkamah Bagi Kanak-Kanak S.83 & S.91 Akta Kanak-Kanak 2001 [Akta 611]"
        return f"Kuasa pemeriksaan & penguatkuasaan di bawah {akta_code or 'Akta Kesihatan Awam KKM'}"

    @classmethod
    def _enrich_two_branch_structure(
        cls,
        result: Dict[str, Any],
        question: str,
        *,
        is_fallback: bool = False,
    ) -> Dict[str, Any]:
        """Memastikan setiap respons Tanya Pakar UIP dikelaskan tegas kepada TIADA_KESALAHAN atau ADA_KESALAHAN."""
        q_low = (question or "").lower()
        sc_id = str(result.get("scenario_id") or "")
        akta_code = str(result.get("akta_disyorkan") or "Akta KKM")
        keputusan_up = str(result.get("keputusan_tindakan") or "").upper()
        explicit_status = str(result.get("status_kesalahan") or "").strip().upper()
        elem_evals = result.get("element_evaluations") or []
        blocked_evals = [
            ev for ev in elem_evals
            if isinstance(ev, dict) and bool(ev.get("action_blocked"))
        ]
        any_blocked = bool(blocked_evals)

        if any_blocked:
            status_kesalahan = "TIADA_KESALAHAN"
        elif explicit_status in ("TIADA_KESALAHAN", "ADA_KESALAHAN"):
            status_kesalahan = explicit_status
        elif (
            sc_id in cls._NO_OFFENCE_SCENARIO_IDS
            or any(
                k in keputusan_up
                for k in (
                    "TIADA KESALAHAN",
                    "BUKAN KESALAHAN",
                    "DITOLAK / TIADA TINDAKAN",
                    "TIDAK BOLEH KOMPAUN SERTA-MERTA",
                    "AKTA BELUM DIINDEKS",
                )
            )
        ):
            status_kesalahan = "TIADA_KESALAHAN"
        else:
            status_kesalahan = "ADA_KESALAHAN"

        result["status_kesalahan"] = status_kesalahan
        result["is_fallback_response"] = bool(
            is_fallback or sc_id in ("rag_custom_query", "unindexed_statute_guard")
        )

        # Apabila perangkap pengecualian (action_blocked) menukar templat ADA_KESALAHAN kepada TIADA_KESALAHAN,
        # kosongkan pertuduhan & selaraskan tajuk/ringkasan/sebab supaya 100% bebas percanggahan!
        if any_blocked:
            trap_notes = [
                str(ev.get("trap_triggered") or "").strip()
                for ev in blocked_evals
                if str(ev.get("trap_triggered") or "").strip()
            ]
            unmet_notes = [
                str(el.get("notes") or "").strip()
                for ev in blocked_evals
                for el in (ev.get("element_evaluations") or [])
                if isinstance(el, dict) and str(el.get("status") or "").upper() == "TIDAK TERPENUHI"
                and str(el.get("notes") or "").strip()
            ]
            combined_trap_reason = " ".join(dict.fromkeys(trap_notes + unmet_notes)).strip()
            result["cadangan_pertuduhan"] = []
            result["sesuai_buka_ip"] = False
            if combined_trap_reason and sc_id not in cls._NO_OFFENCE_SCENARIO_IDS:
                act_upper = akta_code.upper()
                result["tajuk_nasihat"] = f"TIADA KESALAHAN DI BAWAH {act_upper}"
                result["keputusan_tindakan"] = f"TIADA KESALAHAN DI BAWAH {act_upper} — Jangan keluarkan notis kompaun atau buka IP bagi fakta ini."
                result["ringkasan_keputusan"] = f"Tiada kesalahan terbentuk berdasarkan fakta kes ini. {trap_notes[0] if trap_notes else combined_trap_reason}"
                result["sebab_tidak_menyalahi"] = combined_trap_reason
                result["alasan_keputusan"] = combined_trap_reason

        # Ringkasan keputusan 1-2 baris yang tegas & bahasa kerja PPKP
        if not str(result.get("ringkasan_keputusan") or "").strip():
            raw_kep = str(result.get("keputusan_tindakan") or "").strip()
            result["ringkasan_keputusan"] = raw_kep

        if status_kesalahan == "TIADA_KESALAHAN":
            # Pastikan sebab & langkah susulan sentiasa lengkap serta tiada pertuduhan aktif
            if not str(result.get("sebab_tidak_menyalahi") or "").strip():
                result["sebab_tidak_menyalahi"] = str(result.get("alasan_keputusan") or "").strip()
            if not result.get("langkah_susulan_ppkp"):
                result["langkah_susulan_ppkp"] = list(result.get("sop_lapangan") or [])
            result["punca_kuasa"] = None
        else:
            # Cabang B (ADA_KESALAHAN): bina objek Punca Kuasa yang jelas di bahagian atas
            charges = result.get("cadangan_pertuduhan") or []
            primary = charges[0] if charges and isinstance(charges[0], dict) else {}
            comp_txt = str(primary.get("boleh_kompaun") or "").strip()
            comp_low = comp_txt.lower()
            is_comp_flag = bool(
                comp_txt
                and (
                    "boleh kompaun" in comp_low
                    or "boleh dikompaun" in comp_low
                    or "kompaun rm" in comp_low
                )
            ) and not any(
                neg in comp_low
                for neg in ("tidak boleh kompaun", "tidak boleh dikompaun", "tiada kompaun", "tidak disyorkan kompaun")
            )
            obd_ctx = (
                f"{q_low} "
                f"{str(primary.get('seksyen_kesalahan') or '').lower()} "
                f"{str(result.get('tajuk_nasihat') or '').lower()}"
            )
            has_obd_minor = (
                sc_id not in ("ak852_obd_kerja_jual_rokok", "ak281_lesen_pbt_vs_fosim")
                and any(
                    k in obd_ctx
                    for k in ("pelajar", "budak", "murid", "obd", "bawah 18", "bawah umur", "remaja", "17(1)", "13(3)", "13(1)", "kanak-kanak", "15 tahun", "16 tahun", "17 tahun")
                )
                and not any(
                    adult_only in obd_ctx
                    for adult_only in ("dewasa merokok", "orang dewasa", "pengusaha taska", "pemilik taska", "kedai keluarga", "pengawal keselamatan")
                )
            )
            peringatan_611 = (
                "Peringatan Akta Kanak-Kanak 2001 [Akta 611]: Kes ini melibatkan kanak-kanak / pelajar bawah 18 tahun (OBD). "
                "Wajib maklumkan ibu bapa atau penjaga, lindungi identiti/privasi kanak-kanak (Seksyen 15 Akta 611), "
                "dan patuhi tatacara Mahkamah Bagi Kanak-Kanak (Seksyen 83 Akta 611) sekiranya kes dirujuk ke mahkamah."
                if has_obd_minor
                else None
            )
            result["punca_kuasa"] = {
                "akta": akta_code,
                "seksyen_kesalahan": str(primary.get("seksyen_kesalahan") or akta_code),
                "seksyen_hukuman": str(primary.get("seksyen_hukuman") or "-"),
                "had_hukuman": str(primary.get("hukuman_maksimum") or "-"),
                "status_kompaun": comp_txt or ("Boleh Kompaun" if is_comp_flag else "Terus Mahkamah (Buka IP)"),
                "boleh_kompaun_flag": is_comp_flag,
                "kuasa_penguatkuasaan": cls._enforcement_power_for_act(akta_code),
                "peringatan_akta_611": peringatan_611,
            }
            result.setdefault("sebab_tidak_menyalahi", "")
            result.setdefault("langkah_susulan_ppkp", [])

        return result

    @staticmethod
    def _extract_sop_steps_and_exhibits(
        sop_brain: Optional[Any],
        sop_route: Optional[Any],
    ) -> tuple[List[str], List[str]]:
        """Mengekstrak langkah kerja sebenar (`fasa_kerja`) dan lampiran daripada 33 SOP berstruktur KKM 2024."""
        steps: List[str] = []
        lampiran: List[str] = []
        if sop_brain is None or sop_route is None:
            return steps, lampiran
        for sid in (getattr(sop_route, "selected_sop_ids", None) or [])[:2]:
            try:
                detail = sop_brain.get_sop_markdown(str(sid)) or {}
                structured = detail.get("structured")
                if not isinstance(structured, dict):
                    continue
                pdf_page = str(structured.get("muka_surat_pdf") or "").strip()
                pg_tag = f" (m.s. {pdf_page})" if pdf_page else ""
                for fase in (structured.get("fasa_kerja") or [])[:2]:
                    if not isinstance(fase, dict):
                        continue
                    for st in (fase.get("langkah") or [])[:3]:
                        if not isinstance(st, dict):
                            continue
                        ringkas = str(st.get("ringkas") or "").strip()
                        tindakan = [str(t).strip() for t in (st.get("tindakan") or []) if str(t).strip()]
                        body_txt = ringkas or (tindakan[0] if tindakan else "")
                        if body_txt:
                            steps.append(f"[{sid}{pg_tag}] {body_txt}")
                        if len(steps) >= 5:
                            break
                    if len(steps) >= 5:
                        break
                for lamp in (structured.get("lampiran") or [])[:4]:
                    if not isinstance(lamp, dict):
                        continue
                    kod = str(lamp.get("kod") or "").strip()
                    tajuk_l = str(lamp.get("tajuk") or "").strip()
                    if tajuk_l:
                        lampiran.append(f"{kod + ': ' if kod else ''}{tajuk_l} [{sid}]")
            except Exception:
                continue
        return steps, lampiran

    @classmethod
    def _build_rag_fallback_scenario(
        cls,
        question: str,
        akta_hint: str,
        rag_hits: List[Any],
        offence_doc_ids: Optional[set[str]] = None,
        candidate_offences: Optional[List[Dict[str, Any]]] = None,
        strict_safe_fallback: bool = False,
        sop_brain: Optional[Any] = None,
        sop_route: Optional[Any] = None,
        agent_summary: str = "",
        element_evals: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Templat rujukan berstruktur penuh berasaskan RAG statutori (108 Kesalahan + 33 SOP 2024 + Verbatim AGC)."""
        q_low = (question or "").lower()
        is_procedural_query = any(
            k in q_low
            for k in (
                "akta 593", "ktj", "cpc", "107", "108", "112", "113", "119", "152", "163", "376", "377", "399", "407", "51a",
                "akta 56", "90a", "114a", "73aa", "akta 611", "kanak-kanak 2001",
                "akta 388", "akta tafsiran", "tafsiran 1948", "hari bersih", "pos berdaftar", "pemansuhan", "hukuman berganda",
                "akta 92", "mahkamah rendah", "mahkamah majistret", "mahkamah sesyen", "had hukuman",
                "akta 344", "akta polis", "bantuan polis", "iringan polis",
                "rakaman percakapan", "diari siasatan", "sijil 90a", "izin mendakwa", "pelupusan barang", "waran",
            )
        )

        # Tapis keluar Seksyen 1 / Seksyen 2 (Tafsiran/Tajuk Ringkas) kecuali bagi Akta Tafsiran [Akta 388]
        def _is_def_chunk(chunk: Any) -> bool:
            if str(getattr(chunk, "akta_code", "") or "") == "Akta 388":
                return False
            sec_low = str(getattr(chunk, "section", "") or "").lower()
            if any(m in sec_low for m in ("tafsiran", "tajuk ringkas", "permulaan kuat kuasa", "interpretation", "short title")):
                return True
            if re.match(r"^(?:seksyen|section)\s+[12]\b", sec_low):
                cid = str(getattr(chunk, "chunk_id", "") or "")
                if offence_doc_ids is not None and cid not in offence_doc_ids:
                    return True
            return False

        clean_hits = [c for c in rag_hits if not _is_def_chunk(c)]
        if is_procedural_query:
            offence_hits = clean_hits
        else:
            offence_hits = (
                [c for c in clean_hits if str(getattr(c, "chunk_id", "") or "") in offence_doc_ids]
                if offence_doc_ids
                else clean_hits
            )
        charge_hits = offence_hits[:2]
        top_hit = (charge_hits[0] if charge_hits else (clean_hits[0] if clean_hits else None))
        cand_list = [c for c in (candidate_offences or []) if isinstance(c, dict)]
        sop_steps, sop_lampiran = cls._extract_sop_steps_and_exhibits(sop_brain, sop_route)
        eval_list = [ev for ev in (element_evals or []) if isinstance(ev, dict)]
        blocked_eval = next((ev for ev in eval_list if ev.get("action_blocked")), None)

        has_local_evidence = bool(cand_list or charge_hits or sop_steps or clean_hits)

        if strict_safe_fallback and not has_local_evidence:
            akta_label = (
                akta_hint
                if akta_hint and akta_hint != "Semua"
                else (top_hit.akta_code if top_hit else "Rujukan Akta KKM")
            )
            return {
                "id": "rag_custom_query",
                "akta_utama": akta_label,
                "tajuk": f"Mod Rujukan Asas — Analisis AI Tidak Tersedia ({akta_label})",
                "ringkasan_keputusan": (
                    "Tiada padanan kesalahan khusus atau petikan teks rasmi yang kukuh dijumpai tanpa AI. Sila rujuk UIP JKN atau tekan 'Cuba Semula AI' selepas sambungan pulih."
                ),
                "keputusan_tindakan": (
                    "Rujukan Asas Sahaja — Sahkan seksyen dan fakta melalui Teks Asal Akta atau UIP JKN sebelum mengambil tindakan penguatkuasaan."
                ),
                "sesuai_buka_ip": False,
                "alasan_keputusan": (
                    "Sistem tidak dapat menjalankan penaakulan AI buat sementara waktu dan tiada padanan terus dalam pangkalan data kesalahan tempatan."
                ),
                "cadangan_pertuduhan": [],
                "sop_lapangan": [
                    "Semak teks asal akta berkaitan di tab Rujukan Akta dan sahkan bidang kuasa (KKM vs PBT/PDRM/agensi lain).",
                    "Rujuk Pegawai Penyiasat / UIP JKN atau tekan 'Cuba Semula AI' sebaik perkhidmatan AI kembali aktif.",
                ],
                "eksibit_wajib": [
                    "Rekod fakta pemeriksaan lokasi dan gambar foto bertarikh (+ Sijil S.90A(2)) sementara pengesahan perundangan dibuat.",
                ],
                "perangkap_kesilapan": [
                    "JANGAN keluarkan kompaun atau membuka Kertas Siasatan tanpa mengesahkan seksyen tepat daripada teks asal Warta atau UIP JKN.",
                ],
                "templat_ringkas": f"Rujukan asas bagi situasi: {question.strip()[:220]}.",
                "is_fallback_response": True,
            }

        # Jika semakan unsur mandatori mengesan pengecualian / perangkap statutori -> TIADA_KESALAHAN walaupun AI 402
        if blocked_eval and not is_procedural_query:
            b_act = str(
                (cand_list[0].get("canonical_akta_code") if cand_list else "")
                or (akta_hint if akta_hint and akta_hint != "Semua" else "")
                or (top_hit.akta_code if top_hit else "Akta KKM")
            )
            trap_msg = str(blocked_eval.get("trap_triggered") or "Pengecualian statutori atau unsur mandatori kesalahan tidak terpenuhi.").strip()
            steps_no = sop_steps or [
                "Rekod fakta pemeriksaan dan bukti gambar lokasi bagi mengesahkan pengecualian statutori.",
                "Jangan keluarkan Notis Kompaun atau membuka Kertas Siasatan bagi peruntukan yang tidak terpenuhi unsurnya.",
                "Semak sama ada terdapat kesalahan lain di bawah akta berbeza atau agensi lain (cth. PBT / PDRM) jika perlu.",
            ]
            return {
                "id": "rag_custom_query",
                "akta_utama": b_act,
                "status_kesalahan": "TIADA_KESALAHAN",
                "tajuk": f"TIADA KESALAHAN DI BAWAH {b_act.upper()} (Semakan Rujukan Akta)",
                "ringkasan_keputusan": trap_msg,
                "keputusan_tindakan": f"TIADA KESALAHAN — {trap_msg}",
                "sesuai_buka_ip": False,
                "alasan_keputusan": trap_msg + (f"\n\nRingkasan rujukan tambahan: {agent_summary[:600]}" if agent_summary else ""),
                "sebab_tidak_menyalahi": trap_msg,
                "langkah_susulan_ppkp": steps_no,
                "cadangan_pertuduhan": [],
                "sop_lapangan": steps_no,
                "eksibit_wajib": ["Nota pemeriksaan / Diari Siasatan merekodkan fakta pengecualian lokasi."],
                "perangkap_kesilapan": [
                    "JANGAN keluarkan Notis/Kompaun jika unsur mandatori kesalahan atau pengecualian Jadual tidak dipenuhi.",
                ],
                "templat_ringkas": f"Semakan {b_act}: Tiada kesalahan terbentuk berdasarkan fakta ({trap_msg[:180]}).",
                "is_fallback_response": True,
            }

        # Utamakan `grounding["candidate_offences"]` jika tersedia dan tidak bercanggah dengan pertanyaan prosedur
        charges_list: List[Dict[str, str]] = []
        top_cand: Optional[Dict[str, Any]] = None
        if cand_list and not is_procedural_query:
            top_cand = cand_list[0]
            for cand in cand_list[:2]:
                comp_i = cand.get("compound_info") or {}
                pen_i = cand.get("penalty_first_offence") or {}
                rtw = [str(x).strip() for x in (cand.get("read_together_with") or []) if str(x).strip()]
                sec_lbl = cls._format_section_label(
                    str(cand.get("offence_section") or ""),
                    str(cand.get("canonical_akta_code") or ""),
                )
                if rtw:
                    sec_lbl = f"{sec_lbl} (dibaca bersama {', '.join(rtw[:2])})"
                charges_list.append(
                    {
                        "perihal": str(cand.get("offence_title") or f"Peruntukan berkaitan di bawah {cand.get('canonical_akta_code') or 'Akta KKM'}"),
                        "seksyen_kesalahan": sec_lbl,
                        "seksyen_hukuman": str(cand.get("penalty_section") or "Semak peruntukan hukuman dalam Teks Asal Akta di bawah."),
                        "hukuman_maksimum": str(pen_i.get("verbatim_penalty") or "Tertakluk had hukuman di bawah Akta berkaitan."),
                        "boleh_kompaun": str(comp_i.get("compound_amount_or_limit") or "Semak jadual kompaun akta / rujuk Pegawai Pendakwa & UIP JKN."),
                    }
                )
            top_cand_act = str(top_cand.get("canonical_akta_code") or "")
        else:
            top_cand_act = ""
            charges_list = [
                {
                    "perihal": f"Peruntukan berkaitan di bawah {c.akta_code}",
                    "seksyen_kesalahan": cls._format_section_label(c.section, c.akta_code),
                    "seksyen_hukuman": "Semak peruntukan hukuman dalam Teks Asal Akta di bawah.",
                    "hukuman_maksimum": c.max_fine_hint or "Tertakluk had hukuman di bawah Akta berkaitan.",
                    "boleh_kompaun": c.is_compoundable_hint or "Semak jadual kompaun akta / rujuk Pegawai Pendakwa & UIP JKN.",
                }
                for c in charge_hits
            ]

        akta_label = (
            akta_hint
            if akta_hint and akta_hint != "Semua"
            else (top_cand_act or (top_hit.akta_code if top_hit else "Akta Kesihatan Awam KKM"))
        )
        citations_summary = ", ".join(
            dict.fromkeys(
                [ch["seksyen_kesalahan"] for ch in charges_list if ch.get("seksyen_kesalahan")]
                or [cls._format_section_label(c.section, c.akta_code) for c in (charge_hits or clean_hits[:2])]
            )
        ) or "Pustaka Akta KKM"

        sesuai_buka_ip = False
        if top_cand is not None:
            top_sec = cls._format_section_label(
                str(top_cand.get("offence_section") or ""),
                str(top_cand.get("canonical_akta_code") or akta_label),
            )
            comp_top = top_cand.get("compound_info") or {}
            pen_top = top_cand.get("penalty_first_offence") or {}
            pen_txt = str(pen_top.get("verbatim_penalty") or "Tertakluk had hukuman Akta.").strip()
            comp_txt = str(comp_top.get("compound_amount_or_limit") or "Rujuk Jadual Kompaun.").strip()
            is_pdrm_act = any(k in akta_label for k in ("574", "344"))
            if is_pdrm_act:
                sesuai_buka_ip = False
                decision_txt = (
                    f"RUJUK PDRM (LAPORAN POLIS S.107 KTJ) — {top_sec} bukan kuasa kompaun/siasatan PPKP."
                )
            elif comp_top.get("is_compoundable") is True:
                sesuai_buka_ip = False
                decision_txt = f"BOLEH KOMPAUN — {top_sec}: {comp_txt}"
            elif comp_top.get("is_compoundable") is False:
                sesuai_buka_ip = True
                decision_txt = f"TIDAK BOLEH KOMPAUN — BUKA KERTAS SIASATAN (IP) di bawah {top_sec}."
            else:
                decision_txt = f"Semak peruntukan berkaitan ({top_sec}) — sahkan status kompaun & fakta lokasi."

            title_txt = f"{top_cand.get('offence_title') or 'Keputusan & Panduan Tindakan'} ({akta_label})"
            reason_parts = [
                f"Rujukan RAG Pustaka Akta AGC memadankan {top_sec} ({top_cand.get('offence_title') or ''}).",
                f"Hukuman ({top_cand.get('penalty_section') or 'Akta berkaitan'}): {pen_txt}",
                f"Status Kompaun: {comp_txt}",
            ]
            if agent_summary:
                reason_parts.append(f"Ringkasan Rujukan Tambahan KKM: {agent_summary[:650]}")
            gp_tibi_fb = cls._get_gp_tibi_2026_context(question)
            if gp_tibi_fb:
                reason_parts.append("Rujukan Rasmi GP Tibi 2026 (SP KPK Bil. 28/2026): " + gp_tibi_fb.replace("\n", " | ")[:850])
            reason_txt = " ".join(p.strip() for p in reason_parts if p.strip())

            # Bina langkah SOP sebenar daripada 33 SOP berstruktur + special_legal_requirements
            cand_reqs = [str(x).strip() for x in (top_cand.get("special_legal_requirements") or []) if str(x).strip()]
            final_steps = list(dict.fromkeys([*cand_reqs[:2], *sop_steps]))
            if not final_steps:
                final_steps = [
                    "Tunjukkan Kad Kuasa Rasmi KKM sebelum memulakan pemeriksaan atau siasatan di lokasi.",
                    "Sahkan identiti pihak terlibat (MyKad individu / carian rasmi SSM jika syarikat) dan bidang kuasa akta terpakai.",
                    "Rakam gambar bertarikh + Sijil S.90A(2), catat Diari Siasatan, dan semak Teks Asal Akta sebelum mengambil tindakan kompaun atau membuka IP.",
                ]

            # Bina eksibit wajib sebenar daripada mandatory_elements.must_prove + mandatory_exhibits + lampiran SOP
            elem_proofs = [
                str(el.get("must_prove") or "").strip()
                for el in (top_cand.get("mandatory_elements") or [])
                if isinstance(el, dict) and str(el.get("must_prove") or "").strip()
            ]
            cand_exhibits = [str(x).strip() for x in (top_cand.get("mandatory_exhibits") or []) if str(x).strip()]
            final_exhibits = list(dict.fromkeys([*cand_exhibits, *elem_proofs, *sop_lampiran]))[:8]
            if not final_exhibits:
                final_exhibits = [
                    "Diari Siasatan (DS) & Percakapan S.112 KTJ pegawai pengesan / saksi",
                    "Gambar foto lokasi/kejadian berwarna bertarikh + Sijil Seksyen 90A(2) Akta Keterangan 1950",
                ]

            # Bina perangkap kesilapan daripada explicit_exclusions_and_traps
            cand_traps = [str(x).strip() for x in (top_cand.get("explicit_exclusions_and_traps") or []) if str(x).strip()]
            final_traps = cand_traps or [
                "Pastikan akta dan seksyen yang dipilih benar-benar merupakan peruntukan kesalahan yang sepadan dengan fakta lapangan.",
            ]
            tmpl_txt = str(top_cand.get("charge_sheet_template_bm") or "").strip() or (
                f"Rujukan siasatan di bawah {top_sec} berkaitan situasi: {question.strip()[:220]}."
            )
        else:
            decision_txt = (
                f"Semak peruntukan berkaitan ({citations_summary}) — sahkan fakta dan kuasa sebelum keluarkan notis atau buka IP."
            )
            title_txt = f"Keputusan & Panduan Tindakan ({akta_label})"
            reason_txt = (
                f"Berdasarkan carian RAG Pustaka Akta, rujukan terdekat ialah {citations_summary}. "
                "Sila semak petikan teks asal akta dan SOP KKM 2024 di bawah."
                + (f" Ringkasan Rujukan Tambahan KKM: {agent_summary[:650]}" if agent_summary else "")
            )
            final_steps = sop_steps or [
                "Tunjukkan Kad Kuasa Rasmi KKM sebelum memulakan pemeriksaan atau siasatan di lokasi.",
                "Sahkan identiti pihak terlibat (MyKad individu / carian rasmi SSM jika syarikat) dan bidang kuasa akta terpakai.",
                "Rakam gambar bertarikh + Sijil S.90A(2), catat Diari Siasatan, dan semak Teks Asal Akta sebelum mengambil tindakan kompaun atau membuka IP.",
            ]
            final_exhibits = list(dict.fromkeys([
                "Diari Siasatan (DS) & Percakapan S.112 KTJ pegawai pengesan / saksi",
                "Gambar foto lokasi/kejadian berwarna bertarikh + Sijil Seksyen 90A(2) Akta Keterangan 1950",
                *sop_lampiran,
            ]))[:8]
            final_traps = [
                "Pastikan akta dan seksyen yang dipilih benar-benar merupakan peruntukan kesalahan yang sepadan dengan fakta lapangan.",
            ]
            tmpl_txt = f"Rujukan siasatan awal di bawah {akta_label} berkaitan situasi: {question.strip()[:220]}."

        return {
            "id": "rag_custom_query",
            "akta_utama": akta_label,
            "tajuk": title_txt,
            "ringkasan_keputusan": decision_txt,
            "keputusan_tindakan": decision_txt,
            "sesuai_buka_ip": sesuai_buka_ip,
            "alasan_keputusan": reason_txt,
            "cadangan_pertuduhan": charges_list,
            "sop_lapangan": final_steps,
            "eksibit_wajib": final_exhibits,
            "perangkap_kesilapan": final_traps,
            "templat_ringkas": tmpl_txt,
            "is_fallback_response": True,
        }

    @classmethod
    def _match_composite_scenarios(
        cls,
        question: str,
        akta_hint: str = "Semua",
        scenario_id: Optional[str] = None,
        allowed_acts: Optional[set[str]] = None,
    ) -> tuple[Dict[str, Any], float, bool]:
        if scenario_id:
            for s in UIP_SCENARIO_LIBRARY:
                if s["id"] == scenario_id:
                    return s, 10.0, True

        from backend.rag.legal_engine import normalize_ppkp_query

        q_norm = normalize_ppkp_query(question or "")
        q_low = f"{(question or '').lower()} {q_norm.lower()}".strip()
        allowed_low = {a.strip().lower() for a in (allowed_acts or set()) if str(a).strip()}

        pool = [
            s
            for s in UIP_SCENARIO_LIBRARY
            if not allowed_low
            or str(s.get("akta_utama") or "").strip().lower() in allowed_low
            or any(al in str(s.get("akta_utama") or "").strip().lower() for al in allowed_low)
        ]
        if not pool:
            pool = UIP_SCENARIO_LIBRARY

        scored: List[tuple[float, float, int, List[str], Dict[str, Any]]] = []
        for s in pool:
            total, kw_score, neg_hits, matched_kws = cls._score_scenario(s, q_low, akta_hint=akta_hint)
            scored.append((total, kw_score, neg_hits, matched_kws, s))

        scored.sort(key=lambda x: x[0], reverse=True)
        primary_total, primary_kw, primary_neg, primary_kws, primary = scored[0]
        if primary_kw < cls.MIN_SCENARIO_SCORE or primary_neg > 0 or not primary_kws:
            return primary, max(0.0, primary_kw), False

        # Elak templat kesalahan statik merampas soalan prosedur teknikal SOP KKM 2024
        # (cth. bilangan minimum larva / sampul kecil / pecah masuk S.5(5) / BWC / susun folio / serah saman / waran tangkap)
        procedural_scenario_prefixes = ("ktj_", "ak574_", "ak344_", "ak388_", "ak92_")
        is_sop_procedural_question = bool(
            re.search(
                r"(?<!\w)(?:berapa\s+ekor|minimum\s+larva|sampul\s+kecil|pecah\s+masuk|seksyen\s+5\(5\)|s\.?\s*5\(5\)|"
                r"susun(?:an)?\s+fail|folio\s+[abcd]|kamera\s+badan|bodycam|bwc|serah\s+saman|waran\s+tangkap|"
                r"tatacara\s+sop|langkah\s+sop|kod\s+sop|lampiran\s+sop|uip-(?:umum|apspp|apppb|am)|"
                r"rantai\s+jagaan|chain\s+of\s+custody|pelupusan\s+barang\s+kes|pemusnahan\s+barang\s+kes|"
                r"borang\s+rampasan|resit\s+bayaran\s+kompaun|oks\s+mengaku\s+salah)(?!\w)",
                q_low,
            )
        )
        if is_sop_procedural_question and not str(primary.get("id") or "").startswith(procedural_scenario_prefixes):
            return primary, max(0.0, primary_kw * 0.5), False

        # Gabung secara automatik hanya jika kesalahan kedua sah, serasi & berbeza kata kunci
        merged = dict(primary)
        if len(scored) > 1:
            sec_total, sec_kw, sec_neg, sec_kws, secondary = scored[1]
            incompatible = set(primary.get("incompatible_with", [])) | set(secondary.get("incompatible_with", []))
            distinct_sec_kws = [k for k in sec_kws if k not in set(primary_kws)]
            if (
                secondary["id"] != primary["id"]
                and secondary["id"] not in incompatible
                and primary["id"] not in incompatible
                and sec_neg == 0
                and sec_kw >= 3.2
                and primary_kw >= 2.5
                and len(distinct_sec_kws) >= 1
                and (not allowed_low or str(secondary.get("akta_utama") or "").strip().lower() in allowed_low)
            ):
                def _dedup(items: List[str]) -> List[str]:
                    seen = set()
                    out = []
                    for it in items:
                        if it not in seen:
                            seen.add(it)
                            out.append(it)
                    return out

                merged = {
                    "id": f"{primary['id']}+{secondary['id']}",
                    "akta_utama": primary["akta_utama"],
                    "tajuk": f"{primary['tajuk']} + {secondary['tajuk']}",
                    "keputusan_tindakan": f"{primary['keputusan_tindakan']} | DAN {secondary['keputusan_tindakan']}",
                    "sesuai_buka_ip": bool(primary["sesuai_buka_ip"] or secondary["sesuai_buka_ip"]),
                    "alasan_keputusan": (
                        f"Kes gabungan dikesan di lapangan:\n"
                        f"(1) {primary['alasan_keputusan']}\n"
                        f"(2) {secondary['alasan_keputusan']} "
                        f"PENTING: Asingkan setiap kesalahan ke dalam Borang 114 / Notis berlainan (S.163 KTJ)."
                    ),
                    "cadangan_pertuduhan": list(primary["cadangan_pertuduhan"]) + list(secondary["cadangan_pertuduhan"]),
                    "sop_lapangan": _dedup(list(primary["sop_lapangan"]) + list(secondary["sop_lapangan"])),
                    "eksibit_wajib": _dedup(list(primary["eksibit_wajib"]) + list(secondary["eksibit_wajib"])),
                    "perangkap_kesilapan": _dedup(list(primary["perangkap_kesilapan"]) + list(secondary["perangkap_kesilapan"])),
                    "templat_ringkas": f"{primary['templat_ringkas']} Selain itu, {secondary['templat_ringkas']}",
                }

        return merged, primary_kw, True

    @staticmethod
    def _build_prefilled_case_template(
        scenario: Dict[str, Any],
        officer_profile: Optional[Dict[str, Any]] = None,
    ) -> str:
        io_name = "[Sila isi Nama Pegawai Penyiasat (IO)]"
        kad_kuasa = "[No. Kad Kuasa]"
        daerah = "[Sila isi Daerah/Kawasan/Bahagian, Negeri]"
        office_code = "PKD"
        year_now = datetime.now().year
        if officer_profile:
            io_name = officer_profile.get("full_name") or io_name
            kad_kuasa = officer_profile.get("kkm_authority_card_no") or kad_kuasa
            office_ctx = normalize_malaysia_health_office(
                district_pkd=str(officer_profile.get("district_pkd") or ""),
                state_jkn=str(officer_profile.get("state_jkn") or ""),
            )
            if office_ctx.get("daerah") or office_ctx.get("negeri"):
                daerah = ", ".join(
                    part for part in (office_ctx.get("daerah"), office_ctx.get("negeri")) if part
                )
            _pejabat_low = (office_ctx.get("pejabat_rasmi") or "").lower()
            _negeri_low = (office_ctx.get("negeri") or "").lower()
            if "kawasan" in _pejabat_low or _pejabat_low.startswith("pkk") or "sabah" in _negeri_low:
                office_code = "PKK"
            elif "bahagian" in _pejabat_low or _pejabat_low.startswith("pkb") or "sarawak" in _negeri_low:
                office_code = "PKB"
            else:
                office_code = "PKD"

        return (
            f"KERTAS SIASATAN UNIT INSPEKTORAT DAN PERUNDANGAN (UIP)\n"
            f"NO. IP: {office_code}/UIP/{year_now}/[Sila isi No. Siri]\n"
            f"DAERAH / KAWASAN / BAHAGIAN: {daerah}\n"
            f"AKTA: {scenario['akta_utama']}\n\n"
            f"1. BUTIRAN PEMERIKSAAN\n"
            f"Tarikh Kejadian: [Tarikh kejadian]\n"
            f"Masa Kejadian: [Masa kejadian]\n"
            f"Nama Premis: [Nama Premis / Lokasi]\n"
            f"No. SSM: [No. Daftar SSM jika syarikat / - jika individu]\n"
            f"Alamat Kejadian: [Alamat penuh kejadian]\n"
            f"Nama OKS / OKT: [Nama Penuh mengikut MyKad]\n"
            f"No. K/P: [XXXXXX-XX-XXXX]\n"
            f"Pegawai Penyiasat (IO): {io_name} (No. Kad Kuasa: {kad_kuasa})\n\n"
            f"2. RINGKASAN KESALAHAN\n"
            f"{scenario['templat_ringkas']}\n"
        )

    @staticmethod
    def _normalize_charge_items(
        raw_items: Any,
        fallback_items: List[Dict[str, str]],
    ) -> List[Dict[str, str]]:
        if not isinstance(raw_items, list) or not raw_items:
            return fallback_items
        normalized: List[Dict[str, str]] = []
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                continue
            base = fallback_items[idx] if idx < len(fallback_items) else (fallback_items[0] if fallback_items else {})
            normalized.append(
                {
                    "perihal": str(item.get("perihal") or item.get("kesalahan") or base.get("perihal") or "Kesalahan Statutori"),
                    "seksyen_kesalahan": str(item.get("seksyen_kesalahan") or item.get("seksyen") or base.get("seksyen_kesalahan") or "-"),
                    "seksyen_hukuman": str(item.get("seksyen_hukuman") or item.get("hukuman") or base.get("seksyen_hukuman") or "-"),
                    "hukuman_maksimum": str(item.get("hukuman_maksimum") or base.get("hukuman_maksimum") or "-"),
                    "boleh_kompaun": str(item.get("boleh_kompaun") or item.get("kompaun") or base.get("boleh_kompaun") or "-"),
                }
            )
        return normalized or fallback_items

    def consult(
        self,
        question: str,
        akta_hint: str = "Semua",
        scenario_id: Optional[str] = None,
        use_ai: bool = False,
        officer_profile: Optional[Dict[str, Any]] = None,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        is_scenario_click: bool = False,
        force_ai: bool = False,
    ) -> Dict[str, Any]:
        from backend.rag.legal_engine import (
            canonical_akta_code_for_statute,
            evaluate_offence_elements_against_facts,
            get_legal_library,
            infer_domain_statute_ids,
            is_non_offence_or_definition_section,
            is_passive_vape_possession_question,
            validate_legal_output,
        )

        legal_lib = get_legal_library()
        lib_snapshot = legal_lib.to_snapshot_dict()

        # Peringkat 0: Klik eksplisit Contoh Situasi (26) -> terus pulangkan kad templat pantas tanpa router/AI
        effective_scenario_click = bool(
            is_scenario_click or (scenario_id and not use_ai and not force_ai)
        )

        pre_exact_qa: Optional[Dict[str, Any]] = None
        if (
            not effective_scenario_click
            and not force_ai
            and not scenario_id
            and not conversation_history
            and self.db is not None
            and len((question or "").strip()) >= 8
        ):
            try:
                pre_exact_qa = self.db.find_similar_answered_question(
                    question=question,
                    akta_hint=akta_hint,
                    min_score=1.0,
                    exact_only=True,
                )
            except TypeError:
                pre_exact_qa = None
            except Exception:
                pre_exact_qa = None

        pre_fuzzy_candidate: Optional[Dict[str, Any]] = None
        if (
            not effective_scenario_click
            and not force_ai
            and not scenario_id
            and not conversation_history
            and pre_exact_qa is None
            and self.db is not None
            and len((question or "").strip()) >= 8
        ):
            try:
                ai_circuit_open_pre = bool(get_gemini_circuit_status().get("open"))
                qa_pre_thresh = 0.76 if (ai_circuit_open_pre or self.router._genai_client is None) else (0.92 if (use_ai or force_ai) else 0.85)
                pre_fuzzy_candidate = self.db.find_similar_answered_question(
                    question=question,
                    akta_hint=akta_hint,
                    min_score=qa_pre_thresh,
                )
            except Exception:
                pre_fuzzy_candidate = None

        # Penghala Pintar gemini-decision-1 (~200ms, 3-4 keputusan serentak termasuk pengesahan semantik Q&A)
        if pre_exact_qa and isinstance(pre_exact_qa.get("answer"), dict):
            route_info = {
                "akta_utama": str(pre_exact_qa.get("akta_group") or pre_exact_qa["answer"].get("akta_disyorkan") or "Akta Lain"),
                "akta_confidence": 0.99,
                "akta_probabilities": {},
                "is_followup": False,
                "is_followup_score": 0.01,
                "need_deep_ai": False,
                "need_deep_ai_score": 0.01,
                "is_same_legal_question": True,
                "is_same_legal_question_score": 1.0,
                "model_used": "padanan-tepat-qa",
                "used_cloud_decision": False,
            }
        elif effective_scenario_click or scenario_id:
            route_info: Dict[str, Any] = {
                "akta_utama": akta_hint if akta_hint not in ("", "Semua") else "Akta Lain",
                "akta_confidence": 1.0,
                "akta_probabilities": {},
                "is_followup": False,
                "is_followup_score": 0.01,
                "need_deep_ai": bool(use_ai or force_ai) and not effective_scenario_click,
                "need_deep_ai_score": 0.99 if ((use_ai or force_ai) and not effective_scenario_click) else 0.01,
                "is_same_legal_question": False,
                "is_same_legal_question_score": 0.0,
                "model_used": "templat-senario-terpilih",
                "used_cloud_decision": False,
            }
        else:
            cand_q_txt = (
                str(pre_fuzzy_candidate.get("question") or "")
                if isinstance(pre_fuzzy_candidate, dict)
                else None
            )
            cand_ans_txt = (
                str((pre_fuzzy_candidate.get("answer") or {}).get("keputusan_tindakan") or "")
                if isinstance(pre_fuzzy_candidate, dict)
                else None
            )
            try:
                try:
                    route_info = self.router.route_advisor_query(
                        question=question,
                        conversation_history=conversation_history,
                        akta_hint=akta_hint,
                        candidate_qa_question=cand_q_txt,
                        candidate_qa_answer_summary=cand_ans_txt,
                    )
                except TypeError:
                    route_info = self.router.route_advisor_query(
                        question=question,
                        conversation_history=conversation_history,
                        akta_hint=akta_hint,
                    )
            except Exception as _route_exc:
                logger.warning("route_advisor_query fallback ke tempatan: %s", _route_exc)
                route_info = {
                    "akta_utama": "Akta Lain",
                    "akta_confidence": 0.50,
                    "akta_probabilities": {},
                    "is_followup": bool(conversation_history),
                    "is_followup_score": 0.60 if conversation_history else 0.01,
                    "need_deep_ai": False,
                    "need_deep_ai_score": 0.25,
                    "is_same_legal_question": False,
                    "is_same_legal_question_score": 0.0,
                    "model_used": "penghala-tempatan-uip",
                    "used_cloud_decision": False,
                }

        route_info_public: Dict[str, Any] = {
            "akta_utama": route_info.get("akta_utama"),
            "akta_confidence": route_info.get("akta_confidence"),
            "is_followup": bool(route_info.get("is_followup")),
            "is_followup_score": route_info.get("is_followup_score"),
            "need_deep_ai": bool(route_info.get("need_deep_ai")),
            "need_deep_ai_score": route_info.get("need_deep_ai_score"),
            "model_used": route_info.get("model_used"),
            "used_cloud_decision": bool(route_info.get("used_cloud_decision")),
        }

        # Jika bukan susulan kes terdahulu (is_followup=False), JANGAN cantumkan conversation_history!
        effective_history = conversation_history if route_info.get("is_followup") else None
        contextual_question, history_block = self._resolve_followup_question(question, effective_history)
        has_followup_history = bool(route_info.get("is_followup") and history_block)

        routed_act_raw = str(route_info.get("akta_utama") or "").strip()
        routed_act = (
            routed_act_raw
            if (routed_act_raw and routed_act_raw != "Akta Lain" and float(route_info.get("akta_confidence") or 0.0) >= 0.55)
            else ""
        )
        effective_akta_hint = (
            akta_hint
            if (akta_hint and akta_hint.strip() not in ("", "Semua"))
            else (routed_act or "Semua")
        )

        # Bina set akta dibenarkan (gabung akta penghala + rujukan silang statutori agar Akta 574/593/344/388/92/611 tidak tersekat)
        domain_sids = infer_domain_statute_ids(contextual_question, effective_akta_hint) or set()
        allowed_acts: set[str] = {canonical_akta_code_for_statute(s) for s in domain_sids if s}
        if routed_act:
            allowed_acts.add(routed_act)
        if akta_hint and akta_hint.strip() not in ("", "Semua"):
            allowed_acts.add(akta_hint.strip())

        # FASA 3.1: Carian Hibrid Wajib Sebelum Menjawab (Mandatory Closed-Book Grounding)
        grounding = legal_lib.search_closed_book_grounding(
            question=contextual_question,
            akta_hint=effective_akta_hint,
            top_k=4,
        )

        # FASA 5.2: Jika akta belum dimuat naik PDF rasminya (total_sections_indexed == 0), enggan meneka!
        if grounding.get("unindexed_statute"):
            unidx = grounding["unindexed_statute"]
            sid = unidx["statute_id"]
            unidx_msg = (
                f"AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA: Peruntukan bagi {sid} ({unidx.get('official_title_bm', '')}) "
                "belum dimuat naik PDF Warta Kerajaan Rasmi ke dalam Pustaka Akta. "
                "Sistem enggan meneka nombor seksyen atau had denda tanpa teks asal Warta."
            )
            res_unidx: Dict[str, Any] = {
                "scenario_id": "unindexed_statute_guard",
                "status_kesalahan": "TIADA_KESALAHAN",
                "akta_disyorkan": unidx.get("canonical_akta_code") or sid,
                "tajuk_nasihat": f"AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA ({sid})",
                "ringkasan_keputusan": f"Teks Warta rasmi bagi {sid} belum dimasukkan ke dalam sistem. Sila rujuk salinan Warta rasmi atau UIP JKN sebelum mengeluarkan notis atau pertuduhan.",
                "keputusan_tindakan": "AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA",
                "sesuai_buka_ip": False,
                "alasan_keputusan": unidx_msg,
                "sebab_tidak_menyalahi": unidx_msg,
                "langkah_susulan_ppkp": [
                    f"Rujuk teks asal Warta Kerajaan Rasmi ({sid}) di portal lom.agc.gov.my atau rujuk Pegawai Pendakwa / UIP JKN.",
                    "Maklumkan kepada pentadbir sistem untuk memuat naik fail PDF Warta rasmi akta ini ke dalam sistem.",
                ],
                "cadangan_pertuduhan": [],
                "sop_lapangan": [
                    f"Rujuk teks asal Warta Kerajaan Rasmi ({sid}) di portal lom.agc.gov.my atau rujuk Pegawai Pendakwa / UIP JKN.",
                    "Maklumkan kepada pentadbir sistem untuk memuat naik fail PDF Warta rasmi akta ini ke dalam sistem.",
                ],
                "eksibit_wajib": [],
                "perangkap_kesilapan": [unidx_msg],
                "templat_ringkas": unidx_msg,
                "draf_teks_kes_cadangan": "",
                "engine_used": "Pustaka Akta KKM",
                "ai_attempted": False,
                "ai_succeeded": False,
                "fallback_reason": None,
                "from_qa_collection": False,
                "matched_collection_id": None,
                "matched_collection_question": None,
                "matched_collection_similarity": None,
                "matched_collection_ask_count": None,
                "statute_library_version": legal_lib.statute_library_version,
                "cache_status": "ACTIVE",
                "unindexed_statute": True,
                "element_evaluations": [],
                "repealed_warnings": grounding.get("repealed_matches") or [],
                "statutory_citations": [],
            }
            self._enrich_two_branch_structure(res_unidx, contextual_question, is_fallback=True)
            self._attach_sop_brain_metadata(res_unidx, contextual_question, grounding)
            res_unidx["legal_validation"] = validate_legal_output(
                res_unidx, lib_snapshot, question_context=f"{contextual_question} {akta_hint}"
            )
            return res_unidx

        # CABANG A (TIADA_KESALAHAN): Pemilikan pasif vape/rokok dalam beg/checking bag oleh pelajar tanpa bukti menghisap/menggunakan/membeli
        s17_offence = next(
            (o for o in legal_lib.master_offences_matrix if o["offence_id"] == "AKTA_852_S17_1"),
            None,
        )
        if s17_offence and is_passive_vape_possession_question(contextual_question):
            s17_eval = evaluate_offence_elements_against_facts(contextual_question, s17_offence)
            if s17_eval["action_blocked"]:
                s17_verbatim = [
                    {
                        "chunk_id": s["doc_id"],
                        "doc_id": s["doc_id"],
                        "statute_id": s["statute_id"],
                        "akta_code": "Akta 852",
                        "akta_title": "Akta Kawalan Produk Merokok Demi Kesihatan Awam 2024 [Akta 852]",
                        "section": f"Seksyen {s['section_code']} - {s['section_heading']}",
                        "text": s["verbatim_text_bm"],
                        "score": 0.99,
                        "verbatim": True,
                    }
                    for s in legal_lib.statute_sections_verbatim
                    if s["doc_id"] in ("AKTA_852__S17", "AKTA_852__S13")
                ]
                sebab_txt = (
                    "Seksyen 17(1) Akta 852 hanya terpakai bagi perbuatan 'merokok, mengunyah atau menggunakan' produk tembakau "
                    "atau produk pengganti tembakau (termasuk vape) oleh Orang Belum Dewasa (bawah 18 tahun), manakala Seksyen 13(3) "
                    "hanya terpakai jika terbukti perbuatan 'membeli'. Unsur perbuatan menghisap/menggunakan TIDAK TERPENUHI dalam kes ini — "
                    "pemilikan vape dalam beg semata-mata telah digugurkan selepas PPKHT 2004 (Peraturan 13(1)) dimansuhkan."
                )
                langkah_susulan = [
                    "Tindakan Pentadbiran Sekolah: Serahkan urusan rampasan vape dan tindakan tatatertib dalam kawasan sekolah kepada pihak pentadbiran sekolah di bawah peraturan disiplin Kementerian Pendidikan Malaysia (KPM) berserta pemakluman kepada ibu bapa/penjaga.",
                    "Syarat Buka Siasatan Seksyen 17(1) Akta 852: Hanya boleh keluarkan Notis S.47 / kompaun S.48 terhadap pelajar jika ada saksi mata (guru/pengawas) atau rakaman CCTV yang jelas membuktikan pelajar sedang menghisap, mengunyah atau menggunakan vape tersebut.",
                    "Syarat Buka Siasatan Seksyen 13(1) & Seksyen 13(3) Akta 852: Dapatkan maklumat secara berhemah daripada pelajar mengenai premis/kedai yang menjual vape itu. Jika terdapat bukti jualan (resit, keterangan atau operasi pemantauan kedai), siasat penjual di bawah Seksyen 13(1) (dan pembelian OBD di bawah Seksyen 13(3) jika transaksi belian terbukti).",
                ]
                trap_res: Dict[str, Any] = {
                    "scenario_id": "ak852_s17_unsur_tidak_terpenuhi",
                    "status_kesalahan": "TIADA_KESALAHAN",
                    "akta_disyorkan": "Akta 852",
                    "tajuk_nasihat": "TIADA KESALAHAN DI BAWAH AKTA 852",
                    "ringkasan_keputusan": "Jangan keluarkan Notis S.47 atau kompaun atas pemilikan vape dalam beg semata-mata.",
                    "keputusan_tindakan": (
                        "TIADA KESALAHAN DI BAWAH AKTA 852 — Pemilikan dalam beg bukan kesalahan Seksyen 17(1) "
                        "(Unsur mandatori tidak terpenuhi; jangan keluarkan Notis S.47 atau kompaun)"
                    ),
                    "sesuai_buka_ip": False,
                    "alasan_keputusan": sebab_txt,
                    "sebab_tidak_menyalahi": sebab_txt,
                    "langkah_susulan_ppkp": langkah_susulan,
                    "cadangan_pertuduhan": [],
                    "sop_lapangan": langkah_susulan,
                    "eksibit_wajib": [
                        "Tiada barang kes pertuduhan S.17(1) terhadap pelajar — rekodkan maklumat risikan kedai penjual sahaja jika mahu menyiasat di bawah Seksyen 13(1) Akta 852.",
                    ],
                    "perangkap_kesilapan": [
                        "JANGAN guna Peraturan 13(1) PPKHT 2004 (telah dimansuhkan oleh Akta 852).",
                        "JANGAN keluarkan Notis S.47 atau kompaun S.17(1) atas pemilikan dalam beg semata-mata tanpa bukti menghisap, mengunyah, menggunakan atau membeli.",
                    ],
                    "templat_ringkas": (
                        "Semakan Akta 852: Pemilikan vape dalam beg pelajar tanpa bukti menghisap, mengunyah, menggunakan (S.17(1)) "
                        "atau membeli (S.13(3)) bukan suatu kesalahan di bawah Akta 852. Tiada Notis S.47 atau kompaun dikeluarkan kepada pelajar."
                    ),
                    "engine_used": "Rujukan Akta KKM",
                    "ai_attempted": False,
                    "ai_succeeded": False,
                    "fallback_reason": None,
                    "from_qa_collection": False,
                    "matched_collection_id": None,
                    "matched_collection_question": None,
                    "matched_collection_similarity": None,
                    "matched_collection_ask_count": None,
                    "statute_library_version": legal_lib.statute_library_version,
                    "cache_status": "ACTIVE",
                    "element_evaluations": [s17_eval],
                    "repealed_warnings": grounding.get("repealed_matches") or [],
                    "statutory_citations": s17_verbatim,
                }
                trap_res["draf_teks_kes_cadangan"] = ""
                self._enrich_two_branch_structure(trap_res, contextual_question, is_fallback=False)
                self._attach_sop_brain_metadata(trap_res, contextual_question, grounding)
                trap_res["legal_validation"] = validate_legal_output(
                    trap_res, lib_snapshot, question_context=contextual_question
                )
                return trap_res

        verbatim_by_doc_id: Dict[str, Dict[str, Any]] = {
            s["doc_id"]: s for s in legal_lib.statute_sections_verbatim
        }
        offence_doc_ids: set[str] = {
            s["doc_id"] for s in legal_lib.statute_sections_verbatim if s.get("is_offence_provision")
        }

        ai_requested = bool(use_ai or force_ai) and not effective_scenario_click
        ai_circuit_open = bool(get_gemini_circuit_status().get("open"))
        allow_circuit_probe = bool(force_ai) and ai_circuit_open and maybe_allow_circuit_probe(min_elapsed_s=15.0)
        if allow_circuit_probe:
            reset_gemini_circuit()
            ai_circuit_open = False
        has_live_ai = bool(self.router._genai_client is not None) and not ai_circuit_open
        qa_min_score = 0.76 if not has_live_ai else (0.92 if ai_requested else 0.85)

        # 1. Semak Koleksi Soalan & Jawapan Pakar dahulu (ambang ketat >=92% untuk AI-First; pengesahan semantik fail-closed)
        if (
            not effective_scenario_click
            and not force_ai
            and not scenario_id
            and not has_followup_history
            and self.db is not None
            and len((question or "").strip()) >= 8
        ):
            try:
                if pre_exact_qa is not None:
                    matched_qa = pre_exact_qa
                elif pre_fuzzy_candidate is not None and (
                    effective_akta_hint in ("", "Semua")
                    or effective_akta_hint.lower() == str(pre_fuzzy_candidate.get("akta_group") or "").lower()
                    or effective_akta_hint.lower() in str(pre_fuzzy_candidate.get("akta_disyorkan") or "").lower()
                ):
                    matched_qa = pre_fuzzy_candidate
                else:
                    matched_qa = self.db.find_similar_answered_question(
                        question=question,
                        akta_hint=effective_akta_hint,
                        min_score=qa_min_score,
                    )
            except TypeError:
                matched_qa = self.db.find_similar_answered_question(
                    question=question,
                    akta_hint=effective_akta_hint,
                )
            except Exception as exc:
                logger.warning("Carian Koleksi Q&A Pakar gagal (non-fatal): %s", exc)
                matched_qa = None

            if matched_qa is not None:
                sim_val = float(matched_qa.get("similarity") or (float(matched_qa.get("similarity_percent") or 0) / 100.0))
                is_exact_match = sim_val >= 0.9999
                if not is_exact_match and route_info.get("used_cloud_decision"):
                    if not bool(route_info.get("is_same_legal_question")):
                        logger.info(
                            "Calon kabur Koleksi Q&A (%s, %.2f) ditolak oleh gerbang semantik Decisions API.",
                            matched_qa.get("id"),
                            sim_val,
                        )
                        matched_qa = None
                elif not is_exact_match and not route_info.get("used_cloud_decision"):
                    # Luar talian: jika AI langsung tidak aktif (ujian offline), benarkan hanya skor sangat tinggi (>= 0.85 tanpa konflik fakta)
                    # atau tolak jika pemutus litar AI terbuka / padanan terlalu rendah.
                    if sim_val < qa_min_score:
                        matched_qa = None

            if matched_qa and isinstance(matched_qa.get("answer"), dict):
                ans = dict(matched_qa["answer"])
                # Tolak cache rosak (fallback / Seksyen 2 Tafsiran), kecuali bagi Akta Tafsiran [Akta 388]
                ans_dump_low = str(ans.get("cadangan_pertuduhan") or "").lower()
                is_akta_388_ans = (
                    "388" in str(ans.get("akta_disyorkan") or "").lower()
                    or "akta 388" in ans_dump_low
                    or "akta tafsiran" in ans_dump_low
                )
                if (
                    ans.get("scenario_id") not in ("rag_custom_query", "unindexed_statute_guard")
                    and (is_akta_388_ans or not ("seksyen 2" in ans_dump_low and "tafsiran" in ans_dump_low))
                ):
                    self._enrich_two_branch_structure(ans, question, is_fallback=False)
                    self._attach_sop_brain_metadata(ans, question, grounding)
                    # Sahkan jawapan cache menggunakan validate_legal_output sebelum dipetik semula
                    val_check = validate_legal_output(ans, lib_snapshot, question_context=question)
                    if val_check["passed"]:
                        # Pulihkan teks verbatim 100% aksara-demi-aksara daripada statute_sections_verbatim
                        restored_cits: List[Dict[str, Any]] = []
                        for c_item in ans.get("statutory_citations") or []:
                            if not isinstance(c_item, dict):
                                continue
                            did = str(c_item.get("doc_id") or c_item.get("chunk_id") or "")
                            if did in verbatim_by_doc_id:
                                s_v = verbatim_by_doc_id[did]
                                restored_cits.append(
                                    {
                                        **c_item,
                                        "chunk_id": s_v["doc_id"],
                                        "doc_id": s_v["doc_id"],
                                        "statute_id": s_v["statute_id"],
                                        "text": s_v["verbatim_text_bm"],
                                        "verbatim": True,
                                    }
                                )
                        if not restored_cits:
                            restored_cits = [
                                {
                                    "chunk_id": vh["doc_id"],
                                    "doc_id": vh["doc_id"],
                                    "statute_id": vh["statute_id"],
                                    "akta_code": vh["akta_code"],
                                    "akta_title": vh["akta_code"],
                                    "section": f"{vh['section_code']} - {vh['section_heading']}",
                                    "text": vh["verbatim_text_bm"],
                                    "score": vh["score"],
                                    "verbatim": True,
                                }
                                for vh in (grounding.get("verbatim_sections") or [])
                            ]
                        ans["statutory_citations"] = restored_cits
                        resolved_act = str(
                            ans.get("akta_disyorkan") or matched_qa.get("akta_group") or "Akta 852"
                        )
                        ans["akta_disyorkan"] = resolved_act
                        ans["draf_teks_kes_cadangan"] = self._build_prefilled_case_template(
                            {
                                "akta_utama": resolved_act,
                                "templat_ringkas": str(
                                    ans.get("templat_ringkas") or ans.get("keputusan_tindakan") or ""
                                ),
                            },
                            officer_profile=officer_profile,
                        )
                        sim_pct = int(matched_qa.get("similarity_percent") or 100)
                        src_label = (
                            "AI Terdahulu" if matched_qa.get("is_ai_answered") else "Rujukan UIP"
                        )
                        ans["engine_used"] = f"Koleksi Q&A Pakar ({src_label} · Padanan {sim_pct}%)"
                        ans["ai_attempted"] = False
                        ans["ai_succeeded"] = bool(matched_qa.get("is_ai_answered"))
                        ans["fallback_reason"] = None
                        ans["from_qa_collection"] = True
                        ans["matched_collection_id"] = matched_qa.get("id")
                        ans["matched_collection_question"] = matched_qa.get("question")
                        ans["matched_collection_similarity"] = sim_pct
                        ans["matched_collection_ask_count"] = int(matched_qa.get("ask_count") or 1)
                        ans["statute_library_version"] = legal_lib.statute_library_version
                        ans["cache_status"] = "ACTIVE"
                        ans["is_followup"] = False
                        ans["auto_escalated"] = False
                        ans["route_decision"] = route_info_public
                        ans["legal_validation"] = val_check
                        return ans

        # Peringkat 0 vs Peringkat 2:
        # - Hanya klik Contoh Situasi (effective_scenario_click) atau laluan AI berpandukan scenario_id memanggil templat pratetap.
        # - Semua soalan taip bebas AI-First (ai_requested and not scenario_id) DILARANG jatuh ke 26 templat keras!
        if effective_scenario_click or scenario_id:
            matched, kw_score, confident_match = self._match_composite_scenarios(
                contextual_question,
                akta_hint=effective_akta_hint,
                scenario_id=scenario_id,
                allowed_acts=allowed_acts or None,
            )
        elif ai_requested:
            matched = {"id": "rag_custom_query", "akta_utama": effective_akta_hint, "tajuk": "", "cadangan_pertuduhan": []}
            kw_score = 0.0
            confident_match = False
        else:
            matched, kw_score, confident_match = self._match_composite_scenarios(
                contextual_question,
                akta_hint=effective_akta_hint,
                scenario_id=None,
                allowed_acts=allowed_acts or None,
            )

        effective_question = contextual_question.strip()
        if not effective_question or effective_question.lower().startswith(
            ("rujuk templat situasi ini", "rujuk contoh situasi ini")
        ):
            effective_question = str(matched.get("tajuk") or effective_question)

        q_nuance_low = effective_question.lower()
        is_outdoor_parking_nuance = any(
            m in q_nuance_low
            for m in (
                "open car park", "open air", "tempat letak kereta awam terbuka",
                "parkir terbuka", "parking terbuka", "r&r", "taman awam", "luar 3 meter",
            )
        )
        is_nuanced_question = (not scenario_id) and (not effective_scenario_click) and (
            is_outdoor_parking_nuance
            or any(
                m in q_nuance_low
                for m in (
                    "atas alasan", "alasan ", "alasan:", "mendakwa", "dakwa ", "tuan tanah",
                    "pihak universiti", "pihak pengurusan", "tanggungjawab siapa", "siapa yang salah",
                    "baru pindah", "dah pasang", "sudah pasang", "juruwang", "tidak pegang makanan",
                    "luar bangunan", "kabinet bertutup", "kabinet legap", "opaque",
                    "menyental", "berkunci mangga", "outstation", "bersiar-siar",
                )
            )
            or (
                bool(re.search(r"\b(?:tetapi|tapi|namun|walaupun|kecuali|melainkan)\b", q_nuance_low))
                and len(effective_question.split()) >= 14
            )
        )
        fast_handled_nuance_ids = {
            "ak852_tanda_larangan_premis",
            "ak342_tibi_smear_negatif_enggan_mula",
            "ak342_tibi_kontak_ingkar_s15",
            "ak342_tibi_halang_enggan_maklumat_s22",
            "ak342_tibi_cicir_kuarantin_s14",
            "ak342_covid_positif_tempat_kerja",
        }
        if not is_outdoor_parking_nuance:
            fast_handled_nuance_ids.add("ak852_larangan_merokok_bangunan_mall_parkir")

        # Eskalasi automatik pintar bagi panggilan legasi use_ai=False (bila AI aktif):
        auto_escalated = (
            (not ai_requested)
            and (not effective_scenario_click)
            and (not scenario_id)
            and len(effective_question) >= 12
            and (
                (not confident_match)
                or has_followup_history
                or (
                    (bool(route_info.get("need_deep_ai")) or is_nuanced_question)
                    and matched.get("id") not in fast_handled_nuance_ids
                )
            )
        )
        if auto_escalated and has_live_ai:
            confident_match = False

        should_call_ai = (not effective_scenario_click) and (
            ai_requested or (auto_escalated and has_live_ai)
        )
        should_run_cloud_pipeline = bool(should_call_ai and has_live_ai)

        rag_query = (
            f"{contextual_question} {matched['akta_utama']} {matched['tajuk']}"
            if confident_match
            else contextual_question
        )
        effective_rag_akta = (
            None
            if effective_akta_hint in ("", "Semua")
            else effective_akta_hint
        )
        if not effective_rag_akta and confident_match and matched.get("akta_utama", "").startswith("Akta "):
            effective_rag_akta = matched["akta_utama"]

        sop_brain = None
        sop_route = None
        sop_route_mode = "deterministic"
        PAKAR_UIP_SYSTEM_PROMPT = ""
        try:
            from backend.services.sop_brain import (
                PAKAR_UIP_SYSTEM_PROMPT as _PAKAR_PROMPT,
                get_sop_brain,
            )

            PAKAR_UIP_SYSTEM_PROMPT = _PAKAR_PROMPT
            sop_brain = get_sop_brain()
        except Exception as _sop_exc:
            PAKAR_UIP_SYSTEM_PROMPT = ""
            logger.warning("SOP KKM 2024 tidak dapat dimulakan: %s", _sop_exc)

        prefetched_bkkm_hits: Optional[List[Any]] = None
        prefetched_agent_summary = ""
        safe_question_for_llm = effective_question
        safe_history_for_llm = ""

        if should_run_cloud_pipeline:
            # PDPA P0: Nyah-identiti (redaksi) soalan pengguna & sejarah perbualan SEBELUM dihantar ke carian awan/LLM
            try:
                redacted_q_res = self.router.redactor.redact(
                    effective_question,
                    use_ollama=False,
                    redact_moh_emails=True,
                )
                safe_question_for_llm = redacted_q_res.redacted_text
                if history_block:
                    safe_history_for_llm = self.router.redactor.redact(
                        history_block,
                        use_ollama=False,
                        redact_moh_emails=True,
                    ).redacted_text
            except TypeError:
                safe_question_for_llm = self.router.redactor.redact(
                    effective_question,
                    use_ollama=False,
                ).redacted_text
                if history_block:
                    safe_history_for_llm = self.router.redactor.redact(
                        history_block,
                        use_ollama=False,
                    ).redacted_text
            except Exception:
                safe_question_for_llm = effective_question
                safe_history_for_llm = ""

            safe_rag_query = (
                f"{safe_question_for_llm} {matched['akta_utama']} {matched['tajuk']}"
                if confident_match
                else safe_question_for_llm
            )

            def _fetch_statutes() -> List[Any]:
                try:
                    return self.router.rag_store.search_statutes(
                        query=safe_rag_query,
                        akta_filter=effective_rag_akta,
                        top_k=5,
                        use_remote_reranker=True,
                    )
                except Exception as _st_exc:
                    logger.warning("Carian Pustaka Statut AGC gagal (non-fatal): %s", _st_exc)
                    return []

            def _fetch_agent_search() -> tuple[Optional[List[Any]], str]:
                try:
                    from backend.rag.agent_search_client import AgentSearchClient, get_agent_search_client

                    _as_pre = get_agent_search_client()
                    if not _as_pre.is_active:
                        return None, ""
                    if isinstance(_as_pre, AgentSearchClient):
                        eng_resp = _as_pre.search_engine_with_summary(
                            query=safe_question_for_llm,
                            include_sop_store=True,
                            authority_tier=None,
                            page_size=5,
                        )
                        return eng_resp.results, str(eng_resp.summary_text or "").strip()
                    hits = _as_pre.search_bkkm_and_puu(
                        query=safe_question_for_llm,
                        include_sop_store=True,
                        authority_tier=None,
                        page_size=5,
                    )
                    raw_summary = getattr(_as_pre, "_last_search_summary", "")
                    summary = raw_summary.strip() if isinstance(raw_summary, str) else ""
                    return hits, summary
                except Exception as _pre_exc:
                    logger.warning("Carian BKKM/PUU pra-AI gagal (non-fatal): %s", _pre_exc)
                    return [], ""

            def _fetch_sop_route() -> tuple[Any, str]:
                if sop_brain is None:
                    return None, "deterministic"
                try:
                    route_res = sop_brain.route_question(safe_question_for_llm, allow_local_fallback=True)
                    mode_res = "gemini_router_temp_0" if sop_brain.has_api_key else "deterministic"
                    return route_res, mode_res
                except Exception as _r_exc:
                    logger.warning("Penghala SOP Peringkat 1 gagal, guna deterministik: %s", _r_exc)
                    return sop_brain.route_question_deterministic(safe_question_for_llm), "deterministic"

            # Selarikan 3 sumber utama tanpa menyekat `__exit__` sekiranya satu panggilan perlahan
            pool = ThreadPoolExecutor(max_workers=3)
            try:
                fut_statutes = pool.submit(_fetch_statutes)
                fut_agent = pool.submit(_fetch_agent_search)
                fut_sop = pool.submit(_fetch_sop_route)

                try:
                    rag_hits = fut_statutes.result(timeout=25.0)
                except Exception as _fut_st_exc:
                    logger.warning("Carian Statut tamat masa/gagal (non-fatal): %s", _fut_st_exc)
                    rag_hits = []
                try:
                    prefetched_bkkm_hits, prefetched_agent_summary = fut_agent.result(timeout=25.0)
                except Exception as _fut_ag_exc:
                    logger.warning("Carian Agent Search tamat masa/gagal (non-fatal): %s", _fut_ag_exc)
                    prefetched_bkkm_hits, prefetched_agent_summary = [], ""
                try:
                    sop_route, sop_route_mode = fut_sop.result(timeout=25.0)
                except Exception as _fut_sop_exc:
                    logger.warning("Penghala SOP tamat masa/gagal (non-fatal): %s", _fut_sop_exc)
                    sop_route = sop_brain.route_question_deterministic(safe_question_for_llm) if sop_brain is not None else None
                    sop_route_mode = "deterministic"
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
        else:
            rag_hits = []
            try:
                rag_hits = self.router.rag_store.search_statutes(
                    query=rag_query,
                    akta_filter=effective_rag_akta,
                    top_k=5,
                    use_remote_reranker=False,
                )
            except Exception as _st_off_exc:
                logger.warning("Carian Statut tempatan gagal (non-fatal): %s", _st_off_exc)
        if sop_brain is not None and sop_route is None:
            try:
                sop_route = sop_brain.route_question_deterministic(effective_question)
                sop_route_mode = "deterministic"
            except Exception:
                sop_route = None

        element_evals_pre = [
            off["element_evaluation"]
            for off in (grounding.get("candidate_offences") or [])
            if isinstance(off.get("element_evaluation"), dict)
        ]

        if not confident_match:
            matched = self._build_rag_fallback_scenario(
                question,
                effective_akta_hint,
                rag_hits,
                offence_doc_ids=offence_doc_ids,
                candidate_offences=grounding.get("candidate_offences") or [],
                strict_safe_fallback=False,
                sop_brain=sop_brain,
                sop_route=sop_route,
                agent_summary=prefetched_agent_summary,
                element_evals=element_evals_pre,
            )

        # Pastikan pautan wajib Akta Induk <-> Akta Pindaan (AMENDMENT_COMPANIONS) sentiasa aktif apabila Akta 342 / Akta 281 disyorkan
        matched_akta_code = str(matched.get("akta_utama") or "")
        applied_companions = list(grounding.get("amendment_companions_applied") or [])
        if (
            ("342" in matched_akta_code and "AKTA_342_PINDAAN_2025" not in applied_companions)
            or ("281" in matched_akta_code and "AKTA_281_PINDAAN_2024" not in applied_companions)
        ):
            grounding = legal_lib.search_closed_book_grounding(
                question=contextual_question,
                akta_hint=matched_akta_code,
                top_k=4,
            )

        # FASA 3.4 & 5.3: Pastikan `statutory_citations` memaparkan `verbatim_text_bm` 100% aksara-demi-aksara tanpa Seksyen 2 Tafsiran (kecuali Akta 388)
        q_low_cit = (question or "").lower()
        asks_def_cit = any(
            k in q_low_cit for k in ("tafsiran", "definisi", "maksud ", "seksyen 2", "sek. 2", "s.2 ", "akta 388")
        )
        verbatim_by_text: Dict[str, Dict[str, Any]] = {
            s["verbatim_text_bm"]: s for s in legal_lib.statute_sections_verbatim
        }
        citations_dict: List[Dict[str, Any]] = []
        seen_cit_texts: set[str] = set()

        for vh in grounding.get("verbatim_sections") or []:
            v_txt = vh["verbatim_text_bm"]
            allow_pu257_scope = vh.get("doc_id") in (
                "AKTA_852_PERINTAH_LARANGAN_2024__JADUAL_PERTAMA",
                "AKTA_852_PERINTAH_LARANGAN_2024__P2",
            )
            if not asks_def_cit and not allow_pu257_scope and is_non_offence_or_definition_section(vh):
                continue
            if v_txt not in seen_cit_texts:
                seen_cit_texts.add(v_txt)
                citations_dict.append(
                    {
                        "chunk_id": vh["doc_id"],
                        "doc_id": vh["doc_id"],
                        "statute_id": vh["statute_id"],
                        "akta_code": vh["akta_code"],
                        "akta_title": vh["akta_code"],
                        "section": f"Seksyen {vh['section_code']} - {vh['section_heading']}"
                        if not str(vh["section_code"]).lower().startswith(("seksyen", "peraturan", "jadual"))
                        else f"{vh['section_code']} - {vh['section_heading']}",
                        "text": v_txt,
                        "score": vh["score"],
                        "verbatim": True,
                    }
                )

        for c in rag_hits:
            if c.text in verbatim_by_text and c.text not in seen_cit_texts:
                s_obj = verbatim_by_text[c.text]
                if not asks_def_cit and is_non_offence_or_definition_section(s_obj):
                    continue
                seen_cit_texts.add(c.text)
                citations_dict.append(
                    {
                        "chunk_id": s_obj["doc_id"],
                        "doc_id": s_obj["doc_id"],
                        "statute_id": s_obj["statute_id"],
                        "akta_code": c.akta_code,
                        "akta_title": c.akta_title,
                        "section": c.section,
                        "text": s_obj["verbatim_text_bm"],
                        "score": c.score,
                        "verbatim": True,
                    }
                )

        if not citations_dict and legal_lib.statute_sections_verbatim:
            # Cari seksyen kesalahan sebenar dari Akta yang sepadan — JANGAN sekali-kali jatuh ke Seksyen 1 / Seksyen 2 Tafsiran!
            fallback_sec = next(
                (
                    s
                    for s in legal_lib.statute_sections_verbatim
                    if s.get("is_offence_provision")
                    and not is_non_offence_or_definition_section(s)
                    and (
                        not matched_akta_code
                        or matched_akta_code.lower() in canonical_akta_code_for_statute(s["statute_id"]).lower()
                    )
                ),
                None,
            ) or next(
                (
                    s
                    for s in legal_lib.statute_sections_verbatim
                    if s.get("is_offence_provision") and not is_non_offence_or_definition_section(s)
                ),
                None,
            )
            if fallback_sec:
                fb_act = canonical_akta_code_for_statute(fallback_sec["statute_id"])
                citations_dict.append(
                    {
                        "chunk_id": fallback_sec["doc_id"],
                        "doc_id": fallback_sec["doc_id"],
                        "statute_id": fallback_sec["statute_id"],
                        "akta_code": fb_act,
                        "akta_title": fb_act,
                        "section": f"Seksyen {fallback_sec['section_code']} - {fallback_sec['section_heading']}"
                        if not str(fallback_sec["section_code"]).lower().startswith(("seksyen", "peraturan", "jadual"))
                        else f"{fallback_sec['section_code']} - {fallback_sec['section_heading']}",
                        "text": fallback_sec["verbatim_text_bm"],
                        "score": 0.85,
                        "verbatim": True,
                    }
                )

        element_evals = [
            off["element_evaluation"]
            for off in (grounding.get("candidate_offences") or [])
            if isinstance(off.get("element_evaluation"), dict)
        ]

        # Jika soalan menyebut undang-undang yang telah dimansuhkan (cth. PPKHT 2004 / Ordinan Darurat 2021), masukkan amaran jelas
        repealed_warnings = grounding.get("repealed_matches") or []
        perangkap_merged = list(matched.get("perangkap_kesilapan") or [])
        for rw in repealed_warnings:
            msg = f"{rw['warning_message_bm']} ({rw['key_differences_note']})"
            if msg not in perangkap_merged:
                perangkap_merged.insert(0, msg)

        # Mulakan dengan matriks SOP pakar tempatan / rujukan RAG (< 15ms)
        result: Dict[str, Any] = {
            "scenario_id": matched["id"],
            "akta_disyorkan": matched["akta_utama"],
            "tajuk_nasihat": matched["tajuk"],
            "ringkasan_keputusan": matched.get("ringkasan_keputusan") or matched["keputusan_tindakan"],
            "keputusan_tindakan": matched["keputusan_tindakan"],
            "sesuai_buka_ip": matched["sesuai_buka_ip"],
            "alasan_keputusan": matched["alasan_keputusan"],
            "cadangan_pertuduhan": matched["cadangan_pertuduhan"],
            "sop_lapangan": matched["sop_lapangan"],
            "eksibit_wajib": matched["eksibit_wajib"],
            "perangkap_kesilapan": perangkap_merged,
            "templat_ringkas": matched["templat_ringkas"],
            "engine_used": "Rujukan Pantas UIP" if confident_match else "Carian Akta UIP",
            "ai_attempted": False,
            "ai_succeeded": False,
            "fallback_reason": None,
            "from_qa_collection": False,
            "matched_collection_id": None,
            "matched_collection_question": None,
            "matched_collection_similarity": None,
            "matched_collection_ask_count": None,
            "statute_library_version": legal_lib.statute_library_version,
            "cache_status": "ACTIVE",
            "element_evaluations": element_evals,
            "repealed_warnings": repealed_warnings,
            "amendment_companions_applied": grounding.get("amendment_companions_applied") or [],
            "is_fallback_response": bool(matched.get("is_fallback_response", False)),
            "is_followup": has_followup_history,
            "auto_escalated": False,
            "route_decision": route_info_public,
        }

        if prefetched_bkkm_hits:
            result["bkkm_puu_citations"] = [h.to_dict() for h in prefetched_bkkm_hits]

        cache_key: Optional[str] = None
        if should_call_ai and not has_live_ai:
            result["ai_attempted"] = ai_requested
            if ai_requested:
                result["ai_succeeded"] = False
                result["is_fallback_response"] = True
                result["engine_used"] = "Enjin RAG Akta & SOP KKM (Tanpa AI)"
                if ai_circuit_open:
                    circ_info = get_gemini_circuit_status()
                    from backend.core.model_router import friendly_gemini_circuit_message

                    result["fallback_reason"] = friendly_gemini_circuit_message(str(circ_info.get("kind") or "billing_402"))
                else:
                    result["fallback_reason"] = (
                        "Bantuan AI belum diaktifkan. Jawapan di bawah dijana terus daripada RAG Pustaka Akta AGC, Matriks 108 Kesalahan & 33 SOP KKM 2024."
                    )
        elif should_call_ai:
            result["ai_attempted"] = True

            cache_key = "|".join(
                [
                    legal_lib.statute_library_version,
                    "sop-brain-2024-v1",
                    safe_question_for_llm.lower(),
                    safe_history_for_llm.lower()[:240],
                    akta_hint,
                    scenario_id or "",
                    "deep" if ai_requested else "auto",
                    settings.reasoning_model,
                    settings.multimodal_model,
                    settings.standard_fallback_model,
                ]
            )
            # Apabila pengguna klik secara eksplisit 'Semakan Mendalam dengan AI' (use_ai=True),
            # sentiasa jalankan analisis AI segar (jangan pulangkan cache lama) supaya pengguna nampak kupasan mendalam yang baharu!
            with self._consult_cache_lock:
                cached_ai = None if ai_requested else self._consult_cache.get(cache_key)
            if cached_ai:
                result.update(cached_ai)
                result["ai_attempted"] = True
                result["ai_succeeded"] = True
                result["fallback_reason"] = None
                result["is_fallback_response"] = False
                result["engine_used"] = f"{cached_ai.get('engine_used', 'Analisis AI')} (Pantas)"
            else:
                statutory_context_block = grounding["statutory_context_block"]
                amendment_directives_list = grounding.get("amendment_directives") or []
                amendment_rule_str = (
                    "6) KEUTAMAAN AKTA PINDAAN TERKINI (MANDATORI — LABEL `[NOTA PINDAAN]`): "
                    + " | ".join(amendment_directives_list)
                    + "\n"
                    if amendment_directives_list
                    else ""
                )

                # PERINGKAT 2 (DUAL KNOWLEDGE STORE): Suntik teks penuh Markdown SOP aktif (tanpa chunking pecah)
                # bersama konteks statut verbatim sedia ada (`konteks_statut_tambahan`)
                full_sops_xml = ""
                sop_router_header = ""
                nota_852_guard = ""
                if sop_brain is not None and sop_route is not None:
                    full_sops_xml = sop_brain.load_full_sops(sop_route.selected_sop_ids)
                    sop_router_header = (
                        f"KEPUTUSAN ROUTER SOP (PERINGKAT 1): Akta={sop_route.akta_terlibat} | "
                        f"SOP Aktif Dipilih={sop_route.selected_sop_ids} | Sebab={sop_route.sebab_pilihan}\n"
                    )
                    if sop_route.amaran_statut_mansuh:
                        sop_router_header += f"AMARAN STATUT MANSUH: {sop_route.amaran_statut_mansuh}\n"
                    if sop_route.melibatkan_akta_852:
                        nota_852_guard = (
                            "[PERINGATAN SISTEM WAJIB: Kes ini melibatkan produk merokok/vape/OBD. "
                            "PPKHT 2004 telah MANSUH sejak 1 Oktober 2024. WAJIB guna Akta 852 sahaja dan sertakan [NOTA PINDAAN].]\n"
                        )

                # Semak sama ada templat padanan selari dengan kesalahan teratas grounding supaya templat tidak memutarbelitkan AI!
                top_cand_sec = str((grounding.get("candidate_offences") or [{}])[0].get("offence_section") or "").lower()
                matched_first_sec = str((matched.get("cadangan_pertuduhan") or [{}])[0].get("seksyen_kesalahan") or "").lower()
                top_sec_digits = re.findall(r"\d+[A-Za-z]?", top_cand_sec)
                preset_aligns_with_grounding = bool(
                    scenario_id
                    or not top_sec_digits
                    or (top_sec_digits[0] in matched_first_sec)
                )
                charges_summary = "\n".join(
                    f"- {c.get('perihal', '')}: {c.get('seksyen_kesalahan', '')} | Hukuman: {c.get('seksyen_hukuman', '')}"
                    for c in matched.get("cadangan_pertuduhan", [])
                )
                ref_block = (
                    f"RUJUKAN TEMPLAT SOP UMUM ({matched['tajuk']}) — GUNAKAN SEBAGAI PANDUAN SAHAJA, ABAIKAN JIKA SOALAN PPKP MEMBINCANGKAN KESALAHAN/PIHAK/PENGECUALIAN BERBEZA:\n"
                    f"Keputusan asas templat: {matched['keputusan_tindakan']}\n"
                    f"Pertuduhan templat:\n{charges_summary}\n\n"
                    if (confident_match and preset_aligns_with_grounding)
                    else "ANALISIS TERUS DARIPADA SOALAN PPKP, DOKUMEN SOP KKM PENUH YANG DISUNTIK, [KATALOG RINGKAS SEMUA KESALAHAN DOMAIN], DAN [TEKS PENUH VERBATIM WARTA] DI BAWAH.\n\n"
                )
                deep_mode_instruction = (
                    "\nMOD SEMAKAN MENDALAM (DIMINTA KHUSUS OLEH PEGAWAI):\n"
                    "- GAYA DIRECT-ANSWER FIRST: Ayat pertama dalam `ringkasan_keputusan`, `keputusan_tindakan`, dan `alasan_keputusan` (kotak 1. KEPUTUSAN SEGERA) WAJIB menjawab terus soalan spesifik pegawai dengan kata putus ('BOLEH ...' / 'TIDAK BOLEH ...' / 'WAJIB ...' / 'TIADA KESALAHAN ...') berserta seksyen tepat & syarat utama — bukan syarahan umum.\n"
                    "- Guna Bahasa Melayu harian PPKP yang jelas, padat, dan terus kepada tindakan; elakkan bahasa sastera atau jargon IT/akademik.\n"
                    "- Nilai setiap fakta, alasan/pembelaan, pengecualian Jadual, dan siapa yang memikul tanggungjawab di bawah akta (cth. tuan punya vs penghuni, penyewa vs pengurusan bangunan, individu vs syarikat) berdasarkan teks asal Warta dalam <STATUT_TERKINI_DISAHKAN> dan SOP penuh yang dibekalkan.\n"
                    "- Nyatakan bukti penting, barang kes wajib, nombor Lampiran SOP tepat, dan hujah pembelaan yang perlu dijangka oleh PPKP/TPR.\n"
                    if ai_requested
                    else ""
                )
                bkkm_prompt_block = ""
                if prefetched_bkkm_hits or prefetched_agent_summary:
                    bkkm_lines = [
                        f"- [{h.title}]: {str(h.snippet or '')[:450]}"
                        for h in (prefetched_bkkm_hits or [])
                        if getattr(h, "snippet", None)
                    ]
                    parts_bkkm: List[str] = []
                    if prefetched_agent_summary:
                        parts_bkkm.append(f"RINGKASAN CARIAN AGENT SEARCH:\n{prefetched_agent_summary[:900]}")
                    if bkkm_lines:
                        parts_bkkm.append("PETIKAN DOKUMEN BKKM, PUU KKM, SOP & MAKMAL:\n" + "\n".join(bkkm_lines))
                    if parts_bkkm:
                        bkkm_prompt_block = "\n\n".join(parts_bkkm) + "\n\n"
                base_closed_book_prompt = (
                    f"{PAKAR_UIP_SYSTEM_PROMPT}\n\n"
                    "=== ARAHAN RUJUKAN RASMI (AKTA MENGATASI SOP) & FORMAT JAWAPAN ===\n"
                    "0) FOKUS 100% PADA SOALAN SEBENAR PEGAWAI & GAYA DIRECT-ANSWER FIRST: Baca dengan teliti apa yang ditanya (siapa pelaku/pihak terlibat, apa perbuatan atau peninggalan, apa alasan/pengecualian yang disebut). "
                    "Ayat pertama `ringkasan_keputusan`, `keputusan_tindakan`, dan `alasan_keputusan` (kotak 1. KEPUTUSAN SEGERA) MESTI menjawab terus soalan spesifik pegawai dengan kata putus tegas ('BOLEH ...' / 'TIDAK BOLEH ...' / 'WAJIB ...' / 'TIADA KESALAHAN ...') beserta seksyen tepat & syarat utama — DILARANG memberi syarahan umum atau pengenalan panjang, dan JANGAN guna bahasa sastera atau jargon IT. "
                    "JANGAN sesekali menjawab tentang seksyen lain yang tidak ditanya (contohnya: jika soalan tentang tiada tanda larangan merokok oleh peniaga, rujuk Seksyen 18(1)(a) & P.U. (A) 258/2024 — BUKAN Seksyen 16(2) perokok individu!). "
                    "Semak [KATALOG RINGKAS SEMUA KESALAHAN DOMAIN], [TEKS PENUH VERBATIM WARTA], dan DOKUMEN SOP KKM PENUH YANG DISUNTIK.\n"
                    "1) WAJIB kelaskan `status_kesalahan` kepada tepat satu daripada 2 nilai: `TIADA_KESALAHAN` atau `ADA_KESALAHAN`, serta tulis `ringkasan_keputusan` 1–2 baris bergaya Direct-Answer First yang tegas dan terus menjawab soalan pegawai.\n"
                    "   - Jika `TIADA_KESALAHAN`: jelaskan dengan tepat mengapa perbuatan/situasi itu tidak menjadi kesalahan atau termasuk dalam pengecualian Jadual dalam `sebab_tidak_menyalahi`, berikan langkah susulan pentadbiran/bukti tambahan dalam `langkah_susulan_ppkp`, dan kosongkan `cadangan_pertuduhan`.\n"
                    "   - Jika `ADA_KESALAHAN`: letakkan seksyen kesalahan PALING UTAMA bagi soalan pegawai di indeks pertama `cadangan_pertuduhan[0]`, nyatakan hukuman & status kompaun tepat, tindakan segera, langkah SOP bernombor kronologi dengan petikan `[Kod SOP, Langkah X, Muka Surat PDF: Y]` (jika SOP disuntik), dan eksibit + nombor Lampiran wajib.\n"
                    "2) Anda DILARANG KERAS memetik mana-mana nombor seksyen, peraturan, denda, atau kompaun yang TIDAK WUJUD dalam blok <STATUT_TERKINI_DISAHKAN> atau SOP yang disuntik, dan DILARANG mencadangkan Seksyen 2 (Tafsiran) sebagai seksyen kesalahan.\n"
                    "3) WAJIB semak unsur mandatori dan pengecualian/perangkap sebenar dalam teks Warta sebelum memutuskan kesalahan. "
                    "Jika fakta soalan jelas memenuhi pengecualian statutori atau unsur mandatori tidak dipenuhi (cth. pemilikan pasif vape pelajar tanpa menghisap/membeli, merokok di tempat letak kereta awam terbuka R&R Bil. 24, kabinet bertutup legap P.U.(A) 260/2024, pembersihan dapur tanpa menjual semasa perintah tutup S.11, makanan luput diasingkan untuk pelupusan, takungan kosong tiada larva S.13(1) Akta 154, premis berkunci tiada penghuni S.21 Akta 154, atau COVID-19 pasca 15 Julai 2024 tanpa perintah bertulis S.14A(1)/S.15(1)/S.14), WAJIB tetapkan `status_kesalahan = 'TIADA_KESALAHAN'`.\n"
                    "4) DILARANG mencadangkan sebarang akta/peraturan dalam SENARAI HITAM PERUNTUKAN DIMANSUHKAN (seperti PPKHT 2004 atau Ordinan Darurat 2021).\n"
                    "5) Bagi setiap cadangan_pertuduhan (jika ADA_KESALAHAN), wajib sertakan 5 kunci tepat: perihal, seksyen_kesalahan, seksyen_hukuman, hukuman_maksimum, boleh_kompaun.\n"
                    f"{amendment_rule_str}"
                    "7) RUJUKAN SILANG AKTA LAIN (LEX SPECIALIS & BATASAN KUASA PPKP vs PDRM): "
                    "Sentiasa semak Akta KKM spesifik dahulu (Akta 852, 281, 154, 342). "
                    "Apabila kesalahan/prosedur TIADA dalam akta spesifik tersebut, rujuk akta sokongan rasmi yang dibekalkan dalam <STATUT_TERKINI_DISAHKAN>: "
                    "(a) Kanun Keseksaan [Akta 574] bagi halangan (S.186 — khususnya bagi Akta 852 yang tiada seksyen halangan am selain S.27(3)/S.31(3)/S.32(7)), tentangan sitaan (S.183), ugutan (S.189/S.506), serangan (S.353), penyamaran PPKP (S.170), pemalsuan sijil/dokumen (S.465/468/471), maklumat/aduan palsu (S.177/182), penipuan (S.420) — WAJIB nyatakan PPKP TIADA kuasa kompaun/siasat Akta 574 dan WAJIB buat Laporan Polis S.107 KTJ (dan S.108(2) OTI jika Non-Seizable); "
                    "(b) Kanun Tatacara Jenayah [Akta 593] bagi tatacara siasatan, rakaman S.112, diari S.119, waran geledah S.54/56/62, penzahiran S.51A, laporan kimia S.399 & pelupusan barang kes S.407/407A; "
                    "(c) Akta Polis 1967 [Akta 344] bagi permohonan bantuan/iringan polis operasi kebersihan & kuarantin (S.20(3)(c)) — tegaskan S.90 hanya untuk halangan terhadap pegawai polis, bukan PPKP; "
                    "(d) Akta Tafsiran 1948 dan 1967 [Akta 388] (SATU akta bersepadu) bagi kiraan 10 hari bersih & cuti umum (S.54), serahan pos berdaftar (S.12), kesan pemansuhan PPKHT 2004 (S.30), kuasa batal/pinda perintah melalui S.40(1)/S.37/S.22 (BUKAN S.47 yang hanya pelantikan/pemecatan pegawai), pendekatan tujuan (S.17A) & larangan hukuman berganda (S.59); "
                    "(e) Akta Mahkamah Rendah 1948 [Akta 92] bagi bidang kuasa & had hukuman Mahkamah Majistret (S.85/87/88) vs Mahkamah Sesyen (S.63/64) — nyatakan jurang Akta 281 yang tiada klausa non-obstante berbanding S.43 Akta 852, S.23A Akta 154 & S.24A Akta 342.\n"
                    "8) WAJIB isi `nota_pindaan` dengan label `[NOTA PINDAAN]` jika teks SOP (15 Feb 2024) bercanggah dengan Akta 852 atau pindaan akta terkini; dan isi `jawapan_4_lapisan_sop` secara padat mengikut 4 Lapisan Bukti (1. Penilaian Awal, 2. Punca Kuasa & Seksyen, 3. Tatacara & Kod SOP + Muka Surat PDF, 4. Borang/Lampiran Wajib & Rujukan Silang).\n"
                    f"{deep_mode_instruction}\n"
                    f"{sop_router_header}"
                    f"{nota_852_guard}"
                    f"{(safe_history_for_llm + chr(10) + chr(10)) if safe_history_for_llm else ''}"
                    f"SOALAN PPKP:\n{safe_question_for_llm}\n\n"
                    f"DOKUMEN SOP KKM PENUH YANG DISUNTIK:\n{full_sops_xml}\n\n"
                    f"{bkkm_prompt_block}"
                    f"{('<GARIS_PANDUAN_TIBI_2026_RASMI>' + chr(10) + self._get_gp_tibi_2026_context(effective_question) + chr(10) + '</GARIS_PANDUAN_TIBI_2026_RASMI>' + chr(10) + chr(10)) if self._get_gp_tibi_2026_context(effective_question) else ''}"
                    f"{ref_block}"
                    f"<STATUT_TERKINI_DISAHKAN>\n{statutory_context_block}\n</STATUT_TERKINI_DISAHKAN>"
                )
                model_candidates = (
                    [
                        settings.reasoning_model,
                        settings.multimodal_model,
                        settings.standard_fallback_model,
                    ]
                    if force_ai
                    else [
                        settings.multimodal_model,
                        settings.reasoning_model,
                        settings.standard_fallback_model,
                    ]
                )
                # Guardrail Wajib: thinking_level terkawal & max_output_tokens=32768 bagi Gemini Helium / Gemini 4
                ai_json, used_model = self.router._call_gemini_structured_json(
                    model_candidates=model_candidates,
                    input_payload=base_closed_book_prompt,
                    schema=_AdvisorLLMSchema.model_json_schema(),
                    temperature=0.0,
                    prefer_flash=not force_ai,
                    prefer_fast_gc=True,
                    max_output_tokens=32768,
                    thinking_level="medium" if force_ai else "low",
                )

                def _clean_ai_text(val: Any, fallback: str = "") -> str:
                    s = str(val if val is not None else fallback).strip()
                    if not s or s.lower() == "none":
                        s = fallback
                    # Buang kebocoran jargon sistem/prompt dan tukar istilah aras tinggi/jargon kepada Bahasa Melayu mudah faham PPKP
                    s = re.sub(
                        r"</?(?:STATUTORY_CONTEXT|STATUT_TERKINI_DISAHKAN|TIADA_SOP_KHUSUS)>|"
                        r"Closed-Book(?:\s+Verbatim\s+AGC)?|validateLegalOutput|master_offences_matrix|"
                        r"statute_sections_verbatim|Zero-Hallucination\s+Grounding|Enterprise\s+Search|"
                        r"Semantic\s+Ranking|Dual\s+Knowledge\s+Store|Strict\s+Statutory",
                        "",
                        s,
                        flags=re.I,
                    )
                    for _jargon_pat, _plain_bm in (
                        (r"\blex\s+specialis\b", "utamakan akta khusus KKM dahulu"),
                        (r"\bklausa\s+non-obstante\b", "kuasa hukuman penuh di bawah akta ini"),
                        (r"\bnon-obstante\b", "kuasa hukuman penuh"),
                        (r"\bpenzahiran\b", "serahan dokumen (S.51A)"),
                        (r"\beskalasi\b", "rujukan lanjut"),
                        (r"\bstatutori\b", "undang-undang"),
                        (r"\bmukadimah\b", "pengenalan"),
                        (r"\bjustifikasi\b", "sebab"),
                    ):
                        s = re.sub(_jargon_pat, _plain_bm, s, flags=re.I)
                    return re.sub(r"\s{2,}", " ", s).strip()

                def _clean_ai_list(val: Any, fallback: List[str]) -> List[str]:
                    if isinstance(val, str):
                        items = [line.strip(" -•\t") for line in val.splitlines() if line.strip()]
                    elif isinstance(val, list):
                        items = [_clean_ai_text(it) for it in val if it is not None and str(it).strip()]
                    else:
                        items = []
                    items = [x for x in items if x]
                    return items if items else list(fallback)

                def _coerce_bool(val: Any, default: bool) -> bool:
                    if isinstance(val, bool):
                        return val
                    if isinstance(val, str):
                        low = val.strip().lower()
                        if low in ("true", "ya", "yes", "1"):
                            return True
                        if low in ("false", "tidak", "no", "0", ""):
                            return False
                    return default

                def _build_ai_patch(raw_ai: Dict[str, Any]) -> Dict[str, Any]:
                    raw_status = str(raw_ai.get("status_kesalahan") or "").strip().upper()
                    raw_charges = raw_ai.get("cadangan_pertuduhan")
                    fallback_charges = matched.get("cadangan_pertuduhan", []) if preset_aligns_with_grounding else []
                    patch: Dict[str, Any] = {
                        "akta_disyorkan": self._canonicalize_akta_code(
                            _clean_ai_text(raw_ai.get("akta_disyorkan")),
                            result["akta_disyorkan"],
                        ),
                        "tajuk_nasihat": _clean_ai_text(raw_ai.get("tajuk_nasihat"), result["tajuk_nasihat"]),
                        "ringkasan_keputusan": _clean_ai_text(
                            raw_ai.get("ringkasan_keputusan") or raw_ai.get("keputusan_tindakan"),
                            result["ringkasan_keputusan"],
                        ),
                        "keputusan_tindakan": _clean_ai_text(raw_ai.get("keputusan_tindakan"), result["keputusan_tindakan"]),
                        "sesuai_buka_ip": _coerce_bool(raw_ai.get("sesuai_buka_ip"), bool(result["sesuai_buka_ip"])),
                        "alasan_keputusan": _clean_ai_text(raw_ai.get("alasan_keputusan"), result["alasan_keputusan"]),
                        "sebab_tidak_menyalahi": _clean_ai_text(raw_ai.get("sebab_tidak_menyalahi"), ""),
                        "langkah_susulan_ppkp": _clean_ai_list(raw_ai.get("langkah_susulan_ppkp"), []),
                        "cadangan_pertuduhan": (
                            []
                            if raw_status == "TIADA_KESALAHAN"
                            else self._normalize_charge_items(raw_charges, fallback_charges)
                        ),
                        "sop_lapangan": _clean_ai_list(raw_ai.get("sop_lapangan"), result["sop_lapangan"]),
                        "eksibit_wajib": _clean_ai_list(raw_ai.get("eksibit_wajib"), result["eksibit_wajib"]),
                        "perangkap_kesilapan": _clean_ai_list(raw_ai.get("perangkap_kesilapan"), result["perangkap_kesilapan"]),
                        "templat_ringkas": _clean_ai_text(raw_ai.get("templat_ringkas"), result["templat_ringkas"]),
                        "nota_pindaan": _clean_ai_text(raw_ai.get("nota_pindaan"), "") or None,
                        "jawapan_4_lapisan_sop": str(raw_ai.get("jawapan_4_lapisan_sop") or "").strip() or None,
                    }
                    if raw_status in ("TIADA_KESALAHAN", "ADA_KESALAHAN"):
                        patch["status_kesalahan"] = raw_status
                    return patch

                # FASA 3.3: Pengesah Kod Pasca-Penjanaan + Self-Correction Retry jika gagal validasi
                if ai_json:
                    candidate_patch = _build_ai_patch(ai_json)
                    ai_val = validate_legal_output(
                        candidate_patch, lib_snapshot, question_context=effective_question
                    )
                    if not ai_val["passed"]:
                        retry_prompt = (
                            f"{base_closed_book_prompt}\n\n"
                            "AMARAN SELF-CORRECTION (RALAT VALIDASI PUSTAKA AKTA PADA JAWAPAN SEBELUMNYA):\n"
                            f"{ai_val['warning_banner']}\n"
                            "Sila betulkan jawapan anda serta-merta dengan membuang semua petikan seksyen tidak wujud/dimansuhkan dan mematuhi semakan unsur mandatori!"
                        )
                        retry_json, retry_model = self.router._call_gemini_structured_json(
                            model_candidates=model_candidates,
                            input_payload=retry_prompt,
                            schema=_AdvisorLLMSchema.model_json_schema(),
                            temperature=0.0,
                            prefer_flash=True,
                            prefer_fast_gc=True,
                            max_output_tokens=32768,
                            thinking_level="low",
                        )
                        if retry_json:
                            candidate_patch = _build_ai_patch(retry_json)
                            used_model = f"{retry_model} (Disemak Semula)"
                            ai_val = validate_legal_output(
                                candidate_patch, lib_snapshot, question_context=effective_question
                            )

                    if ai_val["passed"]:
                        engine_prefix = "Semakan Mendalam AI" if ai_requested else "Analisis AI"
                        upgraded_sid = (
                            "ai_custom_query"
                            if result.get("scenario_id") == "rag_custom_query"
                            else result.get("scenario_id")
                        )
                        ai_patch = {
                            **candidate_patch,
                            "scenario_id": upgraded_sid,
                            "engine_used": f"{engine_prefix} ({used_model})",
                            "ai_attempted": True,
                            "ai_succeeded": True,
                            "fallback_reason": None,
                            "is_fallback_response": False,
                            "auto_escalated": bool(auto_escalated and not ai_requested),
                            "legal_validation": ai_val,
                        }
                        if not has_followup_history:
                            with self._consult_cache_lock:
                                if len(self._consult_cache) >= 64:
                                    self._consult_cache.clear()
                                self._consult_cache[cache_key] = ai_patch
                        result.update(ai_patch)
                    else:
                        logger.warning("Semakan AI gagal validasi akta: %s", ai_val.get("warning_banner"))
                        result["ai_attempted"] = True
                        result["ai_succeeded"] = False
                        result["is_fallback_response"] = True
                        result["fallback_reason"] = (
                            "Cadangan AI tidak sepadan dengan rujukan teks rasmi akta. "
                            "Sistem memaparkan rujukan asas sahaja bagi memastikan ketepatan undang-undang."
                        )
                        # Sahkan semula jawapan rujukan tempatan (fallback) yang benar-benar dipulangkan kepada pengguna
                        result["legal_validation"] = None
                else:
                    err_detail = self.router._last_ai_error or (
                        "Bantuan AI sedang tergendala buat sementara waktu. Jawapan dijana daripada RAG Pustaka Akta AGC & 33 SOP KKM 2024."
                    )
                    logger.warning("Tanya Pakar fallback ke enjin RAG tempatan: %s", err_detail)
                    result["ai_attempted"] = True
                    result["ai_succeeded"] = False
                    result["is_fallback_response"] = True
                    result["fallback_reason"] = err_detail
                    result["engine_used"] = "Enjin RAG Akta & SOP KKM (Tanpa AI)"
                    # Lapisan 1 pemulihan 402: cuba padanan selamat Bank Q&A (ambang 0.76) jika belum dicuba/ditemui
                    recovered_qa = None
                    if (
                        not force_ai
                        and not scenario_id
                        and not has_followup_history
                        and self.db is not None
                        and len((question or "").strip()) >= 8
                    ):
                        try:
                            cand_rec = self.db.find_similar_answered_question(
                                question=question,
                                akta_hint=effective_akta_hint,
                                min_score=0.76,
                            )
                            if cand_rec and isinstance(cand_rec.get("answer"), dict):
                                ans_r = dict(cand_rec["answer"])
                                if ans_r.get("scenario_id") not in ("rag_custom_query", "unindexed_statute_guard"):
                                    self._enrich_two_branch_structure(ans_r, question, is_fallback=False)
                                    self._attach_sop_brain_metadata(ans_r, question, grounding)
                                    if validate_legal_output(ans_r, lib_snapshot, question_context=question).get("passed"):
                                        recovered_qa = (cand_rec, ans_r)
                        except Exception:
                            recovered_qa = None
                    if recovered_qa is not None:
                        cand_rec, ans_r = recovered_qa
                        sim_p = int(cand_rec.get("similarity_percent") or 80)
                        result.update(ans_r)
                        result["ai_attempted"] = True
                        result["ai_succeeded"] = False
                        result["is_fallback_response"] = True
                        result["fallback_reason"] = err_detail
                        result["from_qa_collection"] = True
                        result["matched_collection_id"] = cand_rec.get("id")
                        result["matched_collection_question"] = cand_rec.get("question")
                        result["matched_collection_similarity"] = sim_p
                        result["engine_used"] = f"Koleksi Q&A Pakar · Padanan {sim_p}% (Mod RAG Tempatan)"
                    elif not is_nuanced_question and not any(ev.get("action_blocked") for ev in element_evals):
                        # Lapisan 2: cuba padanan tegas 26 senario jika sejajar dengan candidate_offences[0]
                        sc_rec, _sc_kw, sc_conf = self._match_composite_scenarios(
                            contextual_question,
                            akta_hint=effective_akta_hint,
                            scenario_id=None,
                            allowed_acts=allowed_acts or None,
                        )
                        if sc_conf:
                            top_c_sec = str((grounding.get("candidate_offences") or [{}])[0].get("offence_section") or "").lower()
                            sc_sec = str((sc_rec.get("cadangan_pertuduhan") or [{}])[0].get("seksyen_kesalahan") or "").lower()
                            c_nums = re.findall(r"\d+[A-Za-z]?", top_c_sec)
                            if not c_nums or c_nums[0] in sc_sec:
                                result.update({
                                    "scenario_id": sc_rec["id"],
                                    "akta_disyorkan": sc_rec["akta_utama"],
                                    "tajuk_nasihat": sc_rec["tajuk"],
                                    "ringkasan_keputusan": sc_rec.get("ringkasan_keputusan") or sc_rec["keputusan_tindakan"],
                                    "keputusan_tindakan": sc_rec["keputusan_tindakan"],
                                    "sesuai_buka_ip": sc_rec["sesuai_buka_ip"],
                                    "alasan_keputusan": sc_rec["alasan_keputusan"],
                                    "cadangan_pertuduhan": sc_rec["cadangan_pertuduhan"],
                                    "sop_lapangan": sc_rec["sop_lapangan"],
                                    "eksibit_wajib": sc_rec["eksibit_wajib"],
                                    "perangkap_kesilapan": list(sc_rec.get("perangkap_kesilapan") or []),
                                    "templat_ringkas": sc_rec["templat_ringkas"],
                                    "engine_used": "Rujukan Pantas UIP + RAG Akta (Tanpa AI)",
                                })

        # PENYELARASAN PASCA-JAWAPAN: Selaraskan `element_evaluations` dan `statutory_citations`
        # supaya 100% sepadan dengan kesalahan SEBENAR yang dipilih oleh jawapan (bukan sisa pra-AI yang bercanggah!)
        self._reconcile_post_answer_grounding(
            result=result,
            effective_question=effective_question,
            legal_lib=legal_lib,
            citations_dict=citations_dict,
            verbatim_by_doc_id=verbatim_by_doc_id,
        )

        self._enrich_two_branch_structure(
            result,
            effective_question,
            is_fallback=bool(result.get("is_fallback_response") and not result.get("ai_succeeded")),
        )
        result["draf_teks_kes_cadangan"] = (
            ""
            if result.get("status_kesalahan") == "TIADA_KESALAHAN"
            else self._build_prefilled_case_template(
                {**matched, "akta_utama": result["akta_disyorkan"], "templat_ringkas": result["templat_ringkas"]},
                officer_profile=officer_profile,
            )
        )
        result["statutory_citations"] = citations_dict

        # Lampirkan metadata Otak SOP KKM 2024 pada SEMUA jawapan (termasuk Mod Pantas / luar talian)
        self._attach_sop_brain_metadata(
            result,
            effective_question,
            grounding,
            sop_brain=sop_brain,
            sop_route=sop_route,
            sop_route_mode=sop_route_mode,
        )

        # Agent Search (BKKM/PUU + CheckGrounding): jalan untuk jawapan AI sebenar (`ai_succeeded=True`) sahaja;
        # LANGKAU pada laluan pantas luar talian, fallback gagal AI, atau from_qa_collection
        if should_run_cloud_pipeline and result.get("ai_succeeded") and not result.get("from_qa_collection"):
            try:
                from backend.rag.agent_search_client import get_agent_search_client

                agent_search = get_agent_search_client()
                if agent_search.is_active:
                    bkkm_hits = (
                        prefetched_bkkm_hits
                        if prefetched_bkkm_hits is not None
                        else agent_search.search_bkkm_and_puu(
                            query=safe_question_for_llm,
                            include_sop_store=True,
                            authority_tier=None,
                            page_size=5,
                        )
                    )
                    if bkkm_hits and not result.get("bkkm_puu_citations"):
                        result["bkkm_puu_citations"] = [h.to_dict() for h in bkkm_hits]

                    grounding_facts: List[Dict[str, Any]] = [
                        {
                            "fact_text": str(c.get("text") or ""),
                            "attributes": {
                                "source": f"{c.get('akta_code', '')} {c.get('section', '')}".strip(),
                                "doc_id": str(c.get("doc_id") or c.get("chunk_id") or ""),
                            },
                        }
                        for c in citations_dict[:8]
                        if str(c.get("text") or "").strip()
                    ]
                    if safe_question_for_llm:
                        grounding_facts.append(
                            {
                                "fact_text": f"Fakta kes pertanyaan pegawai: {safe_question_for_llm[:600]}",
                                "attributes": {
                                    "source": "Fakta Kes PPKP",
                                    "doc_id": "question_facts",
                                },
                            }
                        )
                    for cand_off in (grounding.get("candidate_offences") or [])[:4]:
                        if not isinstance(cand_off, dict):
                            continue
                        comp_d = cand_off.get("compound_info") or {}
                        pen_d = cand_off.get("penalty_first_offence") or {}
                        cand_fact = (
                            f"{cand_off.get('canonical_akta_code', '')} {cand_off.get('offence_section', '')}: "
                            f"{cand_off.get('offence_title', '')}. "
                            f"Hukuman ({cand_off.get('penalty_section', '')}): {pen_d.get('verbatim_penalty', '')}. "
                            f"Status kompaun: {comp_d.get('compound_amount_or_limit', '')}"
                        ).strip()
                        if cand_fact:
                            grounding_facts.append(
                                {
                                    "fact_text": cand_fact,
                                    "attributes": {
                                        "source": f"Matriks {cand_off.get('offence_id', '')}".strip(),
                                        "doc_id": str(cand_off.get("offence_id") or ""),
                                    },
                                }
                            )
                    if prefetched_agent_summary:
                        grounding_facts.append(
                            {
                                "fact_text": prefetched_agent_summary[:1200],
                                "attributes": {"source": "Ringkasan Agent Search KKM", "doc_id": "agent_summary"},
                            }
                        )
                    for adir in (grounding.get("amendment_directives") or [])[:4]:
                        if str(adir or "").strip():
                            grounding_facts.append(
                                {
                                    "fact_text": str(adir).strip(),
                                    "attributes": {"source": "Arahan Pindaan Terkini", "doc_id": "amendment_dir"},
                                }
                            )
                    for bh in bkkm_hits:
                        if bh.snippet:
                            grounding_facts.append(
                                {
                                    "fact_text": bh.snippet,
                                    "attributes": {
                                        "source": bh.title,
                                        "doc_id": bh.document_id,
                                        "authority_tier": str(bh.authority_tier),
                                    },
                                }
                            )
                    # Sertakan kandungan langkah kerja SOP KKM 2024 TANPA YAML frontmatter supaya semakan fakta tepat
                    for sop_ref in (result.get("sop_references") or [])[:3]:
                        if not isinstance(sop_ref, dict) or sop_brain is None:
                            continue
                        sid_ref = str(sop_ref.get("sop_id") or "").strip()
                        if not sid_ref:
                            continue
                        sop_body_parts: List[str] = []
                        try:
                            sop_detail = sop_brain.get_sop_markdown(sid_ref) or {}
                            structured_sop = sop_detail.get("structured")
                            if isinstance(structured_sop, dict):
                                if structured_sop.get("punca_kuasa"):
                                    sop_body_parts.append(f"Punca Kuasa: {structured_sop.get('punca_kuasa')}")
                                langkah_items: List[Any] = []
                                for fase in (structured_sop.get("fasa_kerja") or [])[:3]:
                                    if isinstance(fase, dict):
                                        langkah_items.extend((fase.get("langkah") or [])[:4])
                                if not langkah_items:
                                    langkah_items = structured_sop.get("langkah_kerja") or structured_sop.get("prosedur") or []
                                if isinstance(langkah_items, list):
                                    for st_it in langkah_items[:8]:
                                        sop_body_parts.append(
                                            json.dumps(st_it, ensure_ascii=False)
                                            if isinstance(st_it, dict)
                                            else str(st_it)
                                        )
                            if not sop_body_parts:
                                cleaned_md = str(sop_detail.get("cleaned_markdown") or "").strip()
                                if not cleaned_md:
                                    raw_md = sop_brain.load_full_sops([sid_ref], max_sops=1).strip()
                                    cleaned_md = re.sub(r"^---\s*\n.*?\n---\s*\n?", "", raw_md, flags=re.DOTALL).strip()
                                if cleaned_md:
                                    sop_body_parts.append(cleaned_md)
                        except Exception:
                            sop_body_parts = []
                        sop_clean_fact = "\n".join(p for p in sop_body_parts if p).strip()
                        if sop_clean_fact:
                            grounding_facts.append(
                                {
                                    "fact_text": sop_clean_fact[:1800],
                                    "attributes": {
                                        "source": f"SOP KKM {sid_ref}",
                                        "doc_id": sid_ref,
                                    },
                                }
                            )

                    # Elak pengulangan 3x ringkasan+keputusan+alasan & normalisasi RM500.00 -> RM500 sebelum dihantar ke NLI CheckGrounding
                    kep_txt = str(result.get("keputusan_tindakan") or "").strip()
                    als_txt = str(result.get("alasan_keputusan") or "").strip()
                    summary_parts: List[str] = []
                    if kep_txt:
                        summary_parts.append(kep_txt)
                    if als_txt and als_txt.lower() not in kep_txt.lower():
                        summary_parts.append(als_txt)
                    answer_summary = re.sub(r"\bRM\s*(\d[\d,]*)\.00\b", r"RM\1", "\n".join(summary_parts))
                    if grounding_facts and answer_summary:
                        grounding_res = agent_search.check_grounding(
                            answer_candidate=answer_summary,
                            facts=grounding_facts,
                            threshold=settings.agent_search_grounding_threshold,
                            citation_threshold=0.50,
                            context_label="Tanya Pakar UIP",
                        )
                        result["agent_search_grounding"] = grounding_res.to_dict()
                        if not grounding_res.passed and not grounding_res.fallback_used:
                            pct = int(round(float(grounding_res.support_score or 0.0) * 100))
                            traps = list(result.get("perangkap_kesilapan") or [])
                            traps.insert(
                                0,
                                f"PERLU SEMAKAN MANUAL: Tahap padanan jawapan ini dengan teks Akta/SOP adalah rendah ({pct}%). "
                                "Sila sahkan nombor seksyen dan hukuman melalui tab Teks Asal Akta atau rujuk UIP JKN sebelum bertindak.",
                            )
                            result["perangkap_kesilapan"] = traps
            except Exception as _as_exc:
                logger.warning("Semakan Agent Search Tanya Pakar gagal (non-fatal): %s", _as_exc)

        if "legal_validation" not in result or result["legal_validation"] is None:
            result["legal_validation"] = validate_legal_output(
                result, lib_snapshot, question_context=effective_question
            )
        if cache_key and not self.passes_qa_collection_quality_gate(result):
            with self._consult_cache_lock:
                self._consult_cache.pop(cache_key, None)
        return result

    @staticmethod
    def passes_qa_collection_quality_gate(result: Dict[str, Any]) -> bool:
        """Semak sama ada jawapan layak disimpan ke `qa_collection` (bukan fallback, bebas PPKHT 2004, & support_score >= 0.70)."""
        from backend.core.database import is_qa_collection_eligible

        return is_qa_collection_eligible(result)

    @staticmethod
    def _reconcile_post_answer_grounding(
        *,
        result: Dict[str, Any],
        effective_question: str,
        legal_lib: Any,
        citations_dict: List[Dict[str, Any]],
        verbatim_by_doc_id: Dict[str, Dict[str, Any]],
    ) -> None:
        """Menyelaraskan `element_evaluations` & susunan `statutory_citations` mengikut kesalahan sebenar yang dipilih."""
        from backend.rag.legal_engine import (
            canonical_akta_code_for_statute,
            evaluate_offence_elements_against_facts,
        )

        status_up = str(result.get("status_kesalahan") or "").upper()
        charges = [c for c in (result.get("cadangan_pertuduhan") or []) if isinstance(c, dict)]
        ans_act = str(result.get("akta_disyorkan") or "").upper()

        if status_up == "TIADA_KESALAHAN":
            # Hanya kekalkan penilaian unsur yang benar-benar disekat / mempunyai unsur TIDAK TERPENUHI
            # dan pastikan tiada unsur hijau TERPENUHI dipaparkan pada kad TIADA_KESALAHAN.
            cleaned_no_off_evals: List[Dict[str, Any]] = []
            for ev in result.get("element_evaluations") or []:
                if not isinstance(ev, dict):
                    continue
                els = ev.get("element_evaluations") or []
                has_unmet = bool(ev.get("action_blocked")) or any(
                    str(e.get("status") or "").upper() == "TIDAK TERPENUHI" for e in els
                )
                if not has_unmet:
                    continue
                sanitized_els = [
                    {
                        **e,
                        "status": "PERLU BUKTI TAMBAHAN"
                        if str(e.get("status") or "").upper() == "TERPENUHI"
                        else e.get("status"),
                    }
                    for e in els
                ]
                cleaned_no_off_evals.append(
                    {
                        **ev,
                        "all_elements_satisfied": False,
                        "element_evaluations": sanitized_els,
                    }
                )
            result["element_evaluations"] = cleaned_no_off_evals[:2]
            return

        if not charges:
            return

        # Padankan kesalahan sebenar dalam `cadangan_pertuduhan` dengan entri `master_offences_matrix`
        matched_offs: List[Dict[str, Any]] = []
        seen_oids: set[str] = set()
        for ch in charges[:2]:
            ch_sec = str(ch.get("seksyen_kesalahan") or "").lower()
            sec_m = re.search(r"(?:seksyen|peraturan|s\.|p\.)\s*(\d+[a-z]?(?:\(\d+\))?)", ch_sec, re.I)
            if not sec_m:
                continue
            sec_full = sec_m.group(1).lower()
            sec_base = re.findall(r"^\d+[a-z]?", sec_full)[0]
            ch_act_digits = re.findall(r"\b(852|281|154|342|593|574|344|388|611)\b", ch_sec)
            if not ch_act_digits:
                if re.search(r"\b(?:akta|act)\s*92\b|mahkamah\s+rendah", ch_sec, re.I):
                    ch_act_digits = ["92"]
                elif re.search(r"\b(?:akta|act)\s*56\b|keterangan", ch_sec, re.I):
                    ch_act_digits = ["56"]
            if not ch_act_digits:
                ch_act_digits = re.findall(r"\b(852|281|154|342|593|574|344|388|611)\b", ans_act)
                if not ch_act_digits:
                    if re.search(r"\b(?:akta|act)\s*92\b|mahkamah\s+rendah", ans_act, re.I):
                        ch_act_digits = ["92"]
                    elif re.search(r"\b(?:akta|act)\s*56\b|keterangan", ans_act, re.I):
                        ch_act_digits = ["56"]
            is_ppkm_ch = "ppkm" in ch_sec or "95/2009" in ch_sec
            is_ppm_ch = "ppm" in ch_sec or "1985" in ch_sec

            best_off = None
            best_rank = -1
            for off in legal_lib.master_offences_matrix:
                oid = str(off.get("offence_id") or "")
                if oid in seen_oids or oid == "AKTA_852_PERATURAN_TANDA_2024_PERATURAN_2":
                    continue
                sid = str(off.get("statute_id") or "").upper()
                o_sec = str(off.get("offence_section") or "").lower()
                if is_ppkm_ch and sid != "PPKM_2009":
                    continue
                if is_ppm_ch and sid != "PPM_1985":
                    continue
                if ch_act_digits and not (is_ppkm_ch or is_ppm_ch):
                    c_act = canonical_akta_code_for_statute(sid)
                    if not any(d in c_act or d in sid for d in ch_act_digits):
                        continue
                rank = 0
                if sec_full in o_sec:
                    rank = 3
                elif re.search(rf"\b{re.escape(sec_base)}(?:\(|\b)", o_sec):
                    rank = 2
                if rank > best_rank:
                    best_rank = rank
                    best_off = off
            if best_off and best_rank >= 2:
                seen_oids.add(best_off["offence_id"])
                matched_offs.append(best_off)

        if matched_offs:
            result["element_evaluations"] = [
                evaluate_offence_elements_against_facts(effective_question, off)
                for off in matched_offs
            ]
            # Pastikan seksyen verbatim daripada kesalahan yang benar-benar dipilih berada di bahagian paling atas `citations_dict`
            existing_ids = {str(c.get("doc_id") or c.get("chunk_id") or "") for c in citations_dict}
            priority_cits: List[Dict[str, Any]] = []
            priority_ids: set[str] = set()
            for off in matched_offs:
                for did in off.get("source_section_doc_ids") or []:
                    if did in verbatim_by_doc_id and did not in priority_ids:
                        s_v = verbatim_by_doc_id[did]
                        priority_ids.add(did)
                        act_c = canonical_akta_code_for_statute(s_v["statute_id"])
                        sc_code = str(s_v["section_code"])
                        priority_cits.append(
                            {
                                "chunk_id": s_v["doc_id"],
                                "doc_id": s_v["doc_id"],
                                "statute_id": s_v["statute_id"],
                                "akta_code": act_c,
                                "akta_title": act_c,
                                "section": f"Seksyen {sc_code} - {s_v['section_heading']}"
                                if not sc_code.lower().startswith(("seksyen", "peraturan", "jadual"))
                                else f"{sc_code} - {s_v['section_heading']}",
                                "text": s_v["verbatim_text_bm"],
                                "score": 0.98,
                                "verbatim": True,
                            }
                        )
            if priority_cits:
                rest = [
                    c for c in citations_dict
                    if str(c.get("doc_id") or c.get("chunk_id") or "") not in priority_ids
                ]
                citations_dict[:] = priority_cits + rest[: max(0, 10 - len(priority_cits))]
