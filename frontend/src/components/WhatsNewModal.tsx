"use client";

import React, { useEffect } from "react";
import {
  BookCheck,
  BrainCircuit,
  Check,
  FlaskConical,
  ShieldCheck,
  Sparkles,
  Stethoscope,
  X,
} from "lucide-react";
import { useLockBodyScroll } from "@/lib/uiHelpers";

export const WHATS_NEW_STORAGE_KEY = "iuip_whats_new_2026_12_25";

interface WhatsNewModalProps {
  open: boolean;
  dontShowAgain: boolean;
  onToggleDontShowAgain: (value: boolean) => void;
  onClose: () => void;
  qaCount?: number;
}

export default function WhatsNewModal({
  open,
  dontShowAgain,
  onToggleDontShowAgain,
  onClose,
  qaCount,
}: WhatsNewModalProps) {
  useLockBodyScroll(open);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const qaDisplay = qaCount && qaCount >= 500 ? `${qaCount}` : "518+";

  const capabilityCards = [
    {
      title: "Garis Panduan Pengendalian Tibi 2026 & Modul Unit TB",
      desc: "SP KPK Bil. 28/2026 (ISBN 978-629-94358-5-3): kalkulator SLA 8/21/27 hari, penilaian risiko Lampiran 13, zon beban Bab 11, kesalahan S.22(b)/S.22(c)/S.22(d) & jana Word Perintah S.15/S.14/Kaunseling/Flow Paper UIPD.",
      icon: Stethoscope,
      accent: "bg-teal-50 text-teal-800 ring-teal-100",
    },
    {
      title: `Pustaka ${qaDisplay} Jawapan Sedia Ada`,
      desc: "Liputan 5 Akta utama (Akta 852, Akta 281, Akta 154, Akta 342 & Akta 574) dengan padanan automatik pantas bagi kes hampir sama.",
      icon: BrainCircuit,
      accent: "bg-blue-50 text-[#0f2744] ring-blue-100",
    },
    {
      title: "33 SOP Penguatkuasaan KKM 2024 & Pindaan Terkini",
      desc: "Merangkumi Pekeliling KPK Bil. 18/2024, Pindaan Akta A1702 & Akta A1742. Kesemua 5 SOP lama PPKHT 2004 yang telah dimansuhkan disekat sepenuhnya daripada rujukan.",
      icon: BookCheck,
      accent: "bg-emerald-50 text-emerald-800 ring-emerald-100",
    },
    {
      title: "258 Rujukan BKKM, PUU & 15 Makmal MKKM/MKA",
      desc: "Carian pantas Pandangan PUU KKM, Standard Makanan (MRL/Codex), Iklan & Label, SOP Import/Domestik, serta 1,359 parameter ujian makmal berakreditasi SAMM.",
      icon: FlaskConical,
      accent: "bg-amber-50 text-amber-800 ring-amber-100",
    },
    {
      title: "Semakan Mendalam AI & Pengesahan Fakta",
      desc: "Carian pintar merentasi 108 kesalahan utama dengan Semakan Fakta Disahkan berdasarkan teks Akta dan SOP rasmi bagi Tanya Situasi serta Semakan Pra-TPR Kertas Siasatan.",
      icon: ShieldCheck,
      accent: "bg-indigo-50 text-indigo-800 ring-indigo-100",
    },
  ];

  return (
    <div
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="whats-new-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-2.5 backdrop-blur-sm sm:p-5"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-[92dvh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white text-slate-900 shadow-2xl"
      >
        {/* Header Tema Biru Gelap i-UIP Nerus */}
        <div className="shrink-0 bg-[#0f2744] px-4 py-4 text-white sm:px-6">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 px-2.5 py-0.5 text-[11px] font-extrabold text-amber-300 ring-1 ring-white/20">
                <Sparkles className="h-3 w-3" />
                Kemas Kini Terkini • i-UIP Nerus
              </span>
              <h2
                id="whats-new-modal-title"
                className="mt-2 text-base font-extrabold tracking-tight text-white sm:text-lg"
              >
                Kemas Kini Terkini Sistem
              </h2>
              <p className="mt-0.5 text-xs text-slate-200">
                Naik taraf enjin rujukan pantas PPKP, pustaka BKKM/PUU &amp; pengesahan fakta bersepadu KKM.
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Tutup Info Kemas Kini"
              className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl bg-white/10 text-white transition hover:bg-white/20"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Kandungan: 4 Kad Ikon Ringkas */}
        <div className="flex-1 overflow-y-auto bg-slate-50/70 p-4 sm:p-6">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {capabilityCards.map((card) => {
              const Icon = card.icon;
              return (
                <div
                  key={card.title}
                  className="flex flex-col rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
                >
                  <div className="flex items-start gap-3">
                    <span
                      className={`inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ring-1 ${card.accent}`}
                    >
                      <Icon className="h-5 w-5" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <h3 className="text-xs font-extrabold leading-snug text-[#0f2744] sm:text-sm">
                        {card.title}
                      </h3>
                      <p className="mt-1.5 text-xs leading-relaxed text-slate-600">
                        {card.desc}
                      </p>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Footer */}
        <div className="shrink-0 border-t border-slate-200 bg-white px-4 py-3 pb-safe sm:px-6">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <label className="flex min-h-[44px] cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 select-none">
              <input
                type="checkbox"
                checked={dontShowAgain}
                onChange={(e) => onToggleDontShowAgain(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 accent-[#0f2744]"
              />
              <span>Jangan paparkan lagi untuk kemas kini ini</span>
            </label>

            <button
              type="button"
              onClick={onClose}
              className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl bg-[#0f2744] px-5 py-2 text-xs font-extrabold text-white shadow-sm transition hover:bg-slate-800"
            >
              <Check className="h-4 w-4" />
              <span>Faham &amp; Mula Guna</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
