#!/usr/bin/env bash
# ==============================================================================
# Skrip Penyediaan Google Cloud Agent Search (Discovery Engine) — i-UIP-PKDKN
# ==============================================================================
# Fungsi:
#   1. Mengaktifkan API discoveryengine.googleapis.com, storage.googleapis.com,
#      dan billingbudgets.googleapis.com.
#   2. Mencipta bucket GCS dengan 3 prefix berasingan (Statut AGC, SOP SIP 2024,
#      Rujukan BKKM & PUU) — tanpa sops_arkib_deprecated/.
#   3. Mencipta 3 Data Store Discovery Engine pada GENERAL PRICING
#      (BUKAN Configurable Pricing / tanpa add-on Enterprise yang tidak perlu).
#   4. Menyemak status bil projek & budget alert sedia ada.
#
# Penggunaan:
#   GCP_PROJECT_ID="projek-iuip-anda" \
#   GCP_LOCATION="global" \
#   BUCKET_NAME="iuip-pkdkn-agent-search-docs" \
#   bash scripts/gcp_setup_agent_search.sh
# ==============================================================================

set -euo pipefail

GCP_PROJECT_ID="${GCP_PROJECT_ID:-}"
GCP_LOCATION="${GCP_LOCATION:-global}"
GCS_REGION="${GCS_REGION:-asia-southeast1}"
BUCKET_NAME="${BUCKET_NAME:-}"
BILLING_ACCOUNT_ID="${BILLING_ACCOUNT_ID:-}"
BUDGET_AMOUNT_USD="${BUDGET_AMOUNT_USD:-50}"

DATA_STORE_STATUT="${DATA_STORE_STATUT:-uip-statut-agc-v1}"
DATA_STORE_SOP="${DATA_STORE_SOP:-uip-sop-sip-2024-v1}"
DATA_STORE_BKKM="${DATA_STORE_BKKM:-uip-rujukan-bkkm-v1}"

if [[ -z "${GCP_PROJECT_ID}" ]]; then
  echo "[RALAT] Sila tetapkan pemboleh ubah GCP_PROJECT_ID terlebih dahulu." >&2
  echo "Contoh: GCP_PROJECT_ID=my-uip-project BUCKET_NAME=my-uip-bucket bash $0" >&2
  exit 1
fi

if [[ -z "${BUCKET_NAME}" ]]; then
  BUCKET_NAME="${GCP_PROJECT_ID}-uip-agent-search"
fi

if ! command -v gcloud >/dev/null 2>&1; then
  echo "[RALAT] CLI 'gcloud' tidak ditemui. Sila pasang Google Cloud SDK dahulu." >&2
  exit 1
fi

echo "============================================================"
echo " Penyediaan Agent Search (General Pricing) — i-UIP-PKDKN"
echo "------------------------------------------------------------"
echo " Projek GCP   : ${GCP_PROJECT_ID}"
echo " Lokasi Engine: ${GCP_LOCATION}"
echo " Bucket GCS   : gs://${BUCKET_NAME} (${GCS_REGION})"
echo " Data Stores  : ${DATA_STORE_STATUT}, ${DATA_STORE_SOP}, ${DATA_STORE_BKKM}"
echo "============================================================"

# 1. Tetapkan projek aktif & aktifkan API diperlukan
echo "[1/5] Menetapkan projek & mengaktifkan API GCP..."
gcloud config set project "${GCP_PROJECT_ID}" >/dev/null
gcloud services enable \
  discoveryengine.googleapis.com \
  storage.googleapis.com \
  billingbudgets.googleapis.com \
  --project="${GCP_PROJECT_ID}"

# 2. Cipta bucket GCS & 3 prefix berasingan
echo "[2/5] Menyediakan bucket GCS gs://${BUCKET_NAME} dengan 3 prefix..."
if ! gcloud storage buckets describe "gs://${BUCKET_NAME}" --project="${GCP_PROJECT_ID}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET_NAME}" \
    --project="${GCP_PROJECT_ID}" \
    --location="${GCS_REGION}" \
    --uniform-bucket-level-access
else
  echo "      Bucket gs://${BUCKET_NAME} sudah wujud — melangkau penciptaan."
fi

TMP_MARKER="$(mktemp)"
trap 'rm -f "${TMP_MARKER}"' EXIT
printf "Prefix aktif i-UIP-PKDKN (JANGAN muat naik sops_arkib_deprecated atau PPKHT 2004)\n" > "${TMP_MARKER}"

for prefix in "01_statut_agc" "02_sop_sip_2024" "03_rujukan_bkkm_puu"; do
  gcloud storage cp "${TMP_MARKER}" "gs://${BUCKET_NAME}/${prefix}/.keep" --quiet
  echo "      Prefix disahkan: gs://${BUCKET_NAME}/${prefix}/"
done

# 3. Cipta 3 Data Store pada GENERAL PRICING (bukan Configurable Pricing)
echo "[3/5] Mencipta 3 Data Store Discovery Engine (General Pricing)..."
ACCESS_TOKEN="$(gcloud auth print-access-token)"
if [[ "${GCP_LOCATION}" == "global" ]]; then
  DE_ENDPOINT="https://discoveryengine.googleapis.com"
else
  DE_ENDPOINT="https://${GCP_LOCATION}-discoveryengine.googleapis.com"
fi

create_general_pricing_datastore() {
  local ds_id="$1"
  local display_name="$2"
  local url="${DE_ENDPOINT}/v1/projects/${GCP_PROJECT_ID}/locations/${GCP_LOCATION}/collections/default_collection/dataStores?dataStoreId=${ds_id}"

  # Nota Harga:
  # - Menggunakan General Pricing (SOLUTION_TYPE_SEARCH + CONTENT_REQUIRED + layoutParserConfig)
  # - TIDAK mengaktifkan Configurable Pricing atau Search Tier Enterprise berbayar berasingan
  local payload
  payload="$(cat <<JSON
{
  "displayName": "${display_name}",
  "industryVertical": "GENERIC",
  "solutionTypes": ["SOLUTION_TYPE_SEARCH"],
  "contentConfig": "CONTENT_REQUIRED",
  "documentProcessingConfig": {
    "defaultParsingConfig": {
      "layoutParsingConfig": {}
    },
    "chunkingConfig": {
      "layoutBasedChunkingConfig": {
        "chunkSize": 500,
        "includeAncestorHeadings": true
      }
    }
  }
}
JSON
)"

  local http_code
  http_code="$(curl -sS -o /tmp/ds_create_resp.json -w "%{http_code}" \
    -X POST "${url}" \
    -H "Authorization: Bearer ${ACCESS_TOKEN}" \
    -H "Content-Type: application/json" \
    -H "X-Goog-User-Project: ${GCP_PROJECT_ID}" \
    -d "${payload}")"

  if [[ "${http_code}" == "200" || "${http_code}" == "201" ]]; then
    echo "      [OK] Data Store '${ds_id}' dicipta (General Pricing)."
  elif [[ "${http_code}" == "409" ]]; then
    echo "      [WUJUD] Data Store '${ds_id}' sudah wujud — tiada perubahan."
  else
    echo "      [RALAT HTTP ${http_code}] Gagal mencipta '${ds_id}':" >&2
    cat /tmp/ds_create_resp.json >&2
    return 1
  fi
}

create_general_pricing_datastore "${DATA_STORE_STATUT}" "i-UIP Statut Verbatim AGC (Akta 852/281/154/342)"
create_general_pricing_datastore "${DATA_STORE_SOP}" "i-UIP SOP SIP KKM 2024 (Aktif Sahaja)"
create_general_pricing_datastore "${DATA_STORE_BKKM}" "i-UIP Rujukan BKKM & PUU KKM"

# 4. Semak konfigurasi bil & budget alert
echo "[4/5] Menyemak pautan akaun bil & budget alert projek..."
BILLING_INFO="$(gcloud billing projects describe "${GCP_PROJECT_ID}" --format="value(billingAccountName,billingEnabled)" 2>/dev/null || true)"
if [[ -z "${BILLING_INFO}" ]]; then
  echo "      [AMARAN] Tidak dapat membaca status bil (mungkin tiada kebenaran billing.resourceAssociations.get)."
else
  echo "      Status bil projek: ${BILLING_INFO}"
  DETECTED_BA="${BILLING_ACCOUNT_ID}"
  if [[ -z "${DETECTED_BA}" ]]; then
    DETECTED_BA="$(echo "${BILLING_INFO}" | awk '{print $1}' | sed 's|billingAccounts/||')"
  fi
  if [[ -n "${DETECTED_BA}" ]]; then
    echo "      Senarai budget alert sedia ada bagi akaun bil ${DETECTED_BA}:"
    gcloud billing budgets list --billing-account="${DETECTED_BA}" \
      --format="table(displayName,amount.specifiedAmount.units,thresholdRules.thresholdPercent)" || true
    echo ""
    echo "      Tip: Jika belum ada budget alert, cipta had USD ${BUDGET_AMOUNT_USD} dengan arahan:"
    echo "      gcloud billing budgets create --billing-account=${DETECTED_BA} \\"
    echo "        --display-name='i-UIP Agent Search Guardrail' \\"
    echo "        --budget-amount=${BUDGET_AMOUNT_USD}USD \\"
    echo "        --filter-projects=projects/${GCP_PROJECT_ID} \\"
    echo "        --threshold-rule=percent=0.5 --threshold-rule=percent=0.8 --threshold-rule=percent=1.0"
  fi
fi

# 5. Ringkasan pemboleh ubah persekitaran untuk .env / Cloud Run
echo "[5/5] Selesai! Tambah pemboleh ubah berikut pada persekitaran backend i-UIP-PKDKN:"
cat <<EOF

  ENABLE_AGENT_SEARCH=true
  GCP_PROJECT_ID=${GCP_PROJECT_ID}
  GCP_LOCATION=${GCP_LOCATION}
  AGENT_SEARCH_STATUTE_DATA_STORE_ID=${DATA_STORE_STATUT}
  AGENT_SEARCH_SOP_DATA_STORE_ID=${DATA_STORE_SOP}
  AGENT_SEARCH_BKKM_DATA_STORE_ID=${DATA_STORE_BKKM}
  AGENT_SEARCH_RANKING_MODEL=semantic-ranker-default@latest
  AGENT_SEARCH_GROUNDING_THRESHOLD=0.80

[PERINGATAN PENTING] Jadualkan tutup suis (ENABLE_AGENT_SEARCH=false & padam Data Store)
pada 29 Januari 2027 sebelum tamat tempoh kredit/promosi 30 Januari 2027.
EOF
