export type WorkflowMode = "audit_ip" | "ip_builder" | "notis_kompaun";

export interface AgentSearchCitationItem {
  document_id: string;
  title: string;
  uri: string;
  snippet: string;
  authority_tier: string;
  data_store_id: string;
  relevance_score: number;
  metadata?: Record<string, unknown>;
}

export interface AgentSearchGroundingClaim {
  claim_text: string;
  supported: boolean;
  citation_indices: number[];
  start_pos?: number | null;
  end_pos?: number | null;
}

export interface AgentSearchGroundingResult {
  enabled: boolean;
  fallback_used: boolean;
  support_score?: number | null;
  threshold: number;
  passed: boolean;
  status: "LULUS" | "AMARAN_SEMAK" | "DILANGKAU" | string;
  claims?: AgentSearchGroundingClaim[];
  unsupported_claims?: string[];
  reason?: string;
  context_label?: string;
}

export interface SystemStatus {
  system: string;
  version: string;
  ollama: {
    connected: boolean;
    base_url: string;
    configured_model: string;
    available_models: string[];
    fallback_active: boolean;
  };
  gemini: {
    sdk_installed: boolean;
    provider?: string;
    vertex_ai_enabled?: boolean;
    vertex_ai_location?: string;
    ai_backend_ready?: boolean;
    api_key_configured: boolean;
    masked_api_key?: string;
    decision_model: string;
    multimodal_model: string;
    reasoning_model: string;
    standard_fallback_model?: string;
    effective_model?: string;
    mode: string;
    circuit_open?: boolean;
    circuit_reason?: string;
    circuit_detail?: string;
    circuit_source?: string;
    circuit_retry_after_s?: number;
    key_source?: string;
    env_gemini_key_present?: boolean;
  };
  rag: {
    engine: string;
    chunks_indexed: number;
    acts_loaded: Array<{
      akta_code: string;
      akta_title: string;
      source_file: string;
    }>;
  };
  sop_brain?: {
    version: string;
    active_sops_indexed: number;
    structured_sops_ready?: number;
    pekeliling_rujukan_count?: number;
    deprecated_sops_quarantined: number;
    router_model: string;
    answer_model: string;
    temperature: number;
    context_cache_enabled: boolean;
  } | null;
  cloud_run_revision?: string;
  statute_library_version?: string;
  agent_search_enabled?: boolean;
  qa_collection_count?: number;
}

export interface RuntimeSettings {
  ai_provider?: string;
  vertex_ai_enabled?: boolean;
  vertex_ai_model?: string;
  effective_model?: string;
  gemini_api_key_configured: boolean;
  masked_gemini_api_key: string;
  gemini_api_key_source?: string;
  env_gemini_key_present?: boolean;
  google_client_id?: string;
  google_client_id_configured?: boolean;
  ollama_base_url: string;
  ollama_model: string;
  decision_model: string;
  multimodal_model: string;
  reasoning_model: string;
  standard_fallback_model: string;
}

export interface GeminiConnectionTestResponse {
  ok: boolean;
  provider?: string;
  model: string;
  masked_api_key: string;
  key_source: string;
  latency_ms: number;
  error_kind: string;
  http_status: number | null;
  raw_error: string;
  diagnosis_bm: string;
  system_status: SystemStatus;
}

export interface SampleCase {
  id: string;
  title: string;
  akta_utama: string;
  workflow: WorkflowMode;
  badge: string;
  summary: string;
  text: string;
}

export interface IPCaseRecord {
  id: string;
  is_sample?: boolean;
  no_ip: string;
  tajuk_kes: string;
  akta_utama: string;
  workflow: WorkflowMode;
  badge: string;
  nama_okt: string;
  no_kp_okt: string;
  nama_premis: string;
  no_ssm: string;
  alamat_kejadian: string;
  tarikh_kejadian: string;
  masa_kejadian: string;
  pegawai_io: string;
  no_kad_kuasa: string;
  status_kes: string;
  skor_audit: number;
  case_text: string;
  checklist?: Record<string, string>;
  audit_report?: IPAuditReport | null;
  draft?: DraftGenerationResponse | null;
  created_at?: string;
  updated_at?: string;
}

export interface RedactedEntity {
  token: string;
  category: string;
  original: string;
  source: string;
}

export interface RedactResponse {
  original_text: string;
  redacted_text: string;
  token_map: Record<string, string>;
  entities: RedactedEntity[];
  engine_used: string;
  ollama_available: boolean;
  warnings: string[];
}

export interface CriterionAuditResult {
  code: string;
  title: string;
  category: string;
  status: "LULUS" | "SEMAK" | "GAGAL";
  answer: string;
  calibrated_score: number;
  threshold: number;
  evidence_snippet: string;
  statute_ref: string;
  recommendation: string;
}

export interface KuiriTprItem {
  code: string;
  tahap: string;
  isu: string;
  tindakan_io: string;
}

export interface IPFolderSectionStatus {
  bahagian: string;
  tajuk: string;
  status: string;
}

export interface StatutoryCitation {
  chunk_id?: string;
  doc_id?: string;
  statute_id?: string;
  akta_code: string;
  akta_title: string;
  section: string;
  text: string;
  source_file?: string;
  score: number;
  verbatim?: boolean;
}

export interface SopReferenceItem {
  sop_id: string;
  file_stem?: string;
  tajuk: string;
  kategori: string;
  akta_berkaitan: string[];
  seksyen_kunci: string[];
  lampiran_ringkas: string[];
  rujukan_silang: string[];
  muka_surat_pdf?: string;
  toc_id_alias?: string | null;
}

export interface SopRoutingInfo {
  akta_terlibat: string[];
  selected_sop_ids: string[];
  melibatkan_akta_852: boolean;
  sebab_pilihan: string;
  amaran_statut_mansuh?: string | null;
  mode?: string;
}

export interface SopAuditFindingItem {
  kategori: string;
  status: string;
  rujukan_sop: string;
  perincian: string;
}

export interface SopAuditPraTprReport {
  mod: string;
  lampiran_ks_wajib: string;
  butiran_lampiran_ks: string;
  sops_dirujuk: SopReferenceItem[];
  dapatan_sop: SopAuditFindingItem[];
  ulasan_pra_tpr?: string | null;
}

export interface IPAuditReport {
  filename: string;
  akta_utama: string;
  overall_score: number;
  readiness_status: string;
  counts: {
    LULUS: number;
    SEMAK: number;
    GAGAL: number;
  };
  criteria_results: CriterionAuditResult[];
  tpr_summary_notes: string[];
  kuiri_tpr?: KuiriTprItem[];
  ip_folder_checklist?: IPFolderSectionStatus[];
  statutory_citations: StatutoryCitation[];
  redaction_summary: {
    engine_used: string;
    ollama_available: boolean;
    entities_masked: number;
    token_map: Record<string, string>;
    entities: RedactedEntity[];
    redacted_text: string;
    warnings: string[];
  };
  models_used: Record<string, string>;
  extracted_text: string;
  sop_audit_pra_tpr?: SopAuditPraTprReport | null;
  agent_search_grounding?: AgentSearchGroundingResult | null;
}

export interface EvidenceExtractionResponse {
  filename: string;
  extracted_fields: Record<string, string | number>;
  structured_summary: string;
  raw_text: string;
  confidence: number;
  model_used: string;
  warnings: string[];
}

export interface MinitEntry {
  bil: string;
  tarikh: string;
  daripada: string;
  kepada: string;
  kandungan: string;
}

export interface Borang114Data {
  mahkamah: string;
  negeri?: string;
  no_kes: string;
  nama_tertuduh: string;
  no_kp_tertuduh: string;
  umur_jantina?: string;
  pekerjaan?: string;
  alamat_tertuduh: string;
  tarikh_kejadian: string;
  masa_kejadian: string;
  tempat_kejadian: string;
  daerah?: string;
  akta_dan_seksyen: string;
  seksyen_hukuman: string;
  hukuman_maksimum?: string;
  pegawai_pengadu?: string;
  teks_pertuduhan: string;
}

export interface DiariEntry {
  bil: string;
  tarikh?: string;
  masa?: string;
  tarikh_masa?: string;
  butiran_tindakan: string;
  pegawai: string;
}

export interface SaksiEntry {
  bil: string;
  nama: string;
  no_kp: string;
  jawatan_peranan: string;
  alamat_hubungan?: string;
}

export interface EksibitEntry {
  tanda: string;
  perihal: string;
  no_lak_seal?: string;
  lokasi_simpanan: string;
}

export interface NotisKompaunData {
  no_notis: string;
  nama_penerima: string;
  no_kp: string;
  nama_premis: string;
  alamat_kejadian?: string;
  no_ssm?: string;
  tarikh_masa?: string;
  kesalahan_ringkas: string;
  peruntukan_undang: string;
  peruntukan_kompaun?: string;
  amaun_kompaun_rm: string;
  tempoh_bayaran: string;
  pegawai_pengeluar?: string;
  no_kad_kuasa?: string;
  status_serahan?: string;
  saksi_ppkp?: string;
}

export interface KronologiEntry {
  tarikh: string;
  peristiwa: string;
}

export interface DraftGenerationResponse {
  workflow: string;
  akta_utama: string;
  minit_ip: MinitEntry[] | string;
  kronologi_kes?: KronologiEntry[];
  kertas_cadangan_io?: string;
  saman_111?: Record<string, string>;
  pemberatan_hukuman?: string[];
  borang_143?: Record<string, string>;
  izin_mendakwa?: Record<string, string>;
  borang_114: Borang114Data;
  diari_siasatan: DiariEntry[];
  fakta_kes: string;
  rakaman_112: string;
  senarai_saksi: SaksiEntry[];
  senarai_eksibit: EksibitEntry[];
  sijil_90a: {
    nama_pegawai: string;
    jawatan: string;
    pejabat_pkd?: string;
    peranti_kamera?: string;
    perihal_komputer: string;
    perihal_pencetak?: string;
    senarai_dokumen_digital: string;
  };
  notis_kompaun: NotisKompaunData;
  tpr_simulation_notes: string[];
  statutory_citations: StatutoryCitation[];
  redaction_preview: {
    engine_used: string;
    ollama_available: boolean;
    entities_masked: number;
    rehydrated: boolean;
    redacted_excerpt: string;
    redacted_text?: string;
    token_map: Record<string, string>;
    entities?: RedactedEntity[];
    warnings?: string[];
  };
  models_used: Record<string, string>;
}

export interface CompoundCheckResult {
  readiness_status: string;
  score_percent: number;
  counts: {
    LULUS: number;
    SEMAK: number;
    GAGAL: number;
  };
  checks: Array<{
    code: string;
    label: string;
    status: "LULUS" | "SEMAK" | "GAGAL";
    note: string;
  }>;
  suggested_offense_text: string;
  peruntukan_kompaun?: string;
  legal_validation?: LegalValidationResult | null;
}

export interface SopNotaPindaan {
  tahap: "KRITIKAL" | "AMARAN" | "INFO" | string;
  tajuk: string;
  butiran: string;
  gantian_statut?: string | null;
}

export interface SopTempohSla {
  label: string;
  tempoh: string;
  rujukan?: string | null;
}

export interface SopUndangUndangItem {
  akta: string;
  akta_kod?: string | null;
  status: "AKTIF" | "DIMANSUHKAN" | string;
  nota?: string | null;
}

export interface SopAnggotaItem {
  kod: string;
  jawatan: string;
}

export interface SopSingkatanItem {
  kod: string;
  maksud: string;
}

export interface SopKeputusanBranch {
  soalan?: string;
  cabang_ya?: string;
  cabang_tidak?: string;
}

export interface SopLangkahItem {
  no: string;
  tajuk: string;
  anggota: string[];
  tindakan: string[];
  rujukan: string[];
  rujukan_lampiran: string[];
  rujukan_sop: string[];
  sla?: string | null;
  keputusan?: string | SopKeputusanBranch | null;
  amaran_pindaan?: string | null;
  muka_surat_pdf?: number | string | null;
}

export interface SopFasaKerja {
  fasa_id: string;
  tajuk_fasa: string;
  langkah: SopLangkahItem[];
}

export interface SopCartaAlirNode {
  id: string;
  type: "start" | "process" | "decision" | "end" | string;
  label: string;
  role?: string | null;
  step_ref?: string | null;
  sop_ref?: string | null;
}

export interface SopCartaAlirEdge {
  from: string;
  to: string;
  label?: string | null;
}

export interface SopCartaAlir {
  nodes: SopCartaAlirNode[];
  edges: SopCartaAlirEdge[];
}

export interface SopSenaraiSemakItem {
  id: string;
  kumpulan: string;
  item: string;
  wajib: boolean;
  rujukan?: string | null;
}

export interface SopLampiranItem {
  kod: string;
  tajuk: string;
  jenis: string;
  muka_surat_pdf?: number | null;
  status: "AKTIF" | "DIMANSUHKAN" | string;
  status_ekstrak?: string;
  nota?: string | null;
}

export interface SopRujukanSilangResolved {
  sop_id: string;
  file_stem: string;
  tajuk: string;
}

export interface SopStructuredContent {
  schema_version: string;
  sop_id: string;
  file_stem: string;
  alias_kod: string[];
  tajuk: string;
  kategori: string;
  akta_utama: string;
  akta_berkaitan: string[];
  keluaran: string;
  pindaan: string;
  tarikh_kuatkuasa: string;
  ringkasan_eksekutif: string;
  tujuan: string;
  panduan_am: string[];
  punca_kuasa: string[];
  undang_undang_berkaitan: SopUndangUndangItem[];
  anggota_terlibat: SopAnggotaItem[];
  singkatan: SopSingkatanItem[];
  nota_pindaan: SopNotaPindaan[];
  tempoh_sla: SopTempohSla[];
  fasa_kerja: SopFasaKerja[];
  carta_alir: SopCartaAlir;
  senarai_semak: SopSenaraiSemakItem[];
  lampiran: SopLampiranItem[];
  pematuhan: string[];
  rujukan_silang_resolved: SopRujukanSilangResolved[];
  nota_audit_kualiti: string[];
}

export interface PekelilingRujukanItem {
  kod: string;
  no_rujukan: string;
  tarikh: string;
  tajuk: string;
  status_imbasan: string;
  amaran_ketidaklengkapan: string;
  rujukan_statut_rasmi?: string[];
  akta_berkaitan?: string[];
}

export interface ActiveSopSummary {
  sop_id: string;
  file_stem: string;
  tajuk: string;
  kategori?: string;
  akta: string;
  akta_berkaitan?: string[];
  seksyen_kunci?: string[];
  kata_kunci: string[];
  lampiran_ringkas?: string[];
  borang_lampiran: string[];
  ringkasan: string;
  tujuan_ringkas?: string;
  punca_kuasa?: string;
  rujukan_silang?: string[];
  muka_surat_pdf?: string;
  toc_id_alias?: string | null;
  tarikh_kuat_kuasa?: string;
  pindaan?: string;
  status_sop?: string;
  amaran_konflik_kod?: string | null;
  has_nota_pindaan?: boolean;
  nota_pindaan_ringkas?: string | null;
  nota_pindaan_tahap?: string | null;
  tempoh_sla_ringkas?: string[];
  peranan_utama?: string[];
  bil_langkah?: number;
  bil_lampiran?: number;
  structured_ready?: boolean;
  nota_audit?: string[] | null;
  match_snippet?: string;
}

export interface ActiveSopDetail extends ActiveSopSummary {
  markdown_content: string;
  cleaned_markdown?: string;
  structured?: SopStructuredContent | null;
}

export interface OfficerProfile {
  id: string;
  email: string;
  full_name: string;
  ic_number: string;
  designation: string;
  grade: string;
  kkm_authority_card_no: string;
  prosecution_authorization_no?: string;
  state_jkn: string;
  district_pkd: string;
  office_address: string;
  unit_assignment: string;
  default_magistrate_court: string;
  system_role: string;
  default_computer_desc: string;
  default_printer_desc: string;
  default_camera_desc: string;
  auth_provider?: string;
  last_seen_at?: string;
  is_demo?: boolean;
  is_dev_admin?: boolean;
}

export interface DemoAccountSummary {
  email: string;
  full_name: string;
  designation: string;
  grade: string;
  district_pkd: string;
  system_role: string;
}

export interface AdvisorChargeItem {
  perihal: string;
  seksyen_kesalahan: string;
  seksyen_hukuman: string;
  hukuman_maksimum: string;
  boleh_kompaun: string;
}

export interface AdvisorScenarioItem {
  id: string;
  akta_utama: string;
  tajuk: string;
  keputusan_tindakan: string;
  sesuai_buka_ip: boolean;
  cadangan_pertuduhan: AdvisorChargeItem[];
}

export interface OffenceElementItem {
  element_no: number;
  description: string;
  must_prove: string;
  status?: "TERPENUHI" | "TIDAK TERPENUHI" | "PERLU BUKTI TAMBAHAN";
  notes?: string;
}

export interface OffenceElementEvaluation {
  offence_id: string;
  offence_section?: string;
  statute_id?: string;
  all_elements_satisfied: boolean;
  action_blocked: boolean;
  trap_triggered?: string | null;
  element_evaluations: OffenceElementItem[];
}

export interface RepealedProvisionHit {
  provision_id: string;
  matched_text?: string;
  repealed_statute_or_section?: string;
  status: "DIMANSUHKAN" | "TAMAT_TEMPOH" | "SALAH_PETIK_SEKSYEN" | string;
  replacement_statute_id?: string | null;
  replacement_section?: string | null;
  warning_message_bm: string;
  key_differences_note?: string;
}

export interface LegalValidationResult {
  passed: boolean;
  status:
    | "DISAHKAN_VERBATIM_AGC"
    | "GAGAL_VALIDASI_PUSTAKA_AKTA"
    | "AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA"
    | string;
  statute_library_version: string;
  extracted_citations: string[];
  verified_citations: string[];
  invalid_citations: string[];
  repealed_hits: RepealedProvisionHit[];
  penalty_mismatches: string[];
  unfulfilled_element_errors?: string[];
  element_evaluations?: OffenceElementEvaluation[];
  unindexed_statutes?: string[];
  warning_banner?: string | null;
}

export type StatuteStatus = "BERKUAT_KUASA" | "DIMANSUHKAN" | "BELUM_BERKUAT_KUASA";

export interface StatuteRegistryRecord {
  statute_id: string;
  canonical_akta_code?: string;
  official_title_bm: string;
  official_title_en: string;
  act_number_or_pu: string;
  status: StatuteStatus;
  repealed_by: string | null;
  effective_date: string;
  source_pdf_filename: string;
  source_pdf_hash: string;
  total_sections_indexed: number;
  total_sections_in_pdf?: number;
  total_offences_indexed: number;
  verified_by_admin: boolean;
  last_updated: string;
}

export interface StatuteSubsectionVerbatim {
  sub_code: string;
  verbatim_text: string;
}

export interface StatuteSectionVerbatim {
  doc_id: string;
  statute_id: string;
  part_number: string;
  part_title: string;
  section_code: string;
  section_heading: string;
  verbatim_text_bm: string;
  subsections: StatuteSubsectionVerbatim[];
  cross_references: string[];
  is_offence_provision: boolean;
  is_penalty_provision: boolean;
  is_procedure_or_power: boolean;
  embedding_vector?: number[];
}

export type TargetOffenderCategory =
  | "INDIVIDU"
  | "OBD_BAWAH_18"
  | "PERTUBUHAN_PERBADANAN"
  | "PENGENDALI_MAKANAN"
  | "TUAN_PUNYA_PREMIS"
  | "PENJUAL_PENGILANG";

export type OffenderCategory = TargetOffenderCategory;

export interface OffencePenaltySpec {
  max_fine_rm: number | null;
  max_jail_months: number | null;
  other_orders: string | null;
  verbatim_penalty: string;
}

export interface OffenceCompoundInfo {
  is_compoundable: boolean;
  compound_authority_section: string | null;
  compound_regulation_ref: string | null;
  compound_amount_or_limit: string | null;
  max_compound_rm?: number | null;
  payment_days?: number | null;
  notice_section: string | null;
}

export interface MasterOffenceRecord {
  offence_id: string;
  statute_id: string;
  canonical_akta_code?: string;
  offence_section: string;
  read_together_with: string[];
  offence_title: string;
  target_offender: TargetOffenderCategory;
  mandatory_elements: OffenceElementItem[];
  explicit_exclusions_and_traps: string[];
  penalty_section: string;
  penalty_first_offence: OffencePenaltySpec;
  penalty_subsequent_offence: OffencePenaltySpec | null;
  compound_info: OffenceCompoundInfo;
  special_legal_requirements: string[];
  mandatory_exhibits: string[];
  charge_sheet_template_bm: string;
  source_section_doc_ids: string[];
  verified_status: "VERIFIED_AGC" | "DRAFT_PENDING_REVIEW";
  linked_verbatim_sections?: Array<{
    doc_id: string;
    statute_id: string;
    section_code: string;
    section_heading: string;
    verbatim_text_bm: string;
  }>;
}

export interface RepealedProvisionRecord {
  provision_id: string;
  repealed_statute_or_section: string;
  match_patterns: string[];
  status: "DIMANSUHKAN" | "TAMAT_TEMPOH" | "SALAH_PETIK_SEKSYEN" | string;
  replacement_statute_id: string | null;
  replacement_section: string | null;
  warning_message_bm: string;
  key_differences_note: string;
}

export interface LegalCoverageReport {
  statute_library_version: string;
  total_statutes: number;
  active_statutes_count: number;
  total_verbatim_sections: number;
  total_master_offences: number;
  total_repealed_blocked: number;
  unverified_statutes: string[];
  unindexed_statutes: string[];
  pending_review_offences: string[];
  has_coverage_warning: boolean;
  statutes_registry: StatuteRegistryRecord[];
}

export interface LegalLibrarySnapshot {
  statute_library_version: string;
  statutes_registry: StatuteRegistryRecord[];
  statute_sections_verbatim: StatuteSectionVerbatim[];
  master_offences_matrix: MasterOffenceRecord[];
  repealed_and_blocked_provisions: RepealedProvisionRecord[];
}

export interface AdvisorPuncaKuasa {
  akta: string;
  seksyen_kesalahan: string;
  seksyen_hukuman: string;
  had_hukuman: string;
  status_kompaun: string;
  boleh_kompaun_flag: boolean;
  kuasa_penguatkuasaan: string;
  peringatan_akta_611?: string | null;
}

export interface AdvisorConsultResult {
  scenario_id: string;
  status_kesalahan?: "TIADA_KESALAHAN" | "ADA_KESALAHAN";
  akta_disyorkan: string;
  tajuk_nasihat: string;
  ringkasan_keputusan?: string;
  keputusan_tindakan: string;
  sesuai_buka_ip: boolean;
  alasan_keputusan: string;
  sebab_tidak_menyalahi?: string;
  langkah_susulan_ppkp?: string[];
  punca_kuasa?: AdvisorPuncaKuasa | null;
  cadangan_pertuduhan: AdvisorChargeItem[];
  sop_lapangan: string[];
  eksibit_wajib: string[];
  perangkap_kesilapan: string[];
  templat_ringkas: string;
  draf_teks_kes_cadangan: string;
  engine_used: string;
  ai_attempted?: boolean;
  ai_succeeded?: boolean;
  fallback_reason?: string | null;
  from_qa_collection?: boolean;
  matched_collection_id?: string | null;
  matched_collection_question?: string | null;
  matched_collection_similarity?: number | null;
  matched_collection_ask_count?: number | null;
  statute_library_version?: string;
  cache_status?: "ACTIVE" | "STALE" | string;
  unindexed_statute?: boolean;
  is_fallback_response?: boolean;
  element_evaluations?: OffenceElementEvaluation[];
  repealed_warnings?: RepealedProvisionHit[];
  legal_validation?: LegalValidationResult | null;
  statutory_citations: StatutoryCitation[];
  sop_routing?: SopRoutingInfo | null;
  sop_references?: SopReferenceItem[];
  nota_pindaan?: string | null;
  jawapan_4_lapisan_sop?: string | null;
  bkkm_puu_citations?: AgentSearchCitationItem[];
  agent_search_grounding?: AgentSearchGroundingResult | null;
  is_followup?: boolean;
  auto_escalated?: boolean;
  amendment_companions_applied?: string[];
  route_decision?: Record<string, unknown> | null;
}

export interface AdvisorAnsweredItem {
  id: string;
  question: string;
  akta_group: string;
  akta_disyorkan: string;
  tajuk_nasihat: string;
  keputusan_tindakan: string;
  alasan_ringkas: string;
  seksyen_utama: string;
  sesuai_buka_ip: boolean;
  is_ai_answered: boolean;
  is_scenario_click?: boolean;
  engine_used: string;
  statute_library_version?: string;
  cache_status?: string;
  ask_count: number;
  last_asked_at: string;
  answer: AdvisorConsultResult | null;
}

export interface AdvisorAnsweredGroup {
  akta_code: string;
  akta_title: string;
  count: number;
  items: AdvisorAnsweredItem[];
}

export interface AdvisorAnsweredListResponse {
  statute_library_version?: string;
  total_questions: number;
  total_asks: number;
  total_matching: number;
  act_counts: Record<string, number>;
  groups: AdvisorAnsweredGroup[];
  items: AdvisorAnsweredItem[];
}

export interface DevUserRecord extends OfficerProfile {
  created_at: string;
  updated_at: string;
  total_actions: number;
  latest_activity_at: string;
  archived_records_count?: number;
}

export interface DevActivityLog {
  id: string;
  user_id: string;
  user_email: string;
  user_name: string;
  district_pkd: string;
  action_type: string;
  action_detail: string;
  model_used: string;
  is_cloud_api: number;
  est_input_tokens: number;
  est_output_tokens: number;
  est_cost_usd: number;
  est_cost_myr: number;
  latency_ms: number;
  created_at: string;
}

export interface DevPricingReference {
  module: string;
  engine: string;
  cost_per_call_myr: string;
  notes: string;
}

export interface DevOverviewResponse {
  developer: string;
  host_office: string;
  google_client_id_configured: boolean;
  gemini_api_key_configured: boolean;
  summary: {
    total_users: number;
    active_sessions: number;
    total_actions: number;
    cloud_api_calls: number;
    local_free_calls: number;
    total_input_tokens: number;
    total_output_tokens: number;
    total_cost_usd: number;
    total_cost_myr: number;
    avg_latency_ms: number;
    usd_to_myr_rate: number;
    action_breakdown: Array<{
      action_type: string;
      count: number;
      cloud_calls: number;
      total_usd: number;
      total_myr: number;
    }>;
  };
  pricing_reference: DevPricingReference[];
  users: DevUserRecord[];
  activities: DevActivityLog[];
  vault_summary?: DevVaultStorageHealth & {
    category_counts?: DevVaultCategoryCounts;
  };
}

// ---------------- Arkib & Bucket Eksklusif Pembangun (Dev Vault) ----------------

export type DevVaultCategory =
  | "ALL"
  | "USER_REGISTER"
  | "ADVISOR_QA"
  | "AUDIT_IP"
  | "OCR_EVIDENCE"
  | "DRAFT_COMPOUND";

export type DevVaultStorageBackend =
  | "s3_neon"
  | "postgres_local_vault"
  | "sqlite_local_vault"
  | "local_vault";

export type DevVaultExportMode = "full" | "redacted";

export interface DevVaultCategoryCounts {
  ALL: number;
  USER_REGISTER: number;
  ADVISOR_QA: number;
  AUDIT_IP: number;
  OCR_EVIDENCE: number;
  DRAFT_COMPOUND: number;
}

export interface DevVaultStorageHealth {
  backend_type: DevVaultStorageBackend;
  backend_label: string;
  db_engine: "postgresql" | "sqlite";
  is_cloud_bucket: boolean;
  is_private_locked: boolean;
  bucket_name?: string | null;
  bucket_prefix?: string | null;
  bucket_endpoint_host?: string | null;
  bucket_region?: string | null;
  local_vault_path?: string | null;
  is_ephemeral_warning: boolean;
  total_records: number;
  total_files: number;
  total_bytes: number;
  unsynced_count?: number;
  last_archived_at?: string | null;
  allowed_dev_emails: string[];
}

export interface DevVaultFileAttachment {
  file_id?: string;
  original_filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  storage_backend: DevVaultStorageBackend;
  object_key: string;
  is_available: boolean;
}

export interface DevVaultRecordSummary {
  id: string;
  category: Exclude<DevVaultCategory, "ALL">;
  action_type: string;
  title: string;
  preview_text: string;
  akta_utama?: string | null;
  user_id?: string | null;
  user_email: string;
  user_name: string;
  district_pkd: string;
  model_used: string;
  is_cloud_api: boolean;
  est_cost_myr: number;
  latency_ms: number;
  has_file: boolean;
  file_name?: string | null;
  file_content_type?: string | null;
  file_size_bytes?: number | null;
  storage_backend: DevVaultStorageBackend;
  pdpa_entities_masked: number;
  created_at: string;
}

export interface DevVaultRecordDetail extends DevVaultRecordSummary {
  raw_input_text: string;
  redacted_input_text: string;
  raw_response_text: string;
  redacted_response_text: string;
  analysis_json: Record<string, unknown> | null;
  redacted_analysis_json: Record<string, unknown> | null;
  user_snapshot?: Partial<OfficerProfile> | null;
  file_attachment?: DevVaultFileAttachment | null;
  storage_metadata: {
    object_key?: string | null;
    bucket_name?: string | null;
    payload_sha256?: string | null;
    source_endpoint?: string | null;
    sync_status?: string | null;
  };
}

export interface DevVaultListResponse {
  developer: string;
  storage_health: DevVaultStorageHealth;
  category_counts: DevVaultCategoryCounts;
  total_matching: number;
  limit: number;
  offset: number;
  items: DevVaultRecordSummary[];
}

export interface TbSlaStep {
  bil: number;
  hari_mula: number;
  hari_tamat: number;
  tempoh_label: string;
  tindakan: string;
  pelaksana: string;
  dokumen: string;
  tarikh_mula?: string;
  tarikh_tamat?: string;
  tarikh_mula_my?: string;
  tarikh_tamat_my?: string;
}

export interface TbSlaResponse {
  mode: string;
  label: string;
  rujukan: string;
  tarikh_mula: string;
  tarikh_mula_my: string;
  tarikh_tamat_keseluruhan: string;
  tarikh_tamat_keseluruhan_my: string;
  jumlah_hari: number;
  definisi?: string;
  nota_makmal?: string;
  prinsip_lokaliti?: string[];
  langkah: TbSlaStep[];
  jadual_susulan_2_tahun?: Array<{
    pemeriksaan: string;
    bulan: number;
    catatan: string;
    tarikh_sasaran: string;
    tarikh_sasaran_my: string;
  }>;
}

export interface TbContactRiskResult {
  kategori_kontak: string;
  nama_kategori: string;
  tahap_keutamaan: string;
  skor_risiko: number;
  ulasan_keutamaan: string;
  tempoh_serahan_tbis10c1: string;
  tempoh_hadir_pr: string;
  laluan_saringan: string;
  nota_keputusan: string;
  faktor_dikesan: string[];
  bergejala: boolean;
}

export interface TbBurdenZoneResult {
  kadar_tahunan_per_100k: number[];
  kadar_purata_3_tahun: number;
  populasi: number;
  zon: string;
  label_kadar: string;
  tahap_beban: string;
  kategori_operasi: string;
  tindakan_wajib: string[];
  matriks_b_setting: {
    kategori: string;
    kekerapan: string;
    kriteria: string;
  };
}

export interface TbUnitReference {
  metadata: {
    id: string;
    title: string;
    pekeliling_rujukan: string;
    pekeliling_tarikh: string;
    isbn: string;
    edisi: string;
    penerbit: string;
    rujukan_tambahan?: string[];
  };
  definisi_kontak_rapat: {
    kriteria_teras: string;
    kategori: Array<{
      kod: string;
      nama: string;
      huraian: string;
      serahan_tbis10c1: string;
      hadir_pr: string;
    }>;
  };
  triad_penilaian_risiko: {
    hos_hrg: Array<{ kod: string; label: string }>;
    kes_indeks: Array<{ kod: string; label: string }>;
    persekitaran: Array<{ kod: string; label: string }>;
  };
  punca_kuasa_akta_342: Array<{
    seksyen: string;
    tajuk: string;
    ringkasan: string;
  }>;
  borang_kaunseling_12_klausa: string[];
  senarai_semak_lampiran_17: {
    s15_kontak: { kod: string; tajuk: string; items: string[] };
    s22_halang: { kod: string; tajuk: string; items: string[] };
  };
  kod_borang_tbis: Array<{ kod: string; kegunaan: string }>;
  soalan_pantas_pakar: string[];
  kesalahan_akta_342?: Array<{
    offence_id: string;
    offence_section: string;
    offence_title: string;
    is_compoundable: boolean;
    compound_summary: string;
    penalty_summary: string;
    mandatory_exhibits: string[];
  }>;
}

export interface TbDocxPayload {
  doc_type: "perintah_s15" | "perintah_s14" | "borang_kaunseling" | "flow_paper_uipd";
  no_siri?: string;
  ruj_kami?: string;
  tarikh_keluar?: string;
  tarikh_hadir?: string;
  nama_penama?: string;
  no_kp?: string;
  alamat?: string;
  fasiliti_kesihatan?: string;
  pejabat_pkd?: string;
  pegawai_nama?: string;
  pegawai_jawatan?: string;
  pegawai_kp?: string;
  jenis_senarai_semak?: "s15_kontak" | "s22_halang";
  checked_items?: number[];
  catatan?: string;
}
