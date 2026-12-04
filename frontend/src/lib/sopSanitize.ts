/**
 * Pembantu sanitasi kalis-crash untuk paparan data SOP KKM berstruktur (JSON & Markdown).
 * Mengelak React Error #31 (merender objek sebagai child) dan membuang sintaks Markdown/YAML mentah.
 */

export interface ParsedSopKeputusan {
  soalan: string;
  cabangYa: string;
  cabangTidak: string;
}

const EMPTY_ARRAY: readonly never[] = Object.freeze([]);

export function safeArray<T>(val: unknown): T[] {
  return Array.isArray(val) ? (val as T[]) : (EMPTY_ARRAY as unknown as T[]);
}

export function safeText(val: unknown, fallback = ""): string {
  if (val === null || val === undefined) return fallback;
  if (typeof val === "string") return val;
  if (typeof val === "number" || typeof val === "boolean") return String(val);
  if (Array.isArray(val)) {
    const joined = val
      .map((item) => safeText(item))
      .filter((s) => s.trim().length > 0)
      .join(", ");
    return joined || fallback;
  }
  if (typeof val === "object") {
    const obj = val as Record<string, unknown>;
    const candidate =
      obj.tajuk ??
      obj.soalan ??
      obj.butiran ??
      obj.label ??
      obj.text ??
      obj.maksud ??
      obj.kod ??
      obj.title ??
      obj.name;
    if (candidate !== undefined && candidate !== null) {
      return safeText(candidate, fallback);
    }
    return fallback;
  }
  return fallback;
}

export function cleanSopPlainText(val: unknown, fallback = ""): string {
  let s = safeText(val, fallback);
  if (!s) return fallback;

  // Buang blok YAML frontmatter jika wujud di permulaan
  s = s.replace(/^---\s*\r?\n[\s\S]*?\r?\n---\s*(?:\r?\n|$)/, "");
  // Tukar jujukan literal "\n" dan "\r\n" kepada ruang kemas
  s = s.replace(/\\r\\n|\\n/g, " ").replace(/\r?\n+/g, " ");
  // Buang awalan heading Markdown (###, ##, #) pada segmen teks
  s = s.replace(/(^|\s)#{1,6}\s+/g, "$1");
  // Tukar pembahagi mentah " --- " kepada sengkang rasmi yang kemas dan buang garis "---" / "***"
  s = s.replace(/\s+-{3,}\s+/g, " — ").replace(/(?:^|\s)[-*]{3,}(?=\s|$)/g, " ");
  // Buang tanda tebal/condong/kod sebaris Markdown mentah (**teks**, __teks__, *teks*, `kod`)
  s = s
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/(^|\s)\*([^*\s][^*]*?)\*(?=\s|[.,;:!?)]|$)/g, "$1$2")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\*\*|__/g, "");

  s = s.replace(/\s{2,}/g, " ").trim();
  return s || fallback;
}

export function parseSopKeputusan(val: unknown): ParsedSopKeputusan | null {
  if (val === null || val === undefined) return null;
  if (typeof val === "string") {
    const cleaned = cleanSopPlainText(val);
    return cleaned ? { soalan: cleaned, cabangYa: "", cabangTidak: "" } : null;
  }
  if (typeof val === "object" && !Array.isArray(val)) {
    const obj = val as Record<string, unknown>;
    const soalan = cleanSopPlainText(obj.soalan ?? obj.tajuk ?? obj.label ?? obj.text);
    const cabangYa = cleanSopPlainText(obj.cabang_ya ?? obj.ya);
    const cabangTidak = cleanSopPlainText(obj.cabang_tidak ?? obj.tidak);
    if (!soalan && !cabangYa && !cabangTidak) return null;
    return { soalan, cabangYa, cabangTidak };
  }
  const fallback = cleanSopPlainText(val);
  return fallback ? { soalan: fallback, cabangYa: "", cabangTidak: "" } : null;
}
