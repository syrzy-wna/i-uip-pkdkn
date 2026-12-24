"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Cpu,
  FileCheck2,
  FolderOpen,
  HelpCircle,
  Home,
  MessageSquareQuote,
  MoreVertical,
  Scale,
  Settings,
  Sparkles,
  Stethoscope,
  UserCheck,
} from "lucide-react";
import type { OfficerProfile, SystemStatus } from "@/lib/types";

export type ActiveAppMode =
  | "home"
  | "advisor"
  | "directory"
  | "tb_unit"
  | "compound"
  | "audit"
  | "draft"
  | "redaction"
  | "guide";

interface TopNavbarProps {
  status: SystemStatus | null;
  activeMode: ActiveAppMode;
  onSelectMode: (mode: ActiveAppMode) => void;
  useOllama?: boolean;
  onToggleOllama?: (val: boolean) => void;
  caseCount: number;
  onOpenCases: () => void;
  onOpenSettings: () => void;
  officer: OfficerProfile | null;
  isDevAdmin: boolean;
  onOpenAccount: () => void;
  onOpenSplash: () => void;
  onOpenOnboarding?: () => void;
  onOpenWhatsNew?: () => void;
  onOpenDevConsole: () => void;
}

const PRIMARY_MODES: Array<{
  id: ActiveAppMode;
  matches: ActiveAppMode[];
  label: string;
  icon: React.ReactNode;
}> = [
  {
    id: "home",
    matches: ["home"],
    label: "Utama",
    icon: <Home className="h-4 w-4" />,
  },
  {
    id: "advisor",
    matches: ["advisor", "directory"],
    label: "Pakar & Akta",
    icon: <MessageSquareQuote className="h-4 w-4" />,
  },
  {
    id: "tb_unit",
    matches: ["tb_unit"],
    label: "Unit TB",
    icon: <Stethoscope className="h-4 w-4" />,
  },
  {
    id: "compound",
    matches: ["compound"],
    label: "Kompaun",
    icon: <FileCheck2 className="h-4 w-4" />,
  },
  {
    id: "audit",
    matches: ["audit", "draft", "redaction"],
    label: "Fail IP",
    icon: <Scale className="h-4 w-4" />,
  },
];

export default function TopNavbar({
  activeMode,
  onSelectMode,
  caseCount,
  onOpenCases,
  onOpenSettings,
  officer,
  isDevAdmin,
  onOpenAccount,
  onOpenSplash,
  onOpenWhatsNew,
  onOpenDevConsole,
}: TopNavbarProps) {
  const [showMobileMenu, setShowMobileMenu] = useState(false);
  const mobileMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!showMobileMenu) return;
    const onMouseDown = (e: MouseEvent) => {
      if (mobileMenuRef.current && !mobileMenuRef.current.contains(e.target as Node)) {
        setShowMobileMenu(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setShowMobileMenu(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [showMobileMenu]);

  const firstName = officer?.full_name
    ? officer.full_name.replace(/^(PPKP|PKP|DR\.?|EN\.?|PN\.?|CIK)\s+/i, "").split(" ")[0]
    : "";

  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/40 bg-[#0f2744] text-white shadow-sm">
      <div className="mx-auto flex h-14 max-w-[1440px] flex-nowrap items-center justify-between gap-2 px-3 sm:px-5">
        {/* Kiri: Identiti Rasmi */}
        <button
          type="button"
          onClick={onOpenSplash}
          title="Kembali ke Halaman Utama"
          className="flex min-h-[44px] min-w-0 items-center gap-2.5 text-left transition hover:opacity-90"
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/images/logo-iuip-nerus.png"
            alt="Logo i-UIP Nerus"
            className="h-9 w-9 shrink-0 rounded-full bg-white p-0.5 object-contain shadow-sm ring-1 ring-white/40"
          />
          <div className="min-w-0">
            <h1 className="truncate text-sm font-extrabold tracking-tight text-white sm:text-base">
              i-UIP Nerus
            </h1>
            <p className="truncate text-xs font-medium text-slate-300">
              {officer?.district_pkd || "Unit Inspektorat & Perundangan KKM"}
            </p>
          </div>
        </button>

        {/* Tengah: 4 Ruang Kerja Utama Desktop (Seragam Dengan Bar Bawah Telefon) */}
        <nav
          aria-label="Navigasi Utama"
          className="hidden items-center gap-1 rounded-xl bg-white/10 p-1 lg:flex"
        >
          {PRIMARY_MODES.map((m) => {
            const active = m.matches.includes(activeMode);
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => onSelectMode(m.id)}
                aria-current={active ? "page" : undefined}
                className={`inline-flex h-9 items-center gap-1.5 whitespace-nowrap rounded-lg px-3.5 text-xs font-bold transition ${
                  active
                    ? "bg-white text-[#0f2744] shadow-sm"
                    : "text-slate-200 hover:bg-white/10 hover:text-white"
                }`}
              >
                {m.icon}
                <span>{m.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Kanan: Kawalan Tenang & Jelas */}
        <div className="flex shrink-0 items-center gap-1.5 text-xs">
          <button
            type="button"
            onClick={onOpenCases}
            title="Buka Fail Kes Tersimpan"
            className="hidden min-h-[44px] items-center gap-1.5 rounded-lg bg-white/10 px-3 py-1.5 text-xs font-bold text-white ring-1 ring-white/15 transition hover:bg-white/20 lg:inline-flex"
          >
            <FolderOpen className="h-4 w-4 shrink-0 text-slate-200" />
            <span>Fail Saya</span>
            <span className="rounded-full bg-white/20 px-1.5 py-0.5 text-xs font-extrabold text-white">
              {caseCount}
            </span>
          </button>

          {onOpenWhatsNew && (
            <button
              type="button"
              onClick={onOpenWhatsNew}
              title="Info Kemas Kini Sistem"
              aria-label="Info Kemas Kini"
              className="hidden min-h-[44px] min-w-[44px] items-center justify-center gap-1.5 rounded-lg bg-white/10 px-2.5 py-1.5 text-xs font-bold text-slate-100 ring-1 ring-white/15 transition hover:bg-white/20 sm:inline-flex"
            >
              <Sparkles className="h-4 w-4 shrink-0 text-amber-300" />
              <span className="hidden xl:inline">Info Kemas Kini</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => onSelectMode("guide")}
            title="SOP Lapangan & Panduan Ringkas"
            aria-label="SOP Lapangan dan Panduan Ringkas"
            className={`hidden min-h-[44px] min-w-[44px] items-center justify-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-bold transition sm:inline-flex ${
              activeMode === "guide"
                ? "bg-white text-[#0f2744] shadow-sm"
                : "bg-white/10 text-slate-100 ring-1 ring-white/15 hover:bg-white/20"
            }`}
          >
            <HelpCircle className="h-4 w-4 shrink-0" />
            <span className="hidden xl:inline">Panduan</span>
          </button>

          <button
            type="button"
            onClick={onOpenAccount}
            title={officer ? `Profil: ${officer.full_name}` : "Log Masuk Akaun Pegawai"}
            aria-label={officer ? `Profil ${officer.full_name}` : "Log Masuk Akaun Pegawai"}
            className={`inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-bold transition sm:px-3 ${
              officer
                ? "bg-white/15 text-white ring-1 ring-white/25 hover:bg-white/25"
                : "bg-white text-[#0f2744] hover:bg-slate-100"
            }`}
          >
            <UserCheck className="h-4 w-4 shrink-0" />
            <span className="hidden max-w-[115px] truncate sm:inline">
              {officer ? firstName || officer.full_name : "Log Masuk"}
            </span>
          </button>

          {isDevAdmin && (
            <>
              <button
                type="button"
                onClick={onOpenDevConsole}
                title="Konsol Pembangun"
                aria-label="Konsol Pembangun"
                className="hidden min-h-[44px] min-w-[44px] items-center justify-center gap-1 rounded-lg bg-white/10 px-2.5 py-1.5 text-xs font-bold text-amber-200 ring-1 ring-white/20 hover:bg-white/20 sm:inline-flex"
              >
                <Cpu className="h-4 w-4" />
                <span className="hidden xl:inline">Pembangun</span>
              </button>

              <button
                type="button"
                onClick={onOpenSettings}
                title="Tetapan Sistem AI"
                aria-label="Tetapan Sistem AI"
                className="hidden min-h-[44px] min-w-[44px] items-center justify-center rounded-lg bg-white/10 text-white ring-1 ring-white/20 hover:bg-white/20 sm:inline-flex"
              >
                <Settings className="h-4 w-4" />
              </button>
            </>
          )}

          {/* Menu Tambahan Telefon (< sm) supaya tajuk & logo tidak terpotong pada skrin 360px */}
          <div ref={mobileMenuRef} className="relative sm:hidden">
            <button
              type="button"
              onClick={() => setShowMobileMenu((v) => !v)}
              aria-expanded={showMobileMenu}
              aria-label="Menu Tambahan"
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg bg-white/10 text-white ring-1 ring-white/20 hover:bg-white/20"
            >
              <MoreVertical className="h-4 w-4" />
            </button>

            {showMobileMenu && (
              <div className="absolute right-0 z-40 mt-2 w-56 rounded-xl border border-slate-200 bg-white p-1.5 text-slate-800 shadow-xl">
                <button
                  type="button"
                  onClick={() => {
                    setShowMobileMenu(false);
                    onSelectMode("tb_unit");
                  }}
                  className="flex min-h-[44px] w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-bold text-slate-800 hover:bg-slate-100"
                >
                  <Stethoscope className="h-4 w-4 text-teal-700" />
                  Modul Khas Unit TB
                </button>
                {onOpenWhatsNew && (
                  <button
                    type="button"
                    onClick={() => {
                      setShowMobileMenu(false);
                      onOpenWhatsNew();
                    }}
                    className="flex min-h-[44px] w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-bold text-slate-800 hover:bg-slate-100"
                  >
                    <Sparkles className="h-4 w-4 text-amber-600" />
                    Info Kemas Kini
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setShowMobileMenu(false);
                    onSelectMode("guide");
                  }}
                  className="flex min-h-[44px] w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-bold text-slate-800 hover:bg-slate-100"
                >
                  <HelpCircle className="h-4 w-4 text-[#0f2744]" />
                  Panduan &amp; SOP
                </button>
                {isDevAdmin && (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setShowMobileMenu(false);
                        onOpenDevConsole();
                      }}
                      className="flex min-h-[44px] w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-bold text-slate-800 hover:bg-slate-100"
                    >
                      <Cpu className="h-4 w-4 text-indigo-700" />
                      Konsol Pembangun
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setShowMobileMenu(false);
                        onOpenSettings();
                      }}
                      className="flex min-h-[44px] w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-bold text-slate-800 hover:bg-slate-100"
                    >
                      <Settings className="h-4 w-4 text-slate-700" />
                      Tetapan Sistem AI
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
}
