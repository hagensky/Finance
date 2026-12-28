// Formatierung, Datum und kleine Hilfen. Beträge sind überall ganze Cent.
export * from "../vendor/preact-htm.module.js";
import { useCallback, useEffect, useRef, useState } from "../vendor/preact-htm.module.js";
import { api } from "./api.js";

const money = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });
const moneyRound = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
const plain = new Intl.NumberFormat("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const number = new Intl.NumberFormat("de-DE");
const MINUS = "\u2212";

const minus = (text) => text.replace("-", MINUS);
export const eur = (cents) => minus(money.format((cents ?? 0) / 100));
/** Ganze Euro, für Kennzahlen und Diagramme. */
export const eur0 = (cents) => minus(moneyRound.format(Math.round((cents ?? 0) / 100) || 0));
/** Ganze Euro ohne Währungszeichen, für breite Tabellen mit eigener Überschrift. */
export const euros = (cents) => minus(number.format(Math.round((cents ?? 0) / 100) || 0));
export const signed = (cents, format = eur) => (cents > 0 ? "+" : "") + format(cents);
export const count = (n, one, many) => `${number.format(n)} ${n === 1 ? one : many}`;
export const percent = (ratio, digits = 0) =>
  minus(new Intl.NumberFormat("de-DE", { style: "percent", maximumFractionDigits: digits }).format(ratio));
export const centsToInput = (cents) => (cents == null ? "" : plain.format(cents / 100));

/** „1.234,56“, „1234.5“ oder „12 €“ in Cent; null bei ungültiger Eingabe. */
export function parseEuro(text) {
  let value = String(text ?? "").replace(/[\s€]/g, "").replace(MINUS, "-");
  if (value.includes(",")) value = value.replace(/\./g, "").replace(",", ".");
  else if (/^[+-]?\d{1,3}(\.\d{3})+$/.test(value)) value = value.replace(/\./g, "");
  if (!/^[+-]?(\d+(\.\d{0,2})?|\.\d{1,2})$/.test(value)) return null;
  return Math.round(Number(value) * 100);
}

/** Zahl mit beliebig vielen Nachkommastellen als Text für das Backend („1.234,5678“ → "1234.5678"), null bei ungültiger Eingabe. */
export function parseDecimal(text) {
  let value = String(text ?? "").replace(/\s/g, "");
  if (value.includes(",")) value = value.replace(/\./g, "").replace(",", ".");
  else if (/^\d{1,3}(\.\d{3})+$/.test(value)) value = value.replace(/\./g, "");
  return /^\d+(\.\d*)?$/.test(value) ? value.replace(/\.$/, "") : null;
}
/** "1234.5" als „1.234,5“, ohne Umweg über Kommazahlen. */
export function decimalDe(text) {
  const [whole, fraction] = String(text ?? "").split(".");
  return whole.replace(/\B(?=(\d{3})+$)/g, ".") + (fraction ? `,${fraction}` : "");
}
/** Zinssatz in tausendstel Prozent: 3450 als „3,45 %“. */
export const rateDe = (millis) => `${decimalDe((millis / 1000).toFixed(3)).replace(/,?0+$/, "") || "0"} %`;

// --- Datum: ISO-Texte (JJJJ-MM-TT) in lokaler Zeit -------------------------------------------------

export const iso = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
export const fromIso = (text) => new Date(Number(text.slice(0, 4)), Number(text.slice(5, 7)) - 1, Number(text.slice(8, 10) || 1));
export const today = () => iso(new Date());
export const addDays = (text, days) => {
  const d = fromIso(text);
  d.setDate(d.getDate() + days);
  return iso(d);
};
export const monthStart = (text, offset = 0) => {
  const d = fromIso(text);
  return iso(new Date(d.getFullYear(), d.getMonth() + offset, 1));
};
export const monthEnd = (text, offset = 0) => {
  const d = fromIso(text);
  return iso(new Date(d.getFullYear(), d.getMonth() + offset + 1, 0));
};
const dateFormat = (options) => {
  const format = new Intl.DateTimeFormat("de-DE", options);
  return (text) => (text ? format.format(fromIso(text)) : "");
};
export const dateDe = dateFormat({ day: "2-digit", month: "2-digit", year: "numeric" });
export const dateShort = dateFormat({ day: "numeric", month: "short" });
export const weekday = dateFormat({ weekday: "short", day: "2-digit", month: "2-digit" });
export const monthLong = dateFormat({ month: "long", year: "numeric" });
export const monthName = dateFormat({ month: "long" });
export const monthShort = dateFormat({ month: "short" });
export const monthTick = (text) => (text.slice(5, 7) === "01" ? `${monthShort(text)} ${text.slice(2, 4)}` : monthShort(text));
/** Monat für „seit …“: ohne Jahr, solange er nicht länger als elf Monate zurückliegt. */
export const sinceMonth = (text) => (text >= monthStart(today(), -11) ? monthName(text) : monthLong(text));
/** Zahl mit höchstens einer Nachkommastelle, etwa „5,3“. */
export const decimal1 = (value) => minus(new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 }).format(value));
export const dateTimeDe = (text) =>
  text ? new Date(text).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "";
/** Name, unter dem ein Umsatz erscheint: der eigentliche Händler, falls er über PayPal bekannt ist. */
export const fileSize = (bytes) => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${decimalDe((bytes / 1024 / 1024).toFixed(1))} MB`);
export const txName = (t) => t.merchant || t.counterparty;
export const ibanSpaced = (iban) => (iban || "").replace(/(.{4})(?=.)/g, "$1 ");

export const PERIODS = [
  ["month", "Dieser Monat", (t) => [monthStart(t), t]],
  ["last-month", "Letzter Monat", (t) => [monthStart(t, -1), monthEnd(t, -1)]],
  ["3m", "3 Monate", (t) => [monthStart(t, -2), t]],
  ["6m", "6 Monate", (t) => [monthStart(t, -5), t]],
  ["12m", "12 Monate", (t) => [monthStart(t, -11), t]],
  ["year", "Dieses Jahr", (t) => [`${t.slice(0, 4)}-01-01`, t]],
  ["last-year", "Letztes Jahr", (t) => [`${t.slice(0, 4) - 1}-01-01`, `${t.slice(0, 4) - 1}-12-31`]],
];
export const periodRange = (id) => PERIODS.find((p) => p[0] === id)?.[2](today());

export const INTERVALS = {
  weekly: "wöchentlich", biweekly: "alle zwei Wochen", monthly: "monatlich", bimonthly: "alle zwei Monate",
  quarterly: "vierteljährlich", halfyearly: "halbjährlich", yearly: "jährlich",
};
export const ACCOUNT_TYPES = {
  giro: "Girokonto", savings: "Tagesgeld & Sparen", credit_card: "Kreditkarte", depot: "Depot", cash: "Bargeld",
  loan: "Kredit", other: "Sonstiges",
};

/** Seite, die ein Konto am besten zeigt: Depotpositionen, Tilgungsplan oder sonst die Umsätze. */
export const accountLink = (a) =>
  (a.type === "depot" ? link("depot", { id: a.id }) : a.type === "loan" ? link("kredit", { id: a.id })
    : link("umsaetze", { accounts: a.id, period: "all" }));

// --- Hooks ------------------------------------------------------------------------------------------

/** Daten laden. Beim Neuladen bleibt der alte Stand sichtbar (`loading`), bis die Antwort da ist. */
export function useApi(path) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const run = useRef(0);
  const load = useCallback(async () => {
    const current = ++run.current;
    if (!path) return;
    setState((s) => ({ ...s, loading: true }));
    try {
      const data = await api(path);
      if (current === run.current) setState({ data, error: null, loading: false });
    } catch (error) {
      if (current === run.current) setState((s) => ({ ...s, error: error.message, loading: false }));
    }
  }, [path]);
  useEffect(() => {
    load();
    return () => { run.current++; };
  }, [load]);
  return { ...state, reload: load };
}

/** Speichern mit Sperre gegen Doppelklick und Fehlermeldung zum Anzeigen. */
export function useSubmit(action) {
  const [state, setState] = useState({ busy: false, error: null });
  const submit = async (event) => {
    event?.preventDefault?.();
    if (state.busy) return;
    setState({ busy: true, error: null });
    try {
      await action();
      setState({ busy: false, error: null });
    } catch (error) {
      setState({ busy: false, error: error.message });
    }
  };
  return { ...state, submit };
}

export function useForm(initial) {
  const [values, setValues] = useState(initial);
  const patch = (changes) => setValues((v) => ({ ...v, ...changes }));
  const field = (name) => ({
    value: values[name] ?? "",
    onInput: (e) => patch({ [name]: e.target.value }),
  });
  const check = (name) => ({ checked: Boolean(values[name]), onChange: (e) => patch({ [name]: e.target.checked }) });
  return { values, patch, field, check, setValues };
}

export function useDebounced(value, delay = 250) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

// --- Adresszeile: #/seite?filter=… ------------------------------------------------------------------

export function readRoute() {
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  return { page: path || "", params: Object.fromEntries(new URLSearchParams(query || "")) };
}
export function link(page, params = {}) {
  const entries = Object.entries(params).filter(([, v]) => v !== "" && v != null);
  const query = new URLSearchParams(entries).toString();
  return `#/${page}${query ? `?${query}` : ""}`;
}
export const go = (page, params) => { location.hash = link(page, params); };
export const replaceRoute = (page, params) => {
  history.replaceState(null, "", link(page, params));
  dispatchEvent(new HashChangeEvent("hashchange"));
};
export const query = (values) => {
  const text = new URLSearchParams(Object.entries(values).filter(([, v]) => v !== "" && v != null)).toString();
  return text ? `?${text}` : "";
};
