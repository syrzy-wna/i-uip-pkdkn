"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  ClipboardCheck,
  Download,
  FileText,
  Loader2,
  MessageSquareQuote,
  Scale,
  ShieldAlert,
  Stethoscope,
} from "lucide-react";
import {
  assessTbContactRisk,
  calculateTbSla,
  calculateTbZone,
  downloadTbOfficialDocx,
  fetchTbUnitReference,
} from "@/lib/api";
import type {
  OfficerProfile,
  TbBurdenZoneResult,
  TbContactRiskResult,
  TbDocxPayload,
  TbSlaResponse,
  TbUnitReference,
} from "@/lib/types";

type TbSubTab = "sla" | "risk_zone" | "forms" | "reference";

interface TBUnitModulePanelProps {
  officer: OfficerProfile | null;
  authToken?: string | null;
  onRequireAuth?: () => void;
  onAskAdvisor: (question: string) => void;
  onApplyToCaseBuilder: (
    draftText: string,
    aktaDisyorkan: string,
    bukaIp: boolean,
    meta?: { seksyen?: string }
  ) => void;
}

const SLA_MODES: Array<{ id: string; shortLabel: string; desc: string }> = [
  {
    id: "notifikasi_8_hari",
    shortLabel: "Notifikasi 8 Hari",
    desc: "Lampiran A — Input 24 jam hingga lulus daftar kes",
  },
  {
    id: "kontak_serumah_21_hari",
    shortLabel: "Kontak Serumah (21 Hari)",
    desc: "Lampiran B — TBIS 10C-1 (24j), S.15 & Flow Paper UIPD",
  },
  {
    id: "kontak_lain_27_hari",
    shortLabel: "Lain-lain Kontak (27 Hari)",
    desc: "Lampiran B — TBIS 10C-1 (5h), S.15 & Flow Paper UIPD",
  },
  {
    id: "cicir_rawatan_s14",
    shortLabel: "Cicir Rawatan S.14",
    desc: "Lampiran 10 — Gagal ≥1 dos, Stesen Kuarantin & 8 minggu",
  },
];

function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

export default function TBUnitModulePanel({
  officer,
  authToken,
  onRequireAuth,
  onAskAdvisor,
  onApplyToCaseBuilder,
}: TBUnitModulePanelProps) {
  const [subTab, setSubTab] = useState<TbSubTab>("sla");
  const [refData, setRefData] = useState<TbUnitReference | null>(null);
  const [refLoading, setRefLoading] = useState(true);
  const [refError, setRefError] = useState<string | null>(null);

  // Tab 1: SLA
  const [slaMode, setSlaMode] = useState("kontak_serumah_21_hari");
  const [slaStartDate, setSlaStartDate] = useState(todayIso());
  const [slaResult, setSlaResult] = useState<TbSlaResponse | null>(null);
  const [slaLoading, setSlaLoading] = useState(false);

  // Tab 2: Penilaian Risiko (Lampiran 13) & Zon Beban (Bab 11)
  const [kategoriKontak, setKategoriKontak] = useState("SERUMAH");
  const [bergejala, setBergejala] = useState(false);
  const [faktorHos, setFaktorHos] = useState<string[]>([]);
  const [faktorIndeks, setFaktorIndeks] = useState<string[]>([]);
  const [faktorEnv, setFaktorEnv] = useState<string[]>([]);
  const [riskResult, setRiskResult] = useState<TbContactRiskResult | null>(null);
  const [riskLoading, setRiskLoading] = useState(false);

  const [caseY1, setCaseY1] = useState("45");
  const [caseY2, setCaseY2] = useState("52");
  const [caseY3, setCaseY3] = useState("61");
  const [population, setPopulation] = useState("100000");
  const [settingCases12m, setSettingCases12m] = useState("0");
  const [epiLinked, setEpiLinked] = useState(false);
  const [zoneResult, setZoneResult] = useState<TbBurdenZoneResult | null>(null);
  const [zoneLoading, setZoneLoading] = useState(false);

  // Tab 3: Jana Borang Rasmi (.docx)
  const [docType, setDocType] = useState<TbDocxPayload["doc_type"]>("perintah_s15");
  const [jenisSemak, setJenisSemak] = useState<"s15_kontak" | "s22_halang">("s15_kontak");
  const [checkedItems, setCheckedItems] = useState<number[]>([0, 1, 2, 3, 4]);
  const [noSiri, setNoSiri] = useState("");
  const [rujKami, setRujKami] = useState("");
  const [tarikhKeluar, setTarikhKeluar] = useState(todayIso());
  const [namaPenama, setNamaPenama] = useState("");
  const [noKp, setNoKp] = useState("");
  const [alamat, setAlamat] = useState("");
  const [fasiliti, setFasiliti] = useState("");
  const [pejabatPkd, setPejabatPkd] = useState(officer?.district_pkd || "Pejabat Kesihatan Daerah");
  const [pegawaiNama, setPegawaiNama] = useState(officer?.full_name || "");
  const [pegawaiJawatan, setPegawaiJawatan] = useState("Penolong Pegawai Kesihatan Persekitaran");
  const [pegawaiKp, setPegawaiKp] = useState(officer?.kkm_authority_card_no || "");
  const [catatan, setCatatan] = useState("");
  const [docxBusy, setDocxBusy] = useState(false);
  const [docxMsg, setDocxMsg] = useState<string | null>(null);
  const [docxErr, setDocxErr] = useState<string | null>(null);

  useEffect(() => {
    if (officer?.full_name && !pegawaiNama) setPegawaiNama(officer.full_name);
    if (officer?.district_pkd && pejabatPkd === "Pejabat Kesihatan Daerah") {
      setPejabatPkd(officer.district_pkd);
    }
  }, [officer, pegawaiNama, pejabatPkd]);

  useEffect(() => {
    let active = true;
    setRefLoading(true);
    fetchTbUnitReference()
      .then((d) => {
        if (!active) return;
        setRefData(d);
        setRefError(null);
      })
      .catch((err) => {
        if (!active) return;
        setRefError(err instanceof Error ? err.message : "Gagal memuatkan rujukan GP Tibi 2026.");
      })
      .finally(() => {
        if (active) setRefLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    setSlaLoading(true);
    calculateTbSla(slaMode, slaStartDate)
      .then((res) => {
        if (active) setSlaResult(res);
      })
      .catch(() => {
        if (active) setSlaResult(null);
      })
      .finally(() => {
        if (active) setSlaLoading(false);
      });
    return () => {
      active = false;
    };
  }, [slaMode, slaStartDate]);

  const toggleArr = (
    list: string[],
    setter: React.Dispatch<React.SetStateAction<string[]>>,
    val: string
  ) => {
    setter(list.includes(val) ? list.filter((x) => x !== val) : [...list, val]);
  };

  const handleAssessRisk = async () => {
    setRiskLoading(true);
    try {
      const res = await assessTbContactRisk({
        kategori_kontak: kategoriKontak,
        bergejala,
        faktor_hos: faktorHos,
        faktor_indeks: faktorIndeks,
        faktor_persekitaran: faktorEnv,
      });
      setRiskResult(res);
    } finally {
      setRiskLoading(false);
    }
  };

  const handleCalculateZone = async () => {
    setZoneLoading(true);
    try {
      const res = await calculateTbZone({
        cases_3y: [Number(caseY1) || 0, Number(caseY2) || 0, Number(caseY3) || 0],
        population: Math.max(1, Number(population) || 100000),
        setting_cases_12m: Math.max(0, Number(settingCases12m) || 0),
        epi_linked: epiLinked,
      });
      setZoneResult(res);
    } finally {
      setZoneLoading(false);
    }
  };

  const activeChecklist = useMemo(() => {
    if (!refData) return [];
    return refData.senarai_semak_lampiran_17[jenisSemak]?.items || [];
  }, [refData, jenisSemak]);

  const handleDownloadDocx = async () => {
    if (!officer && !authToken) {
      setDocxErr("Sila log masuk akaun pegawai dahulu untuk menjana borang rasmi Word (.docx).");
      onRequireAuth?.();
      return;
    }
    setDocxBusy(true);
    setDocxMsg(null);
    setDocxErr(null);
    try {
      const fname = await downloadTbOfficialDocx(
        {
          doc_type: docType,
          no_siri: noSiri,
          ruj_kami: rujKami,
          tarikh_keluar: tarikhKeluar,
          nama_penama: namaPenama,
          no_kp: noKp,
          alamat,
          fasiliti_kesihatan: fasiliti,
          pejabat_pkd: pejabatPkd,
          pegawai_nama: pegawaiNama,
          pegawai_jawatan: pegawaiJawatan,
          pegawai_kp: pegawaiKp,
          jenis_senarai_semak: jenisSemak,
          checked_items: checkedItems,
          catatan,
        },
        authToken
      );
      setDocxMsg(`Fail Word '${fname}' berjaya dimuat turun dan sedia dicetak.`);
    } catch (err) {
      setDocxErr(err instanceof Error ? err.message : "Gagal menjana borang rasmi Word (.docx).");
    } finally {
      setDocxBusy(false);
    }
  };

  const handleTransferToIp = () => {
    const sekLabel =
      docType === "perintah_s14"
        ? "Seksyen 22(b) dibaca bersama Seksyen 14 Akta 342"
        : docType === "flow_paper_uipd" && jenisSemak === "s22_halang"
          ? "Seksyen 22(a)/(c) Akta 342"
          : "Seksyen 22(b) dibaca bersama Seksyen 15(1) Akta 342";
    const draftText = [
      `Aduan Unit Tibi (${pejabatPkd}) — GP Pengendalian Tibi 2026 (SP KPK Bil. 28/2026)`,
      rujKami ? `No. Daftar Tibi / Ruj. Kami: ${rujKami}` : "",
      namaPenama ? `Nama OKT / Kontak: ${namaPenama}` : "",
      noKp ? `No. K/P / Pasport: ${noKp}` : "",
      alamat ? `Alamat: ${alamat}` : "",
      fasiliti ? `Fasiliti / Stesen Kuarantin: ${fasiliti}` : "",
      `Tarikh Perintah / Rujukan: ${tarikhKeluar}`,
      `Peruntukan: ${sekLabel}`,
      catatan ? `Catatan / Kronologi: ${catatan}` : "",
    ]
      .filter(Boolean)
      .join("\n");
    onApplyToCaseBuilder(draftText, "Akta 342", true, { seksyen: sekLabel });
  };

  const TABS: Array<{ id: TbSubTab; label: string; icon: React.ReactNode }> = [
    { id: "sla", label: "Garis Masa & SLA", icon: <CalendarClock className="h-4 w-4" /> },
    { id: "risk_zone", label: "Risiko & Zon Beban", icon: <ShieldAlert className="h-4 w-4" /> },
    { id: "forms", label: "Borang Rasmi & UIPD", icon: <FileText className="h-4 w-4" /> },
    { id: "reference", label: "Kuasa Akta & TBIS", icon: <Scale className="h-4 w-4" /> },
  ];

  return (
    <div className="space-y-4">
      {/* Header Modul */}
      <section className="rounded-2xl bg-[#0f2744] p-4 text-white shadow-sm sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-teal-500/20 text-teal-200 ring-1 ring-teal-300/30">
              <Stethoscope className="h-6 w-6" />
            </span>
            <div>
              <span className="inline-flex items-center rounded-full bg-white/15 px-2.5 py-0.5 text-[11px] font-bold text-teal-200">
                SP KPK Bil. 28/2026 • Edisi Semakan 2026
              </span>
              <h2 className="mt-1.5 text-base font-extrabold tracking-tight sm:text-lg">
                Modul Khas PPKP Unit Tibi
              </h2>
              <p className="mt-0.5 text-xs text-slate-200">
                Garis masa 8/21/27 hari, penilaian risiko Lampiran 13, zon beban daerah Bab 11,
                borang rasmi Word (.docx) &amp; serahan Flow Paper ke UIPD.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() =>
              onAskAdvisor(
                "Kontak rapat Tibi enggan hadir saringan selepas TBIS 10C-1 dan Perintah Pemerhatian Seksyen 15 Akta 342 — apakah aliran tindakan Unit Tibi dan UIPD mengikut SP KPK Bil. 28/2026?"
              )
            }
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-white px-3.5 py-2 text-xs font-extrabold text-[#0f2744] transition hover:bg-slate-100"
          >
            <MessageSquareQuote className="h-4 w-4" />
            Tanya Pakar Tibi
          </button>
        </div>

        {/* Sub-Tab Bar */}
        <div className="mt-4 flex gap-1.5 overflow-x-auto pb-1">
          {TABS.map((t) => {
            const active = subTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setSubTab(t.id)}
                className={`inline-flex min-h-[40px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-3.5 py-2 text-xs font-bold transition ${
                  active
                    ? "bg-white text-[#0f2744] shadow-sm"
                    : "bg-white/10 text-slate-100 hover:bg-white/20"
                }`}
              >
                {t.icon}
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      {refError && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{refError}</span>
        </div>
      )}

      {/* TAB 1: GARIS MASA & SLA */}
      {subTab === "sla" && (
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-[1fr_220px]">
            <div>
              <p className="text-xs font-bold text-slate-700">Pilih Aliran Kerja Rasmi (GP Tibi 2026)</p>
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                {SLA_MODES.map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setSlaMode(m.id)}
                    className={`rounded-xl border p-3 text-left transition ${
                      slaMode === m.id
                        ? "border-[#0f2744] bg-slate-50 ring-1 ring-[#0f2744]"
                        : "border-slate-200 bg-white hover:border-slate-300"
                    }`}
                  >
                    <div className="text-xs font-extrabold text-[#0f2744]">{m.shortLabel}</div>
                    <div className="mt-0.5 text-[11px] text-slate-600">{m.desc}</div>
                  </button>
                ))}
              </div>
            </div>
            <div>
              <label className="text-xs font-bold text-slate-700">Tarikh Mula (Hari 0)</label>
              <input
                type="date"
                value={slaStartDate}
                onChange={(e) => setSlaStartDate(e.target.value)}
                className="mt-2 w-full rounded-xl border border-slate-300 px-3 py-2.5 text-sm font-semibold text-slate-900 focus:border-[#0f2744] focus:outline-none"
              />
              {slaResult && (
                <div className="mt-2 rounded-xl border border-teal-200 bg-teal-50 p-2.5 text-xs text-teal-950">
                  <div className="font-bold">Tempoh Penuh: {slaResult.jumlah_hari} hari</div>
                  <div className="mt-0.5 text-[11px]">
                    Sasaran Akhir: <strong>{slaResult.tarikh_tamat_keseluruhan_my}</strong>
                  </div>
                </div>
              )}
            </div>
          </div>

          {slaLoading && (
            <div className="flex items-center gap-2 py-4 text-xs text-slate-600">
              <Loader2 className="h-4 w-4 animate-spin text-[#0f2744]" />
              Mengira garis masa rasmi...
            </div>
          )}

          {slaResult && !slaLoading && (
            <div className="space-y-3">
              <div className="rounded-xl bg-slate-50 p-3 text-xs text-slate-700">
                <div className="font-extrabold text-[#0f2744]">{slaResult.label}</div>
                <div className="mt-0.5 text-[11px] text-slate-500">Rujukan: {slaResult.rujukan}</div>
                {slaResult.definisi && (
                  <p className="mt-1.5 font-semibold text-rose-800">{slaResult.definisi}</p>
                )}
                {slaResult.nota_makmal && (
                  <p className="mt-1 text-[11px] text-slate-600">Makmal: {slaResult.nota_makmal}</p>
                )}
              </div>

              <div className="space-y-2">
                {slaResult.langkah.map((st) => (
                  <div
                    key={st.bil}
                    className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-white p-3 sm:flex-row sm:items-start sm:justify-between"
                  >
                    <div className="flex items-start gap-2.5">
                      <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#0f2744] text-xs font-extrabold text-white">
                        {st.bil}
                      </span>
                      <div className="min-w-0">
                        <div className="text-xs font-bold leading-snug text-slate-900">
                          {st.tindakan}
                        </div>
                        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-slate-600">
                          <span>Pelaksana: <strong>{st.pelaksana}</strong></span>
                          <span>Dokumen: <strong>{st.dokumen}</strong></span>
                        </div>
                      </div>
                    </div>
                    <div className="shrink-0 rounded-lg border border-blue-100 bg-blue-50 px-2.5 py-1.5 text-left text-[11px] font-bold text-[#0f2744] sm:text-right">
                      <div>{st.tempoh_label}</div>
                      <div className="font-semibold text-slate-700">
                        {st.tarikh_mula_my === st.tarikh_tamat_my
                          ? st.tarikh_tamat_my
                          : `${st.tarikh_mula_my} – ${st.tarikh_tamat_my}`}
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {slaResult.jadual_susulan_2_tahun && slaResult.jadual_susulan_2_tahun.length > 0 && (
                <div className="rounded-xl border border-indigo-200 bg-indigo-50/60 p-3.5">
                  <h3 className="text-xs font-extrabold text-indigo-950">
                    Jadual Susulan Kontak 2 Tahun (4 Kali — TBIS 101C NTBR)
                  </h3>
                  <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                    {slaResult.jadual_susulan_2_tahun.map((s) => (
                      <div
                        key={s.bulan}
                        className="rounded-lg border border-indigo-200 bg-white p-2.5 text-xs"
                      >
                        <div className="font-extrabold text-[#0f2744]">{s.pemeriksaan}</div>
                        <div className="mt-0.5 text-sm font-black text-indigo-800">
                          {s.tarikh_sasaran_my}
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-600">{s.catatan}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* TAB 2: PENILAIAN RISIKO (LAMPIRAN 13) & ZON BEBAN (BAB 11) */}
      {subTab === "risk_zone" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
            <div>
              <h3 className="text-sm font-extrabold text-[#0f2744]">
                Penilaian Risiko Kontak (Lampiran 13)
              </h3>
              <p className="text-xs text-slate-600">
                Triad Faktor Hos (HRG), Kes Indeks &amp; Persekitaran (GP Tibi 2026 Rajah 7).
              </p>
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <label className="text-xs font-bold text-slate-700">Kategori Kontak</label>
                <select
                  value={kategoriKontak}
                  onChange={(e) => setKategoriKontak(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold"
                >
                  {(refData?.definisi_kontak_rapat.kategori || []).map((c) => (
                    <option key={c.kod} value={c.kod}>
                      {c.nama}
                    </option>
                  ))}
                </select>
              </div>
              <label className="mt-5 flex min-h-[38px] cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 text-xs font-bold text-slate-800">
                <input
                  type="checkbox"
                  checked={bergejala}
                  onChange={(e) => setBergejala(e.target.checked)}
                  className="h-4 w-4 accent-[#0f2744]"
                />
                Kontak Bergejala Tibi
              </label>
            </div>

            {refData && (
              <div className="space-y-2.5 text-xs">
                <div>
                  <div className="font-bold text-slate-700">1. Faktor Hos (HRG)</div>
                  <div className="mt-1 space-y-1">
                    {refData.triad_penilaian_risiko.hos_hrg.map((f) => (
                      <label key={f.kod} className="flex items-start gap-2 rounded-lg border border-slate-100 bg-slate-50/70 px-2.5 py-1.5">
                        <input
                          type="checkbox"
                          checked={faktorHos.includes(f.kod)}
                          onChange={() => toggleArr(faktorHos, setFaktorHos, f.kod)}
                          className="mt-0.5 h-4 w-4 accent-[#0f2744]"
                        />
                        <span>{f.label}</span>
                      </label>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="font-bold text-slate-700">2. Faktor Kes Indeks</div>
                  <div className="mt-1 space-y-1">
                    {refData.triad_penilaian_risiko.kes_indeks.map((f) => (
                      <label key={f.kod} className="flex items-start gap-2 rounded-lg border border-slate-100 bg-slate-50/70 px-2.5 py-1.5">
                        <input
                          type="checkbox"
                          checked={faktorIndeks.includes(f.kod)}
                          onChange={() => toggleArr(faktorIndeks, setFaktorIndeks, f.kod)}
                          className="mt-0.5 h-4 w-4 accent-[#0f2744]"
                        />
                        <span>{f.label}</span>
                      </label>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="font-bold text-slate-700">3. Faktor Persekitaran</div>
                  <div className="mt-1 space-y-1">
                    {refData.triad_penilaian_risiko.persekitaran.map((f) => (
                      <label key={f.kod} className="flex items-start gap-2 rounded-lg border border-slate-100 bg-slate-50/70 px-2.5 py-1.5">
                        <input
                          type="checkbox"
                          checked={faktorEnv.includes(f.kod)}
                          onChange={() => toggleArr(faktorEnv, setFaktorEnv, f.kod)}
                          className="mt-0.5 h-4 w-4 accent-[#0f2744]"
                        />
                        <span>{f.label}</span>
                      </label>
                    ))}
                  </div>
                </div>
              </div>
            )}

            <button
              type="button"
              onClick={() => void handleAssessRisk()}
              disabled={riskLoading}
              className="inline-flex min-h-[42px] w-full items-center justify-center gap-2 rounded-xl bg-[#0f2744] px-4 py-2 text-xs font-extrabold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {riskLoading && <Loader2 className="h-4 w-4 animate-spin" />}
              Kira Keutamaan Saringan Kontak
            </button>

            {riskResult && (
              <div
                className={`rounded-xl border p-3.5 text-xs ${
                  riskResult.tahap_keutamaan === "KEUTAMAAN TINGGI"
                    ? "border-rose-200 bg-rose-50 text-rose-950"
                    : riskResult.tahap_keutamaan === "SEDERHANA"
                      ? "border-amber-200 bg-amber-50 text-amber-950"
                      : "border-emerald-200 bg-emerald-50 text-emerald-950"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-extrabold">{riskResult.tahap_keutamaan}</span>
                  <span className="rounded-full bg-white/80 px-2 py-0.5 text-[11px] font-bold">
                    Skor {riskResult.skor_risiko}
                  </span>
                </div>
                <p className="mt-1">{riskResult.ulasan_keutamaan}</p>
                <div className="mt-2 grid grid-cols-2 gap-2 rounded-lg bg-white/80 p-2 text-[11px]">
                  <div>Serah TBIS 10C-1: <strong>{riskResult.tempoh_serahan_tbis10c1}</strong></div>
                  <div>Hadir PR: <strong>{riskResult.tempoh_hadir_pr}</strong></div>
                </div>
                <p className="mt-2 leading-relaxed">
                  <strong>Laluan Ujian:</strong> {riskResult.laluan_saringan}
                </p>
                <p className="mt-1 text-[11px] opacity-85">{riskResult.nota_keputusan}</p>
              </div>
            )}
          </section>

          {/* Matriks A & B */}
          <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
            <div>
              <h3 className="text-sm font-extrabold text-[#0f2744]">
                Kalkulator Zon Beban Daerah &amp; Setting Khusus
              </h3>
              <p className="text-xs text-slate-600">
                GP Tibi 2026 Bab 11 — Matriks A (Zon 1–5) &amp; Matriks B (Kluster Setting Khusus).
              </p>
            </div>

            <div className="grid grid-cols-3 gap-2 text-xs">
              <div>
                <label className="font-bold text-slate-700">Kes Tahun 1</label>
                <input
                  type="number"
                  min={0}
                  value={caseY1}
                  onChange={(e) => setCaseY1(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs font-semibold"
                />
              </div>
              <div>
                <label className="font-bold text-slate-700">Kes Tahun 2</label>
                <input
                  type="number"
                  min={0}
                  value={caseY2}
                  onChange={(e) => setCaseY2(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs font-semibold"
                />
              </div>
              <div>
                <label className="font-bold text-slate-700">Kes Tahun 3</label>
                <input
                  type="number"
                  min={0}
                  value={caseY3}
                  onChange={(e) => setCaseY3(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs font-semibold"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
              <div>
                <label className="font-bold text-slate-700">Populasi Setempat</label>
                <input
                  type="number"
                  min={1}
                  value={population}
                  onChange={(e) => setPopulation(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs font-semibold"
                />
              </div>
              <div>
                <label className="font-bold text-slate-700">Kes Setting Khusus (12 bln)</label>
                <input
                  type="number"
                  min={0}
                  value={settingCases12m}
                  onChange={(e) => setSettingCases12m(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs font-semibold"
                />
              </div>
            </div>

            <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800">
              <input
                type="checkbox"
                checked={epiLinked}
                onChange={(e) => setEpiLinked(e.target.checked)}
                className="h-4 w-4 accent-[#0f2744]"
              />
              Berkait secara epidemiologi (blok/dorm/unit/sel sama)
            </label>

            <button
              type="button"
              onClick={() => void handleCalculateZone()}
              disabled={zoneLoading}
              className="inline-flex min-h-[42px] w-full items-center justify-center gap-2 rounded-xl bg-[#0f2744] px-4 py-2 text-xs font-extrabold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {zoneLoading && <Loader2 className="h-4 w-4 animate-spin" />}
              Kira Zon Operasi Daerah
            </button>

            {zoneResult && (
              <div className="space-y-3 rounded-xl border border-blue-200 bg-blue-50/70 p-3.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-black text-[#0f2744]">
                      {zoneResult.zon} — {zoneResult.kategori_operasi}
                    </div>
                    <div className="text-[11px] text-slate-700">
                      Purata 3 Tahun: <strong>{zoneResult.kadar_purata_3_tahun} per 100,000</strong> ({zoneResult.tahap_beban})
                    </div>
                  </div>
                  <span className="rounded-full bg-[#0f2744] px-2.5 py-0.5 text-[11px] font-bold text-white">
                    {zoneResult.label_kadar}
                  </span>
                </div>
                <ul className="list-disc space-y-1 pl-4 text-slate-800">
                  {zoneResult.tindakan_wajib.map((t, i) => (
                    <li key={i}>{t}</li>
                  ))}
                </ul>
                <div className="rounded-lg border border-indigo-200 bg-white p-2.5">
                  <div className="font-extrabold text-indigo-950">
                    Matriks B: {zoneResult.matriks_b_setting.kategori}
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-700">
                    Kekerapan: <strong>{zoneResult.matriks_b_setting.kekerapan}</strong>
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-600">
                    {zoneResult.matriks_b_setting.kriteria}
                  </div>
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 3: JANA BORANG RASMI (.DOCX) & FLOW PAPER UIPD */}
      {subTab === "forms" && (
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <div>
            <h3 className="text-sm font-extrabold text-[#0f2744]">
              Jana Borang Rasmi Word (.docx) &amp; Flow Paper ke UIPD
            </h3>
            <p className="text-xs text-slate-600">
              Templat rasmi GP Tibi 2026 — isi sekali dan muat turun fail Word sedia cetak atau hantar terus ke Fail IP.
            </p>
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {(
              [
                { id: "perintah_s15", title: "Perintah S.15", sub: "Lampiran 14 (Kontak, 3 hari)" },
                { id: "perintah_s14", title: "Perintah Kuarantin S.14", sub: "Cicir rawatan (3 hari)" },
                { id: "borang_kaunseling", title: "Borang Kaunseling", sub: "Lampiran 15 (12 Klausa)" },
                { id: "flow_paper_uipd", title: "Flow Paper UIPD", sub: "Lampiran 17(i) / 17(ii)" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setDocType(opt.id)}
                className={`rounded-xl border p-3 text-left transition ${
                  docType === opt.id
                    ? "border-[#0f2744] bg-slate-50 ring-1 ring-[#0f2744]"
                    : "border-slate-200 bg-white hover:border-slate-300"
                }`}
              >
                <div className="text-xs font-extrabold text-[#0f2744]">{opt.title}</div>
                <div className="mt-0.5 text-[11px] text-slate-600">{opt.sub}</div>
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label className="font-bold text-slate-700">No. Siri</label>
              <input value={noSiri} onChange={(e) => setNoSiri(e.target.value)} placeholder="cth. PKD/TB/01/2026" className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">Ruj. Kami / No. Daftar Tibi</label>
              <input value={rujKami} onChange={(e) => setRujKami(e.target.value)} placeholder="cth. NTBR-2026-00123" className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">Tarikh Keluar</label>
              <input type="date" value={tarikhKeluar} onChange={(e) => setTarikhKeluar(e.target.value)} className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">Nama Pesakit / Kontak</label>
              <input value={namaPenama} onChange={(e) => setNamaPenama(e.target.value)} placeholder="Nama penuh mengikut MyKad / Pasport" className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">No. K/P / Pasport</label>
              <input value={noKp} onChange={(e) => setNoKp(e.target.value)} placeholder="cth. 900101-11-5521" className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">Fasiliti / Stesen Kuarantin</label>
              <input value={fasiliti} onChange={(e) => setFasiliti(e.target.value)} placeholder="Nama Klinik Kesihatan / Hospital / IPR" className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div className="sm:col-span-2">
              <label className="font-bold text-slate-700">Alamat Penama</label>
              <input value={alamat} onChange={(e) => setAlamat(e.target.value)} placeholder="Alamat kediaman semasa" className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">Pejabat Kesihatan Daerah</label>
              <input value={pejabatPkd} onChange={(e) => setPejabatPkd(e.target.value)} className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">Nama PPKP / Pegawai Diberi Kuasa</label>
              <input value={pegawaiNama} onChange={(e) => setPegawaiNama(e.target.value)} className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">Jawatan</label>
              <input value={pegawaiJawatan} onChange={(e) => setPegawaiJawatan(e.target.value)} className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
            <div>
              <label className="font-bold text-slate-700">No. K/P / Kad Kuasa Pegawai</label>
              <input value={pegawaiKp} onChange={(e) => setPegawaiKp(e.target.value)} className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs" />
            </div>
          </div>

          {docType === "flow_paper_uipd" && (
            <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-extrabold text-[#0f2744]">
                  <ClipboardCheck className="h-4 w-4" />
                  Senarai Semak Dokumen Flow Paper
                </span>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setJenisSemak("s15_kontak");
                      setCheckedItems([0, 1, 2, 3, 4]);
                    }}
                    className={`rounded-lg px-2.5 py-1 text-[11px] font-bold ${
                      jenisSemak === "s15_kontak" ? "bg-[#0f2744] text-white" : "bg-white text-slate-700 border border-slate-200"
                    }`}
                  >
                    Lampiran 17(i) — S.15
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setJenisSemak("s22_halang");
                      setCheckedItems([0, 1, 2, 3]);
                    }}
                    className={`rounded-lg px-2.5 py-1 text-[11px] font-bold ${
                      jenisSemak === "s22_halang" ? "bg-[#0f2744] text-white" : "bg-white text-slate-700 border border-slate-200"
                    }`}
                  >
                    Lampiran 17(ii) — S.22
                  </button>
                </div>
              </div>
              <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                {activeChecklist.map((item, idx) => (
                  <label key={idx} className="flex items-start gap-2 rounded-lg border border-slate-200 bg-white px-2.5 py-2">
                    <input
                      type="checkbox"
                      checked={checkedItems.includes(idx)}
                      onChange={() =>
                        setCheckedItems((prev) =>
                          prev.includes(idx) ? prev.filter((x) => x !== idx) : [...prev, idx]
                        )
                      }
                      className="mt-0.5 h-4 w-4 accent-[#0f2744]"
                    />
                    <span>{idx + 1}. {item}</span>
                  </label>
                ))}
              </div>
            </div>
          )}

          <div>
            <label className="text-xs font-bold text-slate-700">Catatan / Ringkasan Kronologi Kes</label>
            <textarea
              rows={3}
              value={catatan}
              onChange={(e) => setCatatan(e.target.value)}
              placeholder="Nyatakan tarikh TBIS 10C-1, TBIS 10D, lawatan rumah, atau alasan penolakan (pilihan)..."
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-xs"
            />
          </div>

          {docxMsg && (
            <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs font-bold text-emerald-900">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{docxMsg}</span>
            </div>
          )}
          {docxErr && (
            <div className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs font-bold text-rose-900">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{docxErr}</span>
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={docxBusy}
              onClick={() => void handleDownloadDocx()}
              className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl bg-[#0f2744] px-4 py-2 text-xs font-extrabold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {docxBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
              Muat Turun Word (.docx)
            </button>
            <button
              type="button"
              onClick={handleTransferToIp}
              className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl border border-[#0f2744]/25 bg-slate-50 px-4 py-2 text-xs font-extrabold text-[#0f2744] hover:bg-slate-100"
            >
              <ArrowRight className="h-4 w-4" />
              Hantar Terus ke Fail IP (Langkah 1)
            </button>
          </div>
        </section>
      )}

      {/* TAB 4: KUASA AKTA 342 & RUJUKAN TBIS */}
      {subTab === "reference" && (
        <div className="space-y-4">
          {refLoading ? (
            <div className="flex items-center gap-2 rounded-2xl border border-slate-200 bg-white p-6 text-xs text-slate-600">
              <Loader2 className="h-4 w-4 animate-spin text-[#0f2744]" />
              Memuatkan rujukan rasmi GP Tibi 2026...
            </div>
          ) : (
            refData && (
              <>
                <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
                  <h3 className="text-sm font-extrabold text-[#0f2744]">
                    Punca Kuasa &amp; Kesalahan Akta 342 (Termasuk Pindaan Akta A1742)
                  </h3>
                  <div className="mt-3 grid grid-cols-1 gap-2.5 md:grid-cols-2">
                    {refData.punca_kuasa_akta_342.map((p) => (
                      <div key={p.seksyen} className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs">
                        <div className="font-extrabold text-[#0f2744]">{p.seksyen}</div>
                        <div className="text-[11px] font-bold text-teal-800">{p.tajuk}</div>
                        <p className="mt-1 leading-relaxed text-slate-700">{p.ringkasan}</p>
                      </div>
                    ))}
                  </div>
                </section>

                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
                    <h3 className="text-sm font-extrabold text-[#0f2744]">Senarai Kod Borang TBIS Rasmi</h3>
                    <div className="mt-3 divide-y divide-slate-100 text-xs">
                      {refData.kod_borang_tbis.map((b) => (
                        <div key={b.kod} className="flex flex-col gap-0.5 py-2 sm:flex-row sm:items-center sm:gap-3">
                          <span className="w-32 shrink-0 rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-bold text-[#0f2744]">
                            {b.kod}
                          </span>
                          <span className="text-slate-700">{b.kegunaan}</span>
                        </div>
                      ))}
                    </div>
                  </section>

                  <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
                    <h3 className="text-sm font-extrabold text-[#0f2744]">Soalan Pantas Tanya Pakar (Unit TB)</h3>
                    <div className="mt-3 space-y-2">
                      {refData.soalan_pantas_pakar.map((q, idx) => (
                        <button
                          key={idx}
                          type="button"
                          onClick={() => onAskAdvisor(q)}
                          className="flex w-full items-start justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-left text-xs font-semibold text-slate-800 transition hover:border-[#0f2744] hover:bg-blue-50/40"
                        >
                          <span>{q}</span>
                          <ArrowRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#0f2744]" />
                        </button>
                      ))}
                    </div>
                  </section>
                </div>
              </>
            )
          )}
        </div>
      )}
    </div>
  );
}
