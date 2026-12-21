"use client";

import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, Eye, EyeOff, Loader2, Settings, X } from "lucide-react";
import { fetchRuntimeSettings, saveRuntimeSettings } from "@/lib/api";
import { useLockBodyScroll } from "@/lib/uiHelpers";
import type { SystemStatus } from "@/lib/types";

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
  const [googleClientId, setGoogleClientId] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState("http://localhost:11434");
  const [ollamaModel, setOllamaModel] = useState("gemma3:12b");
  const [geminiModel, setGeminiModel] = useState("gemini-helium");
  const [loadingSettings, setLoadingSettings] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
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
    setLoadingSettings(true);
    setLoadFailed(false);
    fetchRuntimeSettings()
      .then((s) => {
        if (!active) return;
        setMaskedKey(s.masked_gemini_api_key || "");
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
      setGeminiKey("");
      setMessage("Tetapan berjaya disimpan ke pangkalan data dan diaktifkan serta-merta.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Gagal menyimpan tetapan.");
    } finally {
      setSaving(false);
    }
  };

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
              disabled={saving || loadingSettings || loadFailed}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg bg-[#0f2744] px-4 py-2 text-xs font-bold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Simpan &amp; Uji Sambungan
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
