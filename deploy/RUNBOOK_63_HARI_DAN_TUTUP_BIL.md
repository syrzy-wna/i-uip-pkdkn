# Runbook Operasi Pecutan 58 Hari & Prosedur Penutupan Bil — i-UIP-PKDKN (GenAI App Builder / Agent Search)

- **Sistem:** i-UIP-PKDKN (`syrzy-wna/i-uip-pkdkn`, Cloud Run `https://iuippkdkn.cloud.run`)
- **Tempoh Pecutan Aktif Berbaki:** **2 Disember 2026 – 29 Januari 2027 (58 hari aktif)** *(berdasarkan tetingkap asal 63 hari dari 28 Nov 2026)*
- **Tarikh Tamat Kredit GenAI App Builder:** 30 Januari 2027
- **Tarikh Risiko Caj Kad Jika Tidak Ditutup:** 31 Januari 2027
- **Data Store Eksperimen Terlibat (General Pricing):**
  1. `uip-statut-agc-v1` (`authority_tier = 1`, Statut Verbatim AGC — Akta 852, 281, 154, 342 + A1742, PPKM 2009, PPM 1985)
  2. `uip-sop-sip-2024-v1` (`authority_tier = 2`, 33 SOP SIP KKM Pindaan 2024 Aktif Sahaja — **TIADA** `sops_arkib_deprecated/`)
  3. `uip-rujukan-bkkm-v1` (`authority_tier = 3`, Pekeliling KPK Bil. 18/2024, Garis Panduan BKKM/PUU, `makmal_capability_lookup.json`)

---

## 1. Kawalan Pra-Pelancaran: Tetapan Budget Alert RM50 (Hari 1 Pecutan — 2 Dis 2026)

Laksanakan tetapan amaran bajet **sebelum** mengaktifkan API atau memuat naik sebarang dokumen.

### A. Melalui Google Cloud Console
1. Buka **Google Cloud Console** → **Billing** → pilih Akaun Bil projek `i-uip-pkdkn`.
2. Di menu kiri, klik **Budgets & alerts** → **Create budget**.
3. Isi maklumat berikut:
   - **Name:** `i-UIP Agent Search Guardrail RM50`
   - **Time range:** `Monthly`
   - **Projects:** Pilih projek GCP `i-uip-pkdkn` sahaja.
   - **Services:** `All services` (supaya sebarang limpahan Cloud Storage / Discovery Engine / Cloud Run turut dikesan).
   - **Savings (Credits):** Tandakan **Discounts** dan **Promotions and others** supaya amaran memantau kos bersih selepas tolakan kredit (opsyenal: cipta satu lagi amaran tanpa tolakan kredit untuk memantau kadar penggunaan kredit kasar).
4. **Budget type:** `Specified amount` → masukkan **`RM50`** (atau bersamaan mata wang akaun bil, cth. `USD 12` jika akaun bil dalam USD).
5. **Threshold rules:**
   - `50%` (RM25) — Actual
   - `80%` (RM40) — Actual
   - `100%` (RM50) — Actual & Forecasted
6. **Manage notifications:** Tandakan **Email alerts to billing admins and users** → klik **Finish**.

### B. Semakan Pantas melalui CLI (`gcloud`)
```bash
# Semak Akaun Bil yang dipautkan ke projek
gcloud billing projects describe "${GCP_PROJECT_ID}" \
  --format="value(billingAccountName,billingEnabled)"

# Senaraikan semua budget alert sedia ada
gcloud billing budgets list --billing-account="${BILLING_ACCOUNT_ID}" \
  --format="table(displayName,amount.specifiedAmount.units,amount.specifiedAmount.currencyCode,thresholdRules.thresholdPercent)"
```

---

## 2. Protokol Ujian Rintis 10 Dokumen & Verifikasi Potongan Kredit (2–4 Dis 2026)

**Peraturan Keras:** JANGAN indeks keseluruhan korpus pada Hari 1 Fasa 2 sebelum potongan kredit disahkan dalam laporan bil.

### Langkah Ujian Rintis (10 Dokumen)
- [ ] Jalankan `scripts/gcp_setup_agent_search.sh` untuk mencipta 3 Data Store pada **General Pricing** (`SOLUTION_TYPE_SEARCH` + `CONTENT_REQUIRED` + `layoutParsingConfig`). Pastikan **TIDAK** mengaktifkan Configurable Pricing atau Enterprise Add-on berbayar berasingan.
- [ ] Muat naik **tepat 10 dokumen sampel** sahaja (cth. 4 statut utama Akta 852/281/154/342, 4 SOP aktif `UIP-AKPMDKA-01-24`, `UIP-APSPP-01-24`, `UIP-APPPB-01-21`, `UIP-UMUM-01-24`, Pekeliling 18/2024, dan `makmal_capability_lookup.json`).
- [ ] Jalankan 10–15 pertanyaan ujian melalui `agent_search_client.py` (merangkumi `SearchService`, `RankService`, dan `check_grounding`).
- [ ] **Tunggu 24 hingga 48 jam** untuk sistem pengebilan Google Cloud menyiarkan baris SKU harian.

### Langkah Verifikasi `Billing > Reports > Promotions & others`
- [ ] Buka **Billing** → **Reports**.
- [ ] Pada panel penapis kanan:
  - **Time range:** `Last 7 days` (atau tarikh khusus ujian).
  - **Projects:** Projek `i-uip-pkdkn`.
  - **Group by:** `SKU`.
  - **Savings (Credits):** Tandakan **`Promotions & others`** (dan cuba bandingkan paparan bertanda vs tidak bertanda).
- [ ] **Kriteria Lulus (GO):**
  - SKU berkaitan `Vertex AI Search` / `Discovery Engine` / `Layout Parser` / `Grounding` menunjukkan **kos kasar > RM0** apabila kredit dinyahpilih, tetapi **kos bersih = RM0.00** apabila `Promotions & others` ditandakan.
- [ ] **Kriteria Henti (NO-GO):**
  - Jika mana-mana SKU Discovery Engine/Agent Search **TIDAK** ditolak oleh `Promotions & others` (kos bersih > RM0.00): **HENTIKAN** pengindeksan penuh serta-merta, tetapkan `ENABLE_AGENT_SEARCH=false`, dan semak kelayakan promosi/SKU sebelum meneruskan.

---

## 3. Jadual Pecutan 58 Hari (2 Disember 2026 – 29 Januari 2027)

> **Objektif Pecutan Produktif:** Menggunakan kredit promosi secara maksimum dalam 58 hari berbaki untuk membina **aset kekal milik lokal** (output **Layout Parser penuh** dalam JSON/Markdown + **Bank Q&A berasas sitasi dengan `grounding_score >= 0.80`** dan **0 kebocoran PPKHT 2004**) sebelum suis dimatikan pada **29 Januari 2027**.

| Fasa / Minggu | Tarikh | Fokus Utama | Senarai Semak & Sasaran Produktif |
| :--- | :--- | :--- | :--- |
| **Minggu 1** | 2 Dis – 8 Dis 2026 | Persediaan Fasa 2, Budget Alert & **Layout Parser Penuh** | Tetapkan Budget Alert RM50; jalankan `scripts/gcp_setup_agent_search.sh`; laksana ujian rintis 10 dokumen & sahkan `Promotions & others` (RM0.00 bersih); jalankan **Layout Parser penuh** ke atas Statut AGC (`data/akta/`), 33 SOP SIP 2024 aktif (`sops_aktif/`), `makmal_capability_lookup.json`, dan korpus BKKM/PUU Drive (`ingest_and_export_layout.py` mod `content` + mod `metadata` JSONL `discovery_engine_manifest.jsonl`); eksport arkib JSON/Markdown ke `data/exported_layout_archive/`; sahkan **0 fail** `sops_arkib_deprecated/` atau PPKHT 2004. |
| **Minggu 2–5** | 9 Dis 2026 – 5 Jan 2027 | **Penjanaan Kelompok Bank Q&A Berasas Sitasi** (`prewarm_qa_bank_agent_search.py`) | Jalankan `scripts/prewarm_qa_bank_agent_search.py` secara berkelompok merentasi 108 kesalahan `master_offences_matrix.json`, 40 senario `tests/golden_eval_scenarios_uip.json`, dan rujukan `makmal_capability_lookup.json`; tapis keras & eksport **HANYA** jawapan dengan `grounding_score >= 0.80` dan bebas sitasi PPKHT 2004 ke format `qa_collection` (`prewarmed_qa_bank.json`) untuk `uip_advisor.py`; pantau graf bil mingguan setiap Jumaat (`Net Cost = RM0.00`). |
| **Minggu 6–7** | 6 Jan – 21 Jan 2027 | **Penanda Aras Ketepatan, Penalaan & Audit Pra-TPR PPKP** | Jalankan `scripts/benchmark_grounding_eval.py` pada keseluruhan matriks kesalahan; tala ambang `CheckGrounding` (`>= 0.80`) & `authority_tier` (`1/2/3`); uji Tanya Pakar UIP & Audit Pra-TPR oleh PPKP PKD Kuala Nerus; sahkan fallback tempatan `ENABLE_AGENT_SEARCH=false` pada staging berfungsi 100% tanpa regresi. |
| **Minggu 8 (Cutoff)** | 22 Jan – **29 Jan 2027** | **Eksport Akhir Aset Lokal & Tutup Bil Wajib** | Eksport akhir semua aset tempatan (JSON/Markdown Layout Parser + Bank Q&A `prewarmed_qa_bank.json` + laporan eval); sahkan 0 kebergantungan aktif GCP; **29 Jan 2027 (sebelum 5:00 petang MYT):** matikan `ENABLE_AGENT_SEARCH=false`, padam semua Engine & 3 Data Store eksperimen, dan nyahaktifkan API sebelum kredit tamat pada 30 Jan 2027. |

### Rutin Semakan Bil Mingguan (Setiap Hari Jumaat)
- [ ] Semak **Billing → Reports** (penapis `Promotions & others` bertanda) — sahkan **Net Cost = RM0.00** bagi SKU Agent Search.
- [ ] Semak **Billing → Credits** — catat baki kredit GenAI App Builder dan tarikh tamat (`30 Jan 2027`).
- [ ] Semak kuota pertanyaan harian untuk memastikan tiada gelung (loop) panggilan API daripada skrip ujian.

---

## 4. Prosedur Penutupan Suis & Pemadaman Data Store (Wajib Dilaksanakan: 29 Januari 2027)

Laksanakan prosedur ini pada **29 Januari 2027** (24 jam sebelum kredit tamat pada 30 Jan 2027 dan 48 jam sebelum kitaran caj kad pada 31 Jan 2027).

### Langkah 1: Matikan Suis `ENABLE_AGENT_SEARCH=false` pada Cloud Run & `.env`
```bash
# 1. Kemas kini pemboleh ubah persekitaran perkhidmatan Cloud Run i-UIP-PKDKN
gcloud run services update "${CLOUD_RUN_SERVICE:-i-uip-pkdkn}" \
  --project="${GCP_PROJECT_ID}" \
  --region="${CLOUD_RUN_REGION:-asia-southeast1}" \
  --update-env-vars="ENABLE_AGENT_SEARCH=false"

# 2. Sahkan revisi aktif telah menetapkan ENABLE_AGENT_SEARCH=false
gcloud run services describe "${CLOUD_RUN_SERVICE:-i-uip-pkdkn}" \
  --project="${GCP_PROJECT_ID}" \
  --region="${CLOUD_RUN_REGION:-asia-southeast1}" \
  --format="value(spec.template.spec.containers[0].env)"
```
- [ ] Kemas kini fail `.env` tempatan / GitHub Secrets kepada `ENABLE_AGENT_SEARCH=false`.
- [ ] Jalankan 3 ujian asap (smoke test) pada aplikasi `https://iuippkdkn.cloud.run` (Tanya Pakar UIP & Audit Pra-TPR) bagi mengesahkan sistem kembali menggunakan enjin tempatan (ChromaDB + BM25 + Two-Stage SOP Router) tanpa ralat.

### Langkah 2: Padam Engine/App & 3 Data Store Eksperimen Discovery Engine
> **Nota Penting:** Discovery Engine mengenakan caj penyimpanan/indeks walaupun tiada pertanyaan jika Data Store tidak dipadam selepas kredit tamat. Padam Engine/App terlebih dahulu (jika ada), kemudian padam ketiga-tiga Data Store.

```bash
ACCESS_TOKEN="$(gcloud auth print-access-token)"
GCP_LOCATION="${GCP_LOCATION:-global}"
DE_ENDPOINT="https://discoveryengine.googleapis.com"
if [[ "${GCP_LOCATION}" != "global" ]]; then
  DE_ENDPOINT="https://${GCP_LOCATION}-discoveryengine.googleapis.com"
fi

# Semak senarai Engine (Apps) sedia ada dan padam jika wujud
curl -sS -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  -H "X-Goog-User-Project: ${GCP_PROJECT_ID}" \
  "${DE_ENDPOINT}/v1/projects/${GCP_PROJECT_ID}/locations/${GCP_LOCATION}/collections/default_collection/engines"

# Padam 3 Data Store eksperimen satu per satu
for DS_ID in "uip-statut-agc-v1" "uip-sop-sip-2024-v1" "uip-rujukan-bkkm-v1"; do
  echo "Memadam Data Store: ${DS_ID}..."
  curl -sS -X DELETE \
    -H "Authorization: Bearer ${ACCESS_TOKEN}" \
    -H "X-Goog-User-Project: ${GCP_PROJECT_ID}" \
    "${DE_ENDPOINT}/v1/projects/${GCP_PROJECT_ID}/locations/${GCP_LOCATION}/collections/default_collection/dataStores/${DS_ID}"
  echo ""
done
```

### Langkah 3: Pengesahan Kosong di Console & Penyahaktifan API (Disyorkan)
- [ ] Buka **Google Cloud Console** → **AI Applications / Agent Builder** → **Apps** & **Data Stores** → sahkan senarai **KOSONG (0 Apps, 0 Data Stores)**.
- [ ] (Disyorkan sebagai kunci keselamatan tambahan) Nyahaktifkan API Discovery Engine selepas semua operasi pemadaman selesai:
```bash
gcloud services disable discoveryengine.googleapis.com \
  --project="${GCP_PROJECT_ID}" \
  --force
```
- [ ] Semak bucket GCS eksperimen `gs://${BUCKET_NAME}`: muat turun sebarang fail yang belum disandarkan ke repositori `i-uip-pkdkn`, kemudian padam fail sementara/bucket eksperimen jika tidak lagi diperlukan bagi mengelak caj simpanan bulanan.

---

## 5. Senarai Semak Pengesahan Akhir (29–31 Januari 2027)

- [ ] **29 Jan 2027 (5:00 PM MYT):** `ENABLE_AGENT_SEARCH=false` aktif di Cloud Run dan aplikasi berjalan normal pada fallback tempatan.
- [ ] **29 Jan 2027 (5:30 PM MYT):** Ketiga-tiga Data Store (`uip-statut-agc-v1`, `uip-sop-sip-2024-v1`, `uip-rujukan-bkkm-v1`) dan sebarang Engine/App telah dipadam sepenuhnya.
- [ ] **29 Jan 2027 (6:00 PM MYT):** API `discoveryengine.googleapis.com` dinyahaktifkan.
- [ ] **30 Jan 2027:** Semakan pantas **Billing → Reports** untuk memastikan tiada trafik API Discovery Engine baharu selepas 29 Jan 2027.
- [ ] **31 Jan 2027 – 2 Feb 2027:** Semak **Billing → Transactions / Reports** selepas tamat kredit 30 Jan 2027 bagi mengesahkan **RM0.00 caj kad** berkaitan GenAI App Builder / Discovery Engine.
