"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  RotateCcw,
  Settings,
  X,
} from "lucide-react";
import {
  fetchRuntimeSettings,
  saveRuntimeSettings,
  testGeminiConnection,
} from "@/lib/api";
import { useLockBodyScroll } from "@/lib/uiHelpers";
import type { GeminiConnectionTestResponse, SystemStatus } from "@/lib/types";

interface SystemSettingsModalProps {
  open: boolean;
  onClose: () => void;
  status: SystemStatus | null;
  onStatusUpdated: (newStatus: SystemStatus) => void;
}

export default function SystemSettingsModal({
  open,
  onClose,
  status,
  onStatusUpdated,
}: SystemSettingsModalProps) {
  const [geminiKey, setGeminiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [maskedKey, setMaskedKey] = useState("");
  const [keySource, setKeySource] = useState<string>("");
  const [aiProvider, setAiProvider] = useState<string>("");
  const [effectiveModel, setEffectiveModel] = useState<string>("");
  const [envKeyPresent, setEnvKeyPresent] = useState<boolean>(false);
  const [googleClientId, setGoogleClientId] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState("http://localhost:11434");
  const [ollamaModel, setOllamaModel] = useState("gemma3:12b");
  const [geminiModel, setGeminiModel] = useState("gemini-helium");
  const [loadingSettings, setLoadingSettings] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [resettingKey, setResettingKey] = useState(false);
  const [probeResult, setProbeResult] = useState<GeminiConnectionTestResponse | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useLockBodyScroll(open);

  useEffect(() => {
    if (!open) return;
    let active = true;
    setMessage(null);
    setErrorMsg(null);
    setProbeResult(null);
    setLoadingSettings(true);
    setLoadFailed(false);
    fetchRuntimeSettings()
      .then((s) => {
        if (!active) return;
        setMaskedKey(s.masked_gemini_api_key || "");
        setKeySource(s.gemini_api_key_source || "");
        setAiProvider(s.ai_provider || "");
        setEffectiveModel(s.effective_model || "");
        setEnvKeyPresent(Boolean(s.env_gemini_key_present));
        setGoogleClientId(s.google_client_id || "");
        setOllamaUrl(s.ollama_base_url || "http://localhost:11434");
        setOllamaModel(s.ollama_model || "gemma3:12b");
        setGeminiModel(s.multimodal_model || s.standard_fallback_model || "gemini-helium");
      })
      .catch((err) => {
        if (!active) return;
        setLoadFailed(true);
        setErrorMsg(
          err instanceof Error
            ? `Gagal memuatkan tetapan semasa: ${err.message}`
            : "Gagal memuatkan tetapan semasa sistem. Sila tutup dan buka semula."
        );
      })
      .finally(() => {
        if (active) setLoadingSettings(false);
      });
    return () => {
      active = false;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  if (!open) return null;

  const runLiveProbe = async () => {
    setTesting(true);
    setErrorMsg(null);
    try {
      const probe = await testGeminiConnection();
      setProbeResult(probe);
      if (probe.system_status) {
        onStatusUpdated(probe.system_status);
      }
      setMaskedKey(probe.masked_api_key || maskedKey);
      if (probe.key_source) setKeySource(probe.key_source);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Gagal menjalankan ujian sambungan AI.");
    } finally {
      setTesting(false);
    }
  };

  const handleResetToEnv = async () => {
    if (loadFailed) return;
    setResettingKey(true);
    setMessage(null);
    setErrorMsg(null);
    try {
      const res = await saveRuntimeSettings({ reset_gemini_key_to_env: true });
      onStatusUpdated(res.system_status);
      setMaskedKey(res.settings.masked_gemini_api_key || "");
      setKeySource(res.settings.gemini_api_key_source || "");
      setAiProvider(res.settings.ai_provider || "");
      setEffectiveModel(res.settings.effective_model || "");
      setEnvKeyPresent(Boolean(res.settings.env_gemini_key_present));
      setGeminiKey("");
      setMessage("Override pangkalan data dipadam — sistem kembali menggunakan GEMINI_API_KEY env Cloud Run.");
      await runLiveProbe();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Gagal memulihkan kunci env Cloud Run.");
    } finally {
      setResettingKey(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (loadFailed) return;
    setSaving(true);
    setMessage(null);
    setErrorMsg(null);
    try {
      const payload: {
        gemini_api_key?: string;
        google_client_id: string;
        ollama_base_url: string;
        ollama_model: string;
        multimodal_model: string;
        reasoning_model: string;
        standard_fallback_model: string;
      } = {
        google_client_id: googleClientId.trim(),
        ollama_base_url: ollamaUrl,
        ollama_model: ollamaModel,
        multimodal_model: geminiModel,
        reasoning_model: geminiModel,
        standard_fallback_model: geminiModel,
      };
      if (geminiKey.trim()) {
        payload.gemini_api_key = geminiKey.trim();
      }
      const res = await saveRuntimeSettings(payload);
      onStatusUpdated(res.system_status);
      setMaskedKey(res.settings.masked_gemini_api_key || "");
      setKeySource(res.settings.gemini_api_key_source || "");
      setAiProvider(res.settings.ai_provider || "");
      setEffectiveModel(res.settings.effective_model || "");
      setEnvKeyPresent(Boolean(res.settings.env_gemini_key_present));
      setGeminiKey("");
      setMessage("Tetapan disimpan. Menguji sambungan hidup ke Gemini API...");
      await runLiveProbe();
      setMessage("Tetapan berjaya disimpan dan ujian sambungan hidup selesai.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Gagal menyimpan tetapan.");
    } finally {
      setSaving(false);
    }
  };

  const effectiveProvider = aiProvider || status?.gemini?.provider || "";
  const isVertexAi = effectiveProvider === "vertex_ai" || Boolean(status?.gemini?.vertex_ai_enabled);
  const shownEffectiveModel =
    effectiveModel || status?.gemini?.effective_model || status?.gemini?.multimodal_model || geminiModel;
  const effectiveSource = keySource || status?.gemini?.key_source || "";
  const sourceLabel =
    isVertexAi || effectiveSource === "vertex_ai_gcp_billing"
      ? "Vertex AI (Kredit Google Cloud Billing)"
      : effectiveSource === "database_override"
        ? "Override Pangkalan Data"
        : effectiveSource === "environment_var"
          ? "Env Cloud Run"
          : "Belum ditetapkan";
  const circuitOpen = Boolean(status?.gemini?.circuit_open);
  const circuitDetail = status?.gemini?.circuit_detail || "";

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Tetapan Enjin AI & Privasi Tempatan"
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/60 p-0 backdrop-blur-sm sm:items-center sm:p-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-t-2xl border border-slate-200 bg-white p-4 pb-safe shadow-xl sm:rounded-2xl sm:p-5"
      >
        <div className="flex items-center justify-between border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2">
            <Settings className="h-5 w-5 text-[#0f2744]" />
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                Tetapan Enjin AI &amp; Privasi Tempatan
              </h2>
              <p className="text-[11px] text-slate-500">
                Tetapkan kunci API Gemini dan pelayan Ollama tanpa perlu menyunting fail .env.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tutup tetapan sistem"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSave} className="mt-4 flex-1 space-y-3 overflow-y-auto pr-1 text-xs">
          {/* Kad Diagnostik Sambungan AI (Admin) */}
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-bold text-slate-800">
                <Activity className="h-4 w-4 text-[#0f2744]" />
                <span>Diagnostik Sambungan AI (Admin)</span>
              </div>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                  circuitOpen
                    ? "bg-amber-100 text-amber-900 border border-amber-300"
                    : "bg-emerald-100 text-emerald-800 border border-emerald-200"
                }`}
              >
                {circuitOpen ? "Pemutus Litar Terbuka" : "Aktif"}
              </span>
            </div>
            <div className="grid grid-cols-1 gap-1 text-[11px] text-slate-700 sm:grid-cols-2">
              <div>
                <span className="font-semibold text-slate-500">Sumber Kuasa AI:</span>{" "}
                <span
                  className={
                    isVertexAi
                      ? "font-bold text-emerald-800"
                      : effectiveSource === "database_override"
                        ? "font-bold text-amber-800"
                        : "font-semibold text-slate-800"
                  }
                >
                  {sourceLabel}
                </span>
              </div>
              <div>
                <span className="font-semibold text-slate-500">
                  {isVertexAi ? "Model Aktif:" : "Kunci Aktif:"}
                </span>{" "}
                <code className="rounded bg-white px-1 py-0.5 font-mono text-[10px] text-slate-800 border border-slate-200">
                  {isVertexAi ? shownEffectiveModel : maskedKey || "Tiada"}
                </code>
              </div>
            </div>
            {isVertexAi && (
              <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-2 text-[11px] leading-relaxed text-emerald-900">
                Mod <strong>Vertex AI (Kredit Google Cloud Billing)</strong> aktif. Dompet prabayar (Prepay)
                Google AI Studio <strong>tidak diperlukan</strong> kerana panggilan AI dicaj terus ke kredit GCP anda.
              </div>
            )}
            {circuitOpen && (
              <div className="rounded-lg border border-amber-200 bg-amber-50 p-2 text-[11px] text-amber-950">
                <div className="font-bold">
                  Sebab: {status?.gemini?.circuit_reason || "tidak diketahui"}
                  {status?.gemini?.circuit_source ? ` (${status.gemini.circuit_source})` : ""}
                  {status?.gemini?.circuit_retry_after_s
                    ? ` · cuba semula automatik ~${status.gemini.circuit_retry_after_s}s`
                    : ""}
                </div>
                {circuitDetail && (
                  <div className="mt-1 break-words font-mono text-[10px] text-amber-900">
                    {circuitDetail}
                  </div>
                )}
              </div>
            )}
            <div className="flex flex-wrap gap-2 pt-0.5">
              <button
                type="button"
                disabled={testing || saving || resettingKey || loadingSettings}
                onClick={() => void runLiveProbe()}
                className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-[#0f2744]/25 bg-white px-3 py-1.5 text-[11px] font-bold text-[#0f2744] hover:bg-slate-100 disabled:opacity-60"
              >
                {testing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Activity className="h-3.5 w-3.5" />
                )}
                Uji Sambungan AI Sekarang
              </button>
              {effectiveSource === "database_override" && envKeyPresent && (
                <button
                  type="button"
                  disabled={resettingKey || saving || testing || loadingSettings}
                  onClick={() => void handleResetToEnv()}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-[11px] font-bold text-amber-900 hover:bg-amber-100 disabled:opacity-60"
                >
                  {resettingKey ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RotateCcw className="h-3.5 w-3.5" />
                  )}
                  Guna Semula Kunci Env Cloud Run
                </button>
              )}
            </div>
            {probeResult && (
              <div
                className={`rounded-lg border p-2.5 text-[11px] leading-relaxed ${
                  probeResult.ok
                    ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                    : "border-rose-200 bg-rose-50 text-rose-900"
                }`}
              >
                <div className="flex items-start gap-1.5 font-bold">
                  {probeResult.ok ? (
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-700" />
                  ) : (
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-700" />
                  )}
                  <span>
                    {probeResult.ok
                      ? `Berjaya (${probeResult.model} · ${probeResult.latency_ms}ms)`
                      : `Gagal (${probeResult.http_status ? `HTTP ${probeResult.http_status}` : probeResult.error_kind} · ${probeResult.latency_ms}ms)`}
                  </span>
                </div>
                <p className="mt-1">{probeResult.diagnosis_bm}</p>
                {probeResult.raw_error && (
                  <p className="mt-1 break-words rounded bg-white/70 px-2 py-1 font-mono text-[10px] text-rose-800 border border-rose-200/70">
                    {probeResult.raw_error}
                  </p>
                )}
              </div>
            )}
          </div>

          <div>
            <label className="font-bold text-slate-700">
              GEMINI_API_KEY {maskedKey ? `(Aktif: ${maskedKey})` : "(Belum ditetapkan)"}
            </label>
            <div className="relative mt-1">
              <input
                type={showKey ? "text" : "password"}
                value={geminiKey}
                onChange={(e) => setGeminiKey(e.target.value)}
                placeholder={
                  maskedKey
                    ? "Biarkan kosong untuk kekalkan kunci sedia ada, atau tampal kunci baharu..."
                    : "Masukkan kunci AIza... daripada Google AI Studio"
                }
                className="w-full rounded-lg border border-slate-300 px-3 py-2.5 pr-11 text-base focus:border-blue-500 focus:outline-none sm:text-sm"
              />
              <button
                type="button"
                onClick={() => setShowKey(!showKey)}
                aria-label={showKey ? "Sembunyikan kunci API" : "Paparkan kunci API"}
                className="absolute right-0 top-1/2 flex min-h-[44px] min-w-[44px] -translate-y-1/2 items-center justify-center text-slate-500 hover:text-slate-800"
              >
                {showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </div>

          <div>
            <label className="font-bold text-slate-700">
              Google OAuth 2.0 Web Client ID (Penyambung Log Masuk Google)
            </label>
            <input
              type="text"
              value={googleClientId}
              onChange={(e) => setGoogleClientId(e.target.value)}
              placeholder="Contoh: 1234567890-xxxx.apps.googleusercontent.com"
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-base focus:border-blue-500 focus:outline-none sm:text-sm"
            />
            <p className="mt-0.5 text-[11px] text-slate-500">
              Wajib diisi daripada Google Cloud Console untuk mengaktifkan log masuk Google rasmi.
            </p>
          </div>

          <div>
            <label className="font-bold text-slate-700">Model Gemini Awan</label>
            <select
              value={geminiModel}
              onChange={(e) => setGeminiModel(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-base sm:text-sm"
            >
              <option value="gemini-helium">gemini-helium (Disyorkan — Pantas, Tepat &amp; Jimat)</option>
              <option value="gemini-4-hydrogen">gemini-4-hydrogen (Alternatif Seimbang)</option>
              <option value="gemini-4-neon">gemini-4-neon (Penalaran Mendalam)</option>
              <option value="gemini-4-carbon">gemini-4-carbon (Penalaran Frontier Maksimum)</option>
              <option value="gemini-3.5-flash-lite">gemini-3.5-flash-lite (Ultra Pantas &amp; Ringan)</option>
              {!["gemini-helium", "gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon", "gemini-3.5-flash-lite"].includes(geminiModel) && geminiModel && (
                <option value={geminiModel}>{geminiModel} (Tetapan Tersuai)</option>
              )}
            </select>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="font-bold text-slate-700">URL Pelayan Ollama (PC)</label>
              <input
                type="text"
                value={ollamaUrl}
                onChange={(e) => setOllamaUrl(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-base sm:text-sm"
              />
            </div>
            <div>
              <label className="font-bold text-slate-700">Model Ollama Tempatan</label>
              <input
                type="text"
                value={ollamaModel}
                onChange={(e) => setOllamaModel(e.target.value)}
                list="ollama-models-list"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-base sm:text-sm"
              />
              <datalist id="ollama-models-list">
                {(Array.isArray(status?.ollama?.available_models)
                  ? status.ollama.available_models
                  : []
                ).map((m) => (
                  <option key={m} value={m} />
                ))}
                <option value="gemma3:12b" />
                <option value="qwen2.5:7b" />
              </datalist>
            </div>
          </div>

          {message && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-2.5 text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{message}</span>
            </div>
          )}
          {errorMsg && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-rose-800">
              {errorMsg}
            </div>
          )}

          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <button
              type="button"
              onClick={onClose}
              className="min-h-[44px] rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              Tutup
            </button>
            <button
              type="submit"
              disabled={saving || testing || resettingKey || loadingSettings || loadFailed}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg bg-[#0f2744] px-4 py-2 text-xs font-bold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {(saving || testing) && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Simpan &amp; Uji Sambungan
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
