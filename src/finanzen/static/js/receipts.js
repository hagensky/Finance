import { api } from "./api.js";
import { Icon, confirmAction, toast } from "./components.js";
import { fileSize, html, query, useRef, useState } from "./util.js";

const ACCEPTED = ["application/pdf", "image/jpeg", "image/png", "image/webp"];
const MAX_BYTES = 10 * 1024 * 1024;
const KEEP_AS_IS = 1024 * 1024; // Kleinere Bilder bleiben unverändert.
const MAX_PIXELS = 5_000_000; // Fläche statt Kantenlänge, sonst würde ein langer Kassenbon unleserlich.

/** Fotos vom Handy sind viel größer als nötig. Verkleinert bleiben Datenbank und Sicherungen handlich. */
async function prepare(file) {
  const usable = ACCEPTED.includes(file.type);
  const image = file.type.startsWith("image/") || /\.(heic|heif)$/i.test(file.name);
  if (!image || (usable && file.size <= KEEP_AS_IS)) return file;
  const picture = await createImageBitmap(file, { imageOrientation: "from-image" }).catch(() => null);
  if (!picture) {
    if (usable) return file;
    throw new Error("Dieses Bildformat kann der Browser nicht lesen. Bitte als JPEG oder PDF speichern.");
  }
  const scale = Math.min(1, Math.sqrt(MAX_PIXELS / (picture.width * picture.height)));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(picture.width * scale));
  canvas.height = Math.max(1, Math.round(picture.height * scale));
  const context = canvas.getContext("2d");
  context.fillStyle = "white"; // JPEG kennt keine durchsichtigen Stellen.
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(picture, 0, 0, canvas.width, canvas.height);
  picture.close();
  const smaller = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  if (!smaller || (usable && smaller.size >= file.size)) return file;
  return new File([smaller], `${file.name.replace(/\.[^.]*$/, "")}.jpg`, { type: "image/jpeg" });
}

/** Dateien an einen Umsatz hängen. Was nicht geht, wird einzeln gemeldet, der Rest gespeichert. Liefert die Anzahl. */
export async function uploadReceipts(transactionId, files) {
  let saved = 0;
  for (const original of files) {
    try {
      const file = await prepare(original);
      if (file.size > MAX_BYTES) throw new Error("Der Beleg ist größer als 10 MB.");
      await api(`/transactions/${transactionId}/receipts${query({ name: file.name })}`, { file });
      saved++;
    } catch (e) { toast(`„${original.name}“ nicht gespeichert: ${e.message}`, { kind: "error" }); }
  }
  return saved;
}

/** Überschrift, Auswahlknopf und Ablagefläche. */
function Area({ busy, onFiles, children }) {
  const input = useRef(null);
  const [over, setOver] = useState(false);
  const drop = (e) => { e.preventDefault(); setOver(false); if (!busy && e.dataTransfer.files.length) onFiles([...e.dataTransfer.files]); };
  return html`<div class=${`stack receipts ${over ? "over" : ""}`} onDragOver=${(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave=${(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOver(false); }} onDrop=${drop}>
    <div class="row spread"><h3>Belege</h3><button type="button" class="small" disabled=${busy} onClick=${() => input.current.click()}><${Icon} name="clip" />${busy ? "Wird gespeichert …" : "Beleg anhängen"}</button></div>
    <input ref=${input} type="file" hidden multiple accept="application/pdf,image/*" aria-label="Beleg auswählen" onChange=${(e) => { const files = [...e.target.files]; e.target.value = ""; if (files.length) onFiles(files); }} />
    ${children}</div>`;
}

const Empty = () => html`<p class="hint">PDF oder Foto auswählen oder hierher ziehen.</p>`;

/** Belege eines gespeicherten Umsatzes. Änderungen gelten sofort. */
export function Receipts({ transactionId, items, onChange }) {
  const [busy, setBusy] = useState(false);
  const run = async (action) => {
    setBusy(true);
    try { await action(); await onChange(); } catch (e) { toast(e.message, { kind: "error" }); }
    setBusy(false);
  };
  const remove = async (receipt) => {
    if (!(await confirmAction({ title: "Beleg löschen?", text: `„${receipt.name}“ wird vom Umsatz entfernt und gelöscht.`, confirm: "Löschen" }))) return;
    await run(() => api(`/receipts/${receipt.id}`, { method: "DELETE" }));
  };
  return html`<${Area} busy=${busy} onFiles=${(files) => run(() => uploadReceipts(transactionId, files))}>
    ${items.length ? html`<ul class="simple-list">${items.map((r) => html`<li key=${r.id}>
      <a class="receipt" href=${receiptUrl(r)} target="_blank" rel="noopener" title=${`${r.name} in einem neuen Tab ansehen`}>
        ${r.media_type.startsWith("image/") ? html`<img src=${receiptUrl(r)} alt="" loading="lazy" />` : html`<span class="receipt-icon"><${Icon} name="file" /></span>`}<span class="grow">${r.name}</span></a>
      <span class="muted">${fileSize(r.size)}</span>
      <button type="button" class="quiet icon-only" aria-label=${`${r.name} löschen`} title="Beleg löschen" disabled=${busy} onClick=${() => remove(r)}><${Icon} name="close" /></button></li>`)}</ul>` : html`<${Empty} />`}<//>`;
}

/** Auswahl für einen Umsatz, den es noch nicht gibt. */
export const ReceiptPicker = ({ files, onChange }) => html`<${Area} onFiles=${(more) => onChange([...files, ...more])}>
  ${files.length ? html`<ul class="simple-list">${files.map((f, i) => html`<li key=${i}><span class="receipt"><span class="receipt-icon"><${Icon} name="file" /></span><span class="grow">${f.name}</span></span>
    <button type="button" class="quiet icon-only" aria-label=${`${f.name} entfernen`} onClick=${() => onChange(files.filter((_, j) => j !== i))}><${Icon} name="close" /></button></li>`)}</ul>` : html`<${Empty} />`}<//>`;

export const receiptUrl = (receipt) => `api/receipts/${receipt.id}`;
/** Zusatz für Rückfragen vor dem Löschen. */
export const receiptWarning = (number) => (!number ? "" : number === 1 ? " Der angehängte Beleg wird mitgelöscht." : ` Die ${number} angehängten Belege werden mitgelöscht.`);
