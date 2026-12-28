// Eigene SVG-Diagramme. Farben kommen als CSS-Variablen aus app.css, Texte tragen nie die Datenfarbe.
import { dateDe, eur, eur0, html, monthLong, monthTick, signed, useEffect, useLayoutEffect, useMemo, useRef, useState } from "./util.js";
import { Term } from "./components.js";

export const INCOME = "var(--series-1)";
export const EXPENSE = "var(--series-2)";

/** Runde Achsenwerte, die den Bereich [min, max] abdecken. */
function niceTicks(min, max, target = 4) {
  if (min === max) max = min + 100;
  const raw = (max - min) / target;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * magnitude).find((s) => s >= raw);
  const first = Math.floor(min / step) * step;
  const ticks = [];
  for (let value = first; value < max + step; value += step) {
    ticks.push(Math.round(value));
    if (value >= max) break;
  }
  return ticks;
}

function useWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(ref.current);
    setWidth(Math.floor(ref.current.getBoundingClientRect().width));
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** Säule mit runder Oberkante; negative Werte wachsen nach unten. */
function columnPath(x, width, zero, y) {
  const height = Math.abs(zero - y);
  const r = Math.min(4, width / 2, height);
  const s = y <= zero ? 1 : -1;
  return `M${x},${zero}V${y + s * r}Q${x},${y} ${x + r},${y}H${x + width - r}Q${x + width},${y} ${x + width},${y + s * r}V${zero}Z`;
}

export function Tooltip({ x, y, width, title, rows, note }) {
  const ref = useRef(null);
  const [size, setSize] = useState([180, 60]);
  useLayoutEffect(() => {
    const box = ref.current;
    if (box.offsetWidth !== size[0] || box.offsetHeight !== size[1]) setSize([box.offsetWidth, box.offsetHeight]);
  });
  const left = x + 14 + size[0] > width ? Math.max(0, x - 14 - size[0]) : x + 14;
  return html`<div class="tooltip" role="status" ref=${ref} style=${`left:${left}px;top:${Math.max(0, y - size[1] / 2)}px`}>
    <div class="tooltip-title">${title}</div>
    ${rows.map((row) => html`<div class="tooltip-row" key=${row.label}>
      <span class=${`line-key ${row.dashed ? "dashed" : ""}`} style=${row.color ? `--key:${row.color}` : "visibility:hidden"}></span>
      <strong>${row.value}</strong><span>${row.label}</span>
    </div>`)}
    ${note && html`<div class="tooltip-note">${note}</div>`}
  </div>`;
}

export const Legend = ({ items }) => html`<div class="legend">
  ${items.map((item) => html`<span key=${item.label}>
    <i class=${item.shape || "rect"} style=${`--key:${item.color}`}></i>${item.label}</span>`)}
</div>`;

/** Rahmen um ein Diagramm: Titel, Legende und Umschalter zur Tabellenansicht. */
export function ChartCard({ title, term, subtitle, legend, table, actions, loading, children, class: extra = "" }) {
  const [asTable, setAsTable] = useState(false);
  return html`<section class=${`card ${extra}`} aria-busy=${loading ? "true" : null}>
    <header class="card-head">
      <div><h2>${title}${term && html`<${Term} id=${term} />`}</h2>${subtitle && html`<p>${subtitle}</p>`}</div>
      <div class="card-actions">
        ${actions}
        ${table && html`<button class="quiet small" aria-pressed=${asTable} onClick=${() => setAsTable(!asTable)}>
          ${asTable ? "Diagramm" : "Tabelle"}</button>`}
      </div>
    </header>
    ${legend && !asTable && html`<${Legend} items=${legend} />`}
    ${asTable ? html`<div class="table-scroll chart-table"><table>
        <thead><tr>${table.head.map((h, i) => html`<th class=${i ? "num" : ""} key=${h}>${h}</th>`)}</tr></thead>
        <tbody>${table.rows.map((row, i) => html`<tr key=${i}>${row.map((cell, j) => html`<td class=${j ? "num" : ""} key=${j}>${cell}</td>`)}</tr>`)}</tbody>
      </table></div>` : children}
  </section>`;
}

/**
 * Monatssäulen, eine oder mehrere Reihen. months: ["2026-01"], series: [{label, color, values}], color auch als Funktion je Monat.
 * band: {low, high}, der übliche Bereich. marker: {index, label}, ein Strich vor diesem Monat.
 */
export function ColumnChart({ months, series, height = 240, extraRows, onSelect, label, tick = monthTick, heading = monthLong, band: usual, marker }) {
  const [ref, width] = useWidth();
  const [active, setActive] = useState(null);
  const left = 62, right = 8, top = marker ? 30 : 12, bottom = 26;
  const colorOf = (s, i) => (typeof s.color === "function" ? s.color(i) : s.color);
  const values = [...series.flatMap((s) => s.values), ...(usual ? [usual.high] : [])];
  const ticks = niceTicks(Math.min(0, ...values), Math.max(0, ...values));
  const low = ticks[0], high = ticks[ticks.length - 1];
  const y = (v) => top + ((high - v) / (high - low)) * (height - top - bottom);
  const band = Math.max(0, width - left - right) / months.length;
  const bar = Math.max(2, Math.min(24, (band * 0.62 - 2 * (series.length - 1)) / series.length));
  const group = bar * series.length + 2 * (series.length - 1);
  const every = Math.max(1, Math.ceil(44 / Math.max(band, 1)));
  const rows = (i) => [
    ...series.map((s) => ({ label: s.label, value: eur0(s.values[i]), color: colorOf(s, i) })),
    ...(extraRows ? extraRows(i) : []),
  ];
  const move = (event) => {
    const position = event.clientX - ref.current.getBoundingClientRect().left - left;
    const index = Math.floor(position / band);
    setActive(index >= 0 && index < months.length ? index : null);
  };
  const top_ = (i) => Math.min(...series.map((s) => y(Math.max(0, s.values[i]))));
  return html`<div class="chart" ref=${ref} style=${`height:${height}px`}>
    ${width > 0 && html`<svg width=${width} height=${height} role="group" aria-label=${label} onPointerMove=${move} onPointerLeave=${() => setActive(null)}>
      ${ticks.map((t) => html`<g key=${t}>
        <line class=${t === 0 ? "baseline" : "gridline"} x1=${left} x2=${width - right} y1=${y(t)} y2=${y(t)} />
        <text class="tick" x=${left - 8} y=${y(t) + 4} text-anchor="end">${eur0(t)}</text></g>`)}
      ${usual && html`<rect class="usual" x=${left} y=${y(usual.high)} width=${Math.max(0, width - left - right)} height=${Math.max(2, y(usual.low) - y(usual.high))} />`}
      ${months.map((month, i) => {
        const x = left + band * i;
        const summary = `${heading(month)}: ${rows(i).map((r) => `${r.label} ${r.value}`).join(", ")}`;
        return html`<g key=${month} class=${`column ${active === i ? "active" : ""} ${onSelect ? "clickable" : ""}`} tabindex="0"
            role=${onSelect ? "link" : "img"} aria-label=${summary}
            onFocus=${() => setActive(i)} onBlur=${() => setActive(null)} onClick=${() => onSelect?.(month)}
            onKeyDown=${(e) => e.key === "Enter" && onSelect?.(month)}>
          <rect class="hit" x=${x} y=${top} width=${band} height=${height - top} />
          ${series.map((s, j) => s.values[i] !== 0 && html`<path key=${s.label} fill=${colorOf(s, i)}
            d=${columnPath(x + (band - group) / 2 + j * (bar + 2), bar, y(0), y(s.values[i]))} />`)}
          ${i % every === 0 && html`<text class="tick" x=${x + band / 2} y=${height - 8} text-anchor="middle">${tick(month)}</text>`}
        </g>`;
      })}
      ${marker && html`<g><line class="marker" x1=${left + band * marker.index} x2=${left + band * marker.index} y1=${10} y2=${y(0)} />
        <text class="tick strong" x=${left + band * marker.index + (marker.index * 2 > months.length ? -7 : 7)} y=${18} text-anchor=${marker.index * 2 > months.length ? "end" : "start"}>${marker.label}</text></g>`}
    </svg>`}
    ${active != null && html`<${Tooltip} x=${left + band * active + band / 2 + group / 2} y=${Math.max(40, top_(active))} width=${width}
      title=${heading(months[active])} rows=${rows(active)} note=${onSelect && "Klick zeigt die Umsätze"} />`}
  </div>`;
}

/**
 * Zeitreihen über Tage.
 * series: [{label, color, points: [{date, value}], area, dashed, width}], gemeinsame Datumsachse aus `dates`.
 * band: [{date, low, high}], reference: {value, label}, marker: {date, label}
 * snap: nur an Tagen mit einem Wert einrasten, für wenige Werte über einen langen Zeitraum.
 */
export function LineChart({ dates, series, band, reference, marker, height = 240, label, formatX = dateDe, axis = "months",
                            fromZero = false, bandLabel, endLabels = false, note, snap = false }) {
  const [ref, width] = useWidth();
  const [active, setActive] = useState(null);
  const left = 66, right = endLabels ? 84 : 14, top = 16, bottom = 26;
  const maps = useMemo(() => series.map((s) => new Map(s.points.map((p) => [p.date, p.value]))), [series]);
  const bandMap = useMemo(() => new Map((band || []).map((p) => [p.date, p])), [band]);
  const values = [
    ...series.flatMap((s) => s.points.map((p) => p.value)), ...(band || []).flatMap((p) => [p.low, p.high]),
    ...(reference ? [reference.value] : []), ...(fromZero ? [0] : []),
  ];
  const ticks = useMemo(() => niceTicks(Math.min(...values), Math.max(...values)), [series, band, reference?.value]);
  const low = ticks[0], high = ticks[ticks.length - 1];
  const plot = Math.max(1, width - left - right);
  const index = useMemo(() => new Map(dates.map((d, i) => [d, i])), [dates]);
  const x = (date) => left + (index.get(date) / Math.max(1, dates.length - 1)) * plot;
  const y = (v) => top + ((high - v) / (high - low)) * (height - top - bottom);
  const path = (points) => points.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)},${y(p.value).toFixed(1)}`).join("");

  const labels = useMemo(() => {
    if (axis === "days") {
      const severalMonths = dates[0]?.slice(0, 7) !== dates[dates.length - 1]?.slice(0, 7);
      const step = Math.max(1, Math.ceil(dates.length / Math.max(2, plot / 48)));
      return dates.filter((_, i) => i % step === 0).map((d) => [d, `${Number(d.slice(8))}.${severalMonths ? `${Number(d.slice(5, 7))}.` : ""}`]);
    }
    if (axis === "years") {
      const starts = dates.filter((d, i) => i > 0 && d.slice(0, 4) !== dates[i - 1].slice(0, 4));
      const step = Math.max(1, Math.ceil(starts.length / Math.max(2, plot / 56)));
      return starts.filter((_, i) => i % step === 0).map((d) => [d, d.slice(0, 4)]);
    }
    // Bei langen Zeiträumen sind die Tage ausgedünnt: erster vorhandener Tag je Monat.
    const starts = dates.filter((d, i) => i > 0 && d.slice(0, 7) !== dates[i - 1].slice(0, 7));
    const step = Math.max(1, Math.ceil(starts.length / Math.max(2, plot / 56)));
    return starts.filter((_, i) => i % step === 0).map((d) => [d, monthTick(d)]);
  }, [dates, plot, axis]);

  const stops = useMemo(() => dates.map((_, i) => i).filter((i) => !snap || maps.some((m) => m.has(dates[i]))), [dates, maps, snap]);
  const nearest = (i) => stops.reduce((best, stop) => (Math.abs(stop - i) < Math.abs(best - i) ? stop : best), stops[0]);
  const move = (event) => {
    const position = event.clientX - ref.current.getBoundingClientRect().left - left;
    const i = Math.max(0, Math.min(dates.length - 1, Math.round((position / plot) * (dates.length - 1))));
    setActive(snap ? nearest(i) : i);
  };
  const keys = (event) => {
    const jump = { ArrowLeft: -1, ArrowRight: 1, PageUp: -30, PageDown: 30 }[event.key];
    if (!jump) return;
    event.preventDefault();
    setActive((i) => stops[Math.max(0, Math.min(stops.length - 1, Math.max(0, stops.indexOf(i)) + jump))]);
  };
  useEffect(() => { if (active != null && active >= dates.length) setActive(null); }, [dates.length]);

  const date = active == null ? null : dates[active];
  const rows = date ? [
    ...series.map((s, i) => maps[i].has(date) && { label: s.label, value: eur(maps[i].get(date)), color: s.color, dashed: s.dashed }).filter(Boolean),
    ...(bandMap.has(date) ? [{ label: bandLabel, value: `${eur0(bandMap.get(date).low)} bis ${eur0(bandMap.get(date).high)}` }] : []),
    ...(reference ? [{ label: reference.label, value: eur0(reference.value), color: "var(--text-secondary)", dashed: true }] : []),
  ] : [];
  const focus = date && maps.map((m) => m.get(date)).find((v) => v != null);

  return html`<div class="chart" ref=${ref} style=${`height:${height}px`}>
    ${width > 0 && html`<svg width=${width} height=${height} tabindex="0" role="img" aria-label=${`${label}. Mit den Pfeiltasten Werte ablesen.`}
        onPointerMove=${move} onPointerLeave=${() => setActive(null)} onKeyDown=${keys} onFocus=${() => setActive((i) => i ?? stops[stops.length - 1])} onBlur=${() => setActive(null)}>
      ${ticks.map((t) => html`<g key=${t}>
        <line class=${t === 0 ? "baseline" : "gridline"} x1=${left} x2=${width - right} y1=${y(t)} y2=${y(t)} />
        <text class="tick" x=${left - 8} y=${y(t) + 4} text-anchor="end">${eur0(t)}</text></g>`)}
      ${labels.map(([d, text]) => html`<text key=${d} class="tick" x=${x(d)} y=${height - 8} text-anchor=${x(d) < left + 12 ? "start" : "middle"}>${text}</text>`)}
      ${band?.length > 1 && html`<path fill=${series[0].color} opacity="0.13"
        d=${`${path(band.map((p) => ({ date: p.date, value: p.high })))}${path([...band].reverse().map((p) => ({ date: p.date, value: p.low }))).replace("M", "L")}Z`} />`}
      ${series.map((s) => s.area && low <= 0 && s.points.length > 1 && html`<path key=${`a${s.label}`} fill=${s.color} opacity="0.1"
        d=${`${path(s.points)}L${x(s.points[s.points.length - 1].date)},${y(Math.max(low, Math.min(high, 0)))}L${x(s.points[0].date)},${y(Math.max(low, Math.min(high, 0)))}Z`} />`)}
      ${reference && html`<g><line class="reference" x1=${left} x2=${width - right} y1=${y(reference.value)} y2=${y(reference.value)} />
        <text class="tick strong" x=${left + 4} y=${y(reference.value) - 5}>${reference.label} ${eur0(reference.value)}</text></g>`}
      ${marker && index.has(marker.date) && html`<g><line class="baseline" x1=${x(marker.date)} x2=${x(marker.date)} y1=${top} y2=${height - bottom} />
        <text class="tick" x=${x(marker.date) + 5} y=${top + 14}>${marker.label}</text></g>`}
      ${series.map((s) => s.points.length > 0 && html`<path key=${s.label} class=${`line ${s.dashed ? "dashed" : ""}`} stroke=${s.color} d=${path(s.points)} />`)}
      ${endLabels && series.map((s) => {
        const last = s.points[s.points.length - 1];
        return last && html`<g key=${`e${s.label}`}><circle class="dot" cx=${x(last.date)} cy=${y(last.value)} r="4.5" fill=${s.color} />
          <text class="tick strong" x=${x(last.date) + 10} y=${y(last.value) + 4}>${eur0(last.value)}</text></g>`;
      })}
      ${date && html`<g><line class="crosshair" x1=${x(date)} x2=${x(date)} y1=${top} y2=${height - bottom} />
        ${series.map((s, i) => maps[i].has(date) && html`<circle key=${s.label} class="dot" cx=${x(date)} cy=${y(maps[i].get(date))} r="4.5" fill=${s.color} />`)}</g>`}
    </svg>`}
    ${date && html`<${Tooltip} x=${x(date)} y=${focus == null ? height / 2 : y(focus)} width=${width} title=${formatX(date)} rows=${rows} note=${note?.(date)} />`}
  </div>`;
}

/** Rangliste mit waagerechten Balken, eine Farbe. items: [{key, label, value, text, detail, children}], text ersetzt den Betrag. */
export function BarList({ items, color, onSelect, total, limit = 10 }) {
  const [open, setOpen] = useState(new Set());
  const [all, setAll] = useState(false);
  const max = Math.max(1, ...items.map((i) => i.value));
  const shown = all ? items : items.slice(0, limit);
  const toggle = (key) => setOpen((s) => {
    const next = new Set(s);
    if (!next.delete(key)) next.add(key);
    return next;
  });
  const row = (item, child) => html`<div class=${`bar-row ${child ? "child" : ""}`} key=${`${child ? "c" : "g"}${item.key}`}>
    ${item.children?.length ? html`<button class="expander" aria-expanded=${open.has(item.key)} aria-label=${`${item.label} aufklappen`}
        onClick=${() => toggle(item.key)}><span class="chevron"></span></button>` : html`<span class="expander"></span>`}
    <button class="bar-hit" onClick=${() => onSelect?.(item)} title=${`${item.label}: ${eur(item.value)}${total > 0 ? ` (${Math.round((item.value / total) * 100)} %)` : ""}${item.detail ? `, ${item.detail}` : ""}`}>
      <span class="bar-label">${item.label}</span>
      <span class="bar-track"><span class="bar-fill" style=${`width:${Math.max(0, (item.value / max) * 100)}%;background:${color}`}></span></span>
      <span class="bar-value">${item.text ?? eur0(item.value)}</span>
    </button>
  </div>`;
  if (!items.length) return html`<p class="empty">Keine Umsätze in diesem Zeitraum.</p>`;
  return html`<div class="bar-list">
    ${shown.flatMap((item) => [row(item), ...(open.has(item.key) ? item.children.map((c) => row(c, true)) : [])])}
    ${items.length > limit && html`<button class="quiet small" onClick=${() => setAll(!all)}>${all ? "Weniger anzeigen" : `${items.length - limit} weitere anzeigen`}</button>`}
  </div>`;
}

/**
 * Wie aus einem Betrag ein anderer wird, Zeile für Zeile. rows: [{key, label, total}] für Anfang und Ende,
 * [{key, label, change, note, muted}] für die Schritte dazwischen. Blau ist gut, Orange kostet mehr.
 */
export function Waterfall({ rows, active, onSelect }) {
  let level = 0;
  const spans = rows.map((row) => {
    const span = row.total != null ? [0, row.total] : [level, level + row.change];
    level = span[1];
    return span;
  });
  const low = Math.min(0, ...spans.flat()), high = Math.max(1, ...spans.flat());
  const at = (value) => ((value - low) / (high - low)) * 100;
  return html`<div class="waterfall">${rows.map((row, i) => {
    const [from, to] = spans[i];
    const color = row.total != null || row.muted ? "var(--baseline)" : row.change > 0 ? INCOME : EXPENSE;
    const cells = html`<span class="waterfall-label">${row.label}</span>
      <span class="waterfall-track" aria-hidden="true"><i style=${`left:${Math.min(at(from), at(to))}%;width:${Math.abs(at(to) - at(from))}%;background:${color}`}></i>${i < rows.length - 1 && html`<b style=${`left:${at(to)}%`}></b>`}</span>
      <span class="num">${row.total != null ? eur0(row.total) : signed(row.change, eur0)}</span><span class="waterfall-note">${row.note}</span>`;
    return row.total == null && onSelect ? html`<button key=${row.key} class=${`waterfall-row ${active === row.key ? "active" : ""}`} aria-expanded=${active === row.key} onClick=${() => onSelect(row.key)}>${cells}</button>`
      : html`<div key=${row.key} class=${`waterfall-row ${row.total != null ? "total" : ""}`}>${cells}</div>`;
  })}</div>`;
}

/** Wie sich ein Betrag aufteilt, eine Zeile je Fall. rows: [{label, hint, parts: [{name, cents, color}]}], color: Klasse aus app.css */
export const Shares = ({ rows }) => html`<div class="legend share-legend">${rows[0].parts.filter((p) => p.cents > 0).map((p) => html`<span key=${p.name}><i class=${`share ${p.color}`}></i>${p.name}</span>`)}</div><div class="shares">${rows.map((row) => {
  const total = row.parts.reduce((sum, p) => sum + p.cents, 0);
  return html`<div class="share-label" key=${`l${row.label}`}><strong>${row.label}</strong>${row.hint && html`<span class="hint">${row.hint}</span>`}</div>
    <div class="share-bar" key=${row.label}>${row.parts.filter((p) => p.cents > 0).map((p) => html`<div key=${p.name} class=${`share ${p.color}`} style=${`flex:${p.cents / total} 1 0`} title=${`${p.name}: ${eur0(p.cents)}`}><div><span>${p.name}</span><strong>${eur0(p.cents)}</strong></div></div>`)}</div>`;
})}</div>`;

/** Füllstand eines Budgets. Der Strich zeigt, wie weit der Monat ist. */
export function Meter({ spent, limit, progress }) {
  const ratio = spent / limit;
  const state = ratio > 1 ? "critical" : ratio > Math.max(progress, 0.8) ? "warning" : "ok";
  return html`<div class=${`meter ${state}`} role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow=${Math.round(ratio * 100)}
      aria-label=${`${Math.round(ratio * 100)} % des Budgets verbraucht`}>
    <div class="meter-fill" style=${`width:${Math.max(0, Math.min(100, ratio * 100))}%`}></div>
    ${progress < 1 && html`<div class="meter-today" style=${`left:${progress * 100}%`} title="So weit ist der Monat"></div>`}
  </div>`;
}

export { signed };
