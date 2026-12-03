// Charts following the dataviz rules (design-spec §4.13): one hue per job, 2 px lines, 8 px
// markers with a 2 px surface ring, columns <= 24 px with a 4 px rounded data end and a square
// base, solid 1 px hairlines, at most one (right-hand) axis, selective direct labels, a
// crosshair/tooltip layer, keyboard access, an answer sentence as aria-label and a table view.
// Labels and values in tooltips are written with textContent (they can come from bank data).

import { esc, html, icon, raw } from "./dom.js";
import { dateShortDE, eur, eurAxis, eurWhole, parseISO, sentence, todayISO, weekdayShort } from "./format.js";

const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)", "var(--series-7)", "var(--series-8)"];
const CATEGORY_KEYS = ["wohnen", "lebensmittel", "essen", "mobilitaet", "shopping", "freizeit", "reisen", "versicherungen"];

/** compat: fixed colours of the eight slotted spending groups. */
export const GROUP_COLORS = Object.fromEntries(CATEGORY_KEYS.map((key, i) => [key, SERIES[i]]));
export const OTHER_COLOR = "var(--series-other)";
export const seriesColor = (index) => SERIES[index % SERIES.length];
/** Category identity colour token: "var(--cat-wohnen)", else "var(--cat-other)". */
export const groupColor = (key) => (CATEGORY_KEYS.includes(key) ? `var(--cat-${key})` : "var(--cat-other)");

/** Only CSS variables and hex colours go into style and fill attributes. */
function safeColor(color, fallback = OTHER_COLOR) {
  const text = String(color ?? "");
  return /^var\(--[a-z0-9-]+\)$/.test(text) || /^#[0-9a-f]{3,8}$/i.test(text) ? text : fallback;
}

const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const fmt = (n) => (Math.round(n * 10) / 10).toString();

function niceStep(range, targetTicks) {
  const rough = range / Math.max(1, targetTicks);
  const power = Math.pow(10, Math.floor(Math.log10(Math.max(rough, 1e-9))));
  const unit = rough / power;
  const nice = unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 2.5 ? 2.5 : unit <= 5 ? 5 : 10;
  return nice * power;
}

/** The smallest „nice" value ≥ value (> 0): 1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8 × 10^k – a tight axis top. */
const NICE_LADDER = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
function niceCeil(value) {
  if (!(value > 0)) return 0;
  const power = Math.pow(10, Math.floor(Math.log10(value)));
  const unit = value / power;
  const nice = NICE_LADDER.find((n) => n >= unit - 1e-9) ?? 10;
  return Math.round(nice * power);
}

/** Nice ticks covering [min, max] (cents): 3–4 values, whole euros, steps of 1/2/2,5/5 × 10^n. */
function niceTicks(min, max, count = 3) {
  if (!(max > min)) max = min + 10000;
  const step = Math.max(100, niceStep(max - min, count));
  const ticks = (size) => {
    const out = [];
    const end = Math.ceil(max / size) * size;
    for (let v = Math.floor(min / size) * size; v <= end + size * 0.01; v += size) out.push(Math.round(v));
    return out;
  };
  const out = ticks(step);
  // In „Tsd. €" a 2,5 step gives „22,5 / 27,5": take the 5 step then, „20 / 25 / 30 Tsd. €" (W48).
  const power = Math.pow(10, Math.floor(Math.log10(step)));
  const halfStep = Math.abs(step / power - 2.5) < 1e-9;
  if (halfStep && out.some((t) => Math.abs(t) >= 1000000) && out.some((t) => t % 100000 !== 0)) return ticks(step * 2);
  return out;
}

/**
 * One unit per axis (W48): once the largest tick reaches 10.000 €, every tick reads „Tsd. €", from 1 Mio. €
 * „Mio. €", from 1 Mrd. € „Mrd. €" (with one decimal only when a tick needs it), else whole euros. The zero
 * line always reads „0 €" (QA-05). → (cents) => label
 */
function axisFormat(ticks) {
  const top = Math.max(0, ...ticks.map((t) => Math.abs(t)));
  if (top < 1000000) return (t) => eurAxis(t);
  const [size, word] = top >= 1e11 ? [1e11, "Mrd."] : top >= 1e8 ? [1e8, "Mio."] : [1e5, "Tsd."];
  const decimals = ticks.some((t) => Math.round(Math.abs(t) / (size / 1000)) % 1000 !== 0) ? 1 : 0;
  const number = new Intl.NumberFormat("de-DE", { minimumFractionDigits: 0, maximumFractionDigits: decimals });
  return (t) => (Math.abs(t) < size / 2000 ? "0\u00a0€" : `${t < 0 ? "\u2212" : ""}${number.format(Math.abs(t) / size)}\u00a0${word}\u00a0€`);
}

function rootFontPx() {
  return parseFloat(getComputedStyle(document.documentElement).fontSize) || 17;
}

/** Estimated width of caption text (12 px at the default size) – enough to size the axis band. */
function captionWidth(text) {
  return String(text).length * rootFontPx() * 0.706 * 0.56;
}

/** Redraw on width changes; survives being drawn while detached or hidden. */
function observe(element, draw) {
  draw();
  if (!("ResizeObserver" in window)) return;
  let width = element.clientWidth;
  let seen = element.isConnected;
  const observer = new ResizeObserver(() => {
    if (!element.isConnected) {
      if (seen) observer.disconnect();
      return;
    }
    seen = true;
    if (Math.abs(element.clientWidth - width) > 1) {
      width = element.clientWidth;
      draw();
    }
  });
  observer.observe(element);
}

/** One floating tooltip per chart; content built with textContent. */
function tooltip(container) {
  let tip = container.querySelector(".chart-tip");
  if (!tip) {
    tip = document.createElement("div");
    tip.className = "chart-tip";
    tip.hidden = true;
    tip.setAttribute("aria-hidden", "true");
    container.append(tip);
  }
  return {
    /** rows: [{value, label, key, muted}] – the first line is the value (strong), then the label. */
    show({ value, label, rows = [] }, x, y) {
      tip.replaceChildren();
      if (value !== undefined) {
        const v = document.createElement("div");
        v.className = "tip-value";
        v.textContent = value;
        tip.append(v);
      }
      if (label) {
        const l = document.createElement("div");
        l.className = "tip-label";
        l.textContent = label;
        tip.append(l);
      }
      for (const r of rows) {
        const line = document.createElement("div");
        line.className = `tip-row${r.muted ? " muted" : ""}`;
        const name = document.createElement("span");
        if (r.key) {
          const key = document.createElement("i");
          key.className = "tip-key";
          key.style.background = safeColor(r.key);
          name.append(key);
        }
        name.append(document.createTextNode(r.name ?? ""));
        line.append(name);
        if (r.value !== undefined) {
          const val = document.createElement("span");
          val.className = "tip-num";
          val.textContent = r.value;
          line.append(val);
        }
        tip.append(line);
      }
      tip.hidden = false;
      const box = container.getBoundingClientRect();
      const w = tip.offsetWidth;
      const h = tip.offsetHeight;
      const left = Math.min(Math.max(0, x - w / 2), Math.max(0, box.width - w));
      const top = y - h - 14 < -8 ? y + 14 : y - h - 14;
      tip.style.left = `${left}px`;
      tip.style.top = `${top}px`;
    },
    hide() {
      tip.hidden = true;
    },
  };
}

/** Hidden polite live region for keyboard scrubbing. */
function liveRegion(container) {
  let live = container.querySelector(".chart-live");
  if (!live) {
    live = document.createElement("div");
    live.className = "chart-live sr-only";
    live.setAttribute("aria-live", "polite");
    container.append(live);
  }
  return live;
}

function roundedTop(x, y, w, h, r) {
  if (h <= 0) return "";
  r = Math.min(r, w / 2, h);
  return `M${fmt(x)},${fmt(y + h)}V${fmt(y + r)}Q${fmt(x)},${fmt(y)} ${fmt(x + r)},${fmt(y)}H${fmt(x + w - r)}Q${fmt(x + w)},${fmt(y)} ${fmt(x + w)},${fmt(y + r)}V${fmt(y + h)}Z`;
}

function roundedBottom(x, y, w, h, r) {
  if (h <= 0) return "";
  r = Math.min(r, w / 2, h);
  return `M${fmt(x)},${fmt(y)}V${fmt(y + h - r)}Q${fmt(x)},${fmt(y + h)} ${fmt(x + r)},${fmt(y + h)}H${fmt(x + w - r)}Q${fmt(x + w)},${fmt(y + h)} ${fmt(x + w)},${fmt(y + h - r)}V${fmt(y)}Z`;
}

// Text inside a chart is never read on its own: the group's name (line charts) or the hit areas (columns)
// carry the words, so every label is aria-hidden (W15).
const textEl = (cls, x, y, anchor, text, extra = "") => `<text class="${cls}" x="${fmt(x)}" y="${fmt(y)}" text-anchor="${anchor}" aria-hidden="true"${extra}>${esc(text)}</text>`;

/** compat: „am 2. Jan." + „." → „am 2. Jan." (never „Jan.."): one sentence end, now in format.js (PH-08). */
export { sentence };

/** Estimated box of a caption at (x, y) (baseline), about 12 px high. */
function textBox(x, y, text, anchor, bold = false) {
  const w = captionWidth(text) * (bold ? 1.08 : 1);
  const left = anchor === "start" ? x : anchor === "end" ? x - w : x - w / 2;
  return { left, right: left + w, top: y - 10, bottom: y + 3 };
}

const overlaps = (a, b, gap = 2) => a.left < b.right + gap && b.left < a.right + gap && a.top < b.bottom + gap && b.top < a.bottom + gap;

// ---------------------------------------------------------------------------- line chart

const AXIS_DAY = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" });
const AXIS_DAY_YEAR = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short", year: "numeric" });
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Axis date „30. Jan." – without the year, so three labels fit a phone. Only when the range crosses a
 * year boundary does the last label carry the year („31. März 2027"); a first point today reads „heute".
 */
function defaultXLabel(point, index, { last = false, crossesYear = false } = {}) {
  if (index === 0 && point.x === todayISO()) return "heute";
  if (!ISO_DAY.test(String(point.x || ""))) return point.label || point.title || String(point.x ?? "");
  return (last && crossesYear ? AXIS_DAY_YEAR : AXIS_DAY).format(parseISO(point.x));
}

function scrubText(point, format) {
  const day = /^\d{4}-\d{2}-\d{2}/.test(point.x) ? `${weekdayShort(point.x)}, ${dateShortDE(point.x)}` : point.title || point.x;
  return `${day}: ${format(point.y)}`;
}

/**
 * Line chart for a single magnitude series (balance). lineChart(el, opts):
 *   points [{x: "2026-12-10", y: cents, events: [{name, amount}], title, label, note}]
 *   height (96 compact, 140, 200), axis "right" | "none", markers [{index, label}] (<= 3),
 *   threshold {value, label} (compat: a number), format, onScrub(point|null, index), onTap(),
 *   ariaLabel (the answer sentence), xLabel(point, i) (compat), zero (compat: include 0).
 * Compact mode (axis "none"): no ticks or labels inside the SVG and no area fill (a drop does not read
 * as a cliff); the marker labels become one left-aligned caption below the chart, in time order, joined
 * by „ · ", each part on one line, wrapping between the parts.
 * Marker labels of the detail chart never cross the line: each tries its place, the other side, above the
 * line's highest point under it and the left side, and takes the first that is free (W15).
 */
export function lineChart(element, options = {}) {
  const {
    points = [], height = 180, markers = [], format = eur, onScrub = null, onTap = null, ariaLabel = "", zero = false,
  } = options;
  const years = points.filter((p) => ISO_DAY.test(String(p?.x || ""))).map((p) => p.x.slice(0, 4));
  const crossesYear = years.length > 1 && years[0] !== years[years.length - 1];
  const xLabel = typeof options.xLabel === "function"
    ? options.xLabel
    : (point, index) => defaultXLabel(point, index, { last: index === points.length - 1, crossesYear });
  const axis = options.axis || (height <= 110 ? "none" : "right");
  const compact = axis === "none";
  let threshold = options.threshold;
  if (isNum(threshold)) threshold = { value: threshold, label: threshold === 0 ? "0 €" : eurWhole(threshold) };
  if (threshold && !isNum(threshold.value)) threshold = null;
  const color = safeColor(options.color, "var(--chart-line)");
  element.classList.add("chart", "line-chart");
  element.classList.toggle("compact", compact);
  if (!element.hasAttribute("tabindex") && points.length) element.tabIndex = 0;
  element.setAttribute("aria-label", ariaLabel || "Verlauf");
  element.setAttribute("role", "group");
  if (!element.getAttribute("aria-roledescription")) element.setAttribute("aria-roledescription", "Diagramm");

  const state = { index: null };

  const draw = () => {
    if (!points.length) {
      element.replaceChildren();
      return;
    }
    const width = Math.max(240, element.clientWidth || 320);
    const values = points.map((p) => p.y);
    let min = Math.min(...values);
    let max = Math.max(...values);
    const range = Math.max(1, max - min);
    if (threshold && threshold.value >= min - range * 0.1 && threshold.value <= max + range * 0.1) {
      min = Math.min(min, threshold.value);
      max = Math.max(max, threshold.value);
    }
    if (zero || (min > 0 && min - range * 0.1 <= 0) || (max < 0 && max + range * 0.1 >= 0)) {
      min = Math.min(min, 0);
      max = Math.max(max, 0);
    }
    let ticksY = [];
    let lo;
    let hi;
    if (compact) {
      const pad = Math.max(1, (max - min) * 0.12);
      lo = min - pad;
      hi = max + pad;
    } else {
      ticksY = niceTicks(min, max, 3);
      lo = Math.min(...ticksY);
      hi = Math.max(...ticksY);
    }
    const tickText = axisFormat(ticksY);
    const band = compact ? 0 : Math.min(Math.round(width * 0.4), Math.max(44, Math.max(...ticksY.map((t) => captionWidth(tickText(t)))) + 10));
    const xBand = compact ? 0 : 22;
    const top = compact ? 6 : 10;
    const plotW = width - band - (compact ? 0 : 6);
    const plotH = height - top - xBand - (compact ? 6 : 4);
    const x = (i) => (points.length === 1 ? plotW / 2 : 4 + (i / (points.length - 1)) * (plotW - 8));
    const y = (v) => top + plotH - ((v - lo) / (hi - lo || 1)) * plotH;
    let svg = "";
    if (!compact) {
      for (const t of ticksY) {
        const ty = y(t);
        svg += `<line class="${t === 0 ? "axis-line" : "grid-line"}" x1="0" x2="${fmt(plotW)}" y1="${fmt(ty)}" y2="${fmt(ty)}"/>`;
        svg += textEl("tick-label", width, ty + 4, "end", tickText(t));
      }
    } else if (lo < 0 && hi > 0) {
      svg += `<line class="axis-line" x1="0" x2="${fmt(plotW)}" y1="${fmt(y(0))}" y2="${fmt(y(0))}"/>`;
    }
    const line = points.map((p, i) => `${i ? "L" : "M"}${fmt(x(i))},${fmt(y(p.y))}`).join("");
    const baseY = top + plotH;
    // The fill hangs from the 0 € line when the domain crosses zero (FR4-07), else from the plot's bottom.
    const areaY = lo < 0 && hi > 0 ? Math.min(baseY, Math.max(top, y(0))) : baseY;
    if (!compact) svg += `<path class="area" d="${line}L${fmt(x(points.length - 1))},${fmt(areaY)}L${fmt(x(0))},${fmt(areaY)}Z" fill="${color}"/>`;
    /** The line's y at plot x (linear between points). */
    const lineY = (px) => {
      if (points.length === 1) return y(points[0].y);
      const t = Math.max(0, Math.min(points.length - 1, ((px - 4) / Math.max(1, plotW - 8)) * (points.length - 1)));
      const i = Math.min(points.length - 2, Math.floor(t));
      return y(points[i].y) + (y(points[i + 1].y) - y(points[i].y)) * (t - i);
    };
    /** Does the line pass through the box (sampled every 2 px)? */
    const crossesLine = (box) => {
      for (let px = Math.max(0, box.left - 2); px <= Math.min(plotW, box.right + 2); px += 2) {
        const ly = lineY(px);
        if (ly > box.top - 3 && ly < box.bottom + 3) return true;
      }
      return false;
    };
    const placed = [];
    // The threshold is drawn only when it lies inside the domain (it is included when the data
    // comes within 10 % of it); far away it would only squash the line.
    if (threshold && threshold.value >= lo && threshold.value <= hi) {
      const ty = y(threshold.value);
      svg += `<line class="threshold" x1="0" x2="${fmt(plotW)}" y1="${fmt(ty)}" y2="${fmt(ty)}"/>`;
      if (!compact && threshold.label) svg += textEl("mark-label", plotW - 2, ty - 5, "end", threshold.label);
    }
    svg += `<path class="series-line" d="${line}" stroke="${color}"/>`;
    const captions = [];
    for (const marker of markers.slice(0, 3)) {
      const p = points[marker.index];
      if (!p) continue;
      const mx = x(marker.index);
      const my = y(p.y);
      svg += `<circle class="marker" cx="${fmt(mx)}" cy="${fmt(my)}" r="4" fill="${color}"/>`;
      if (!marker.label) continue;
      if (compact) {
        captions.push(marker);
        continue;
      }
      // On the side the line is not on: below a local low, above a local high; at the ends
      // opposite to where the line comes from. Always inside the plot.
      const prev = points[marker.index - 1];
      const next = points[marker.index + 1];
      const around = [prev, next].filter(Boolean).map((q) => q.y);
      const lineAbove = around.length ? around.reduce((a, b) => a + b, 0) / around.length > p.y : false;
      const nearRight = mx > plotW - 90;
      const nearLeft = mx < 90;
      const anchor = nearRight ? "end" : nearLeft ? "start" : "middle";
      let below = lineAbove;
      if (below && my + 20 > baseY) below = false;
      if (!below && my - 12 < top + 8) below = true;
      const clampY = (v) => Math.min(baseY - 3, Math.max(top + 10, v));
      const lx = anchor === "end" ? mx - 6 : anchor === "start" ? mx + 6 : mx;
      const first = { x: lx, y: clampY(below ? my + 20 : my - 10), anchor };
      const w = captionWidth(marker.label);
      const spanLeft = anchor === "end" ? lx - w : anchor === "start" ? lx : lx - w / 2;
      let highest = Infinity;
      for (let px = Math.max(0, spanLeft); px <= Math.min(plotW, spanLeft + w); px += 2) highest = Math.min(highest, lineY(px));
      const candidates = [
        first,
        { x: lx, y: clampY(below ? my - 10 : my + 20), anchor },
        { x: lx, y: clampY(highest - 8), anchor },
        { x: mx - 10, y: clampY(my + 4), anchor: "end" },
        { x: mx - 10, y: clampY(my - 10), anchor: "end" },
      ];
      const free = (c) => {
        const box = textBox(c.x, c.y, marker.label, c.anchor);
        return box.left >= -2 && box.right <= plotW + 2 && !crossesLine(box) && !placed.some((b) => overlaps(b, box, 4));
      };
      const spot = candidates.find(free) || first;
      placed.push(textBox(spot.x, spot.y, marker.label, spot.anchor));
      svg += textEl("mark-label", spot.x, spot.y, spot.anchor, marker.label);
    }
    if (!compact) {
      // First, middle and last date; the middle one is left out when it would touch a neighbour.
      const idx = [...new Set([0, Math.round((points.length - 1) / 2), points.length - 1])];
      const labels = idx.map((i, n) => {
        const anchor = n === 0 ? "start" : n === idx.length - 1 ? "end" : "middle";
        const text = String(xLabel(points[i], i) ?? "");
        const lx = x(i) + (anchor === "start" ? -4 : anchor === "end" ? 4 : 0);
        const w = captionWidth(text);
        const left = anchor === "start" ? lx : anchor === "end" ? lx - w : lx - w / 2;
        return { anchor, text, lx, left, right: left + w };
      });
      let kept = labels.length === 3 && (labels[1].left < labels[0].right + 8 || labels[1].right > labels[2].left - 8)
        ? [labels[0], labels[2]] : labels;
      // At large text the last date („heute") would run into the lowest € label: leave the date out then (PH-04).
      // Both boxes are estimated with captionWidth and the caption's size (12 px at the default text size).
      const size = rootFontPx() * 0.706;
      const capBox = (bx, by, text, anchor) => {
        const w = captionWidth(text);
        const left = anchor === "start" ? bx : anchor === "end" ? bx - w : bx - w / 2;
        return { left, right: left + w, top: by - size * 0.8, bottom: by + size * 0.25 };
      };
      const lowest = Math.min(...ticksY);
      const lowBox = capBox(width, y(lowest) + 4, tickText(lowest), "end");
      const lastLabel = kept[kept.length - 1];
      if (kept.length > 1 && overlaps(capBox(lastLabel.lx, height - 6, lastLabel.text, lastLabel.anchor), lowBox)) kept = kept.slice(0, -1);
      for (const l of kept) svg += textEl("tick-label x", l.lx, height - 6, l.anchor, l.text);
    }
    svg += `<line class="crosshair" x1="0" x2="0" y1="${fmt(top)}" y2="${fmt(baseY)}" visibility="hidden"/>`;
    svg += `<circle class="cross-dot" r="4" fill="${color}" visibility="hidden"/>`;
    svg += `<rect class="hit" x="0" y="0" width="${fmt(plotW)}" height="${height}"/>`;
    // One left-aligned line in time order, so the captions never read like the ends of an axis. Each part
    // stays on one line; the caption wraps between parts (W15). The group's name already says it all.
    const captionParts = [...captions].sort((a, b) => a.index - b.index).map((c) => `<span class="cap">${esc(c.label)}</span>`);
    const captionHtml = compact && captions.length
      ? `<div class="chart-captions" aria-hidden="true">${captionParts.join('<span class="cap-sep"> · </span>')}</div>`
      : "";
    // The group carries the name (aria-label above); the drawing itself is hidden from screen readers.
    element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" aria-hidden="true" focusable="false" preserveAspectRatio="none">${svg}</svg>${captionHtml}`;
    const svgEl = element.querySelector("svg");
    const cross = element.querySelector(".crosshair");
    const dot = element.querySelector(".cross-dot");
    const tip = compact ? null : tooltip(element);
    const live = liveRegion(element);

    const showAt = (i, { announce = false } = {}) => {
      i = Math.max(0, Math.min(points.length - 1, i));
      state.index = i;
      const p = points[i];
      cross.setAttribute("x1", fmt(x(i)));
      cross.setAttribute("x2", fmt(x(i)));
      cross.setAttribute("visibility", "visible");
      dot.setAttribute("cx", fmt(x(i)));
      dot.setAttribute("cy", fmt(y(p.y)));
      dot.setAttribute("visibility", "visible");
      if (tip) {
        const events = Array.isArray(p.events) ? p.events : [];
        const rows = events.slice(0, 3).map((e) => ({ name: e.name, value: eur(e.amount, { sign: true }) }));
        if (events.length > 3) rows.push({ name: `+${events.length - 3} weitere`, muted: true });
        if (!events.length && p.note) rows.push({ name: p.note, muted: true });
        const scale = svgEl.getBoundingClientRect().width / width || 1;
        const day = /^\d{4}-\d{2}-\d{2}/.test(p.x) ? `${weekdayShort(p.x)}, ${dateShortDE(p.x)}` : "";
        tip.show({ value: format(p.y), label: p.title || day || xLabel(p, i), rows }, x(i) * scale, y(p.y) * scale);
      }
      onScrub?.(p, i);
      if (announce) live.textContent = scrubText(p, format);
    };
    const hide = () => {
      state.index = null;
      cross.setAttribute("visibility", "hidden");
      dot.setAttribute("visibility", "hidden");
      tip?.hide();
      onScrub?.(null, -1);
    };
    const indexAt = (clientX) => {
      const box = svgEl.getBoundingClientRect();
      const px = ((clientX - box.left) / box.width) * width;
      return Math.round(((px - 4) / Math.max(1, plotW - 8)) * (points.length - 1));
    };
    const hit = element.querySelector(".hit");
    let press = null;
    hit.addEventListener("pointerdown", (event) => {
      press = { x: event.clientX, y: event.clientY, t: performance.now(), id: event.pointerId, scrub: event.pointerType === "mouse", moved: false };
      if (event.pointerType !== "mouse") {
        press.timer = setTimeout(() => {
          if (press && !press.cancel) {
            press.scrub = true;
            showAt(indexAt(press.x));
          }
        }, 120);
      }
    });
    hit.addEventListener("pointermove", (event) => {
      if (event.pointerType === "mouse" && !press) {
        showAt(indexAt(event.clientX));
        return;
      }
      if (!press || event.pointerId !== press.id) return;
      const dx = Math.abs(event.clientX - press.x);
      const dy = Math.abs(event.clientY - press.y);
      if (dx > 8 || dy > 8) press.moved = true;
      if (!press.scrub && dx > 8) press.scrub = true;
      if (!press.scrub && dy > 8) {
        press.cancel = true;
        clearTimeout(press.timer);
      }
      if (press.scrub) {
        hit.setPointerCapture?.(event.pointerId);
        showAt(indexAt(event.clientX));
      }
    });
    const release = (event) => {
      if (!press || (event && event.pointerId !== press.id)) return;
      clearTimeout(press.timer);
      const tap = !press.moved && performance.now() - press.t < 250;
      const mouse = event?.pointerType === "mouse";
      press = null;
      if (!mouse) hide();
      if (tap && event?.type === "pointerup") onTap?.();
    };
    hit.addEventListener("pointerup", release);
    hit.addEventListener("pointercancel", (event) => {
      if (press) clearTimeout(press.timer);
      press = null;
      if (event.pointerType !== "mouse") hide();
    });
    hit.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "mouse") hide();
    });
    // The keyboard handler (installed once per element) always talks to the latest drawing.
    element._ksChart = { state, count: points.length, showAt, hide, onTap };
    if (state.index !== null) showAt(state.index);
  };

  if (!element.dataset.chartKeys) {
    element.dataset.chartKeys = "1";
    element.addEventListener("keydown", (event) => {
      const chart = element._ksChart;
      if (!chart || !chart.count) return;
      const last = chart.count - 1;
      let i = chart.state.index ?? -1;
      if (event.key === "ArrowRight") i = Math.min(last, i + 1);
      else if (event.key === "ArrowLeft") i = i < 0 ? 0 : Math.max(0, i - 1);
      else if (event.key === "Home") i = 0;
      else if (event.key === "End") i = last;
      else if (event.key === "Escape") {
        if (chart.state.index !== null) {
          event.preventDefault();
          chart.hide();
        }
        return;
      } else if (event.key === "Enter" && chart.onTap) {
        chart.onTap();
        return;
      } else return;
      event.preventDefault();
      chart.showAt(i, { announce: true });
    });
    element.addEventListener("blur", () => {
      const chart = element._ksChart;
      if (chart && chart.state.index !== null) chart.hide();
    });
  }
  observe(element, draw);
}

// ---------------------------------------------------------------------------- column chart

/**
 * Single-series emphasis columns (§4.13). columnChart(el, opts):
 *   data [{label: "Nov.", title, value, rows: [{name, value}], running}], selected, onSelect(i),
 *   average {value, label}, height (160), format, ariaLabel.
 * compat: the old multi-series form {data: [{label, title, values: {key: cents}, extra}],
 *   series: [{key, name, color}]} still renders (one series → emphasis form; two or more →
 *   grouped columns with a legend).
 */
export function columnChart(element, options = {}) {
  const { series } = options;
  if (Array.isArray(series) && series.length > 1) return groupedColumns(element, options);
  const key = Array.isArray(series) && series.length === 1 ? series[0].key : null;
  const data = (options.data || []).map((d) => ({
    ...d,
    value: key ? Number(d.values?.[key]) || 0 : Number(d.value) || 0,
    rows: d.rows || (key ? [{ name: series[0].name, value: Number(d.values?.[key]) || 0 }] : []),
    note: d.extra || d.note,
  }));
  const { selected = null, onSelect = null, average = null, height = 160, format = eur } = options;
  const ariaLabel = options.ariaLabel || (selected !== null && data[selected] ? `${data[selected].title || data[selected].label}: ${eurWhole(data[selected].value)}` : "Säulendiagramm");
  element.classList.add("chart", "column-chart");
  element.setAttribute("role", "group");
  element.setAttribute("aria-label", ariaLabel);

  const draw = () => {
    if (!data.length) {
      element.replaceChildren();
      return;
    }
    const width = Math.max(240, element.clientWidth || 320);
    const maxValue = Math.max(0, ...data.map((d) => d.value), average && isNum(average.value) ? average.value : 0);
    const minValue = Math.min(0, ...data.map((d) => d.value), average && isNum(average.value) ? average.value : 0);
    // A tight, round top (4.066 € → 5.000 €, not 6.000 €), so the columns use the height.
    const topValue = maxValue > 0 ? niceCeil(maxValue) : minValue < 0 ? 0 : 10000;
    const bottomValue = minValue < 0 ? -niceCeil(-minValue) : 0;
    const tickText = axisFormat([bottomValue, topValue]);
    const band = Math.min(Math.round(width * 0.4), Math.max(40, captionWidth(tickText(topValue)) + 8));
    const labelBand = 22;
    const top = 20;
    const plotW = width - band;
    const plotH = height - top - labelBand;
    const y = (v) => top + plotH - ((v - bottomValue) / (topValue - bottomValue || 1)) * plotH;
    const slot = plotW / data.length;
    const colW = Math.max(6, Math.min(24, slot * 0.42, 20 * Math.max(1, slot / 53)));
    let svg = "";
    for (const t of [bottomValue, topValue].filter((v, i, a) => a.indexOf(v) === i)) {
      svg += `<line class="${t === 0 ? "axis-line" : "grid-line"}" x1="0" x2="${fmt(plotW)}" y1="${fmt(y(t))}" y2="${fmt(y(t))}"/>`;
      svg += textEl("tick-label", width, y(t) + 4, "end", tickText(t));
    }
    if (bottomValue < 0) svg += `<line class="axis-line" x1="0" x2="${fmt(plotW)}" y1="${fmt(y(0))}" y2="${fmt(y(0))}"/>`;
    let valueLabel = null;
    const bars = [];
    data.forEach((d, i) => {
      const cx = slot * i + slot / 2;
      const base = y(0);
      const h = Math.abs(y(d.value) - base);
      bars.push({ left: cx - colW / 2, right: cx + colW / 2, top: d.value >= 0 ? base - h : base, bottom: d.value >= 0 ? base : base + h });
      const path = d.value >= 0 ? roundedTop(cx - colW / 2, base - h, colW, h, 4) : roundedBottom(cx - colW / 2, base, colW, h, 4);
      const isSel = selected === i;
      if (path) svg += `<path class="col ${isSel ? "sel" : ""}" d="${path}"/>`;
      if (isSel) valueLabel = { x: cx, y: (d.value >= 0 ? base - h : base) - 6, text: eurWhole(d.value) };
      svg += textEl(`tick-label x ${isSel ? "sel" : ""}`, cx, height - 6, "middle", d.label);
    });
    // Text boxes (estimated): a caption is about 12 px high, its baseline 3 px above the bottom.
    const labelBox = textBox;
    const touches = (a, b) => a.left < b.right + 4 && b.left < a.right + 4 && a.top < b.bottom + 2 && b.top < a.bottom + 2;
    let avgLabel = null;
    if (average && isNum(average.value)) {
      // The Ø line lies under the selected column's value label …
      const ay = y(average.value);
      svg += `<line class="avg-line" x1="0" x2="${fmt(plotW)}" y1="${fmt(ay)}" y2="${fmt(ay)}"/>`;
      // … which moves just above the line when the line would strike through it.
      if (valueLabel && ay > valueLabel.y - 12 && ay < valueLabel.y + 5) valueLabel.y = Math.max(12, ay - 5);
      const text = average.label || `Ø ${eurWhole(average.value)}`;
      // „Ø …" sits at the right end of its line, else at the left end, else under the line (right, then
      // left): the first place that touches neither the value label nor any column (W15).
      const below = Math.min(height - labelBand - 2, ay + 15);
      const spots = [
        { x: plotW - 2, y: ay - 5, anchor: "end", text }, { x: 2, y: ay - 5, anchor: "start", text },
        { x: plotW - 2, y: below, anchor: "end", text }, { x: 2, y: below, anchor: "start", text },
      ];
      const value = valueLabel ? labelBox(valueLabel.x, valueLabel.y, valueLabel.text, "middle", true) : null;
      const clear = (spot) => {
        const box = labelBox(spot.x, spot.y, text, spot.anchor);
        return !(value && touches(box, value)) && !bars.some((bar) => touches(box, bar));
      };
      avgLabel = spots.find(clear) || spots.find((spot) => !(value && touches(labelBox(spot.x, spot.y, text, spot.anchor), value))) || spots[0];
    }
    if (valueLabel) svg += textEl("value-label", valueLabel.x, valueLabel.y, "middle", valueLabel.text);
    if (avgLabel) svg += textEl("mark-label", avgLabel.x, avgLabel.y, avgLabel.anchor, avgLabel.text);
    data.forEach((d, i) => {
      const label = `${d.title || d.label}: ${format(d.value)}${d.running ? ", läuft noch" : ""}`;
      svg += `<rect class="hit${onSelect ? " pick" : ""}" data-i="${i}" x="${fmt(slot * i)}" y="0" width="${fmt(slot)}" height="${height}" tabindex="0" role="${onSelect ? "button" : "img"}" aria-label="${esc(label)}"${selected === i ? ' aria-current="true"' : ""}/>`;
    });
    element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" preserveAspectRatio="none">${svg}</svg>`;
    const tip = tooltip(element);
    const svgEl = element.querySelector("svg");
    const show = (i) => {
      const d = data[i];
      const scale = svgEl.getBoundingClientRect().width / width || 1;
      const rows = (d.rows || []).map((r) => ({ name: r.name, value: format(r.value) }));
      if (d.note) rows.push({ name: d.note, muted: true });
      if (d.running) rows.push({ name: "läuft noch", muted: true });
      tip.show({ value: format(d.value), label: d.title || d.label, rows: rows.length > 1 || d.note || d.running ? rows : [] }, (slot * i + slot / 2) * scale, y(Math.max(0, d.value)) * scale);
      element.querySelectorAll(".col").forEach((c, n) => c.classList.toggle("hover", n === i));
    };
    const hide = () => {
      tip.hide();
      element.querySelectorAll(".col.hover").forEach((c) => c.classList.remove("hover"));
    };
    element.querySelectorAll(".hit").forEach((hit) => {
      const i = Number(hit.dataset.i);
      hit.addEventListener("pointerenter", () => show(i));
      hit.addEventListener("pointerleave", hide);
      hit.addEventListener("focus", () => show(i));
      hit.addEventListener("blur", hide);
      if (onSelect) {
        hit.addEventListener("click", () => onSelect(i));
        hit.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onSelect(i);
          }
        });
      }
    });
  };
  observe(element, draw);
}

/**
 * compat: grouped columns for 2+ series (e.g. Einnahmen / Ausgaben), with a 2 px gap and legend.
 * axis (an element, PH-03): the € tick labels go into it as their own small SVG of the band's width, so they stay
 * in sight while the columns scroll; the chart's grid lines then run across its full width. A data item with
 * `running` (FR4-04) draws lighter and says „läuft noch" in its tooltip and name.
 */
function groupedColumns(element, { data = [], series = [], height = 200, selected = null, onSelect = null, format = eur, axis = null }) {
  element.classList.add("chart", "column-chart");
  element.setAttribute("role", "group");
  const draw = () => {
    const all = data.flatMap((d) => series.map((s) => Number(d.values?.[s.key]) || 0));
    const max = Math.max(0, ...all);
    const min = Math.min(0, ...all);
    const ticksY = niceTicks(min, max, 3);
    const lo = Math.min(...ticksY);
    const hi = Math.max(...ticksY);
    const tickText = axisFormat(ticksY);
    const need = Math.max(40, Math.max(...ticksY.map((t) => captionWidth(tickText(t)))) + 8);
    const outside = axis instanceof Element;
    // V4-web-01: the axis gets its width BEFORE the chart's width is read, so the chart is drawn at its final width
    // (else the svg is scaled down and the € labels no longer sit on their grid lines).
    if (outside) axis.style.width = `${Math.min(Math.round((axis.parentElement?.clientWidth || element.clientWidth || 320) * 0.4), need)}px`;
    const width = Math.max(240, element.clientWidth || 320);
    // A 200 % caption gets its room (PH-04): the band grows up to 40 % of the width.
    const band = outside ? parseFloat(axis.style.width) : Math.min(Math.round(width * 0.4), need);
    const top = 10;
    const plotW = outside ? width : width - band;
    const plotH = height - top - 22;
    const y = (v) => top + plotH - ((v - lo) / (hi - lo || 1)) * plotH;
    const slot = plotW / Math.max(1, data.length);
    const barW = Math.max(3, Math.min(24, (slot * 0.7 - 2 * (series.length - 1)) / series.length));
    const groupW = barW * series.length + 2 * (series.length - 1);
    let svg = "";
    let axisSvg = "";
    for (const t of ticksY) {
      svg += `<line class="${t === 0 ? "axis-line" : "grid-line"}" x1="0" x2="${fmt(plotW)}" y1="${fmt(y(t))}" y2="${fmt(y(t))}"/>`;
      if (outside) axisSvg += textEl("tick-label", band - 2, y(t) + 4, "end", tickText(t));
      else svg += textEl("tick-label", width, y(t) + 4, "end", tickText(t));
    }
    if (outside) {
      axis.innerHTML = `<svg class="chart-axis" viewBox="0 0 ${fmt(band)} ${height}" width="${fmt(band)}" height="${height}" aria-hidden="true" focusable="false">${axisSvg}</svg>`;
    }
    const labelStep = Math.ceil(data.length / Math.max(1, Math.floor(plotW / 44)));
    data.forEach((d, i) => {
      const x0 = slot * i + (slot - groupW) / 2;
      if (selected === i) svg += `<rect class="sel-band" x="${fmt(slot * i + 1)}" y="${top}" width="${fmt(slot - 2)}" height="${fmt(plotH)}" rx="6"/>`;
      series.forEach((s, j) => {
        const value = Number(d.values?.[s.key]) || 0;
        const bx = x0 + j * (barW + 2);
        const base = y(0);
        const h = Math.abs(y(value) - base);
        const path = value >= 0 ? roundedTop(bx, base - h, barW, h, 4) : roundedBottom(bx, base, barW, h, 4);
        if (path) svg += `<path${d.running ? ' class="running" fill-opacity="0.45"' : ""} d="${path}" fill="${safeColor(s.color)}"/>`;
      });
      if ((data.length - 1 - i) % labelStep === 0) svg += textEl(`tick-label x ${selected === i ? "sel" : ""}`, slot * i + slot / 2, height - 6, "middle", d.label);
      svg += `<rect class="hit${onSelect ? " pick" : ""}" data-i="${i}" x="${fmt(slot * i)}" y="0" width="${fmt(slot)}" height="${height}" tabindex="0" role="${onSelect ? "button" : "img"}" aria-label="${esc(`${d.title || d.label}: ${series.map((s) => `${s.name} ${format(Number(d.values?.[s.key]) || 0)}`).join(", ")}${d.running ? ", läuft noch" : ""}`)}"/>`;
    });
    element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" preserveAspectRatio="none">${svg}</svg>`;
    const tip = tooltip(element);
    const svgEl = element.querySelector("svg");
    element.querySelectorAll(".hit").forEach((hit) => {
      const i = Number(hit.dataset.i);
      const show = () => {
        const d = data[i];
        const scale = svgEl.getBoundingClientRect().width / width || 1;
        const rows = series.map((s) => ({ name: s.name, value: format(Number(d.values?.[s.key]) || 0), key: s.color }));
        if (d.extra) rows.push({ name: d.extra, muted: true });
        if (d.running) rows.push({ name: "läuft noch", muted: true });
        tip.show({ label: d.title || d.label, rows }, (slot * i + slot / 2) * scale, top * scale + 20);
      };
      hit.addEventListener("pointerenter", show);
      hit.addEventListener("focus", show);
      hit.addEventListener("pointerleave", () => tip.hide());
      hit.addEventListener("blur", () => tip.hide());
      if (onSelect) {
        hit.addEventListener("click", () => onSelect(i));
        hit.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onSelect(i);
          }
        });
      }
    });
  };
  observe(element, draw);
}

// ---------------------------------------------------------------------------- figures

/** compat: legend for two or more series: [{name, color, line}] */
export function legend(items) {
  return html`<div class="legend">${items.map(
    (item) => html`<span><i class="key ${item.line ? "line" : ""}" style="background:${raw(safeColor(item.color))}"></i>${item.name}</span>`,
  )}</div>`;
}

/** compat only (unused in this release): one whole split into parts [{name, value, color}]. */
export function segmentedBar(parts, { legendItems = true } = {}) {
  const total = parts.reduce((sum, p) => sum + Math.max(0, p.value), 0) || 1;
  const visible = parts.filter((p) => p.value > 0);
  return html`
    <div class="segbar" role="img" aria-label="${visible.map((p) => `${p.name} ${Math.round((p.value / total) * 100)} %`).join(", ")}">
      ${visible.map((p) => html`<span style="width:${((p.value / total) * 100).toFixed(2)}%;background:${raw(safeColor(p.color))}" title="${p.name}: ${eur(p.value)}"></span>`)}
    </div>
    ${legendItems ? legend(visible.map((p) => ({ name: `${p.name} ${Math.round((p.value / total) * 100)} %`, color: p.color }))) : ""}`;
}

/**
 * "Als Tabelle" (§4.13): tableView(headers, rows, numericCols). rows = [[cell, …]]; numeric
 * columns are right-aligned and tabular. The rows wait in an inert <template> and are filled in
 * when the table is opened (a 120-row table costs no layout while it is closed).
 */
export function tableView(headers, rows, numeric = []) {
  const body = (Array.isArray(rows) ? rows : []).map((row) => html`<tr>${row.map((cell, i) => html`<td class="${numeric.includes(i) ? "r" : ""}">${cell}</td>`)}</tr>`);
  return html`<details class="table-toggle"><summary>${icon("table", { size: 16 })}<span>Als Tabelle</span></summary>
    <div class="table-scroll"><table class="data"><thead><tr>${headers.map((h, i) => html`<th scope="col" class="${numeric.includes(i) ? "r" : ""}">${h}</th>`)}</tr></thead>
    <tbody></tbody></table></div>${body.length ? html`<template data-table-rows>${body}</template>` : ""}</details>`;
}

/** Fill a „Als Tabelle" when it opens (the `toggle` event does not bubble: listen in the capture phase). */
function fillTable(event) {
  const details = event.target;
  if (!(details instanceof HTMLDetailsElement) || !details.open || !details.classList.contains("table-toggle")) return;
  const rows = details.querySelector(":scope > template[data-table-rows]");
  const body = details.querySelector(":scope > .table-scroll tbody");
  if (!rows || !body) return;
  body.append(rows.content);
  rows.remove();
}
if (typeof document !== "undefined" && !document.documentElement.dataset.ksTables) {
  document.documentElement.dataset.ksTables = "1";
  document.addEventListener("toggle", fillTable, true);
}

const METER_STATES = { ok: "", good: "", warn: "warn", warning: "warn", over: "over", critical: "over", neutral: "neutral" };

/**
 * Meter (§4.14): meter(ratio, state = "ok"|"warn"|"over"|"neutral", tick (0..1, "today"),
 * {valuetext, dense, label, hidden}). Text always sits next to it (remainder left, tag right, meta line).
 * label: the meter's name (aria-label). hidden: true where the row already says the numbers in words –
 * the meter is then only a picture (aria-hidden), so nothing is read twice (W12).
 */
export function meter(ratio, state = "ok", tick = null, { valuetext = "", dense = false, label = "", hidden = false } = {}) {
  const r = isNum(ratio) ? ratio : 0;
  const width = Math.max(0, Math.min(1, r)) * 100;
  const cls = METER_STATES[state] ?? "";
  const now = Math.round(Math.max(0, r) * 100);
  const fill = html`<span style="width:${width.toFixed(1)}%"></span>${isNum(tick) ? html`<i class="tick" style="left:${(Math.max(0, Math.min(1, tick)) * 100).toFixed(1)}%"></i>` : ""}`;
  if (hidden) return html`<div class="meter ${cls} ${dense ? "dense" : ""}" aria-hidden="true">${fill}</div>`;
  if (label) return html`<div class="meter ${cls} ${dense ? "dense" : ""}" role="meter" aria-label="${label}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(100, now)}" aria-valuetext="${valuetext || `${now} %`}">${fill}</div>`;
  return html`<div class="meter ${cls} ${dense ? "dense" : ""}" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(100, now)}" ${valuetext ? raw(`aria-valuetext="${esc(valuetext)}"`) : raw(`aria-valuetext="${now} %"`)}>
    <span style="width:${width.toFixed(1)}%"></span>${isNum(tick) ? html`<i class="tick" style="left:${(Math.max(0, Math.min(1, tick)) * 100).toFixed(1)}%"></i>` : ""}</div>`;
}

/**
 * „Geld vs. Zeit" (§4.14): two bars on one 0–100 % scale.
 * meterPair({money (0..1+), moneyState, time (0..1), moneyText ("13 %"), timeText ("Tag 5 von 27")})
 */
export function meterPair({ money = 0, moneyState = "ok", time = 0, moneyText = "", timeText = "" } = {}) {
  const pct = (v) => (Math.max(0, Math.min(1, isNum(v) ? v : 0)) * 100).toFixed(1);
  const cls = METER_STATES[moneyState] ?? "";
  return html`<div class="meter-pair">
    <div class="mp-row"><span class="mp-label">Geld</span><div class="meter ${cls}" role="meter" aria-label="Geld" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(Math.min(1, money) * 100)}" aria-valuetext="${moneyText}"><span style="width:${pct(money)}%"></span></div><span class="mp-value">${moneyText}</span></div>
    <div class="mp-row"><span class="mp-label">Zeit</span><div class="meter neutral" role="meter" aria-label="Zeit" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(Math.min(1, time) * 100)}" aria-valuetext="${timeText}"><span style="width:${pct(time)}%"></span></div><span class="mp-value">${timeText}</span></div>
  </div>`;
}

/** Ranked bar inside a row (§4.13): one hue for the whole list; ratio = value / largest value. */
export function rankBar(ratio) {
  const r = Math.max(0, Math.min(1, isNum(ratio) ? ratio : 0));
  return html`<span class="rank-bar" style="--r: ${r.toFixed(4)}" aria-hidden="true"></span>`;
}
