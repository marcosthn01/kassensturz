// SVG charts following the dataviz rules: thin marks, 4px rounded data ends, 2px lines,
// hairline grid, one axis, legend for 2+ series, hover tooltips, table view.

import { esc, html, raw } from "./dom.js";
import { eur, eurShort } from "./format.js";

const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)", "var(--series-7)", "var(--series-8)"];

/** Fixed colors for the spending groups that are big enough to get one; the rest is "Weitere". */
export const GROUP_COLORS = {
  wohnen: SERIES[0], lebensmittel: SERIES[1], essen: SERIES[2], mobilitaet: SERIES[3],
  shopping: SERIES[4], freizeit: SERIES[5], reisen: SERIES[6], versicherungen: SERIES[7],
};
export const OTHER_COLOR = "var(--series-other)";
export const seriesColor = (index) => SERIES[index % SERIES.length];

/** Only CSS variables and hex colors go into style and fill attributes. */
function safeColor(color) {
  const text = String(color ?? "");
  return /^var\(--[a-z0-9-]+\)$/.test(text) || /^#[0-9a-f]{3,8}$/i.test(text) ? text : OTHER_COLOR;
}

function niceStep(range, targetTicks) {
  const rough = range / Math.max(1, targetTicks);
  const power = Math.pow(10, Math.floor(Math.log10(Math.max(rough, 1e-9))));
  const unit = rough / power;
  const nice = unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 2.5 ? 2.5 : unit <= 5 ? 5 : 10;
  return nice * power;
}

function ticks(min, max, count = 4) {
  if (min === max) max = min + 100;
  const step = niceStep(max - min, count);
  const start = Math.floor(min / step) * step;
  const end = Math.ceil(max / step) * step;  // the top line is never below the largest value
  const out = [];
  for (let v = start; v <= end + step * 0.01; v += step) out.push(Math.round(v));
  return out;
}

function roundedTop(x, y, w, h, r, downward = false) {
  // Bar with a rounded data end (top for positive values), square at the baseline.
  r = Math.min(r, w / 2, Math.abs(h));
  if (h <= 0) return "";
  if (!downward) {
    return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  }
  return `M${x},${y}V${y + h - r}Q${x},${y + h} ${x + r},${y + h}H${x + w - r}Q${x + w},${y + h} ${x + w},${y + h - r}V${y}Z`;
}

function tooltip(container) {
  let tip = container.querySelector(".chart-tip");
  if (!tip) {
    tip = document.createElement("div");
    tip.className = "chart-tip hidden";
    container.append(tip);
  }
  return {
    show(content, x, y) {
      tip.innerHTML = String(content);
      tip.classList.remove("hidden");
      const box = container.getBoundingClientRect();
      const width = tip.offsetWidth;
      const left = Math.min(Math.max(4, x - width / 2), box.width - width - 4);
      tip.style.left = `${left}px`;
      tip.style.top = `${Math.max(0, y - tip.offsetHeight - 12)}px`;
    },
    hide() {
      tip.classList.add("hidden");
    },
  };
}

function observe(element, draw) {
  draw();
  if (!("ResizeObserver" in window)) return;
  let width = element.clientWidth;
  const observer = new ResizeObserver(() => {
    if (!element.isConnected) {
      observer.disconnect();
      return;
    }
    if (Math.abs(element.clientWidth - width) > 4) {
      width = element.clientWidth;
      draw();
    }
  });
  observer.observe(element);
}

/** Legend for two or more series: [{name, color, line}] */
export function legend(items) {
  return html`<div class="legend">${items.map(
    (item) => html`<span><i class="key ${item.line ? "line" : ""}" style="background:${raw(safeColor(item.color))}"></i>${item.name}</span>`,
  )}</div>`;
}

/**
 * Column chart. data: [{label, title, values: {seriesKey: cents}}], series: [{key, name, color}].
 * Options: height, selected (index), onSelect(index), format(cents).
 */
export function columnChart(element, { data, series, height = 200, selected = null, onSelect = null, format = eur }) {
  element.classList.add("chart");
  const draw = () => {
    const width = Math.max(260, element.clientWidth || 320);
    const pad = { top: 12, right: 6, bottom: 24, left: 52 };
    const innerW = width - pad.left - pad.right;
    const innerH = height - pad.top - pad.bottom;
    const allValues = data.flatMap((d) => series.map((s) => d.values[s.key] || 0));
    const max = Math.max(0, ...allValues);
    const min = Math.min(0, ...allValues);
    const tickValues = ticks(min, max, 4);
    const top = Math.max(...tickValues);
    const bottom = Math.min(...tickValues);
    const y = (v) => pad.top + innerH - ((v - bottom) / (top - bottom || 1)) * innerH;
    const band = innerW / data.length;
    const groupGap = Math.min(10, band * 0.25);
    const barW = Math.max(3, Math.min(24, (band - groupGap) / series.length - 2));
    const groupW = barW * series.length + 2 * (series.length - 1);
    let svg = "";
    for (const t of tickValues) {
      svg += `<line class="${t === 0 ? "axis-line" : "grid-line"}" x1="${pad.left}" x2="${width - pad.right}" y1="${y(t)}" y2="${y(t)}"/>`;
      svg += `<text class="tick-label" x="${pad.left - 8}" y="${y(t) + 4}" text-anchor="end">${esc(eurShort(t))}</text>`;
    }
    data.forEach((d, i) => {
      const x0 = pad.left + band * i + (band - groupW) / 2;
      if (selected === i) {
        svg += `<rect x="${pad.left + band * i + 1}" y="${pad.top}" width="${band - 2}" height="${innerH}" rx="6" fill="var(--surface-3)" opacity="0.7"/>`;
      }
      series.forEach((s, j) => {
        const value = d.values[s.key] || 0;
        const x = x0 + j * (barW + 2);
        const base = y(0);
        const h = Math.abs(y(value) - base);
        const path = value >= 0 ? roundedTop(x, base - h, barW, h, 4) : roundedTop(x, base, barW, h, 4, true);
        if (path) svg += `<path d="${path}" fill="${safeColor(s.color)}"/>`;
      });
      const step = Math.ceil(data.length / Math.max(1, Math.floor(innerW / 44)));
      // Counted from the last column, so the newest one always has its label and the gaps stay even.
      if ((data.length - 1 - i) % step === 0) {
        svg += `<text class="tick-label" x="${pad.left + band * i + band / 2}" y="${height - 6}" text-anchor="middle" ${selected === i ? 'style="font-weight:700;fill:var(--ink)"' : ""}>${esc(d.label)}</text>`;
      }
      svg += `<rect class="hit" data-i="${i}" x="${pad.left + band * i}" y="${pad.top}" width="${band}" height="${innerH + pad.bottom}"/>`;
    });
    element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Säulendiagramm">${svg}</svg>`;
    const tip = tooltip(element);
    element.querySelectorAll(".hit").forEach((hit) => {
      const i = Number(hit.dataset.i);
      const showTip = () => {
        const d = data[i];
        const rows = series.map((s) => `<div class="tip-row"><span><i class="key" style="background:${safeColor(s.color)}"></i> ${esc(s.name)}</span><span>${esc(format(d.values[s.key] || 0))}</span></div>`).join("");
        const extra = d.extra ? `<div class="tip-row faint"><span>${esc(d.extra)}</span></div>` : "";
        tip.show(`<div class="tip-title">${esc(d.title || d.label)}</div>${rows}${extra}`, pad.left + band * i + band / 2, y(Math.max(0, ...series.map((s) => d.values[s.key] || 0))));
      };
      hit.addEventListener("pointerenter", showTip);
      hit.addEventListener("pointerleave", () => tip.hide());
      if (onSelect) {
        hit.style.cursor = "pointer";
        hit.addEventListener("click", () => onSelect(i));
      }
    });
  };
  observe(element, draw);
}

/**
 * Line chart with an area wash. points: [{x: label/iso, y: cents, title}], options:
 * color, height, zero (draw the zero line strongly), markers: [{index, label}], format, xLabel(point).
 */
export function lineChart(element, { points, color: rawColor = "var(--line-series)", height = 180, zero = true, markers = [], format = eur, xLabel = (p) => p.x, threshold = null }) {
  element.classList.add("chart");
  const color = safeColor(rawColor);
  const draw = () => {
    if (!points.length) {
      element.innerHTML = "";
      return;
    }
    const width = Math.max(260, element.clientWidth || 320);
    const pad = { top: 14, right: 14, bottom: 24, left: 56 };
    const innerW = width - pad.left - pad.right;
    const innerH = height - pad.top - pad.bottom;
    const values = points.map((p) => p.y);
    let min = Math.min(...values);
    let max = Math.max(...values);
    if (zero) {
      min = Math.min(min, 0);
      max = Math.max(max, 0);
    }
    const tickValues = ticks(min, max, 4);
    const top = Math.max(...tickValues);
    const bottom = Math.min(...tickValues);
    const x = (i) => pad.left + (points.length === 1 ? innerW / 2 : (i / (points.length - 1)) * innerW);
    const y = (v) => pad.top + innerH - ((v - bottom) / (top - bottom || 1)) * innerH;
    let svg = "";
    for (const t of tickValues) {
      svg += `<line class="${t === 0 && zero ? "axis-line" : "grid-line"}" x1="${pad.left}" x2="${width - pad.right}" y1="${y(t)}" y2="${y(t)}"/>`;
      svg += `<text class="tick-label" x="${pad.left - 8}" y="${y(t) + 4}" text-anchor="end">${esc(eurShort(t))}</text>`;
    }
    const line = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.y).toFixed(1)}`).join("");
    const baseY = y(Math.max(bottom, Math.min(0, top)));
    svg += `<path d="${line}L${x(points.length - 1)},${baseY}L${x(0)},${baseY}Z" fill="${color}" opacity="0.1"/>`;
    if (threshold !== null && min < threshold) {
      // Part of the curve below the threshold, drawn in the critical status color.
      svg += `<clipPath id="below-${element.id || "c"}"><rect x="${pad.left}" y="${y(threshold)}" width="${innerW}" height="${Math.max(0, pad.top + innerH - y(threshold))}"/></clipPath>`;
    }
    svg += `<path d="${line}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    if (threshold !== null && min < threshold) {
      svg += `<path d="${line}" fill="none" stroke="var(--critical)" stroke-width="2" stroke-linejoin="round" clip-path="url(#below-${element.id || "c"})"/>`;
    }
    const labelCount = Math.max(2, Math.floor(innerW / 80));
    const step = Math.max(1, Math.ceil(points.length / labelCount));
    points.forEach((p, i) => {
      const fromEnd = points.length - 1 - i;
      if (fromEnd % step === 0) {
        const anchor = i === 0 ? "start" : fromEnd === 0 ? "end" : "middle";
        svg += `<text class="tick-label" x="${x(i)}" y="${height - 6}" text-anchor="${anchor}">${esc(xLabel(p, i))}</text>`;
      }
    });
    for (const marker of markers) {
      const p = points[marker.index];
      if (!p) continue;
      svg += `<circle cx="${x(marker.index)}" cy="${y(p.y)}" r="4" fill="${color}" stroke="var(--chart-surface)" stroke-width="2"/>`;
      if (marker.label) {
        // Beside the point, on the side the line is not heading to, so the line never crosses the text.
        const next = points[marker.index + 1];
        const rising = next && next.y > p.y;
        const nearRight = x(marker.index) > width - 70;
        const left = rising || nearRight;
        const tx = x(marker.index) + (left ? -7 : 7);
        svg += `<text class="label" x="${tx}" y="${y(p.y) + 4}" text-anchor="${left ? "end" : "start"}">${esc(marker.label)}</text>`;
      }
    }
    const last = points.length - 1;
    svg += `<circle cx="${x(last)}" cy="${y(points[last].y)}" r="4.5" fill="${color}" stroke="var(--chart-surface)" stroke-width="2"/>`;
    svg += `<line class="crosshair hidden" x1="0" x2="0" y1="${pad.top}" y2="${pad.top + innerH}"/>`;
    svg += `<circle class="cross-dot hidden" r="4.5" fill="${color}" stroke="var(--chart-surface)" stroke-width="2"/>`;
    svg += `<rect class="hit" x="${pad.left}" y="0" width="${innerW}" height="${height}"/>`;
    element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Verlaufsdiagramm">${svg}</svg>`;
    const tip = tooltip(element);
    const svgEl = element.querySelector("svg");
    const hit = element.querySelector(".hit");
    const cross = element.querySelector(".crosshair");
    const dot = element.querySelector(".cross-dot");
    const move = (event) => {
      const box = svgEl.getBoundingClientRect();
      const px = ((event.clientX - box.left) / box.width) * width;
      const i = Math.max(0, Math.min(points.length - 1, Math.round(((px - pad.left) / innerW) * (points.length - 1))));
      const p = points[i];
      cross.setAttribute("x1", x(i));
      cross.setAttribute("x2", x(i));
      cross.classList.remove("hidden");
      dot.setAttribute("cx", x(i));
      dot.setAttribute("cy", y(p.y));
      dot.classList.remove("hidden");
      const scale = box.width / width;
      tip.show(`<div class="tip-title">${esc(p.title || xLabel(p, i))}</div><div class="tip-row"><span>${esc(p.label || "Stand")}</span><span>${esc(format(p.y))}</span></div>${p.note ? `<div class="faint">${esc(p.note)}</div>` : ""}`, x(i) * scale, y(p.y) * scale);
    };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerdown", move);
    hit.addEventListener("pointerleave", () => {
      tip.hide();
      cross.classList.add("hidden");
      dot.classList.add("hidden");
    });
  };
  observe(element, draw);
}

/** One whole split into parts: parts [{name, value, color}] -> html (with legend). */
export function segmentedBar(parts, { legendItems = true } = {}) {
  const total = parts.reduce((sum, p) => sum + Math.max(0, p.value), 0) || 1;
  const visible = parts.filter((p) => p.value > 0);
  return html`
    <div class="segbar" role="img" aria-label="${visible.map((p) => `${p.name} ${Math.round((p.value / total) * 100)} %`).join(", ")}">
      ${visible.map((p) => html`<span style="width:${((p.value / total) * 100).toFixed(2)}%;background:${raw(safeColor(p.color))}" title="${p.name}: ${eur(p.value)}"></span>`)}
    </div>
    ${legendItems ? legend(visible.map((p) => ({ name: `${p.name} ${Math.round((p.value / total) * 100)} %`, color: p.color }))) : ""}`;
}

/** Collapsible table view for a chart: rows = [[cell, …]], headers = [..]; numeric columns right-aligned. */
export function tableView(headers, rows, numeric = []) {
  return html`<details class="table-toggle"><summary class="muted">Als Tabelle anzeigen</summary>
    <table class="data mt-1"><thead><tr>${headers.map((h, i) => html`<th class="${numeric.includes(i) ? "r" : ""}">${h}</th>`)}</tr></thead>
    <tbody>${rows.map((row) => html`<tr>${row.map((cell, i) => html`<td class="${numeric.includes(i) ? "r" : ""}">${cell}</td>`)}</tr>`)}</tbody></table></details>`;
}

/** Budget/progress meter: ratio 0..1+, state ok|warn|over. tickRatio marks "today" within the period. */
export function meter(ratio, state = "ok", tickRatio = null) {
  const width = Math.max(0, Math.min(1, ratio)) * 100;
  return html`<div class="meter ${state === "ok" ? "" : state}" role="progressbar" aria-valuenow="${Math.round(ratio * 100)}" aria-valuemin="0" aria-valuemax="100">
    <span style="width:${width.toFixed(1)}%"></span>${tickRatio !== null ? html`<i class="tick" style="left:${(Math.min(1, tickRatio) * 100).toFixed(1)}%"></i>` : ""}</div>`;
}
