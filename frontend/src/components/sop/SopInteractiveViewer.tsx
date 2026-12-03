"use client";

import React, { useState, useEffect } from "react";
import {
  AlertTriangle,
  BookOpen,
  Check,
  CheckSquare,
  Clock,
  Copy,
  ExternalLink,
  FileText,
  GitBranch,
  Info,
  ListChecks,
  MessageSquare,
  Printer,
  Scale,
  ShieldAlert,
  Target,
  Users,
} from "lucide-react";
import type {
  ActiveSopDetail,
  SopAnggotaItem,
  SopFasaKerja,
  SopLampiranItem,
  SopNotaPindaan,
  SopRujukanSilangResolved,
  SopSenaraiSemakItem,
  SopSingkatanItem,
  SopTempohSla,
  SopUndangUndangItem,
} from "@/lib/types";
import { cleanSopPlainText, safeArray, safeText } from "@/lib/sopSanitize";
import { copyTextSafe } from "@/lib/uiHelpers";
import RichLegalText from "@/components/RichLegalText";
import SopStepTimeline from "./SopStepTimeline";
import SopFlowchart from "./SopFlowchart";
import SopFieldChecklist from "./SopFieldChecklist";

interface SopInteractiveViewerProps {
  detail: ActiveSopDetail;
  onOpenSop?: (sopCode: string) => void;
  onAskExpertWithSop?: (promptText: string) => void;
}

type ViewerTab = "langkah" | "carta" | "semak" | "borang" | "teks";

export default function SopInteractiveViewer({
  detail,
  onOpenSop,
  onAskExpertWithSop,
}: SopInteractiveViewerProps) {
  const [activeTab, setActiveTab] = useState<ViewerTab>("langkah");
  const [highlightedStep, setHighlightedStep] = useState<string | null>(null);
  const [highlightedLampiran, setHighlightedLampiran] = useState<string | null>(null);
  const [copiedSummary, setCopiedSummary] = useState(false);

  const structured = detail?.structured ?? null;
  const sopIdText = cleanSopPlainText(detail?.sop_id || structured?.sop_id, "SOP KKM");
  const sopTajukText = cleanSopPlainText(detail?.tajuk || structured?.tajuk, "Prosedur Penguatkuasaan KKM");
  const sopAktaText = cleanSopPlainText(detail?.akta || structured?.akta_utama, "Akta KKM");
  const sopEffectiveDate = cleanSopPlainText(
    detail?.tarikh_kuat_kuasa || structured?.tarikh_kuatkuasa
  );
  const sopPdfPage = cleanSopPlainText(detail?.muka_surat_pdf);
  const fileStemSafe = cleanSopPlainText(detail?.file_stem || structured?.file_stem || sopIdText);
  const objectiveText = cleanSopPlainText(
    structured?.tujuan || structured?.ringkasan_eksekutif || detail?.ringkasan
  );

  useEffect(() => {
    setActiveTab("langkah");
    setHighlightedStep(null);
    setHighlightedLampiran(null);
  }, [fileStemSafe]);

  const fasaKerja = safeArray<SopFasaKerja>(structured?.fasa_kerja);
  const totalSteps = fasaKerja.reduce(
    (sum, ph) => sum + safeArray(ph?.langkah).length,
    0
  );
  const lampiranList = safeArray<SopLampiranItem>(structured?.lampiran);
  const fallbackBorangList = safeArray<unknown>(detail?.borang_lampiran)
    .map((b) => cleanSopPlainText(b))
    .filter(Boolean);
  const totalLampiran = lampiranList.length || fallbackBorangList.length;
  const checklistItems = safeArray<SopSenaraiSemakItem>(structured?.senarai_semak);
  const totalChecklist = checklistItems.length;
  const notaPindaan = safeArray<SopNotaPindaan>(structured?.nota_pindaan);
  const tempohSla = safeArray<SopTempohSla>(structured?.tempoh_sla);
  const anggota = safeArray<SopAnggotaItem>(structured?.anggota_terlibat).filter((a) => {
    const kod = cleanSopPlainText(a?.kod);
    return kod.length > 0 && kod.length <= 16;
  });

  const puncaKuasaList = safeArray<unknown>(
    safeArray(structured?.punca_kuasa).length > 0
      ? structured?.punca_kuasa
      : detail?.seksyen_kunci
  )
    .map((pk) => cleanSopPlainText(pk))
    .filter(Boolean);
  const aktaBerkaitanPills = safeArray<unknown>(
    safeArray(structured?.akta_berkaitan).length > 0
      ? structured?.akta_berkaitan
      : detail?.akta_berkaitan
  )
    .map((a) => cleanSopPlainText(a))
    .filter(Boolean);
  const panduanAmList = safeArray<unknown>(structured?.panduan_am)
    .map((p) => cleanSopPlainText(p))
    .filter(Boolean);
  const pematuhanList = safeArray<unknown>(structured?.pematuhan)
    .map((p) => cleanSopPlainText(p))
    .filter(Boolean);
  const undangUndangList = safeArray<SopUndangUndangItem>(structured?.undang_undang_berkaitan);
  const notaAuditList = safeArray<unknown>(structured?.nota_audit_kualiti)
    .map((n) => cleanSopPlainText(n))
    .filter(Boolean);
  const rujukanSilangList = safeArray<SopRujukanSilangResolved>(
    structured?.rujukan_silang_resolved
  );
  const singkatanList = safeArray<SopSingkatanItem>(structured?.singkatan);

  const handleJumpToStep = (stepNo: string) => {
    setActiveTab("langkah");
    setHighlightedStep(stepNo);
  };

  const handleJumpToLampiran = (lampiranKod: string) => {
    setActiveTab("borang");
    setHighlightedLampiran(cleanSopPlainText(lampiranKod).toLowerCase());
  };

  const handleCopySummary = async () => {
    const lines = [
      `${sopIdText} — ${sopTajukText}`,
      `Akta: ${sopAktaText} | Kuat Kuasa: ${sopEffectiveDate || "2024"}`,
      "",
      `Objektif: ${objectiveText}`,
      ...(puncaKuasaList.length > 0
        ? ["", "PUNCA KUASA:", ...puncaKuasaList.map((pk) => `- ${pk}`)]
        : []),
      ...(notaPindaan.length > 0
        ? [
            "",
            "NOTA PINDAAN:",
            ...notaPindaan.map(
              (n) => `- ${cleanSopPlainText(n?.tajuk)}: ${cleanSopPlainText(n?.butiran)}`
            ),
          ]
        : []),
      ...(tempohSla.length > 0
        ? [
            "",
            "TEMPOH SLA:",
            ...tempohSla.map(
              (t) => `- ${cleanSopPlainText(t?.label)}: ${cleanSopPlainText(t?.tempoh)}`
            ),
          ]
        : []),
    ];
    const ok = await copyTextSafe(lines.join("\n"));
    if (ok) {
      setCopiedSummary(true);
      window.setTimeout(() => setCopiedSummary(false), 2000);
    }
  };

  const handlePrint = () => {
    if (typeof window !== "undefined") {
      window.print();
    }
  };

  const tabs: Array<{ id: ViewerTab; label: string; badge?: number; icon: React.ReactNode }> = [
    {
      id: "langkah",
      label: "Langkah Kerja",
      badge: totalSteps || undefined,
      icon: <ListChecks className="h-3.5 w-3.5" />,
    },
    {
      id: "carta",
      label: "Carta Alir",
      icon: <GitBranch className="h-3.5 w-3.5" />,
    },
    {
      id: "semak",
      label: "Senarai Semak",
      badge: totalChecklist || undefined,
      icon: <CheckSquare className="h-3.5 w-3.5" />,
    },
    {
      id: "borang",
      label: "Borang & Lampiran",
      badge: totalLampiran || undefined,
      icon: <FileText className="h-3.5 w-3.5" />,
    },
    {
      id: "teks",
      label: "Dokumen Lengkap",
      icon: <BookOpen className="h-3.5 w-3.5" />,
    },
  ];

  const konflikText = cleanSopPlainText(detail?.amaran_konflik_kod);
  const fullDocumentText = safeText(detail?.cleaned_markdown || detail?.markdown_content);

  return (
    <div className="sop-print-area space-y-4">
      {/* Kepala Dokumen Rasmi SOP KKM */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="inline-flex items-center rounded-md bg-[#0f2744] px-2.5 py-0.5 font-mono text-xs font-bold text-white">
                {sopIdText}
              </span>
              <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                {sopAktaText}
              </span>
              {sopEffectiveDate && (
                <span className="inline-flex items-center rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                  Kuat Kuasa: {sopEffectiveDate}
                </span>
              )}
              {sopPdfPage && (
                <span className="inline-flex items-center rounded-md bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-500 ring-1 ring-slate-200">
                  PDF m/s {sopPdfPage}
                </span>
              )}
            </div>

            <h3 className="text-base font-extrabold leading-snug text-slate-900 sm:text-lg">
              {sopTajukText}
            </h3>
          </div>

          <div className="no-print flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={handleCopySummary}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              {copiedSummary ? (
                <Check className="h-3.5 w-3.5 text-emerald-600" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              {copiedSummary ? "Disalin" : "Salin"}
            </button>
            <button
              type="button"
              onClick={handlePrint}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <Printer className="h-3.5 w-3.5" />
              Cetak
            </button>
            {onAskExpertWithSop && (
              <button
                type="button"
                onClick={() =>
                  onAskExpertWithSop(
                    `Terangkan langkah pelaksanaan lapangan, punca kuasa dan borang wajib bagi ${sopIdText} (${sopTajukText}).`
                  )
                }
                className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg bg-[#0f2744] px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-slate-800"
              >
                <MessageSquare className="h-3.5 w-3.5" />
                Tanya Pakar
              </button>
            )}
          </div>
        </div>

        {/* Objektif & Skop */}
        {objectiveText && (
          <div className="mt-3.5 rounded-xl border border-slate-200/80 bg-slate-50/70 p-3">
            <div className="mb-1 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-[#0f2744]">
              <Target className="h-3.5 w-3.5 text-indigo-600" />
              Objektif &amp; Skop
            </div>
            <p className="text-xs leading-relaxed text-slate-700 sm:text-sm">{objectiveText}</p>
          </div>
        )}

        {/* Amaran [NOTA PINDAAN] & Konflik Kod */}
        {(notaPindaan.length > 0 || konflikText) && (
          <div className="mt-3 space-y-2">
            {notaPindaan.map((np, idx) => {
              const tahap = safeText(np?.tahap).toUpperCase();
              const isCrit = tahap === "KRITIKAL";
              const isWarn = tahap === "AMARAN";
              return (
                <div
                  key={`np-${idx}`}
                  className={`rounded-xl border px-3.5 py-2.5 text-xs leading-relaxed ${
                    isCrit
                      ? "border-rose-300 bg-rose-50 text-rose-950"
                      : isWarn
                      ? "border-amber-300 bg-amber-50 text-amber-950"
                      : "border-sky-200 bg-sky-50 text-sky-950"
                  }`}
                >
                  <div className="flex items-start gap-2">
                    {isCrit ? (
                      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                    ) : isWarn ? (
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                    ) : (
                      <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
                    )}
                    <div className="space-y-0.5">
                      <div className="font-bold">{cleanSopPlainText(np?.tajuk)}</div>
                      <p>{cleanSopPlainText(np?.butiran)}</p>
                      {np?.gantian_statut && (
                        <div className="pt-0.5 text-[11px] font-semibold opacity-90">
                          Rujukan Statut Mengatasi: {cleanSopPlainText(np.gantian_statut)}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
            {konflikText && (
              <div className="flex items-start gap-2 rounded-xl border border-sky-200 bg-sky-50 px-3.5 py-2 text-xs text-sky-900">
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
                <span>{konflikText}</span>
              </div>
            )}
          </div>
        )}

        {/* Ringkasan Pantas: Punca Kuasa & Seksyen (pil), SLA & Anggota */}
        {(puncaKuasaList.length > 0 ||
          aktaBerkaitanPills.length > 0 ||
          tempohSla.length > 0 ||
          anggota.length > 0) && (
          <div className="mt-3.5 grid gap-2.5 sm:grid-cols-3">
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-slate-600">
                <Scale className="h-3.5 w-3.5 text-indigo-600" />
                Punca Kuasa &amp; Seksyen
              </div>
              <div className="flex flex-wrap gap-1">
                {puncaKuasaList.slice(0, 6).map((pk, idx) => (
                  <span
                    key={`pk-${idx}`}
                    className="inline-flex items-center rounded-md border border-indigo-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-indigo-900"
                  >
                    {pk}
                  </span>
                ))}
                {puncaKuasaList.length === 0 &&
                  aktaBerkaitanPills.slice(0, 4).map((ab, idx) => (
                    <span
                      key={`ab-${idx}`}
                      className="inline-flex items-center rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-700"
                    >
                      {ab}
                    </span>
                  ))}
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-slate-600">
                <Clock className="h-3.5 w-3.5 text-amber-600" />
                Tempoh / SLA Penting
              </div>
              <div className="space-y-1 text-xs text-slate-800">
                {tempohSla.length > 0 ? (
                  tempohSla.slice(0, 3).map((t, idx) => (
                    <div key={`sla-${idx}`} className="leading-snug">
                      <span className="font-bold text-amber-900">
                        {cleanSopPlainText(t?.tempoh)}
                      </span>{" "}
                      <span className="text-slate-600">— {cleanSopPlainText(t?.label)}</span>
                    </div>
                  ))
                ) : (
                  <span className="text-slate-500">
                    Tiada had tempoh statutori khusus dinyatakan.
                  </span>
                )}
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-slate-600">
                <Users className="h-3.5 w-3.5 text-emerald-600" />
                Anggota Terlibat
              </div>
              <div className="flex flex-wrap gap-1">
                {anggota.length > 0 ? (
                  anggota.slice(0, 8).map((a, aIdx) => {
                    const kod = cleanSopPlainText(a?.kod);
                    const jawatan = cleanSopPlainText(a?.jawatan);
                    return (
                      <span
                        key={`${kod}-${aIdx}`}
                        title={jawatan}
                        className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-bold text-slate-700"
                      >
                        {kod}
                      </span>
                    );
                  })
                ) : (
                  <span className="text-xs text-slate-500">Pegawai Diberi Kuasa (PDK / PPKP)</span>
                )}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Bar 5 Tab Kandungan SOP */}
      <div
        role="tablist"
        aria-label="Paparan Kandungan SOP"
        className="no-print flex gap-1.5 overflow-x-auto rounded-xl border border-slate-200 bg-slate-100/80 p-1.5 no-scrollbar"
      >
        {tabs.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setActiveTab(tab.id)}
              className={`inline-flex min-h-[40px] shrink-0 items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition ${
                active
                  ? "bg-white text-[#0f2744] shadow-sm ring-1 ring-slate-200"
                  : "text-slate-600 hover:bg-white/60 hover:text-slate-900"
              }`}
            >
              {tab.icon}
              <span>{tab.label}</span>
              {tab.badge !== undefined && (
                <span
                  className={`rounded-full px-1.5 py-0.2 text-[10px] font-bold ${
                    active ? "bg-indigo-100 text-indigo-800" : "bg-slate-200 text-slate-700"
                  }`}
                >
                  {tab.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* Kandungan Tab */}
      <div role="tabpanel" className="min-h-[260px]">
        {activeTab === "langkah" && (
          <div className="space-y-4">
            {structured ? (
              <>
                <SopStepTimeline
                  fasaKerja={fasaKerja}
                  highlightedStepNo={highlightedStep}
                  onJumpToLampiran={handleJumpToLampiran}
                  onOpenSop={onOpenSop}
                />

                {(panduanAmList.length > 0 || pematuhanList.length > 0) && (
                  <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                    <h4 className="mb-2.5 text-xs font-bold uppercase tracking-wide text-slate-600">
                      Panduan Am &amp; Keperluan Pematuhan
                    </h4>
                    <ul className="list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-slate-700">
                      {[...panduanAmList, ...pematuhanList].slice(0, 10).map((item, idx) => (
                        <li key={`pm-${idx}`}>{item}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {undangUndangList.length > 0 && (
                  <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                    <h4 className="mb-2.5 text-xs font-bold uppercase tracking-wide text-slate-600">
                      Undang-Undang &amp; Peraturan Berkaitan
                    </h4>
                    <div className="space-y-2">
                      {undangUndangList.map((uu, idx) => {
                        const statusTxt = cleanSopPlainText(uu?.status, "AKTIF");
                        const isRepealed = statusTxt.toUpperCase() === "DIMANSUHKAN";
                        const notaTxt = cleanSopPlainText(uu?.nota);
                        return (
                          <div
                            key={`uu-${idx}`}
                            className={`flex flex-wrap items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs ${
                              isRepealed
                                ? "border-rose-200 bg-rose-50/70 text-rose-900"
                                : "border-slate-200 bg-slate-50/70 text-slate-800"
                            }`}
                          >
                            <div className="min-w-0 flex-1">
                              <span className={isRepealed ? "line-through" : "font-medium"}>
                                {cleanSopPlainText(uu?.akta)}
                              </span>
                              {notaTxt && (
                                <p className="mt-0.5 text-[11px] font-semibold text-rose-700">
                                  {notaTxt}
                                </p>
                              )}
                            </div>
                            <span
                              className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                isRepealed
                                  ? "bg-rose-200 text-rose-900"
                                  : "bg-emerald-100 text-emerald-800"
                              }`}
                            >
                              {statusTxt}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {notaAuditList.length > 0 && (
                  <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600">
                    <span className="font-bold text-slate-700">Nota Semakan SOP: </span>
                    {notaAuditList.join(" ")}
                  </div>
                )}
              </>
            ) : (
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <RichLegalText text={fullDocumentText} onOpenSop={onOpenSop} />
              </div>
            )}
          </div>
        )}

        {activeTab === "carta" && (
          <SopFlowchart
            cartaAlir={structured?.carta_alir || { nodes: [], edges: [] }}
            onSelectStep={handleJumpToStep}
            onOpenSop={onOpenSop}
          />
        )}

        {activeTab === "semak" && (
          <SopFieldChecklist
            fileStem={fileStemSafe}
            sopId={sopIdText}
            items={checklistItems}
          />
        )}

        {activeTab === "borang" && (
          <div className="space-y-4">
            {/* Borang & Lampiran */}
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <h4 className="mb-3 text-sm font-bold text-slate-900">
                Senarai Borang &amp; Lampiran ({totalLampiran})
              </h4>
              {lampiranList.length > 0 ? (
                <div className="grid gap-2.5 sm:grid-cols-2">
                  {lampiranList.map((lp, idx) => {
                    const lpKod = cleanSopPlainText(lp?.kod, `Lampiran ${idx + 1}`);
                    const lpTajuk = cleanSopPlainText(lp?.tajuk);
                    const lpNota = cleanSopPlainText(lp?.nota);
                    const lpStatus = cleanSopPlainText(lp?.status, "AKTIF");
                    const isMatch =
                      Boolean(highlightedLampiran) &&
                      lpKod.toLowerCase().includes(highlightedLampiran || "");
                    const isRepealed = lpStatus.toUpperCase() === "DIMANSUHKAN";
                    return (
                      <div
                        key={`lp-${idx}-${lpKod}`}
                        className={`rounded-xl border p-3 text-xs transition ${
                          isRepealed
                            ? "border-rose-200 bg-rose-50/70"
                            : isMatch
                            ? "border-emerald-400 bg-emerald-50 ring-2 ring-emerald-300"
                            : "border-slate-200 bg-slate-50/60"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-xs font-bold text-indigo-800">
                            {lpKod}
                          </span>
                          <div className="flex items-center gap-1">
                            {lp?.status_ekstrak === "imej_raster_borang" && (
                              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                                Templat Imej
                              </span>
                            )}
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                isRepealed
                                  ? "bg-rose-200 text-rose-900"
                                  : "bg-emerald-100 text-emerald-800"
                              }`}
                            >
                              {lpStatus}
                            </span>
                          </div>
                        </div>
                        {lpTajuk && <p className="mt-1 font-medium text-slate-800">{lpTajuk}</p>}
                        {lpNota && (
                          <p className="mt-1 text-[11px] font-semibold text-rose-700">{lpNota}</p>
                        )}
                      </div>
                    );
                  })}
                </div>
              ) : fallbackBorangList.length > 0 ? (
                <ul className="space-y-1.5 text-xs text-slate-700">
                  {fallbackBorangList.map((b, idx) => (
                    <li
                      key={`bl-${idx}`}
                      className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2"
                    >
                      {b}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-slate-500">
                  Tiada borang atau lampiran khusus disenaraikan dalam SOP ini.
                </p>
              )}
            </div>

            {/* Rujukan Silang SOP */}
            {rujukanSilangList.length > 0 && (
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <h4 className="mb-2.5 text-sm font-bold text-slate-900">
                  SOP Rujukan Silang Berkaitan
                </h4>
                <div className="flex flex-wrap gap-2">
                  {rujukanSilangList.map((rs, rIdx) => {
                    const rStem = cleanSopPlainText(rs?.file_stem || rs?.sop_id);
                    const rTajuk = cleanSopPlainText(rs?.tajuk);
                    if (!rStem) return null;
                    return (
                      <button
                        key={`${rStem}-${rIdx}`}
                        type="button"
                        onClick={() => onOpenSop?.(rStem)}
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2 text-left text-xs font-semibold text-indigo-800 transition hover:bg-indigo-100"
                      >
                        <ExternalLink className="h-3.5 w-3.5 shrink-0" />
                        <span>
                          <span className="font-mono font-bold">{rStem}</span>
                          {rTajuk ? ` — ${rTajuk}` : ""}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Glosari Singkatan (Jadual HTML Bersih) */}
            {singkatanList.length > 0 && (
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <h4 className="mb-3 text-sm font-bold text-slate-900">
                  Glosari Singkatan Rasmi ({singkatanList.length})
                </h4>
                <div className="overflow-x-auto rounded-lg border border-slate-200">
                  <table className="min-w-full divide-y divide-slate-200 text-xs">
                    <thead className="bg-slate-50">
                      <tr>
                        <th className="w-32 px-3 py-2 text-left font-bold text-slate-700">
                          Singkatan
                        </th>
                        <th className="px-3 py-2 text-left font-bold text-slate-700">
                          Maksud Rasmi
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 bg-white">
                      {singkatanList.map((sg, sIdx) => (
                        <tr key={`${cleanSopPlainText(sg?.kod)}-${sIdx}`} className="hover:bg-slate-50/70">
                          <td className="px-3 py-2 font-mono font-bold text-indigo-800">
                            {cleanSopPlainText(sg?.kod)}
                          </td>
                          <td className="px-3 py-2 text-slate-700">
                            {cleanSopPlainText(sg?.maksud)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}

        {activeTab === "teks" && (
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="mb-3 border-b border-slate-100 pb-2 text-xs font-semibold text-slate-600">
              Dokumen penuh SOP rasmi KKM (paparan visual bersih tanpa sintaks mentah)
            </div>
            <div className="max-h-[68vh] overflow-y-auto pr-1">
              <RichLegalText text={fullDocumentText} onOpenSop={onOpenSop} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
