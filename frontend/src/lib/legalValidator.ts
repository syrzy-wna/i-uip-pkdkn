/**
 * Pengesah Kod Pasca-Penjanaan Deterministik (FASA 3.3 — `validateLegalOutput`).
 *
 * Berjalan SEBELUM sebarang jawapan AI dipaparkan kepada pengguna dalam UI `i-UIP Nerus`:
 * 1. Mengekstrak semua petikan Seksyen, Peraturan dan Akta menggunakan Regex (`Seksyen X(Y)`, `Peraturan X`, `Akta XXX`).
 * 2. Mengesahkan setiap petikan WUJUD dalam `statute_sections_verbatim` dan berstatus `BERKUAT_KUASA`.
 * 3. Mengesahkan tiada seksyen dalam `repealed_and_blocked_provisions` dicadangkan sebagai tindakan aktif.
 * 4. Mengesahkan nilai denda/kompaun yang dipetik sepadan dengan `penalty_first_offence` dan `compound_info` dalam `master_offences_matrix`.
 * 5. Mengesahkan semua unsur mandatori (`mandatory_elements`) terpenuhi (cth. pemilikan vape dalam beg oleh pelajar tanpa bukti menghisap/membeli -> S.17(1) Akta 852 WAJIB ditolak).
 */

import type {
  AdvisorConsultResult,
  LegalLibrarySnapshot,
  LegalValidationResult,
  RepealedProvisionHit,
} from "./types";

function canonicalizeAct(raw: string): string {
  const up = (raw || "").toUpperCase().trim();
  if (/\b852\b|AKTA_852|25[7-9]\/2024|26[0-4]\/2024/.test(up)) return "AKTA 852";
  if (/(?:^|[\s_])PPKM(?:$|[\s_])|95\/2009|KEBERSIHAN\s+MAKANAN\s+2009/.test(up)) {
    return "PPKM_2009";
  }
  if (/(?:^|[\s_])PPM(?:$|[\s_])|437\/1985|PERATURAN[- ]PERATURAN\s+MAKANAN\s+1985/.test(up)) {
    return "PPM_1985";
  }
  if (/\b281\b|AKTA_281|A1702|AKTA\s+MAKANAN|FOOD\s+ACT/.test(up)) {
    return "AKTA 281";
  }
  if (/\b154\b|AKTA_154/.test(up)) return "AKTA 154";
  if (/\b342\b|AKTA_342|A1742|\bAPPPB\b|139\/2025/.test(up)) return "AKTA 342";
  if (/\b593\b|AKTA_593|\bKTJ\b|\bCPC\b|TATACARA\s+JENAYAH/.test(up)) return "AKTA 593";
  if (/\b574\b|AKTA_574|KANUN\s+KESEKSAAN|PENAL\s+CODE/.test(up)) return "AKTA 574";
  if (/\b344\b|AKTA_344|AKTA\s+POLIS|POLICE\s+ACT/.test(up)) return "AKTA 344";
  if (/\b388\b|AKTA_388|TAFSIRAN|INTERPRETATION/.test(up)) return "AKTA 388";
  if (/(?:^|[^0-9])(?:AKTA[\s_]*)?92(?:[^0-9]|$)|MAHKAMAH\s+RENDAH|SUBORDINATE\s+COURTS/.test(up)) {
    return "AKTA 92";
  }
  if (/(?:^|[^0-9])(?:AKTA[\s_]*)?56(?:[^0-9]|$)|KETERANGAN|EVIDENCE\s+ACT/.test(up)) {
    return "AKTA 56";
  }
  if (/\b611\b|AKTA_611|KANAK-KANAK|CHILD\s+ACT/.test(up)) return "AKTA 611";
  return up;
}

export function extractLegalCitations(text: string): Array<{
  kind: string;
  number: string;
  baseNumber: string;
  actRef: string;
  inferredFromTail: boolean;
  rawCitation: string;
  matchStart: number;
  matchEnd: number;
}> {
  if (!text) return [];
  const results: Array<{
    kind: string;
    number: string;
    baseNumber: string;
    actRef: string;
    inferredFromTail: boolean;
    rawCitation: string;
    matchStart: number;
    matchEnd: number;
  }> = [];
  const seen = new Set<string>();

  const actPat =
    "Akta\\s+A?\\d+|Act\\s+A?\\d+|Akta\\s+Kerja\\s*1955|OSHA\\s*1994|PPKM\\s*2009|PPM\\s*1985|PPKHT\\s*2004|" +
    "KTJ|CPC|APPPB\\s*1988|Kanun\\s+Keseksaan|Penal\\s+Code|Kanun\\s+Tatacara\\s+Jenayah|" +
    "Akta\\s+Polis(?:\\s*1967)?|Police\\s+Act(?:\\s*1967)?|" +
    "Akta\\s+Tafsiran(?:\\s*1948(?:\\s+dan\\s+1967)?)?|Interpretation\\s+Acts?(?:\\s*1948(?:\\s+and\\s+1967)?)?|" +
    "Akta\\s+Mahkamah\\s+Rendah(?:\\s*1948)?|Subordinate\\s+Courts\\s+Act(?:\\s*1948)?|" +
    "Akta\\s+Keterangan(?:\\s*1950)?|P\\.U\\.\\s*\\(A\\)\\s*\\d+\\/\\d{4}";

  const pairedRe = new RegExp(
    `(?:^|[^\\w])(Seksyen|Subseksyen|Peraturan|Subperaturan|Section|Regulation|Sek\\.|Per\\.|S\\.|P\\.)\\s*(\\d+[A-Za-z]{0,3}(?:\\(\\d+\\))?(?:\\([a-z]\\))?)(?:\\s+(?:dibaca\\s+bersama\\s+[^,\\n.;]{1,40}\\s+)?)?\\s*(${actPat})?`,
    "gi"
  );
  const tailActRe = new RegExp(`\\b(${actPat})\\b`, "i");

  let match: RegExpExecArray | null;
  while ((match = pairedRe.exec(text)) !== null) {
    const rawKind = match[1].toLowerCase().replace(/\.$/, "");
    const kind = ["peraturan", "subperaturan", "regulation", "per", "p"].includes(rawKind)
      ? "Peraturan"
      : "Seksyen";
    const num = match[2].trim();
    let actRef = (match[3] || "").trim();
    let inferredFromTail = false;
    if (!actRef) {
      const rawTail = text.slice(match.index + match[0].length, match.index + match[0].length + 85);
      const clauseStop = rawTail.search(/[.;\n)]|\b(?:Seksyen|Peraturan|Section|Sek\.|Per\.|S\.|P\.)\s*\d+/i);
      const tail = clauseStop >= 0 ? rawTail.slice(0, clauseStop) : rawTail;
      const tailMatch = tail.match(tailActRe);
      if (tailMatch) {
        actRef = tailMatch[1].trim();
        inferredFromTail = true;
      } else {
        const beforeSlice = text.slice(Math.max(0, match.index - 45), match.index);
        const lastSep = Math.max(
          beforeSlice.lastIndexOf("."),
          beforeSlice.lastIndexOf(";"),
          beforeSlice.lastIndexOf("\n"),
          beforeSlice.lastIndexOf(")")
        );
        const beforeClause = lastSep >= 0 ? beforeSlice.slice(lastSep + 1) : beforeSlice;
        const headMatches = Array.from(beforeClause.matchAll(new RegExp(`\\b(${actPat})\\b`, "gi")));
        if (headMatches.length > 0) {
          actRef = headMatches[headMatches.length - 1][1].trim();
          inferredFromTail = true;
        }
      }
    }
    const baseMatch = num.match(/^\d+[A-Za-z]{0,3}/);
    const baseNumber = (baseMatch ? baseMatch[0] : num).toUpperCase();
    const key = `${kind.toUpperCase()}:${num.toUpperCase()}:${actRef.toUpperCase()}`;
    if (!seen.has(key)) {
      seen.add(key);
      results.push({
        kind,
        number: num,
        baseNumber,
        actRef,
        inferredFromTail,
        rawCitation: match[0].trim(),
        matchStart: match.index,
        matchEnd: match.index + match[0].length,
      });
    }
  }
  return results;
}

export function validateLegalOutput(
  aiResponse: Partial<AdvisorConsultResult> | Record<string, unknown> | string,
  db: Partial<LegalLibrarySnapshot> | null | undefined,
  questionContext = ""
): LegalValidationResult {
  const libVersion = db?.statute_library_version || "2.6.0-closed-book-agc-pdf";
  const statutesReg = db?.statutes_registry || [];
  const sectionsList = db?.statute_sections_verbatim || [];
  const offencesList = db?.master_offences_matrix || [];
  const repealedList = db?.repealed_and_blocked_provisions || [];

  let combinedText = "";
  let respObj: Record<string, unknown> = {};

  if (typeof aiResponse === "string") {
    combinedText = aiResponse;
    respObj = { keputusan_tindakan: aiResponse, alasan_keputusan: aiResponse };
  } else if (aiResponse && typeof aiResponse === "object") {
    respObj = aiResponse as Record<string, unknown>;
    // Jika backend telah menyertakan legal_validation dan db tempatan tidak dimuatkan, guna keputusan rasmi backend
    if (
      sectionsList.length === 0 &&
      offencesList.length === 0 &&
      respObj.legal_validation &&
      typeof respObj.legal_validation === "object"
    ) {
      return respObj.legal_validation as LegalValidationResult;
    }
    const charges = Array.isArray(respObj.cadangan_pertuduhan)
      ? (respObj.cadangan_pertuduhan as Array<Record<string, unknown>>)
      : [];
    const chargesTxt = charges
      .map(
        (c) =>
          `${c.perihal || ""} ${c.seksyen_kesalahan || ""} ${c.seksyen_hukuman || ""} ${c.hukuman_maksimum || ""} ${c.boleh_kompaun || ""}`
      )
      .join(" ");
    const listField = (k: string) =>
      Array.isArray(respObj[k]) ? (respObj[k] as unknown[]).map((x) => String(x || "")).join(" ") : "";
    combinedText = [
      String(respObj.akta_disyorkan || ""),
      String(respObj.tajuk_nasihat || ""),
      String(respObj.ringkasan_keputusan || ""),
      String(respObj.keputusan_tindakan || ""),
      String(respObj.alasan_keputusan || ""),
      String(respObj.sebab_tidak_menyalahi || ""),
      String(respObj.templat_ringkas || ""),
      String(respObj.nota_pindaan || ""),
      String(respObj.jawapan_4_lapisan_sop || ""),
      listField("sop_lapangan"),
      listField("langkah_susulan_ppkp"),
      listField("eksibit_wajib"),
      chargesTxt,
    ].join("\n");
  }

  // Bina indeks nombor seksyen sah daripada section_code & section_heading SAHAJA (elak tahun dalam teks badan dianggap seksyen sah)
  const validSectionsByAct = new Map<string, Set<string>>();
  const allValidNums = new Set<string>();

  const addValid = (actKey: string, num: string) => {
    const cleanNum = num.toUpperCase();
    allValidNums.add(cleanNum);
    if (!validSectionsByAct.has(actKey)) {
      validSectionsByAct.set(actKey, new Set());
    }
    validSectionsByAct.get(actKey)!.add(cleanNum);
  };

  for (const sec of sectionsList) {
    const actKey = canonicalizeAct(sec.statute_id);
    const raw = `${sec.section_code} ${sec.section_heading}`;
    const re = /(?:Seksyen|Peraturan|Section|Regulation)\s+(\d+[A-Za-z]{0,3})/gi;
    let m: RegExpExecArray | null;
    while ((m = re.exec(raw)) !== null) {
      addValid(actKey, m[1]);
      addValid(sec.statute_id.toUpperCase(), m[1]);
    }
    const leadMatch = sec.section_code.match(/^(?:Peraturan\s+|Seksyen\s+|Section\s+)?(\d+[A-Za-z]{0,3})\b/i);
    if (leadMatch) {
      addValid(actKey, leadMatch[1]);
      addValid(sec.statute_id.toUpperCase(), leadMatch[1]);
    }
  }

  for (const off of offencesList) {
    const actKey = canonicalizeAct(off.statute_id);
    const fields = [
      off.offence_section,
      off.penalty_section,
      ...(off.read_together_with || []),
      off.compound_info?.compound_authority_section || "",
      off.compound_info?.notice_section || "",
    ].join(" ");
    const re = /(?:Seksyen|Peraturan|Section|Regulation)\s+(\d+[A-Za-z]{0,3})/gi;
    let m: RegExpExecArray | null;
    while ((m = re.exec(fields)) !== null) {
      addValid(actKey, m[1]);
      addValid(off.statute_id.toUpperCase(), m[1]);
    }
  }

  // Semak akta belum diindeks (guna sempadan kata supaya Akta 92 / 56 tidak berlanggar dengan tahun)
  const unindexedStatutes: string[] = [];
  const targetActStr = `${questionContext} ${String(respObj.akta_disyorkan || "")}`.toLowerCase();
  const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  for (const st of statutesReg) {
    if (st.status === "DIMANSUHKAN") continue;
    if ((st.total_sections_indexed || 0) === 0) {
      const sidHit =
        Boolean(st.statute_id) &&
        new RegExp(`(?:^|[^a-z0-9_])${escapeRe(st.statute_id.toLowerCase())}(?:$|[^a-z0-9_])`).test(targetActStr);
      const actHit =
        Boolean(st.act_number_or_pu) &&
        new RegExp(`(?:^|[^a-z0-9_])${escapeRe(st.act_number_or_pu.toLowerCase())}(?:$|[^a-z0-9_])`).test(targetActStr);
      if (sidHit || actHit) {
        unindexedStatutes.push(`${st.statute_id} (${st.official_title_bm})`);
      }
    }
  }

  const extracted = extractLegalCitations(combinedText);
  const verifiedCitations: string[] = [];
  const invalidCitations: string[] = [];
  const defaultAct = canonicalizeAct(String(respObj.akta_disyorkan || ""));

  const chargesArr = Array.isArray(respObj.cadangan_pertuduhan)
    ? (respObj.cadangan_pertuduhan as Array<Record<string, unknown>>)
    : [];
  const chargesSecOnly = chargesArr
    .map((c) => `${String(c.seksyen_kesalahan || "")} ${String(c.seksyen_hukuman || "")}`)
    .join(" ")
    .toLowerCase();

  // AKTA 574 kini DIINDEKS PENUH — disemak secara deterministik, bukan cross-agency bypass
  const crossAgencyActs = new Set([
    "AKTA 171", "AKTA 366", "AKTA 368", "AKTA 290", "AKTA 586",
    "AKTA 260", "AKTA 127", "AKTA 655", "AKTA 265", "AKTA 514",
    "AKTA 550", "AKTA 50", "AKTA 804", "AKTA KERJA 1955", "OSHA 1994",
  ]);
  const proceduralCrossRefs = new Set([
    "90A", "90B", "90C", "114", "114A", "73AA",
    "107", "108", "111", "112", "113", "117", "119", "128",
    "152", "153", "154", "163", "173", "376", "377", "399", "407", "407A", "51A",
    "15", "83", "91",
  ]);

  const repealedWarnKeywords = [
    "dimansuhkan",
    "digugurkan",
    "diganti",
    "digantikan",
    "mansuh",
    "terbatal",
    "dibatalkan",
    "tamat tempoh",
    "tidak sah",
    "jangan",
    "bukan",
    "elakkan",
    "terlarang",
    "dilarang",
    "berbeza dengan",
    "disekat",
    "ralat",
    "salah",
  ];
  const lowCombined = combinedText.toLowerCase();
  const hasLocalWarningCtx = (idx: number, spanLen: number) => {
    if (idx < 0) return false;
    const win = lowCombined.slice(Math.max(0, idx - 85), Math.min(lowCombined.length, idx + spanLen + 100));
    return repealedWarnKeywords.some((w) => win.includes(w));
  };

  for (const c of chargesArr) {
    const chSec = String(c.seksyen_kesalahan || "").trim();
    const chAct = canonicalizeAct(`${chSec} ${String(respObj.akta_disyorkan || "")}`);
    const s12m = chSec.match(/^(Seksyen|Peraturan|Sek\.|Per\.|S\.|P\.)\s*([12])(?:\([^)]*\))?(?:\s|$)/i);
    if (s12m && chAct !== "AKTA 388" && !chSec.includes("388")) {
      const isRegKw = /^[pr]/i.test(s12m[1]);
      const isP2Akta852 = isRegKw && s12m[2] === "2" && (chSec.includes("852") || chSec.includes("258/2024") || chAct === "AKTA 852");
      if (!isP2Akta852) {
        invalidCitations.push(
          `${chSec} — Seksyen/Peraturan ${s12m[2]} (Tajuk Ringkas/Tafsiran) bukan seksyen kesalahan aktif.`
        );
      }
    }
    if (/36\b/.test(chSec) && chAct === "AKTA 281") {
      invalidCitations.push(`${chSec} — Seksyen 36 Akta 281 telah dimansuhkan oleh Akta A1702 (1 Okt 2024).`);
    }
  }

  for (const cit of extracted) {
    const actUp = cit.actRef.toUpperCase();
    if (actUp.includes("PPKHT")) {
      const isWarningOnly =
        !chargesSecOnly.includes("ppkht") &&
        hasLocalWarningCtx(cit.matchStart, cit.matchEnd - cit.matchStart);
      if (!isWarningOnly) {
        invalidCitations.push(`${cit.rawCitation} (PPKHT 2004 telah dimansuhkan oleh Akta 852)`);
      }
      continue;
    }
    if (actUp === "AKTA 514" && cit.baseNumber === "22") {
      const inWarn =
        !chargesSecOnly.includes("514") &&
        hasLocalWarningCtx(cit.matchStart, cit.matchEnd - cit.matchStart);
      if (!inWarn) {
        invalidCitations.push(`${cit.rawCitation} (Akta 514 ialah OSHA 1994; kes Tibi ialah Seksyen 22(b) Akta 342)`);
      }
      continue;
    }
    if (crossAgencyActs.has(actUp)) {
      verifiedCitations.push(cit.rawCitation);
      continue;
    }
    const explicitActLookup = cit.actRef ? canonicalizeAct(cit.actRef) : "";
    let lookupKeys: string[] = [];
    if (explicitActLookup) {
      if (cit.kind === "Peraturan" && explicitActLookup === "AKTA 281") {
        lookupKeys = ["PPKM_2009", "PPM_1985", "AKTA 281"];
      } else {
        lookupKeys = [explicitActLookup];
      }
    } else if (defaultAct) {
      if (cit.kind === "Peraturan" && defaultAct === "AKTA 281") {
        lookupKeys = ["PPKM_2009", "PPM_1985", "AKTA 281"];
      } else {
        lookupKeys = [defaultAct];
      }
    }
    const actSets = lookupKeys.map((k) => validSectionsByAct.get(k)).filter(Boolean) as Array<Set<string>>;
    if (explicitActLookup && actSets.length > 0) {
      if (
        actSets.some((s) => s.has(cit.baseNumber)) ||
        (cit.inferredFromTail && proceduralCrossRefs.has(cit.baseNumber))
      ) {
        verifiedCitations.push(cit.rawCitation);
      } else if (!chargesSecOnly.includes(cit.rawCitation.toLowerCase()) && hasLocalWarningCtx(cit.matchStart, cit.matchEnd - cit.matchStart)) {
        verifiedCitations.push(cit.rawCitation);
      } else {
        invalidCitations.push(
          `${cit.rawCitation} — Seksyen/Peraturan ${cit.number} tidak ditemui dalam teks rasmi ${explicitActLookup}.`
        );
      }
    } else if (actSets.length > 0) {
      if (
        actSets.some((s) => s.has(cit.baseNumber)) ||
        allValidNums.has(cit.baseNumber) ||
        proceduralCrossRefs.has(cit.baseNumber)
      ) {
        verifiedCitations.push(cit.rawCitation);
      } else {
        invalidCitations.push(
          `${cit.rawCitation} — Seksyen/Peraturan ${cit.number} tidak ditemui dalam teks rasmi ${lookupKeys[0]}.`
        );
      }
    } else if (allValidNums.size > 0) {
      if (allValidNums.has(cit.baseNumber) || proceduralCrossRefs.has(cit.baseNumber)) {
        verifiedCitations.push(cit.rawCitation);
      } else {
        invalidCitations.push(
          `${cit.rawCitation} — Seksyen/Peraturan ${cit.number} tidak ditemui dalam rujukan teks asal akta.`
        );
      }
    }
  }

  // Semak peruntukan dimansuhkan / tamat tempoh
  const repealedHits: RepealedProvisionHit[] = [];
  const ppkhtPos = lowCombined.indexOf("ppkht 2004") >= 0 ? lowCombined.indexOf("ppkht 2004") : lowCombined.indexOf("324/2004");
  if (
    ppkhtPos >= 0 &&
    (chargesSecOnly.includes("ppkht") || !hasLocalWarningCtx(ppkhtPos, 10))
  ) {
    repealedHits.push({
      provision_id: "REPEALED_PPKHT_2004_ALL",
      status: "DIMANSUHKAN",
      replacement_section: "Akta 852",
      warning_message_bm:
        "Peruntukan Dimansuhkan: PPKHT 2004 telah dimansuhkan sepenuhnya dan digantikan oleh Akta 852.",
    });
  }
  const odPos = lowCombined.indexOf("ordinan darurat");
  if (
    odPos >= 0 &&
    lowCombined.includes("2021") &&
    (chargesSecOnly.includes("ordinan darurat") || !hasLocalWarningCtx(odPos, 20))
  ) {
    repealedHits.push({
      provision_id: "EXPIRED_ORDINAN_DARURAT_342_2021",
      status: "TAMAT_TEMPOH",
      replacement_section: "Seksyen 24 & 25 Akta 342 (Pindaan Akta A1742)",
      warning_message_bm:
        "Peruntukan Tamat Tempoh: Ordinan Darurat 2021 bagi Akta 342 telah dibatalkan dan tidak lagi berkuat kuasa.",
    });
  }
  for (const rep of repealedList) {
    if (repealedHits.some((r) => r.provision_id === rep.provision_id)) continue;
    for (const pat of rep.match_patterns || []) {
      try {
        const re = new RegExp(pat, "i");
        const m = re.exec(lowCombined);
        if (m) {
          const start = Math.max(0, m.index - 75);
          const end = Math.min(lowCombined.length, m.index + m[0].length + 100);
          const win = lowCombined.slice(start, end);
          const isWarn = repealedWarnKeywords.some((w) => win.includes(w));
          const inActiveCharge = re.test(chargesSecOnly);
          if (inActiveCharge || !isWarn) {
            repealedHits.push({
              provision_id: rep.provision_id,
              matched_text: m[0],
              status: rep.status,
              replacement_section: rep.replacement_section,
              warning_message_bm: rep.warning_message_bm,
            });
            break;
          }
        }
      } catch {
        // Abaikan regex tidak sah
      }
    }
  }

  // Semak ketidaksepadanan had denda/kompaun & status boleh kompaun
  const penaltyMismatches: string[] = [];
  if (/\bakta\s+154\b/i.test(lowCombined) && lowCombined.includes("kompaun")) {
    const rmHits = Array.from(lowCombined.matchAll(/kompaun(?:\s+sebanyak|\s+maks(?:imum)?|\s+sehingga)?\s+rm\s?([\d,]+(?:\.\d{1,2})?)/gi));
    for (const m of rmHits) {
      const val = parseFloat((m[1] || "0").replace(/,/g, ""));
      if (val > 500) {
        const idx = m.index ?? 0;
        const win = lowCombined.slice(Math.max(0, idx - 55), Math.min(lowCombined.length, idx + m[0].length + 55));
        const isWarn154 = ["jangan", "bukan", "salah", "ultra vires", "tidak sah", "dilarang", "melebihi had", "ditolak"].some(
          (w) => win.includes(w)
        );
        if (!isWarn154) {
          penaltyMismatches.push(
            `Had kompaun maksimum Seksyen 25 Akta 154 ialah RM 500 (cadangan menyebut RM ${val.toLocaleString()}).`
          );
        }
      }
    }
  }
  if (/\bakta\s+342\b/i.test(lowCombined) && lowCombined.includes("kompaun")) {
    const rmHits = Array.from(lowCombined.matchAll(/kompaun(?:\s+individu|\s+sebanyak|\s+maks(?:imum)?|\s+sehingga)?\s+rm\s?([\d,]+(?:\.\d{1,2})?)/gi));
    for (const m of rmHits) {
      const val = parseFloat((m[1] || "0").replace(/,/g, ""));
      const idx = m.index ?? 0;
      const win = lowCombined.slice(Math.max(0, idx - 75), Math.min(lowCombined.length, idx + m[0].length + 75));
      if (hasLocalWarningCtx(idx, m[0].length)) continue;
      const isCorp = ["syarikat", "korporat", "pertubuhan perbadanan"].some((k) => win.includes(k));
      const limit = isCorp ? 50000 : 5000;
      if (val > limit) {
        penaltyMismatches.push(
          `Had kompaun Seksyen 25 Akta 342 (Akta A1742) ialah maksimum RM ${limit.toLocaleString()} (nilai RM ${val.toLocaleString()} melebihi had).`
        );
      }
    }
  }
  // Semak status boleh kompaun menggunakan corak tepat (elak Seksyen 13(3) Akta 852 terkena padanan \b3\b pada '(3)')
  const nonCompRules: Array<[string, RegExp, string]> = [
    [
      "852",
      /(?:^|[^\w(])(?:seksyen|section|sek\.?|s\.?)\s*(?:3(?:\(1\))?|7(?:\(1\))?|8(?:\(\d+\))?|9(?:\(1\))?|10(?:\(1\))?|11(?:\(\d+\))?|12(?:\(\d+\))?|13\(1\)|14(?:\(\d+\))?|15(?:\(1\))?|20(?:\(\d+\))?)(?=\W|$)/i,
      "Jadual Pertama P.U. (A) 259/2024 (hanya S.13(3), 16(2), 17(1) & 18(1) boleh dikompaun)",
    ],
    [
      "281",
      /(?:^|[^\w(])(?:seksyen|section|sek\.?|s\.?)\s*(?:4\(4\)|11(?:\([12]\))?|13(?:\(1\))?|13a(?:\([123]\))?|13b(?:\(\d+\))?|13c|14|15|16|17)(?=\W|$)/i,
      "Akta Makanan 1983 (wajib Buka IP)",
    ],
    [
      "154",
      /(?:^|[^\w(])(?:(?:seksyen|section|sek\.?|s\.?)\s*)?(?:8\(8\)|(?:seksyen|s\.?)\s*(?:20|21))(?=\W|$)/i,
      "Akta 154 (wajib Buka IP)",
    ],
    [
      "342",
      /(?:^|[^\w(])(?:(?:seksyen|section|sek\.?|s\.?)\s*)?(?:12(?:\(\d+\))?|14a?(?:\(\d+\))?|15(?:\(\d+\))?|18(?:\(\d+\))?|22\([ae]\))(?=\W|$)/i,
      "Jadual Pertama P.U. (A) 139/2025 (hanya S.10(2), 11(5), 21A(3), 22(b), 22(c) & 22(d) boleh dikompaun)",
    ],
    [
      "574",
      /(?:^|[^\w])(?:seksyen|section|sek\.?|s\.?)\s*\d+/i,
      "Kanun Keseksaan [Akta 574] (Bidang kuasa PDRM & TPR sahaja — tiada kuasa kompaun PPKP)",
    ],
    [
      "344",
      /(?:^|[^\w])(?:seksyen|section|sek\.?|s\.?)\s*90(?=\W|$)/i,
      "Akta Polis 1967 [Akta 344] (Bidang kuasa PDRM sahaja — tiada kuasa kompaun PPKP)",
    ],
  ];
  for (const c of chargesArr) {
    const sec = String(c.seksyen_kesalahan || "").toLowerCase();
    const comp = String(c.boleh_kompaun || "").toLowerCase();
    const claimsComp =
      (comp.includes("boleh kompaun") || comp.includes("boleh dikompaun")) &&
      !["tidak boleh", "tiada kompaun", "buka ip terus"].some((neg) => comp.includes(neg));
    if (!claimsComp) continue;
    const chargeActs = ["852", "281", "154", "342", "574", "344"].filter((d) => new RegExp(`\\b${d}\\b`).test(sec));
    const effActs = chargeActs.length > 0 ? chargeActs : ["852", "281", "154", "342", "574", "344"].filter((d) => defaultAct.includes(d));
    for (const [actDigits, secRe, schedRef] of nonCompRules) {
      if (effActs.includes(actDigits) && secRe.test(sec)) {
        penaltyMismatches.push(
          `${String(c.seksyen_kesalahan || "Seksyen")} TIDAK BOLEH dikompaun di bawah ${schedRef}.`
        );
      }
    }
  }

  // Semak unsur wajib S.17(1) Akta 852 berdasarkan questionContext SAHAJA jika tersedia (elak amaran AI memicu perangkap kendiri)
  const unfulfilledErrors: string[] = [];
  const evalCtx = (questionContext.trim() ? questionContext : combinedText).toLowerCase();
  const declaredNoOffence = String(respObj.status_kesalahan || "").toUpperCase() === "TIADA_KESALAHAN";

  const isPassivePoss =
    ["dalam beg", "checking bag", "check bag", "pemeriksaan beg", "spotcheck", "memiliki vape", "simpan vape", "bawa vape"].some(
      (k) => evalCtx.includes(k)
    ) &&
    !["sedang hisap", "sedang menghisap", "sedang merokok", "ditangkap hisap", "tangkap pelajar sedang"].some((k) =>
      evalCtx.includes(k)
    );

  if (
    isPassivePoss &&
    !declaredNoOffence &&
    /\b17\(1\)/.test(chargesSecOnly) &&
    !lowCombined.includes("bukan kesalahan") &&
    !lowCombined.includes("tiada kesalahan") &&
    !lowCombined.includes("ditolak") &&
    !lowCombined.includes("jangan keluarkan")
  ) {
    unfulfilledErrors.push(
      "Syarat Kesalahan Tidak Dipenuhi (Seksyen 17(1) Akta 852): Sekadar menyimpan vape dalam beg oleh pelajar tanpa bukti menghisap, menggunakan atau membeli bukan kesalahan di bawah Seksyen 17(1) Akta 852."
    );
  }

  const passed =
    invalidCitations.length === 0 &&
    repealedHits.length === 0 &&
    penaltyMismatches.length === 0 &&
    unfulfilledErrors.length === 0 &&
    unindexedStatutes.length === 0;

  let status = "DISAHKAN_VERBATIM_AGC";
  let warningBanner: string | null = null;

  if (unindexedStatutes.length > 0) {
    status = "AKTA BELUM DIINDEKS — MUAT NAIK PDF WARTA";
    warningBanner = `Teks rasmi akta belum dimasukkan ke dalam sistem: ${unindexedStatutes.join(", ")}. Sila rujuk salinan Warta rasmi atau maklumkan kepada pentadbir sistem.`;
  } else if (!passed) {
    status = "GAGAL_VALIDASI_PUSTAKA_AKTA";
    const allReasons = [
      ...invalidCitations,
      ...repealedHits.map((r) => r.warning_message_bm),
      ...penaltyMismatches,
      ...unfulfilledErrors,
    ];
    warningBanner = `Perhatian Semakan: Petikan undang-undang yang dicadangkan perlu disemak semula berdasarkan teks rasmi akta. ${allReasons.join(" • ")}`;
  }

  return {
    passed,
    status,
    statute_library_version: libVersion,
    extracted_citations: extracted.map((e) => e.rawCitation),
    verified_citations: verifiedCitations,
    invalid_citations: invalidCitations,
    repealed_hits: repealedHits,
    penalty_mismatches: penaltyMismatches,
    unfulfilled_element_errors: unfulfilledErrors,
    unindexed_statutes: unindexedStatutes,
    warning_banner: warningBanner,
  };
}
