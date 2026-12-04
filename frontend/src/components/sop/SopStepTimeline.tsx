"use client";

import React, { useState, useEffect } from "react";
import {
  ChevronDown,
  ChevronRight,
  Clock,
  FileText,
  GitBranch,
  AlertTriangle,
  ExternalLink,
  BookOpen,
} from "lucide-react";
import type { SopFasaKerja, SopLangkahItem } from "@/lib/types";
import { cleanSopPlainText, parseSopKeputusan, safeArray, safeText } from "@/lib/sopSanitize";

interface SopStepTimelineProps {
  fasaKerja: SopFasaKerja[];
  highlightedStepNo?: string | null;
  onJumpToLampiran?: (lampiranKod: string) => void;
  onOpenSop?: (sopCode: string) => void;
}

const ROLE_BADGE_MAP: Record<string, string> = {
  PPKP: "bg-sky-100 text-sky-800 border-sky-200",
  PKP: "bg-indigo-100 text-indigo-800 border-indigo-200",
  KPPKP: "bg-indigo-100 text-indigo-800 border-indigo-200",
  PPKPK: "bg-indigo-100 text-indigo-800 border-indigo-200",
  PKD: "bg-purple-100 text-purple-800 border-purple-200",
  IO: "bg-teal-100 text-teal-800 border-teal-200",
  RO: "bg-cyan-100 text-cyan-800 border-cyan-200",
  PO: "bg-violet-100 text-violet-800 border-violet-200",
  TPR: "bg-rose-100 text-rose-800 border-rose-200",
  PDK: "bg-blue-100 text-blue-800 border-blue-200",
  PKA: "bg-emerald-100 text-emerald-800 border-emerald-200",
  PKAK: "bg-emerald-100 text-emerald-800 border-emerald-200",
  PSPP: "bg-lime-100 text-lime-800 border-lime-200",
  PDRM: "bg-slate-200 text-slate-800 border-slate-300",
};

function badgeForRole(role: unknown): string {
  const roleStr = safeText(role).trim();
  if (!roleStr) return "bg-slate-100 text-slate-700 border-slate-200";
  const key = roleStr.toUpperCase().split(/[/,\s]+/)[0];
  return ROLE_BADGE_MAP[key] || "bg-slate-100 text-slate-700 border-slate-200";
}

export default function SopStepTimeline({
  fasaKerja,
  highlightedStepNo,
  onJumpToLampiran,
  onOpenSop,
}: SopStepTimelineProps) {
  const phases = safeArray<SopFasaKerja>(fasaKerja);
  const phasesKey = phases.map((ph, idx) => ph?.fasa_id || `fasa-${idx}`).join("|");
  const [openPhases, setOpenPhases] = useState<Record<string, boolean>>({});

  useEffect(() => {
    const initial: Record<string, boolean> = {};
    for (const ph of phases) {
      if (ph?.fasa_id) initial[ph.fasa_id] = true;
    }
    setOpenPhases(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phasesKey]);

  useEffect(() => {
    if (!highlightedStepNo) return;
    const targetPhase = phases.find((ph) =>
      safeArray<SopLangkahItem>(ph?.langkah).some((st) => safeText(st?.no) === highlightedStepNo)
    );
    if (targetPhase?.fasa_id) {
      setOpenPhases((prev) => ({ ...prev, [targetPhase.fasa_id]: true }));
    }
    const timer = window.setTimeout(() => {
      const el = document.getElementById(`sop-step-${highlightedStepNo}`);
      el?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 80);
    return () => window.clearTimeout(timer);
  }, [highlightedStepNo, phases]);

  if (phases.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-sm text-slate-500">
        Tiada pecahan langkah ditemui. Sila rujuk tab <strong>Dokumen Lengkap</strong>.
      </div>
    );
  }

  const allOpen = phases.every((ph) => openPhases[ph.fasa_id] !== false);
  const toggleAll = () => {
    const nextVal = !allOpen;
    const updated: Record<string, boolean> = {};
    for (const ph of phases) {
      if (ph?.fasa_id) updated[ph.fasa_id] = nextVal;
    }
    setOpenPhases(updated);
  };

  return (
    <div className="space-y-4">
      {phases.length > 1 && (
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-slate-500">
            {phases.length} Fasa Pelaksanaan
          </span>
          <button
            type="button"
            onClick={toggleAll}
            className="no-print text-xs font-semibold text-indigo-700 hover:text-indigo-900 hover:underline"
          >
            {allOpen ? "Tutup Semua Fasa" : "Buka Semua Fasa"}
          </button>
        </div>
      )}

      {phases.map((phase, pIdx) => {
        const phaseId = cleanSopPlainText(phase?.fasa_id, `fasa-${pIdx}`);
        const phaseTitle = cleanSopPlainText(phase?.tajuk_fasa, `Fasa ${pIdx + 1}`);
        const langkahList = safeArray<SopLangkahItem>(phase?.langkah);
        const isOpen = openPhases[phaseId] !== false;

        return (
          <section
            key={`${phaseId}-${pIdx}`}
            className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm"
          >
            <button
              type="button"
              onClick={() => setOpenPhases((prev) => ({ ...prev, [phaseId]: !isOpen }))}
              aria-expanded={isOpen}
              className="flex min-h-[44px] w-full items-center justify-between gap-3 bg-slate-50/90 px-4 py-3 text-left transition hover:bg-slate-100/80"
            >
              <div className="flex items-center gap-2.5">
                {isOpen ? (
                  <ChevronDown className="h-4 w-4 text-indigo-600" />
                ) : (
                  <ChevronRight className="h-4 w-4 text-slate-500" />
                )}
                <h4 className="text-sm font-bold text-slate-900">{phaseTitle}</h4>
              </div>
              <span className="shrink-0 rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-bold text-indigo-700">
                {langkahList.length} Langkah
              </span>
            </button>

            {isOpen && (
              <div className="divide-y divide-slate-100 p-4">
                {langkahList.map((step, sIdx) => {
                  const stepNo = cleanSopPlainText(step?.no, String(sIdx + 1));
                  const stepTitle = cleanSopPlainText(step?.tajuk);
                  const isHighlighted = highlightedStepNo === stepNo;
                  const cleanRoles = safeArray<unknown>(step?.anggota)
                    .map((r) => cleanSopPlainText(r))
                    .filter((r) => r.length > 0 && r.length <= 24);
                  const tindakanList = safeArray<unknown>(step?.tindakan)
                    .map((t) => cleanSopPlainText(t))
                    .filter((t) => t.length > 0);
                  const lampiranList = safeArray<unknown>(step?.rujukan_lampiran)
                    .map((l) => cleanSopPlainText(l))
                    .filter(Boolean);
                  const sopRefList = safeArray<unknown>(step?.rujukan_sop)
                    .map((s) => cleanSopPlainText(s))
                    .filter(Boolean);
                  const rujukanList = safeArray<unknown>(step?.rujukan)
                    .map((r) => cleanSopPlainText(r))
                    .filter((r) => r.length > 0 && r.length <= 120)
                    .slice(0, 3);
                  const slaText = cleanSopPlainText(step?.sla);
                  const pdfPage = cleanSopPlainText(step?.muka_surat_pdf);
                  const amaranText = cleanSopPlainText(step?.amaran_pindaan);
                  const keputusan = parseSopKeputusan(step?.keputusan);

                  return (
                    <div
                      key={`${phaseId}-${stepNo}-${sIdx}`}
                      id={`sop-step-${stepNo}`}
                      className={`sop-step-card relative py-3.5 first:pt-1 last:pb-1 transition ${
                        isHighlighted
                          ? "rounded-xl bg-indigo-50/70 px-3 ring-2 ring-indigo-400"
                          : ""
                      }`}
                    >
                      <div className="flex items-start gap-3">
                        <div className="flex flex-col items-center">
                          <span className="inline-flex h-7 min-w-[28px] items-center justify-center rounded-full bg-[#0f2744] px-2 text-xs font-bold text-white shadow-sm">
                            {stepNo}
                          </span>
                          {sIdx < langkahList.length - 1 && (
                            <span className="mt-1.5 h-full min-h-[16px] w-0.5 bg-slate-200" />
                          )}
                        </div>

                        <div className="min-w-0 flex-1 space-y-2">
                          {/* Role badges + SLA + PDF Page */}
                          {(cleanRoles.length > 0 || slaText || pdfPage) && (
                            <div className="flex flex-wrap items-center gap-1.5">
                              {cleanRoles.map((role, rIdx) => (
                                <span
                                  key={`${stepNo}-role-${rIdx}`}
                                  className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-bold ${badgeForRole(
                                    role
                                  )}`}
                                >
                                  {role}
                                </span>
                              ))}
                              {slaText && (
                                <span className="inline-flex items-center gap-1 rounded-md border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
                                  <Clock className="h-3 w-3" />
                                  {slaText}
                                </span>
                              )}
                              {pdfPage && (
                                <span className="ml-auto text-[11px] font-medium text-slate-400">
                                  m/s PDF {pdfPage}
                                </span>
                              )}
                            </div>
                          )}

                          {/* Tindakan bullets / paragraphs */}
                          {tindakanList.length <= 1 ? (
                            <p className="text-sm leading-relaxed text-slate-800">
                              {tindakanList[0] || stepTitle}
                            </p>
                          ) : (
                            <ul className="list-disc space-y-1 pl-4 text-sm leading-relaxed text-slate-800">
                              {tindakanList.map((act, aIdx) => (
                                <li key={`${stepNo}-act-${aIdx}`}>{act}</li>
                              ))}
                            </ul>
                          )}

                          {/* Decision branch note (kalis-crash bagi string atau objek cabang Ya/Tidak) */}
                          {keputusan && (
                            <div className="rounded-xl border border-amber-200 bg-amber-50/80 px-3 py-2.5 text-xs text-amber-950">
                              <div className="flex items-start gap-2">
                                <GitBranch className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" />
                                <div className="min-w-0 flex-1 space-y-1">
                                  <div className="font-bold text-amber-900">Cabang Keputusan</div>
                                  {keputusan.soalan && (
                                    <p className="leading-relaxed text-amber-950">
                                      {keputusan.soalan}
                                    </p>
                                  )}
                                  {(keputusan.cabangYa || keputusan.cabangTidak) && (
                                    <div className="grid gap-1.5 pt-1 sm:grid-cols-2">
                                      {keputusan.cabangYa && (
                                        <div className="rounded-lg border border-emerald-200 bg-white/80 px-2.5 py-1.5 text-[11px]">
                                          <span className="font-extrabold text-emerald-800">
                                            Jika Ya:{" "}
                                          </span>
                                          <span className="text-slate-700">{keputusan.cabangYa}</span>
                                        </div>
                                      )}
                                      {keputusan.cabangTidak && (
                                        <div className="rounded-lg border border-slate-200 bg-white/80 px-2.5 py-1.5 text-[11px]">
                                          <span className="font-extrabold text-slate-700">
                                            Jika Tidak:{" "}
                                          </span>
                                          <span className="text-slate-600">{keputusan.cabangTidak}</span>
                                        </div>
                                      )}
                                    </div>
                                  )}
                                </div>
                              </div>
                            </div>
                          )}

                          {/* Inline [NOTA PINDAAN] override */}
                          {amaranText && (
                            <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-900">
                              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
                              <span>{amaranText}</span>
                            </div>
                          )}

                          {/* References, Lampiran pills, Cross-SOP pills */}
                          {(lampiranList.length > 0 ||
                            sopRefList.length > 0 ||
                            rujukanList.length > 0) && (
                            <div className="flex flex-wrap items-center gap-1.5 pt-1">
                              {lampiranList.map((lamp, lIdx) => (
                                <button
                                  key={`${stepNo}-lp-${lIdx}-${lamp}`}
                                  type="button"
                                  onClick={() => onJumpToLampiran?.(lamp)}
                                  className="inline-flex min-h-[32px] items-center gap-1 rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
                                >
                                  <FileText className="h-3 w-3" />
                                  {lamp}
                                </button>
                              ))}
                              {sopRefList.map((sopCode, scIdx) => (
                                <button
                                  key={`${stepNo}-sop-${scIdx}-${sopCode}`}
                                  type="button"
                                  onClick={() => onOpenSop?.(sopCode)}
                                  className="inline-flex min-h-[32px] items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100"
                                >
                                  <ExternalLink className="h-3 w-3" />
                                  {sopCode}
                                </button>
                              ))}
                              {rujukanList.map((ref, rfIdx) => (
                                <span
                                  key={`${stepNo}-ref-${rfIdx}`}
                                  className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600"
                                >
                                  <BookOpen className="h-3 w-3 text-slate-400" />
                                  {ref}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}
