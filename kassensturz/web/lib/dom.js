// DOM helpers and the shared components of the design system (design-spec §4):
// escaped HTML templates, icons, page header, hero, sections, rows, sheets, action sheets,
// menus, toasts, empty states and skeletons. Every helper returns markup built with html``
// (escaped) unless it says otherwise; behaviour is attached by delegation (see "behaviour").
//
// Icons: own inline SVG paths in the style of Lucide (https://lucide.dev). Paths derived from
// Lucide are used under the ISC License, Copyright (c) Lucide Contributors 2022; Copyright (c)
// Feather Contributors (Cole Bemis) 2013-2022. Full text: lib/LICENSE-lucide.txt.
// Nothing is loaded from anywhere else: no CDN, no icon font, no SF Symbols.

import { dateShortDE, eur, eurParts, eurSpoken, sentence, weekdayShort } from "./format.js";

const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ESCAPES[ch]);
}

class Raw {
  constructor(text) {
    this.text = text;
  }
  toString() {
    return this.text;
  }
}

/** Mark trusted markup so `html` does not escape it. */
export function raw(text) {
  return new Raw(String(text ?? ""));
}

/** Tagged template: interpolated values are escaped, arrays are joined, raw() and nested html`` pass through. */
export function html(strings, ...values) {
  let out = strings[0];
  values.forEach((value, i) => {
    out += render(value) + strings[i + 1];
  });
  return new Raw(out);
}

function render(value) {
  if (value instanceof Raw) return value.text;
  if (Array.isArray(value)) return value.map(render).join("");
  if (value === false || value === null || value === undefined) return "";
  return esc(value);
}

/** Replace the content of an element with a template result. */
export function mount(element, template) {
  element.innerHTML = render(template);
  return element;
}

/** Event delegation: on(root, "click", "[data-action=save]", (event, target) => …) */
export function on(root, type, selector, handler) {
  const listener = (event) => {
    const target = event.target instanceof Element ? event.target.closest(selector) : null;
    if (target && root.contains(target)) handler(event, target);
  };
  root.addEventListener(type, listener);
  return () => root.removeEventListener(type, listener);
}

export function $(selector, root = document) {
  return root.querySelector(selector);
}

export function $$(selector, root = document) {
  return [...root.querySelectorAll(selector)];
}

/** Read named form fields into an object (checkboxes become booleans). */
export function formData(form) {
  const out = {};
  for (const element of form.elements) {
    if (!element.name) continue;
    if (element.type === "checkbox") out[element.name] = element.checked;
    else if (element.type === "radio") {
      if (element.checked) out[element.name] = element.value;
    } else out[element.name] = element.value;
  }
  return out;
}

/** data-* attributes from an object; keys are restricted to [a-z0-9-], values escaped. */
function dataAttrs(data = {}) {
  return raw(
    Object.entries(data)
      .filter(([key, value]) => /^[a-z][a-z0-9-]*$/.test(key) && value !== undefined && value !== null && value !== false)
      .map(([key, value]) => ` data-${key}="${esc(value === true ? "" : value)}"`)
      .join(""),
  );
}

const isNum = (value) => typeof value === "number" && Number.isFinite(value);
const isTemplate = (value) => value instanceof Raw;

// ---------------------------------------------------------------------------- shell state

/**
 * Filled by app.js (GET /api/auth/state, GET /api/onboarding) and read by pageHeader: {demo, test_instance,
 * has_data, intro_seen, attention, demo_allowed, today}. Pages never write it, except through setAttention().
 */
export const shellState = { demo: false, test_instance: false, has_data: true, intro_seen: true, attention: 0, navSeq: 0, demo_allowed: null, today: "" };

/**
 * May this installation offer the sample data (OWN-01, lead decision 2)? The server says so in GET
 * /api/onboarding `demo_allowed` (false on the owner's Mac); an older server without the field: only a test copy.
 */
export function demoAllowed(state = shellState) {
  return typeof state?.demo_allowed === "boolean" ? state.demo_allowed : Boolean(state?.test_instance);
}

/** app.js calls this once per real navigation (not on refresh), for the adaptive subtitles. */
export function noteNavigation() {
  shellState.navSeq += 1;
}

/**
 * Number of bank connections that need the owner (a consent, a failed sync or a missing setup).
 * Shows the 8 px dot on every gear button and changes its aria-label (§2.2). Pages that know it
 * (Übersicht, Konten) call it after loading, or pass `attention` to pageHeader().
 */
export function setAttention(count) {
  shellState.attention = Math.max(0, Number(count) || 0);
  document.querySelectorAll("[data-gear]").forEach((gear) => {
    gear.setAttribute("aria-label", gearLabel());
    gear.classList.toggle("has-dot", shellState.attention > 0);
  });
}

/** „Einstellungen – 1 Bankverbindung braucht deine Aufmerksamkeit" (fits a consent, an error and a missing setup). */
export function gearLabel(count = shellState.attention) {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  if (!n) return "Einstellungen";
  return `Einstellungen – ${n} ${n === 1 ? "Bankverbindung braucht" : "Bankverbindungen brauchen"} deine Aufmerksamkeit`;
}

// ---------------------------------------------------------------------------- icons

const DOT = (cx, cy, r = 1.3) => `<circle cx="${cx}" cy="${cy}" r="${r}" fill="currentColor" stroke="none"/>`;

const PATHS = {
  // navigation (outline / filled tab variants)
  house: '<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/><path d="M3 10a2 2 0 0 1 .709-1.528l7-5.999a2 2 0 0 1 2.582 0l7 5.999A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  "house.fill": '<path fill="currentColor" stroke="none" d="M10.94 2.5a1.6 1.6 0 0 1 2.12 0l7.6 6.5c.4.34.64.84.64 1.37V19.6a1.9 1.9 0 0 1-1.9 1.9H15.2a.7.7 0 0 1-.7-.7v-5.55a1.35 1.35 0 0 0-1.35-1.35h-2.3a1.35 1.35 0 0 0-1.35 1.35v5.55a.7.7 0 0 1-.7.7H4.6a1.9 1.9 0 0 1-1.9-1.9v-9.23c0-.53.23-1.03.64-1.37z"/>',
  list: `<path d="M9 6h11M9 12h11M9 18h11"/>${DOT(4.5, 6)}${DOT(4.5, 12)}${DOT(4.5, 18)}`,
  "list.fill": `<path d="M9 6h11M9 12h11M9 18h11" stroke-width="2.4"/>${DOT(4.5, 6, 1.8)}${DOT(4.5, 12, 1.8)}${DOT(4.5, 18, 1.8)}`,
  chart: '<rect x="3.5" y="12" width="4.5" height="8.5" rx="1.2"/><rect x="9.75" y="3.5" width="4.5" height="17" rx="1.2"/><rect x="16" y="8" width="4.5" height="12.5" rx="1.2"/>',
  "chart.fill": '<rect x="3.5" y="12" width="4.5" height="8.5" rx="1.2" fill="currentColor"/><rect x="9.75" y="3.5" width="4.5" height="17" rx="1.2" fill="currentColor"/><rect x="16" y="8" width="4.5" height="12.5" rx="1.2" fill="currentColor"/>',
  doc: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8M16 13H8M16 17H8"/>',
  "doc.fill": '<path fill="currentColor" stroke="none" fill-rule="evenodd" d="M6 1.1h8.6c.77 0 1.5.3 2.05.85l3.4 3.4c.55.55.85 1.28.85 2.05V20a2.9 2.9 0 0 1-2.9 2.9H6A2.9 2.9 0 0 1 3.1 20V4A2.9 2.9 0 0 1 6 1.1zM8 8.1h2.8v1.8H8zm0 4h8v1.8H8zm0 4h8v1.8H8z"/>',
  wallet: '<path d="M20 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4"/><path d="M21 11h-5a2 2 0 0 0 0 4h5z"/>',
  "wallet.fill": '<path fill="currentColor" stroke="none" d="M5.5 2.1h12.6a2.1 2.1 0 0 1 2.1 2.1V8h-3.8a3.6 3.6 0 0 0 0 7.2h3.8v3.6a2.1 2.1 0 0 1-2.1 2.1H5.5a2.6 2.6 0 0 1-2.6-2.6V4.7a2.6 2.6 0 0 1 2.6-2.6z"/><path fill="currentColor" stroke="none" d="M16.4 9.4h5.5v4.4h-5.5a2.2 2.2 0 0 1 0-4.4z"/>',
  gear: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
  plus: '<path d="M5 12h14M12 5v14"/>',
  "chevron-right": '<path d="m9 18 6-6-6-6"/>',
  "chevron-left": '<path d="m15 18-6-6 6-6"/>',
  "chevron-down": '<path d="m6 9 6 6 6-6"/>',
  close: '<path d="M18 6 6 18M6 6l12 12"/>',
  "close-circle": '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6M9 9l6 6"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  search: '<circle cx="11" cy="11" r="7.5"/><path d="m20.5 20.5-4.2-4.2"/>',
  share: '<path d="M8.5 9.5H7a2 2 0 0 0-2 2V19a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7.5a2 2 0 0 0-2-2h-1.5"/><path d="M12 14.5V3M8 6.5l4-4 4 4"/>',
  filter: '<path d="M3 6h18M7 12h10M10 18h4"/>',
  sort: '<path d="m21 16-4 4-4-4M17 20V4M3 8l4-4 4 4M7 4v16"/>',
  table: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M12 3v18"/>',
  more: `${DOT(5, 12, 1.6)}${DOT(12, 12, 1.6)}${DOT(19, 12, 1.6)}`,
  // status
  check: '<path d="M20 6 9 17l-5-5"/>',
  "check-circle": '<circle cx="12" cy="12" r="10"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
  "check-circle.fill": '<circle cx="12" cy="12" r="10" fill="currentColor"/><path d="m8.5 12 2.5 2.5 4.5-5" stroke="var(--glyph-on-status, #fff)" stroke-width="2.2"/>',
  exclamation: '<path d="M12 5v9M12 19h.01"/>',
  triangle: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4M12 17h.01"/>',
  "triangle.fill": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" fill="currentColor"/><path d="M12 9v4M12 17h.01" stroke="var(--glyph-on-warning, #0b0b0b)" stroke-width="2.2"/>',
  "exclamation-circle": '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  "arrow-up": '<path d="m5 12 7-7 7 7M12 19V5"/>',
  "arrow-down": '<path d="M12 5v14M19 12l-7 7-7-7"/>',
  "arrow-up-right": '<path d="M7 7h10v10M7 17 17 7"/>',
  "arrows-left-right": '<path d="M8 3 4 7l4 4M4 7h16M16 21l4-4-4-4M20 17H4"/>',
  // things
  bank: '<path d="M3 22h18M6 18v-7M10 18v-7M14 18v-7M18 18v-7"/><path d="M12 2 20 7H4z"/>',
  card: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>',
  piggy: '<path d="M19 5c-1.5 0-2.8 1.4-3 2-3.5-1.5-11-.3-11 5 0 1.8 0 3 2 4.5V20h4v-2h3v2h4v-4c1-.5 1.7-1 2-2h2v-4h-2c0-1-.5-1.5-1-2V5z"/><path d="M2 9v1c0 1.1.9 2 2 2h1M16 11h.01"/>',
  trend: '<path d="M22 7 13.5 15.5 8.5 10.5 2 17"/><path d="M16 7h6v6"/>',
  banknote: '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="2"/><path d="M6 12h.01M18 12h.01"/>',
  shared: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  target: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
  flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1zM4 22v-7"/>',
  plane: '<path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"/>',
  gift: '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M12 8v13M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7"/><path d="M7.5 8a2.5 2.5 0 0 1 0-5A4.8 8 0 0 1 12 8a4.8 8 0 0 1 4.5-5 2.5 2.5 0 0 1 0 5"/>',
  heart: '<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/>',
  car: '<path d="M19 17h2c.6 0 1-.4 1-1v-3c0-.9-.7-1.7-1.5-1.9C18.7 10.6 16 10 16 10s-1.3-1.4-2.2-2.3c-.5-.4-1.1-.7-1.8-.7H5c-.6 0-1.1.4-1.4.9l-1.4 2.9A3.7 3.7 0 0 0 2 12v4c0 .6.4 1 1 1h2"/><circle cx="7" cy="17" r="2"/><path d="M9 17h6"/><circle cx="17" cy="17" r="2"/>',
  tag: '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/>' + DOT(7.5, 7.5, 1.2),
  receipt: '<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z"/><path d="M8 8h8M8 12h8M8 16h5"/>',
  mail: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>',
  phone: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 18h.01"/>',
  laptop: '<path d="M18 5a2 2 0 0 1 2 2v8.526a2 2 0 0 0 .212.897l1.068 2.127a1 1 0 0 1-.9 1.45H3.62a1 1 0 0 1-.9-1.45l1.068-2.127A2 2 0 0 0 4 15.526V7a2 2 0 0 1 2-2z"/><path d="M20.054 15.987H3.946"/>',
  sparkle: '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  trash: '<path d="M3 6h18M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
  edit: '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/><path d="m15 5 4 4"/>',
  copy: '<rect x="8" y="8" width="14" height="14" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  external: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  eye: '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/>',
  "eye-off": '<path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49M14.084 14.158a3 3 0 0 1-4.242-4.242M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143M2 2l20 20"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
  pause: '<rect x="14" y="4" width="4" height="16" rx="1"/><rect x="6" y="4" width="4" height="16" rx="1"/>',
  file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
  note: '<path d="M4 4h16v12l-4 4H4z"/><path d="M16 20v-4h4M8 9h8M8 13h5"/>',
  // category glyphs (group icons of the taxonomy)
  home: '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M9 22V12h6v10"/>',
  cart: '<circle cx="8" cy="21" r="1"/><circle cx="19" cy="21" r="1"/><path d="M2.05 2.05h2l2.66 12.42a2 2 0 0 0 2 1.58h9.78a2 2 0 0 0 1.95-1.57l1.65-7.43H5.12"/>',
  utensils: '<path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2M7 2v20"/><path d="M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/>',
  bag: '<path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z"/><path d="M3 6h18M16 10a4 4 0 0 1-8 0"/>',
  ticket: '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/><path d="M13 5v2M13 17v2M13 11v2"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
  graduation: '<path d="M22 10v6M2 10l10-5 10 5-10 5z"/><path d="M6 12v5c3 3 9 3 12 0v-5"/>',
  income: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  repeat: '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
  // a booking split across categories (Lucide „split")
  split: '<path d="M16 3h5v5"/><path d="M8 3H3v5"/><path d="M12 22v-8.3a4 4 0 0 0-1.172-2.872L3 3"/><path d="m15 9 6-6"/>',
};
PATHS.dots = PATHS.more;
PATHS.users = PATHS.shared;
PATHS.landmark = PATHS.bank;

/** Old names keep working (§4.27). */
const ALIASES = {
  start: "house", contract: "doc", settings: "gear", right: "chevron-right", left: "chevron-left", down: "chevron-down",
  alert: "triangle", up: "arrow-up", arrowdown: "arrow-down", wealth: "trend", budget: "target", eyeoff: "eye-off",
};

export const ICON_NAMES = Object.keys(PATHS);

/**
 * One glyph per concept (D09): every row, tile, tag and Hinweis that stands for one of these things uses
 * the same picture, so the owner learns it once. Apple Pay is a card, Bankverbindungen a link, a Rückblick
 * a calendar and a price increase the arrow up and to the right.
 */
export const GLYPH = Object.freeze({ applePay: "card", connections: "link", review: "calendar", priceUp: "arrow-up-right" });

/**
 * Inline SVG icon: icon(name, {size, filled, cls}). 24-unit viewBox, stroke 1.8 (2 at <= 17 px).
 * Unknown names fall back to "dots". compat: icon(name, "extra-class").
 */
export function icon(name, options = {}) {
  const opts = typeof options === "string" ? { cls: options } : options || {};
  let key = ALIASES[name] || name;
  if (opts.filled && PATHS[`${key}.fill`]) key = `${key}.fill`;
  const body = PATHS[key] || PATHS.dots;
  const size = isNum(opts.size) ? opts.size : null;
  const stroke = opts.stroke || (size !== null && size <= 17 ? 2 : 1.8);
  const style = size !== null ? ` style="width:${size}px;height:${size}px"` : "";
  const cls = `icon${opts.cls ? ` ${esc(opts.cls)}` : ""}`;
  return raw(
    `<svg class="${cls}"${style} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${stroke}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`,
  );
}

/** Row chevron (9 × 15, stroke 2.2): only on rows that open a page. */
export const CHEVRON = raw('<svg class="chev" viewBox="0 0 9 15" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m1.5 1.5 6 6-6 6"/></svg>');
const CHEVRON_DOWN = raw('<svg class="chev down" viewBox="0 0 15 9" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m1.5 1.5 6 6 6-6"/></svg>');
const BACK_CHEVRON = raw('<svg class="back-chev" viewBox="0 0 12 20" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M10 2 2 10l8 8"/></svg>');

/** App mark ("K" + dot) on the tint, for the sidebar, login and welcome. */
export const LOGO = raw(
  '<svg class="logo" viewBox="0 0 32 32" aria-hidden="true" focusable="false"><rect width="32" height="32" rx="7.2" fill="var(--tint-fill)"/><path d="M10.4 22.2V9.8M10.4 16l7.6-5.6M10.4 16l8 6.2" stroke="#fff" stroke-width="2.9" stroke-linecap="round" stroke-linejoin="round" fill="none"/><circle cx="22.4" cy="16" r="2.4" fill="#fff"/></svg>',
);

// ---------------------------------------------------------------------------- small pieces

const SLOTTED = new Set(["wohnen", "lebensmittel", "essen", "mobilitaet", "shopping", "freizeit", "reisen", "versicherungen"]);

/** Category avatar (tinted squircle): avatar(groupKey, iconName, {size: 29|36|56}); compat: avatar(g, i, true) = small. */
export function avatar(groupKey, iconName, options = {}) {
  const size = options === true ? 29 : options && isNum(options.size) ? options.size : 36;
  const sizeClass = size >= 56 ? "lg" : size <= 29 ? "sm" : "";
  const key = String(groupKey || "");
  const color = SLOTTED.has(key) ? `var(--cat-${key})` : "var(--cat-other)";
  return html`<span class="avatar ${sizeClass}" data-group="${key}" style="--c: ${raw(color)}" aria-hidden="true">${icon(iconName || "dots")}</span>`;
}

/** Account monogram ("DKB", "TR") in the avatar shape, on the tint. */
export function monogram(text, { size = 36 } = {}) {
  const letters = String(text || "").replace(/[^A-Za-zÄÖÜäöü0-9]/g, "").slice(0, 3).toUpperCase() || "?";
  return html`<span class="avatar monogram ${size >= 56 ? "lg" : ""}" aria-hidden="true">${letters}</span>`;
}

/** 29 px settings icon tile (grey; tint: true only for an action row such as „Konto verbinden"); tone: "warning" for attention rows. */
export function iconTile(name, { tint = false, tone = "" } = {}) {
  return html`<span class="icon-tile ${tint ? "tint" : ""} ${tone}" aria-hidden="true">${icon(name, { size: 17 })}</span>`;
}

/** 40 × 44 date tile ("MI" over "2") for upcoming rows. */
export function dateTile(iso) {
  const day = String(iso || "").slice(8, 10).replace(/^0/, "");
  return html`<span class="date-tile" aria-hidden="true"><span class="wd">${weekdayShort(iso).replace(".", "")}</span><span class="d">${day}</span></span>`;
}

const TAG_GLYPHS = { good: "check-circle", warning: "triangle", critical: "exclamation-circle", shared: "shared" };

/** State or fact label: tag("warning", "wird knapp"); neutral tags take a context glyph (clock, repeat …). */
export function tag(tone, text, iconName) {
  const t = ["good", "warning", "critical", "neutral", "shared"].includes(tone) ? tone : "neutral";
  const glyph = iconName === null ? null : iconName || TAG_GLYPHS[t];
  return html`<span class="tag ${t}">${glyph ? icon(glyph, { size: 13 }) : ""}${text}</span>`;
}

/** 20 px status dot with glyph (good = check, warning/critical = exclamation). */
export function statusDot(tone = "good") {
  const t = ["good", "warning", "critical"].includes(tone) ? tone : "good";
  return html`<span class="status-dot ${t}" aria-hidden="true">${icon(t === "good" ? "check" : "exclamation", { size: 13, stroke: 3 })}</span>`;
}

// ---------------------------------------------------------------------------- page header

const visitedSeq = {};

/** Adaptive subtitle (§4.4): `explain` for the first 3 visits, then `context`. */
function adaptiveSubtitle(subtitle) {
  if (!subtitle) return "";
  if (typeof subtitle === "string" || isTemplate(subtitle)) return subtitle;
  const { key, explain = "", context = "" } = subtitle;
  if (!key || !context) return explain || context;
  try {
    // Session storage on purpose (security-model §3.12): localStorage holds only `ks-theme`;
    // `ks-intro-seen` and `ks-visits` live in sessionStorage. See docs/ui-guide.md („Adaptive subtitles").
    const store = window.sessionStorage;
    const visits = JSON.parse(store.getItem("ks-visits") || "{}") || {};
    if (visitedSeq[key] !== shellState.navSeq) {
      visitedSeq[key] = shellState.navSeq;
      visits[key] = (Number(visits[key]) || 0) + 1;
      store.setItem("ks-visits", JSON.stringify(visits));
    }
    return visits[key] <= 3 ? explain : context;
  } catch {
    return explain;
  }
}

function actionButton(action, cls) {
  const label = action.label || "";
  if (action.href) return html`<a class="${cls}" href="${action.href}" aria-label="${label}">${icon(action.icon || "plus")}</a>`;
  return html`<button type="button" class="${cls}" data-action="${action.action || ""}" aria-label="${label}">${icon(action.icon || "plus")}</button>`;
}

function gearButton(cls) {
  return html`<a class="${cls} gear ${shellState.attention ? "has-dot" : ""}" href="#/einstellungen" data-gear aria-label="${gearLabel()}">${icon("gear")}<span class="dot" aria-hidden="true"></span></a>`;
}

/** Demo pill (§4.23); on the test instance a non-interactive span. */
export function demoPill() {
  if (shellState.test_instance) return html`<span class="demo-pill static">${icon("sparkle", { size: 16 })}<span>Testversion mit Beispieldaten</span></span>`;
  return html`<a class="demo-pill" href="#/konten/verbinden">${icon("sparkle", { size: 16 })}<span>Beispieldaten · Eigene Konten verbinden <span aria-hidden="true">›</span></span></a>`;
}

/**
 * The top of every page (§4.4): compact nav bar, large (or inline) title with the title-row
 * buttons, adaptive subtitle, demo pill, sentinel for the compact bar.
 * pageHeader({title, subtitle: "…" | {key, explain, context}, actions: [{icon, label, href | action}],
 *             settings = true, back: {label, href}, inline = false, modal = false, attention})
 */
export function pageHeader({ title, subtitle, actions = [], settings = true, back = null, inline = false, modal = false, attention } = {}) {
  if (isNum(attention)) shellState.attention = attention;
  const detail = Boolean(back);
  const root = !detail;
  const gear = root && settings && !modal;
  const done = modal && root;
  const sub = adaptiveSubtitle(subtitle);
  const plain = actions.map((a) => actionButton(a, "nav-plain"));
  const round = actions.slice(0, gear ? 1 : 2).map((a) => actionButton(a, "nav-btn"));
  return html`
    <header class="navbar ${detail ? "detail" : ""}" data-navbar>
      <div class="navbar-lead">${detail ? html`<a class="back-btn" href="${back.href}" data-back aria-label="Zurück zu ${back.label}">${BACK_CHEVRON}<span>${back.label}</span></a>` : ""}</div>
      <div class="navbar-title" aria-hidden="true">${title}</div>
      <div class="navbar-trail">${plain}${gear ? gearButton("nav-plain") : ""}${done ? html`<button type="button" class="done-btn" data-close-modal>Fertig</button>` : ""}</div>
    </header>
    <div class="titlebar ${inline ? "inline" : ""}">
      ${inline ? html`<h1 class="inline-title">${title}</h1>` : html`<h1 class="large-title">${title}</h1>`}
      ${root ? html`<div class="title-actions">${round}${gear ? gearButton("nav-btn") : ""}${done ? html`<button type="button" class="done-btn" data-close-modal>Fertig</button>` : ""}</div>` : ""}
    </div>
    ${sub ? html`<p class="subtitle">${sub}</p>` : ""}
    ${root && !modal && shellState.demo ? demoPill() : ""}
    <div class="title-sentinel" aria-hidden="true"></div>`;
}

// ---------------------------------------------------------------------------- hero

/**
 * The one number of a view (§4.5).
 * hero({label, cents | whole, size: "lg"|"md", status: {tone, text, extra}, delta: {dir, good, text},
 *       explain, link: {label, action | href}, valueLabel, id})
 */
export function hero({ label, cents, whole, size = "lg", status, delta, explain, link, valueLabel, id = "hero" } = {}) {
  let value;
  let spoken = valueLabel || "";
  let negative = false;
  if (whole !== undefined && whole !== null) {
    value = html`${whole}`;
    negative = /^[−-]/.test(String(whole));
    if (!spoken) spoken = String(whole).replace("−", "minus ").replace(/\s?€$/, " Euro");
  } else if (isNum(cents)) {
    const [euros, rest] = eurParts(cents);
    value = html`${euros}<span class="cents">${rest}</span>`;
    negative = cents < 0;
    if (!spoken) spoken = eurSpoken(cents);
  } else {
    value = html`–`;
  }
  const deltaTone = delta ? (delta.good === true ? "good" : delta.good === false ? "bad" : "neutral") : "";
  const deltaGlyph = delta && delta.dir === "up" ? "arrow-up" : delta && delta.dir === "down" ? "arrow-down" : null;
  return html`<section class="hero ${size === "md" ? "md" : ""}" aria-labelledby="${id}-label">
    <p class="hero-label" id="${id}-label">${label}</p>
    <p class="hero-value ${negative ? "alert" : ""}"><span class="sr-only">${spoken}</span><span aria-hidden="true">${value}</span></p>
    ${status ? html`<p class="hero-status">${statusDot(status.tone)}<span class="status-text"><span class="status-word">${status.text}</span>${status.extra ? html`<span class="status-extra"> · ${String(status.extra).replace(/^[\s·]+/, "")}</span>` : ""}</span></p>` : ""}
    ${delta ? html`<p class="hero-delta ${deltaTone}">${deltaGlyph ? icon(deltaGlyph, { size: 16 }) : ""}<span>${delta.text}</span></p>` : ""}
    ${explain !== undefined && explain !== null ? html`<p class="hero-explain" data-hero-explain>${explain}</p>` : ""}
    ${link ? (link.href
      ? html`<a class="hero-link" href="${link.href}">${icon("info", { size: 16 })}<span>${link.label}</span></a>`
      : html`<button type="button" class="hero-link" data-action="${link.action || "explain"}">${icon("info", { size: 16 })}<span>${link.label}</span></button>`) : ""}
  </section>`;
}

/**
 * Temporarily replace the hero explain line (chart scrubbing), null restores it (§4.13).
 * The line is never hidden.
 */
const heroOriginals = new WeakMap();
export function setHeroExplain(root, text) {
  const line = (root || document).querySelector("[data-hero-explain]");
  if (!line) return;
  // The original may hold more than text (a second line, W16): keep its nodes and put them back.
  if (!heroOriginals.has(line)) heroOriginals.set(line, [...line.childNodes].map((node) => node.cloneNode(true)));
  if (text === null || text === undefined) line.replaceChildren(...heroOriginals.get(line).map((node) => node.cloneNode(true)));
  else line.textContent = text;
}

// ---------------------------------------------------------------------------- sections, groups, rows

/**
 * section({title, link: {label, href, aria}, count, body, foot, id, cls}). link.aria: a longer name that
 * starts with the visible words („Alle Zahlungen der nächsten 7 Tage" for „Alle", W12).
 */
export function section({ title, link, count, body, foot, id, cls = "" } = {}) {
  const linkName = link && link.aria ? html` aria-label="${link.aria}"` : "";
  return html`<section class="section ${cls}" ${id ? raw(`id="${esc(id)}"`) : ""}>
    ${title ? html`<div class="section-head"><h2>${title}</h2>${link ? html`<a class="section-link" href="${link.href}"${linkName}>${link.label}</a>` : count !== undefined && count !== null ? html`<span class="section-count">${count}</span>` : ""}</div>` : ""}
    ${body || ""}
    ${foot ? html`<p class="section-foot">${foot}</p>` : ""}
  </section>`;
}

/**
 * Head above a group (day heads, categories, buckets): looks like .group-head and is a level-3
 * heading for screen readers (W11). groupHead(title, {end, cls, id}) – end: text at the right (a sum).
 */
export function groupHead(title, { end = null, cls = "", id = "" } = {}) {
  return html`<div class="group-head ${cls}" role="heading" aria-level="3" ${id ? html`id="${id}"` : ""}><span>${title}</span>${end !== null && end !== undefined && end !== "" ? html`<span>${end}</span>` : ""}</div>`;
}

/**
 * Heading levels without gaps (W11): a group head (level 3) that comes after the page title with no level-2
 * heading in between becomes level 2. The shell runs it after every render, sheets on open.
 */
export function normalizeHeadings(root) {
  if (!root) return;
  let last = 0;
  for (const el of root.querySelectorAll("h1, h2, h3, h4, [role=heading][aria-level]")) {
    if (el.closest("[hidden], [aria-hidden=true]")) continue;
    const level = /^H\d$/.test(el.tagName) ? Number(el.tagName[1]) : Number(el.getAttribute("aria-level")) || 2;
    if (el.getAttribute("role") === "heading" && last && level > last + 1) {
      el.setAttribute("aria-level", String(last + 1));
      last += 1;
      continue;
    }
    last = level;
  }
}

/** group(rows, {footer, tag = "div", cls}) – an inset grouped list. */
export function group(rows, { footer, tag: tagName = "div", cls = "" } = {}) {
  const t = ["div", "ul", "ol", "nav"].includes(tagName) ? tagName : "div";
  const items = t === "ul" || t === "ol" ? (rows || []).map((r) => html`<li>${r}</li>`) : rows;
  return html`${raw(`<${t} class="group ${esc(cls)}">`)}${items}${raw(`</${t}>`)}${footer ? html`<p class="section-foot">${footer}</p>` : ""}`;
}

/**
 * One list row (§4.7).
 * row({lead, title, titleGlyph, meta, amount, amountTone: "pos"|"alert"|"muted", end, endMeta, href,
 *      action, data = {}, chevron, kind: "data"|"setting"|"plain"|"danger", value, cls, label})
 * amount: preformatted text, or cents (then signed, income "pos").
 */
export function row({ lead = null, title, titleGlyph, meta, amount, amountTone, end, endMeta, href, action, data = {}, chevron, kind = "data", value, cls = "", label } = {}) {
  const leadText = lead ? String(lead) : "";
  const isDate = leadText.includes('class="date-tile');
  const classes = ["item", kind === "setting" ? "setting" : "", kind === "danger" ? "danger" : "", !lead ? "no-lead" : "", isDate ? "date-lead" : "", cls].filter(Boolean).join(" ");
  let amountText = amount;
  let tone = amountTone || "";
  if (isNum(amount)) {
    amountText = eur(amount, { sign: true });
    if (!amountTone && amount > 0) tone = "pos";
  }
  const showChevron = chevron ?? (Boolean(href) && kind !== "danger");
  const inner = html`${lead || ""}
    <span class="body">
      <span class="title">${titleGlyph ? html`<span class="title-text">${title}</span>${titleGlyph}` : title}</span>
      ${meta ? html`<span class="meta">${meta}</span>` : ""}
    </span>
    ${amountText !== undefined && amountText !== null && amountText !== "" || end || endMeta ? html`<span class="end">
      ${end || ""}${amountText !== undefined && amountText !== null && amountText !== "" ? html`<span class="amount ${tone}">${amountText}</span>` : ""}
      ${endMeta ? html`<span class="meta">${endMeta}</span>` : ""}</span>` : ""}
    ${value !== undefined && value !== null && value !== "" ? html`<span class="value">${value}</span>` : ""}
    ${showChevron ? CHEVRON : ""}`;
  const extra = dataAttrs(data);
  const aria = label ? raw(` aria-label="${esc(label)}"`) : "";
  if (href) return html`<a class="${classes}" href="${href}"${extra}${aria}>${inner}</a>`;
  if (action) return html`<button type="button" class="${classes}" data-action="${action}"${extra}${aria}>${inner}</button>`;
  return html`<div class="${classes}"${extra}>${inner}</div>`;
}

let disclosureSeq = 0;

/**
 * Disclosure row + collapsible body (§4.7): disclosure({title, lead, meta, amount, body, open, id}).
 * amount: preformatted text shown at the end (e.g. the Alltagskonten total).
 */
export function disclosure({ title, lead = null, meta, amount, body, open = false, id } = {}) {
  const bodyId = id || `disclosure-${++disclosureSeq}`;
  return html`<button type="button" class="item ${lead ? "" : "no-lead"} disclosure" aria-expanded="${open ? "true" : "false"}" aria-controls="${bodyId}">
      ${lead || ""}<span class="body"><span class="title">${title}</span>${meta ? html`<span class="meta">${meta}</span>` : ""}</span>${amount ? html`<span class="end"><span class="amount">${amount}</span></span>` : ""}${CHEVRON_DOWN}</button>
    <div class="disclosure-body" id="${bodyId}" ${open ? raw("data-open") : raw("inert")}><div class="disclosure-inner">${body}</div></div>`;
}

// ---------------------------------------------------------------------------- controls

/** Visible length of a label (string or html`` template), for segmented({fit}). */
function textLength(label) {
  const text = String(label instanceof Raw ? label.text.replace(/<[^>]*>/g, "").replace(/&(?:#\d+|#x[0-9a-f]+|[a-z]+);/gi, "x") : label ?? "");
  return text.replace(/\s+/g, " ").trim().length;
}

/**
 * Segmented control (§4.12). Emits a bubbling `change` CustomEvent {detail: {value}} on [data-seg=name].
 * fit: true lets the labels shrink (to 11 px at most) so the longest one fits its segment, like iOS,
 * instead of ending in „…" (narrow places such as the sidebar, or larger text sizes). The control
 * must then take its width from its container (a block, a grid cell or a stretched flex item).
 * A pure choice is a radio group (role=radio, aria-checked; arrow keys move the choice). Only a control
 * that switches a panel passes `panel` (the panel's id): then it is a tab list with aria-controls, and
 * the page gives the panel role="tabpanel" (W11).
 */
export function segmented({ name, options = [], value, label = "", fit = false, panel = "" } = {}) {
  const index = Math.max(0, options.findIndex((o) => String(o.value) === String(value)));
  const chars = Math.min(40, Math.max(1, ...options.map((o) => textLength(o.label))));
  const style = fit ? `--n: ${options.length}; --i: ${index}; --chars: ${chars}` : `--n: ${options.length}; --i: ${index}`;
  const tabs = Boolean(panel);
  const item = (o, i) => (tabs
    ? html`<button type="button" role="tab" aria-selected="${i === index ? "true" : "false"}" aria-controls="${panel}" tabindex="${i === index ? 0 : -1}" data-value="${o.value}"><span class="seg-label">${o.label}</span></button>`
    : html`<button type="button" role="radio" aria-checked="${i === index ? "true" : "false"}" tabindex="${i === index ? 0 : -1}" data-value="${o.value}"><span class="seg-label">${o.label}</span></button>`);
  return html`<div class="segmented${fit ? " fit" : ""}" role="${tabs ? "tablist" : "radiogroup"}" aria-label="${label}" data-seg="${name}" style="${style}">
    <span class="seg-thumb" aria-hidden="true"></span>
    ${options.map(item)}
  </div>`;
}

/**
 * Chips (§4.12): chips([{label, value, active, menu, removable}], {name, radio, label}).
 * radio: single choice (role=radiogroup, emits `change` with detail.value on [data-chips=name]).
 * removable: an active filter in a calm look (fill, ink, ✕): the label is a button
 * (.chip-main, data-value) and the ✕ a button with data-remove=value. menu: trailing chevron-down.
 */
export function chips(items = [], { name = "", radio = false, label = "", wrap = false } = {}) {
  // a named row of chips is a radiogroup or a group: a <div> without a role may not carry a name (W11)
  return html`<div class="chips ${wrap ? "wrap" : ""}" data-chips="${name}" ${radio || label ? html`role="${radio ? "radiogroup" : "group"}" aria-label="${label}"` : ""}>
    ${items.map((item) => {
      if (item.removable) {
        return html`<span class="chip removable"><button type="button" class="chip-main" data-value="${item.value ?? ""}">${item.label}</button><button type="button" class="chip-x" data-remove="${item.value ?? ""}" aria-label="Filter entfernen: ${item.label}">${icon("close", { size: 13, stroke: 2.4 })}</button></span>`;
      }
      if (radio) {
        return html`<button type="button" class="chip" role="radio" aria-checked="${item.active ? "true" : "false"}" tabindex="${item.active ? 0 : -1}" data-value="${item.value ?? ""}">${icon("check", { size: 14, stroke: 2.4, cls: "chip-check" })}<span>${item.label}</span></button>`;
      }
      return html`<button type="button" class="chip ${item.menu ? "menu" : ""}" aria-pressed="${item.active ? "true" : "false"}" data-value="${item.value ?? ""}">${item.label}${item.menu ? icon("chevron-down", { size: 12, stroke: 2.4 }) : ""}</button>`;
    })}
  </div>`;
}

/** Switch row (§4.19): the whole row toggles. switchRow({name, label, help, checked, disabled}). */
export function switchRow({ name, label, help, checked = false, disabled = false } = {}) {
  return html`<label class="item switch-row no-lead"><span class="body"><span class="title">${label}</span>${help ? html`<span class="meta wrap">${help}</span>` : ""}</span>
    <input type="checkbox" role="switch" class="switch" name="${name}" ${checked ? raw("checked") : ""} ${disabled ? raw("disabled") : ""}></label>`;
}

/** Amount field (§4.19): large, centred, decimal keyboard; parse with parseEuro. */
export function amountInput(name, cents, { label = "Betrag", placeholder = "0,00 €" } = {}) {
  const value = isNum(cents) ? (Math.abs(cents) / 100).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "";
  return html`<input class="amount-input" name="${name}" inputmode="decimal" autocomplete="off" enterkeyhint="done" placeholder="${placeholder}" aria-label="${label}" value="${value}">`;
}

/**
 * A date row (W17): the value as German text („2. Dez.") with the native date picker laid over it,
 * transparent, so an iPhone set to English never shows „12/02/2026". The <input type="date"> keeps the
 * name, the label and the value; a tap opens its picker. dateField({id, name, label, value, required})
 */
export function dateField({ id, name, label, value = "", required = false, min = "", max = "" } = {}) {
  // min/max: the range the server accepts (QA-14), as "YYYY-MM-DD"; anything else is left out.
  const day = (text) => (typeof text === "string" && /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : "");
  return html`<div class="form-row date-row"><label for="${id}">${label}</label>
    <span class="date-field"><span class="date-text" aria-hidden="true">${value ? dateShortDE(value) : "Datum wählen"}</span>
    <input type="date" class="date-native" id="${id}" name="${name}" value="${value}" ${day(min) ? html`min="${day(min)}"` : ""} ${day(max) ? html`max="${day(max)}"` : ""} ${required ? raw("required") : ""}></span></div>`;
}

/**
 * Search field (§4.19) with clear button and the phone-only "Abbrechen". The field sits in a
 * <label> that is a 44 px target (pages need no band around it); the ✕ is 44 × 44 as well.
 */
export function searchField({ name = "q", placeholder = "Suchen", value = "", cancel = true } = {}) {
  return html`<div class="search-wrap ${value ? "has-value" : ""}">
    <label class="search-hit"><span class="search-field">${icon("search", { size: 17, cls: "search-glass" })}
      <input type="search" name="${name}" value="${value}" placeholder="${placeholder}" aria-label="${placeholder}" enterkeyhint="search" autocomplete="off" autocorrect="off" spellcheck="false">
      <button type="button" class="search-clear" aria-label="Suche löschen">${icon("close-circle", { size: 17 })}</button>
    </span></label>
    ${cancel ? html`<button type="button" class="search-cancel">Abbrechen</button>` : ""}
  </div>`;
}

// ---------------------------------------------------------------------------- behaviour (delegated once)

function emit(element, value) {
  element.dispatchEvent(new CustomEvent("change", { bubbles: true, detail: { value } }));
}

/** The German text of a dateField() follows its native input. */
function syncDateField(input) {
  if (!(input instanceof HTMLInputElement) || !input.classList.contains("date-native")) return;
  const label = input.parentElement?.querySelector(".date-text");
  if (label) label.textContent = input.value ? dateShortDE(input.value) : "Datum wählen";
}

function selectSegment(button, focus = false) {
  const seg = button.closest("[data-seg]");
  if (!seg) return;
  const buttons = [...seg.querySelectorAll(":scope > button")];
  const index = buttons.indexOf(button);
  if (index < 0) return;
  const attr = button.getAttribute("role") === "radio" ? "aria-checked" : "aria-selected";
  const changed = button.getAttribute(attr) !== "true";
  buttons.forEach((b, i) => {
    b.setAttribute(attr, i === index ? "true" : "false");
    b.tabIndex = i === index ? 0 : -1;
  });
  seg.style.setProperty("--i", index);
  if (focus) button.focus();
  if (changed) emit(seg, button.dataset.value);
}

function selectChip(chip, focus = false) {
  const groupEl = chip.closest('[data-chips][role="radiogroup"]');
  if (!groupEl) return;
  const all = [...groupEl.querySelectorAll('[role="radio"]')];
  const changed = chip.getAttribute("aria-checked") !== "true";
  all.forEach((c) => {
    c.setAttribute("aria-checked", c === chip ? "true" : "false");
    c.tabIndex = c === chip ? 0 : -1;
  });
  if (focus) chip.focus();
  if (changed) emit(groupEl, chip.dataset.value);
}

function toggleDisclosure(rowEl) {
  const body = document.getElementById(rowEl.getAttribute("aria-controls") || "");
  if (!body) return;
  const open = rowEl.getAttribute("aria-expanded") !== "true";
  rowEl.setAttribute("aria-expanded", open ? "true" : "false");
  if (open) {
    body.setAttribute("data-open", "");
    body.removeAttribute("inert");
  } else {
    body.removeAttribute("data-open");
    body.setAttribute("inert", "");
  }
}

function installBehaviour() {
  if (typeof document === "undefined" || document.documentElement.dataset.ksBehaviour) return;
  document.documentElement.dataset.ksBehaviour = "1";
  // iOS only applies :active press states when a touch listener exists.
  document.addEventListener("touchstart", () => {}, { passive: true });
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const segButton = target.closest("[data-seg] > button");
    if (segButton) return selectSegment(segButton);
    const radio = target.closest('[data-chips][role="radiogroup"] [role="radio"]');
    if (radio) return selectChip(radio);
    const disc = target.closest('.item[aria-expanded][aria-controls]');
    if (disc) return toggleDisclosure(disc);
    const clear = target.closest(".search-clear");
    if (clear) {
      const input = clear.closest(".search-wrap")?.querySelector("input");
      if (input) {
        input.value = "";
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.focus();
      }
      return;
    }
    const cancel = target.closest(".search-cancel");
    if (cancel) {
      const wrap = cancel.closest(".search-wrap");
      const input = wrap?.querySelector("input");
      if (input) {
        if (input.value) {
          input.value = "";
          input.dispatchEvent(new Event("input", { bubbles: true }));
        }
        input.blur();
      }
      wrap?.classList.remove("is-focused");
    }
  });
  document.addEventListener("keydown", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
    if (!keys.includes(event.key)) return;
    const seg = target.closest("[data-seg] > button");
    const chip = target.closest('[data-chips][role="radiogroup"] [role="radio"]');
    const current = seg || chip;
    if (!current) return;
    const list = seg ? [...seg.parentElement.querySelectorAll(":scope > button")] : [...chip.closest("[data-chips]").querySelectorAll('[role="radio"]')];
    let index = list.indexOf(current);
    if (event.key === "Home") index = 0;
    else if (event.key === "End") index = list.length - 1;
    else index = (index + (event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 1) + list.length) % list.length;
    event.preventDefault();
    if (seg) selectSegment(list[index], true);
    else selectChip(list[index], true);
  });
  document.addEventListener("input", (event) => {
    const input = event.target;
    if (input instanceof HTMLInputElement && input.closest(".search-wrap")) {
      input.closest(".search-wrap").classList.toggle("has-value", Boolean(input.value));
    }
    syncDateField(input);
  });
  document.addEventListener("change", (event) => syncDateField(event.target));
  // A tap anywhere on a date row opens the picker (Chromium opens it only from its own icon otherwise).
  document.addEventListener("click", (event) => {
    const input = event.target instanceof Element ? event.target.closest(".date-field > .date-native") : null;
    if (!input || typeof input.showPicker !== "function") return;
    try {
      input.showPicker();
    } catch {
      /* not allowed here: the native control still works */
    }
  });
  document.addEventListener("focusin", (event) => {
    const wrap = event.target instanceof Element ? event.target.closest(".search-wrap") : null;
    if (wrap && event.target.matches("input")) wrap.classList.add("is-focused");
  });
  document.addEventListener("focusout", (event) => {
    const wrap = event.target instanceof Element ? event.target.closest(".search-wrap") : null;
    if (!wrap) return;
    setTimeout(() => {
      if (!wrap.contains(document.activeElement)) wrap.classList.remove("is-focused");
    }, 120);
  });
}
installBehaviour();

// ---------------------------------------------------------------------------- menu / popover

let openMenu = null;

/**
 * The safe-area insets (notch, home indicator) in px, read with a hidden probe once per viewport size (PH-05).
 */
let safeInsets = null;
export function safeAreaInsets() {
  const key = `${window.innerWidth}x${window.innerHeight}`;
  if (safeInsets?.key === key) return safeInsets;
  const probe = document.createElement("div");
  probe.style.cssText = "position:fixed;top:0;left:0;visibility:hidden;pointer-events:none;padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom)";
  document.body.append(probe);
  const style = getComputedStyle(probe);
  safeInsets = { key, top: parseFloat(style.paddingTop) || 0, bottom: parseFloat(style.paddingBottom) || 0 };
  probe.remove();
  return safeInsets;
}

/** Close an open popover menu (resolves it with undefined). */
export function closeMenus() {
  openMenu?.(undefined);
}

/**
 * Popover menu anchored to a button (§4.12). Resolves with the chosen value, or undefined.
 * menu(anchorEl, [{value, label, checked, danger, separatorBefore}], {label})
 */
export function menu(anchorEl, items = [], { label = "" } = {}) {
  closeMenus();
  return new Promise((resolve) => {
    const pop = document.createElement("div");
    pop.className = "popover";
    pop.setAttribute("role", "menu");
    if (label) pop.setAttribute("aria-label", label);
    const hasChecks = items.some((item) => item.checked !== undefined);
    pop.innerHTML = render(html`${items.map((item, i) => html`${item.separatorBefore ? html`<div class="menu-sep" role="separator"></div>` : ""}<button type="button" class="menu-item ${item.danger ? "danger" : ""}" role="${hasChecks ? "menuitemradio" : "menuitem"}" ${hasChecks ? raw(`aria-checked="${item.checked ? "true" : "false"}"`) : ""} data-i="${i}">${item.checked ? icon("check", { size: 16, stroke: 2.4, cls: "menu-check" }) : ""}<span>${item.label}</span></button>`)}`);
    // Above the topmost open sheet (overlays stack at 50 + 2n), so a menu inside a sheet can be seen
    // and tapped; toasts (60) stay above it while fewer than six sheets are open.
    const sheetLayer = Math.max(0, ...[...document.querySelectorAll(".overlay")].map((el) => Number.parseInt(getComputedStyle(el).zIndex, 10) || 0));
    if (sheetLayer) pop.style.zIndex = String(sheetLayer + 1);
    document.body.append(pop);
    const box = anchorEl?.getBoundingClientRect?.() || { left: 16, right: 16, top: 80, bottom: 80, width: 0 };
    const width = pop.offsetWidth;
    const height = pop.offsetHeight;
    const vw = document.documentElement.clientWidth;
    const vh = window.innerHeight;
    let left = Math.min(Math.max(16, box.left), vw - width - 16);
    // PH-05: inside the safe areas (8 px from the notch and the home indicator); below the anchor, else above it;
    // when it fits on neither side, on the side with more room, as high as that room (the popover scrolls) –
    // never over its own anchor.
    const safe = safeAreaInsets();
    const minTop = safe.top + 8;
    const maxBottom = vh - safe.bottom - 8;
    const below = maxBottom - (box.bottom + 6);
    const above = box.top - 6 - minTop;
    let top = box.bottom + 6;
    let originY = "top";
    let shown = height;
    if (height <= below) top = box.bottom + 6;
    else if (height <= above) {
      top = box.top - 6 - height;
      originY = "bottom";
    } else if (Math.max(below, above) >= 88) {
      shown = Math.floor(Math.max(below, above));
      pop.style.maxHeight = `${shown}px`;
      if (below >= above) top = box.bottom + 6;
      else {
        top = box.top - 6 - shown;
        originY = "bottom";
      }
    }
    top = Math.max(minTop, Math.min(top, maxBottom - shown));
    left = Math.max(16, left);
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
    pop.style.transformOrigin = `${Math.max(0, Math.min(width, box.left + box.width / 2 - left))}px ${originY}`;
    anchorEl?.setAttribute?.("aria-expanded", "true");
    requestAnimationFrame(() => pop.classList.add("is-open"));
    const buttons = [...pop.querySelectorAll(".menu-item")];
    (buttons.find((b) => b.getAttribute("aria-checked") === "true") || buttons[0])?.focus({ preventScroll: true });
    const finish = (value) => {
      if (openMenu !== finish) return;
      openMenu = null;
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("keydown", keys, true);
      window.removeEventListener("resize", dismiss);
      anchorEl?.setAttribute?.("aria-expanded", "false");
      pop.classList.remove("is-open");
      setTimeout(() => pop.remove(), 160);
      // The focus goes back to the button that opened the menu, also after a pick (W10).
      if (anchorEl?.isConnected) anchorEl.focus?.({ preventScroll: true });
      resolve(value);
    };
    const dismiss = () => finish(undefined);
    const outside = (event) => {
      if (!pop.contains(event.target) && !(anchorEl && anchorEl.contains(event.target))) finish(undefined);
    };
    const keys = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        finish(undefined);
        return;
      }
      if (event.key === "Tab") return finish(undefined);
      const index = buttons.indexOf(document.activeElement);
      if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
        event.preventDefault();
        let next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : index + (event.key === "ArrowDown" ? 1 : -1);
        next = (next + buttons.length) % buttons.length;
        buttons[next]?.focus();
      }
    };
    pop.addEventListener("click", (event) => {
      const button = event.target.closest(".menu-item");
      if (button) finish(items[Number(button.dataset.i)]?.value);
    });
    openMenu = finish;
    setTimeout(() => {
      document.addEventListener("pointerdown", outside, true);
      window.addEventListener("resize", dismiss);
    }, 0);
    document.addEventListener("keydown", keys, true);
  });
}

// ---------------------------------------------------------------------------- toast

let toastHost;

/**
 * The toast live region (role=status). app.js creates it empty when the shell starts and again after
 * every wipe, so screen readers know it before the first message arrives (W11).
 */
export function ensureToastHost() {
  if (!toastHost || !toastHost.isConnected) {
    toastHost = document.createElement("div");
    toastHost.className = "toast-host";
    toastHost.setAttribute("role", "status");
    toastHost.setAttribute("aria-live", "polite");
    document.body.append(toastHost);
  }
  return toastHost;
}

/**
 * Glass toast (§4.16): toast(message, {error, action: {label, onClick}, timeout}). An error is an
 * alert; the timer pauses while the toast is hovered or has the focus; a toast with an action
 * („Rückgängig", „Neu laden") stays at least 10 s.
 */
export function toast(message, { error = false, action = null, timeout } = {}) {
  ensureToastHost();
  // Only the newest „Rückgängig" can be tapped: an older undo would restore a state that is gone.
  if (action && action.label) toastHost.querySelectorAll(".toast.has-action").forEach((old) => old.remove());
  while (toastHost.children.length >= 2) toastHost.firstElementChild.remove();
  const element = document.createElement("div");
  element.className = `toast ${error ? "error" : ""}`;
  if (error) element.setAttribute("role", "alert");
  element.innerHTML = String(icon(error ? "exclamation-circle" : "check", { size: 18, stroke: error ? 2 : 2.4 }));
  const text = document.createElement("span");
  text.className = "toast-text";
  text.textContent = message;
  element.append(text);
  let timer;
  const remove = () => {
    clearTimeout(timer);
    element.classList.add("is-out");
    setTimeout(() => element.remove(), 260);
  };
  if (action && action.label) {
    element.classList.add("has-action");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn plain strong toast-action";
    button.textContent = action.label;
    button.addEventListener("click", () => {
      remove();
      action.onClick?.();
    });
    element.append(button);
  }
  toastHost.append(element);
  requestAnimationFrame(() => element.classList.add("is-in"));
  const hasAction = Boolean(action && action.label);
  const total = hasAction ? Math.max(10000, timeout || 0) : timeout || (error ? 6000 : 3000);
  let left = total;
  let since = Date.now();
  let held = 0; // pointer over it and/or focus inside it
  const pause = () => {
    held += 1;
    if (held === 1) {
      clearTimeout(timer);
      left = Math.max(1500, left - (Date.now() - since));
    }
  };
  const resume = () => {
    held = Math.max(0, held - 1);
    if (held === 0 && element.isConnected && !element.classList.contains("is-out")) {
      since = Date.now();
      timer = setTimeout(remove, left);
    }
  };
  element.addEventListener("mouseenter", pause);
  element.addEventListener("mouseleave", resume);
  element.addEventListener("focusin", pause);
  element.addEventListener("focusout", resume);
  timer = setTimeout(remove, total);
  return { close: remove };
}

/** Show an error from an API call (or any Error) as a toast. */
export function showError(error) {
  console.warn(error);
  toast(error?.message || "Etwas ist schiefgelaufen.", { error: true });
}

// ---------------------------------------------------------------------------- sheets

const openSheets = [];
let sheetSeq = 0;
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Can the element take the focus right now (not inert, not display:none, not visibility:hidden)? */
function canFocus(el) {
  if (el.closest("[inert]")) return false;
  if (typeof el.checkVisibility === "function") return el.checkVisibility({ visibilityProperty: true }) !== false;
  return el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
}

/** The focusable elements inside `root`, in tab order of the document (for focus traps). */
export function focusables(root) {
  return [...root.querySelectorAll(FOCUSABLE)].filter(canFocus);
}

// The element that had the focus when busy() started (a sheet opened while a button is busy returns there).
let busyFocus = null;
let busyDepth = 0;

const prefersReducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const isDialogWidth = () => window.matchMedia?.("(min-width: 700px)").matches;

function headButton(button, slot) {
  if (!button) return "";
  return html`<button type="button" class="btn plain ${button.strong ? "strong" : ""}" data-sheet-${raw(slot)} ${button.disabled ? raw("disabled") : ""}>${button.label}</button>`;
}

const QUIET_EVENTS = ["change", "input", "blur", "focusout", "focusin", "focus", "keydown", "click"];

/**
 * Close the open sheets. A route change (no options) keeps a sheet that cannot be dismissed (the
 * welcome sheet): it must be answered, not swept away by a link. `all: true` closes every sheet
 * (wipe, logout). `silent: true` (the idle-lock wipe) first swallows every event the removal could
 * fire (a focused note field sends „change" and „blur" when it goes), so no sheet handler can save
 * anything after the session ended; lib/api.js sends nothing then either.
 */
export function closeAllSheets({ all = false, silent = false } = {}) {
  let quiet = null;
  if (silent) {
    quiet = (event) => {
      event.stopImmediatePropagation();
    };
    QUIET_EVENTS.forEach((type) => window.addEventListener(type, quiet, true));
    const active = document.activeElement;
    if (active && active !== document.body && active.closest?.(".overlay, .action-overlay, .popover")) active.blur?.();
  }
  try {
    [...openSheets].reverse().forEach((s) => {
      if (all || s.dismissible) s.close(undefined, { instant: true, silent });
    });
    document.querySelectorAll(".action-overlay, .popover").forEach((el) => el.remove());
    if (!openSheets.length) document.documentElement.classList.remove("has-sheet");
  } finally {
    if (quiet) setTimeout(() => QUIET_EVENTS.forEach((type) => window.removeEventListener(type, quiet, true)), 0);
  }
}

/**
 * Bottom sheet; a centred dialog at >= 700 px (§4.18).
 * sheet(title, content, {detent = "auto"|"medium"|"large", lead, trail, foot, onClose, wide,
 *                        dismissible = true, className, ariaLabel, opener})
 *   opener: where the focus returns on close (default: the focused element, or the one focused when
 *   a busy() button started).
 *   lead / trail = {label, action(sheetApi) | "close", strong, disabled}; with no trail there is a close circle.
 * Returns {element, body, foot, close(value), done, setTitle(text), setDetent(d), markClean()}.
 * Legacy content keeps working: [data-close] closes, .sheet-actions is styled.
 */
export function sheet(title, content, options = {}) {
  const { detent = "auto", lead = null, trail = null, foot = null, onClose, wide = false, dismissible = true, className = "", ariaLabel = "" } = options;
  const titleId = `sheet-title-${++sheetSeq}`;
  // Where the focus returns: the opener given, else what had the focus (or what had it when busy() started).
  const focused = document.activeElement && document.activeElement !== document.body ? document.activeElement : null;
  const opener = options.opener instanceof Element ? options.opener : focused || (busyFocus?.isConnected ? busyFocus : null);
  // When the page draws its rows again while the sheet is open, the focus finds the new copy of the opener.
  const openerKey = opener ? focusKey(opener) : null;
  const overlay = document.createElement("div");
  overlay.className = "overlay";
  overlay.style.zIndex = String(50 + openSheets.length * 2);
  const showHead = Boolean(title || lead || trail || dismissible);
  overlay.innerHTML = render(html`
    <div class="sheet ${wide ? "wide" : ""} ${dismissible ? "" : "fixed"} ${className}" role="dialog" aria-modal="true" ${title ? raw(`aria-labelledby="${titleId}"`) : raw(`aria-label="${esc(ariaLabel || "Dialog")}"`)} data-detent="medium" tabindex="-1">
      ${dismissible ? html`<button type="button" class="sheet-grabber" aria-label="Größe ändern"></button>` : ""}
      ${showHead ? html`<div class="sheet-head">
        <div class="sheet-lead">${headButton(lead, "lead")}</div>
        <h2 class="sheet-title" id="${titleId}">${title || ""}</h2>
        <div class="sheet-trail">${trail ? headButton(trail, "trail") : dismissible ? html`<button type="button" class="sheet-close" data-close aria-label="Schließen">${icon("close", { size: 12, stroke: 2.4 })}</button>` : ""}</div>
      </div>` : ""}
      <div class="sheet-body">${content}</div>
      ${foot ? html`<div class="sheet-foot">${foot}</div>` : ""}
    </div>`);
  document.body.append(overlay);
  document.documentElement.classList.add("has-sheet");
  const element = overlay.querySelector(".sheet");
  const body = element.querySelector(".sheet-body");
  let dirty = false;
  let closed = false;
  let resolveDone;
  const done = new Promise((resolve) => (resolveDone = resolve));

  const api = {
    element,
    overlay,
    body,
    get foot() {
      return element.querySelector(".sheet-foot");
    },
    done,
    dismissible,
    close: (value, { instant = false } = {}) => close(value, instant),
    setTitle(text) {
      const h = element.querySelector(".sheet-title");
      if (h) h.textContent = text;
    },
    setDetent(value) {
      element.classList.remove("hug");
      element.dataset.detent = value === "large" ? "large" : "medium";
    },
    markClean() {
      dirty = false;
    },
    markDirty() {
      dirty = true;
    },
    get dirty() {
      return dirty;
    },
  };

  function close(value, instant = false) {
    if (closed) return;
    closed = true;
    const index = openSheets.indexOf(api);
    if (index >= 0) openSheets.splice(index, 1);
    document.removeEventListener("keydown", onKey, true);
    const finish = () => {
      overlay.remove();
      if (!openSheets.length && !document.querySelector(".action-overlay")) document.documentElement.classList.remove("has-sheet");
    };
    if (instant) finish();
    else {
      overlay.classList.remove("is-open");
      overlay.classList.add("is-closing");
      element.style.transform = "";
      const ms = prefersReducedMotion() ? 140 : 300;
      setTimeout(finish, ms);
    }
    if (!instant && opener && opener.isConnected && typeof opener.focus === "function") opener.focus({ preventScroll: true });
    else if (!instant && openerKey && !openSheets.length) refocus(document.getElementById("view") || document.body, { ...openerKey, sheet: null });
    try {
      onClose?.(value);
    } finally {
      resolveDone(value);
    }
  }

  async function requestClose() {
    if (!dismissible) return;
    if (dirty) {
      const discard = await actionSheet({ title: "Änderungen verwerfen?", actions: [{ label: "Verwerfen", value: true, danger: true }], cancel: "Weiter bearbeiten" });
      if (discard !== true) return;
    }
    close(undefined);
  }

  function onKey(event) {
    if (openSheets[openSheets.length - 1] !== api || document.querySelector(".action-overlay, .popover")) return;
    if (event.key === "Escape") {
      event.preventDefault();
      requestClose();
    } else if (event.key === "Tab") {
      const items = focusables(element);
      if (!items.length) {
        event.preventDefault();
        element.focus();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === element)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  }
  document.addEventListener("keydown", onKey, true);

  if (lead || options.confirmDiscard) {
    element.addEventListener("input", (event) => {
      if (body.contains(event.target)) dirty = true;
    });
  }

  overlay.addEventListener("click", (event) => {
    if (event.target === overlay) return requestClose();
    const closer = event.target.closest("[data-close]");
    if (closer && element.contains(closer)) return close(undefined);
    const leadButton = event.target.closest("[data-sheet-lead]");
    const trailButton = event.target.closest("[data-sheet-trail]");
    const spec = leadButton ? lead : trailButton ? trail : null;
    if (spec) {
      if (typeof spec.action === "function") spec.action(api);
      // „Abbrechen" without its own action asks „Änderungen verwerfen?" like a tap outside or Escape.
      else if (leadButton && dismissible) requestClose();
      else close(undefined);
    }
    if (event.target.closest(".sheet-grabber")) api.setDetent(element.dataset.detent === "large" && !element.classList.contains("hug") ? "medium" : "large");
  });

  // Detent: medium if the content fits, otherwise large – hugging its content (no empty band between
  // the content and the foot); the grabber still makes it full height.
  const fit = () => {
    if (detent === "large" || detent === "medium") {
      element.dataset.detent = detent;
      return;
    }
    element.classList.remove("hug");
    element.dataset.detent = "medium";
    const overflowing = body.scrollHeight > body.clientHeight + 1;
    if (overflowing) {
      element.dataset.detent = "large";
      element.classList.add("hug");
    }
  };
  fit();
  requestAnimationFrame(() => {
    if (detent === "auto") fit();
    requestAnimationFrame(() => overlay.classList.add("is-open"));
  });

  enableDrag(api, element, dismissible, requestClose);
  fitSheetHead(element);
  fitSettingRows(element);
  normalizeHeadings(element);

  // Focus: the field marked autofocus, the first field on desktop, else the dialog itself
  // (on phones a focused field opens the keyboard over a sheet that was only opened to read).
  const touch = window.matchMedia?.("(pointer: coarse), (hover: none)").matches;
  setTimeout(() => {
    if (closed) return;
    const target = element.querySelector("[autofocus]") || (touch ? null : body.querySelector("input:not([type=hidden]):not([type=checkbox]), select, textarea"));
    (target || element).focus({ preventScroll: true });
  }, 60);

  openSheets.push(api);
  return api;
}

let measureCanvas = null;

/**
 * The sheet title takes its own row under „Abbrechen" and „Sichern" when its longest word does not fit
 * between them (large text sizes, W13): a title is never broken inside a word. Rechecked on resize.
 */
function fitSheetHead(element) {
  const head = element.querySelector(".sheet-head");
  const title = head?.querySelector(".sheet-title");
  if (!head || !title) return;
  const check = () => {
    const words = (title.textContent || "").split(/\s+/).filter(Boolean);
    if (!words.length) return head.classList.remove("stacked");
    measureCanvas ||= document.createElement("canvas");
    const ctx = measureCanvas.getContext("2d");
    if (!ctx) return;
    const style = getComputedStyle(title);
    ctx.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const longest = Math.max(...words.map((word) => ctx.measureText(word).width));
    // The buttons' own widths (their grid cells stretch to share the free space).
    const width = (slot) => Math.max(0, ...[...(head.querySelector(slot)?.children || [])].map((el) => el.getBoundingClientRect().width));
    const lead = width(".sheet-lead");
    const trail = width(".sheet-trail");
    const padding = parseFloat(getComputedStyle(head).paddingLeft) + parseFloat(getComputedStyle(head).paddingRight);
    const room = head.clientWidth - padding - 2 * Math.max(lead, trail) - 16;
    head.classList.toggle("stacked", longest > room);
  };
  check();
  if ("ResizeObserver" in window) new ResizeObserver(check).observe(head);
}

const fittedGroups = new WeakSet();

/**
 * PH-10 (fix 2): a settings value goes under its title (`stack-value`, iOS value cells) when the title's longest
 * word and the whole value do not fit side by side, or the value would need more than 60 % of the row: a title
 * is never broken inside a word and a value never ends in „…". Measured with the canvas (the computed fonts),
 * rechecked when a group changes its width.
 */
export function fitSettingRows(root) {
  if (!root?.querySelectorAll) return;
  const items = [...root.querySelectorAll(".item.setting")].filter((item) => item.querySelector(":scope > .value"));
  if (!items.length) return;
  measureCanvas ||= document.createElement("canvas");
  const ctx = measureCanvas.getContext("2d");
  if (!ctx) return;
  const textWidth = (el, text) => {
    const style = getComputedStyle(el);
    ctx.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    return ctx.measureText(text).width + (parseFloat(style.letterSpacing) || 0) * text.length;
  };
  const check = (item) => {
    if (!item.isConnected || !item.clientWidth) return;
    const value = item.querySelector(":scope > .value");
    const title = item.querySelector(":scope > .body .title");
    if (!value || !title) return item.classList.remove("stack-value");
    const style = getComputedStyle(item);
    const room = item.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const words = (title.textContent || "").split(/\s+/).filter(Boolean);
    const longest = Math.max(0, ...words.map((word) => textWidth(title, word)));
    const text = (value.textContent || "").replace(/\s+/g, " ").trim();
    let wanted = text ? textWidth(value, text) : 0;
    for (const el of value.querySelectorAll("svg, img")) wanted += el.getBoundingClientRect().width + 6;
    const shown = [...item.children].filter((el) => getComputedStyle(el).display !== "none");
    const others = shown.filter((el) => el !== value && !el.classList.contains("body")).reduce((sum, el) => sum + el.getBoundingClientRect().width, 0);
    const gaps = (parseFloat(style.columnGap) || 0) * Math.max(0, shown.length - 1);
    item.classList.toggle("stack-value", longest + wanted + others + gaps + 4 > room || wanted > room * 0.6);
  };
  items.forEach(check);
  if (!("ResizeObserver" in window)) return;
  for (const group of new Set(items.map((item) => item.parentElement).filter(Boolean))) {
    if (fittedGroups.has(group)) continue;
    fittedGroups.add(group);
    let width = group.clientWidth;
    new ResizeObserver(() => {
      if (!group.isConnected || Math.abs(group.clientWidth - width) < 1) return;
      width = group.clientWidth;
      group.querySelectorAll(":scope > .item.setting").forEach(check);
    }).observe(group);
  }
}

/** [P1] drag the grabber or head: down to close, up to grow (phones only). */
function enableDrag(api, element, dismissible, requestClose) {
  let start = null;
  const handle = (event) => event.target.closest(".sheet-grabber, .sheet-head") && !event.target.closest("button:not(.sheet-grabber), a, input");
  element.addEventListener("pointerdown", (event) => {
    if (isDialogWidth() || !handle(event) || event.button > 0) return;
    start = { y: event.clientY, t: performance.now(), id: event.pointerId, moved: false };
  });
  element.addEventListener("pointermove", (event) => {
    if (!start || event.pointerId !== start.id) return;
    const dy = event.clientY - start.y;
    if (!start.moved && Math.abs(dy) < 6) return;
    if (!start.moved) {
      start.moved = true;
      element.setPointerCapture?.(event.pointerId);
      element.classList.add("is-dragging");
    }
    const offset = dy > 0 ? (dismissible ? dy : dy * 0.3) : dy * 0.3;
    element.style.transform = `translateY(${offset}px)`;
    start.dy = dy;
    start.v = dy / Math.max(1, performance.now() - start.t);
  });
  const end = (event) => {
    if (!start || event.pointerId !== start.id) return;
    const { dy = 0, v = 0, moved } = start;
    start = null;
    element.classList.remove("is-dragging");
    element.style.transform = "";
    if (!moved) return;
    const height = element.offsetHeight || 1;
    if (dismissible && (dy > height * 0.25 || v > 0.5)) requestClose();
    else if (element.dataset.detent === "medium" && dy < -60) api.setDetent("large");
  };
  element.addEventListener("pointerup", end);
  element.addEventListener("pointercancel", end);
}

/**
 * Action sheet (§4.18): actionSheet({title, message, actions: [{label, value, danger, bold}], cancel})
 * → Promise<value | undefined>. On desktop a centred alert.
 */
export function actionSheet({ title = "", message = "", actions = [], cancel = "Abbrechen" } = {}) {
  return new Promise((resolve) => {
    const opener = document.activeElement;
    const id = `as-${++sheetSeq}`;
    const overlay = document.createElement("div");
    overlay.className = "action-overlay";
    overlay.style.zIndex = String(60 + openSheets.length * 2);
    overlay.innerHTML = render(html`<div class="action-sheet" role="alertdialog" aria-modal="true" tabindex="-1" ${title ? raw(`aria-labelledby="${id}-t"`) : ""} ${message ? raw(`aria-describedby="${id}-m"`) : ""}>
      <div class="as-group">
        ${title || message ? html`<div class="as-head">${title ? html`<p class="as-title" id="${id}-t">${title}</p>` : ""}${message ? html`<p class="as-message" id="${id}-m">${message}</p>` : ""}</div>` : ""}
        ${actions.map((a, i) => html`<button type="button" class="as-btn ${a.danger ? "danger" : ""} ${a.bold ? "bold" : ""}" data-as="${i}">${a.label}</button>`)}
      </div>
      <div class="as-group cancel"><button type="button" class="as-btn as-cancel" data-as-cancel>${cancel}</button></div>
    </div>`);
    document.body.append(overlay);
    document.documentElement.classList.add("has-sheet");
    requestAnimationFrame(() => requestAnimationFrame(() => overlay.classList.add("is-open")));
    let finished = false;
    const finish = (value) => {
      if (finished) return;
      finished = true;
      document.removeEventListener("keydown", onKey, true);
      overlay.classList.remove("is-open");
      overlay.classList.add("is-closing");
      setTimeout(() => {
        overlay.remove();
        if (!openSheets.length && !document.querySelector(".action-overlay")) document.documentElement.classList.remove("has-sheet");
      }, prefersReducedMotion() ? 120 : 260);
      if (opener && opener.isConnected) opener.focus?.({ preventScroll: true });
      resolve(value);
    };
    const buttons = [...overlay.querySelectorAll(".as-btn")];
    const onKey = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        finish(undefined);
      } else if (event.key === "Tab") {
        event.preventDefault();
        const index = buttons.indexOf(document.activeElement);
        const next = index < 0 ? (event.shiftKey ? buttons.length - 1 : 0) : (index + (event.shiftKey ? -1 : 1) + buttons.length) % buttons.length;
        buttons[next].focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    overlay.addEventListener("click", (event) => {
      if (event.target === overlay) return finish(undefined);
      if (event.target.closest("[data-as-cancel]")) return finish(undefined);
      const button = event.target.closest("[data-as]");
      if (button) finish(actions[Number(button.dataset.as)]?.value);
    });
    // Focus the dialog itself (title and message are read first); Tab reaches the buttons.
    setTimeout(() => overlay.querySelector(".action-sheet")?.focus({ preventScroll: true }), 40);
  });
}

/** Yes/no question as an action sheet. Resolves true/false. (compat) */
export function confirmDialog(title, text, { confirm = "OK", danger = false } = {}) {
  return actionSheet({ title, message: text, actions: [{ label: confirm, value: true, danger, bold: !danger }] }).then((value) => value === true);
}

// ---------------------------------------------------------------------------- busy, copy

/**
 * The „Sichern" of a sheet form (W12): dimmed while the form is incomplete, but still tappable – a tap then
 * marks what is missing and focuses the first such field (the page's save() does that). Only while it saves
 * is it really disabled. submitState(button, {busy, ready})
 */
export function submitState(button, { busy: saving = false, ready = true } = {}) {
  if (!button) return;
  button.disabled = Boolean(saving);
  button.classList.toggle("is-incomplete", !ready);
  // PH-09: VoiceOver hears the dimmed state too; aria-disabled keeps the button focusable and tappable
  if (ready) button.removeAttribute("aria-disabled");
  else button.setAttribute("aria-disabled", "true");
}

/**
 * While a switch or field saves, it keeps the focus and ignores taps – instead of `disabled`, which would
 * drop the focus onto the page (W10). → release()
 */
export function hold(control) {
  if (!control) return () => {};
  const block = (event) => event.preventDefault();
  control.addEventListener("click", block, true);
  control.setAttribute("aria-busy", "true");
  control.classList.add("is-held");
  return () => {
    control.removeEventListener("click", block, true);
    control.removeAttribute("aria-busy");
    control.classList.remove("is-held");
  };
}

/** While busy, taps on the button do nothing (it stays focusable, W11). */
function swallowClick(event) {
  event.preventDefault();
  event.stopImmediatePropagation();
}

/**
 * Button loading state (§4.11): label stays, spinner replaces the leading glyph, width locked. The
 * button keeps the focus (aria-disabled, taps ignored) instead of becoming disabled, so the focus
 * never falls back to the page; a sheet opened meanwhile returns the focus to it.
 */
export async function busy(button, action) {
  if (!button) return action();
  if (busyDepth === 0) busyFocus = document.activeElement && document.activeElement !== document.body ? document.activeElement : button;
  busyDepth += 1;
  const lockWidth = button.style.minWidth;
  button.style.minWidth = `${button.offsetWidth}px`;
  const spinner = document.createElement("span");
  spinner.className = "spinner";
  spinner.setAttribute("aria-hidden", "true");
  const leading = [...button.children].find((child) => child.tagName.toLowerCase() === "svg" && child === button.firstElementChild);
  if (leading) leading.replaceWith(spinner);
  else button.prepend(spinner);
  button.setAttribute("aria-busy", "true");
  button.classList.add("loading");
  const hadAria = button.getAttribute("aria-disabled");
  const wasIncomplete = button.classList.contains("is-incomplete");
  button.setAttribute("aria-disabled", "true");
  button.addEventListener("click", swallowClick, true);
  try {
    return await action();
  } finally {
    if (spinner.isConnected) {
      if (leading) spinner.replaceWith(leading);
      else spinner.remove();
    }
    button.removeAttribute("aria-busy");
    button.classList.remove("loading");
    button.removeEventListener("click", swallowClick, true);
    // A dimmed „Sichern" (submitState, PH-09) owns its aria-disabled: it follows the form's state of now.
    if (wasIncomplete || button.classList.contains("is-incomplete")) {
      if (button.classList.contains("is-incomplete")) button.setAttribute("aria-disabled", "true");
      else button.removeAttribute("aria-disabled");
    } else if (hadAria === null) button.removeAttribute("aria-disabled");
    else button.setAttribute("aria-disabled", hadAria);
    button.style.minWidth = lockWidth;
    busyDepth = Math.max(0, busyDepth - 1);
    if (busyDepth === 0) busyFocus = null;
  }
}

/** The old way, for browsers without the Clipboard API (or when it refuses): true only if it worked. */
function legacyCopy(text) {
  const focused = document.activeElement;
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.setAttribute("aria-hidden", "true");
  area.style.position = "fixed";
  area.style.top = "0";
  area.style.left = "0";
  area.style.opacity = "0";
  document.body.append(area);
  let ok = false;
  try {
    area.select();
    area.setSelectionRange(0, area.value.length);
    ok = document.execCommand("copy") === true;
  } catch {
    ok = false;
  } finally {
    area.remove();
    if (focused && focused !== document.body && focused.isConnected) focused.focus?.({ preventScroll: true });
  }
  return ok;
}

export const COPY_FAILED = "Kopieren hat nicht geklappt. Markiere den Text und kopiere ihn selbst.";

/**
 * Copy text to the clipboard (call it from a tap). Resolves true only when the text was copied, and
 * never reports success when it was not. Toasts `message` on success and `error` on failure;
 * null leaves the toast to the caller.
 */
export async function copyText(text, { message = "Kopiert.", error = COPY_FAILED } = {}) {
  const value = String(text ?? "");
  let ok = false;
  try {
    if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") throw new Error("no clipboard");
    await navigator.clipboard.writeText(value);
    ok = true;
  } catch {
    ok = legacyCopy(value);
  }
  if (ok && message) toast(message);
  else if (!ok && error) toast(error, { error: true });
  return ok;
}

// ---------------------------------------------------------------------------- row metas (W17)

/**
 * A one-line row meta („Internet & Mobilfunk · DKB") never ends in a segment that collapsed to „…": when
 * less than about three letters of its last „ · " segment would show, that segment is dropped. Runs over
 * the rows in `root` that are laid out (a content-visibility group that is skipped is checked later).
 * A meta marked data-fit="whole" (a row between own accounts, SW-12: „Eigene Konten · DKB") loses its trailing
 * segments whole, last first, until it fits; when even its first segment does not fit, it takes a second line.
 * So such a meta never ends in „…".
 */
export function fitMetas(root) {
  if (!root || typeof document.createRange !== "function") return;
  const laidOut = (m) => m.isConnected && m.checkVisibility?.({ contentVisibilityAuto: true }) !== false;
  const over = (m) => m.scrollWidth > m.clientWidth + 1 && getComputedStyle(m).whiteSpace === "nowrap";
  const whole = [...root.querySelectorAll('.item .meta[data-fit="whole"]')].filter(laidOut);
  for (let pass = 0; pass < 3; pass += 1) {
    const nodes = whole.filter(over).map(lastSegmentNode).filter(Boolean);
    if (!nodes.length) break;
    for (const node of nodes) node.nodeValue = node.nodeValue.slice(0, node.nodeValue.lastIndexOf(" · "));
  }
  for (const meta of whole.filter(over)) meta.classList.add("wrap");
  const metas = [...root.querySelectorAll(".item .meta")].filter((m) => m.dataset.fit !== "whole" && m.textContent.includes(" · "));
  for (let pass = 0; pass < 3; pass += 1) {
    const cut = [];
    for (const meta of metas) {
      // A group skipped by content-visibility is not laid out: it is checked when it comes into view.
      if (!meta.isConnected || meta.checkVisibility?.({ contentVisibilityAuto: true }) === false) continue;
      if (meta.scrollWidth <= meta.clientWidth + 1) continue;
      if (getComputedStyle(meta).whiteSpace !== "nowrap") continue;
      const node = lastSegmentNode(meta);
      if (!node) continue;
      const range = document.createRange();
      const at = node.nodeValue.lastIndexOf(" · ");
      range.setStart(node, at + 3);
      range.setEnd(node, node.nodeValue.length);
      const shown = meta.getBoundingClientRect().right - range.getBoundingClientRect().left;
      if (shown < 36) cut.push([node, at]);
    }
    if (!cut.length) return;
    for (const [node, at] of cut) node.nodeValue = node.nodeValue.slice(0, at);
  }
}

/**
 * Money values never end in „…" and never push the page sideways (QA-05): a hero amount or a tile value that
 * is wider than its box gets a smaller font until it fits (at least 12 px). Runs after every render (the
 * shell) and after a page redraws its content in place; the next run starts again from the CSS size.
 */
export function fitAmounts(root) {
  if (!root) return;
  for (const el of root.querySelectorAll(".hero-value, .tile .value, .sheet-amount")) {
    el.style.removeProperty("font-size");
    if (!el.isConnected || !el.clientWidth || el.scrollWidth <= el.clientWidth + 1) continue;
    const size = parseFloat(getComputedStyle(el).fontSize) || 0;
    if (!size) continue;
    let next = Math.max(12, Math.floor((size * el.clientWidth) / el.scrollWidth));
    el.style.fontSize = `${next}px`;
    while (next > 12 && el.scrollWidth > el.clientWidth + 1) {
      next -= 1;
      el.style.fontSize = `${next}px`;
    }
  }
}

function lastSegmentNode(meta) {
  const walker = document.createTreeWalker(meta, NodeFilter.SHOW_TEXT);
  let found = null;
  while (walker.nextNode()) if (walker.currentNode.nodeValue.includes(" · ")) found = walker.currentNode;
  return found;
}

// ---------------------------------------------------------------------------- focus across re-renders (W10)

const CSS_ESCAPE = (value) => (typeof CSS !== "undefined" && CSS.escape ? CSS.escape(String(value)) : String(value).replace(/["\\]/g, "\\$&"));
const GENERATED_ID = /(?:^|-)\d+$|^(?:sheet-title|disclosure|as)-/;
const VOLATILE_DATA = /^data-(?:i|open|state|original)$/;

/**
 * A description of the focused element that survives a re-render: selectors from its id, name,
 * data-* attributes (e.g. data-action + data-id), its place in a segmented control or chip group,
 * its aria-label, and its text. null for nothing focused.
 */
export function focusKey(el) {
  if (!(el instanceof Element) || el === document.body || el === document.documentElement) return null;
  const tag = el.tagName.toLowerCase();
  const selectors = [];
  if (el.id && !GENERATED_ID.test(el.id)) selectors.push(`#${CSS_ESCAPE(el.id)}`);
  const control = el.closest("[data-seg], [data-chips]");
  if (control && el.dataset.value !== undefined) {
    const attr = control.hasAttribute("data-seg") ? "data-seg" : "data-chips";
    selectors.push(`[${attr}="${CSS_ESCAPE(control.getAttribute(attr))}"] [data-value="${CSS_ESCAPE(el.dataset.value)}"]`);
  }
  const name = el.getAttribute("name");
  if (name) {
    if (el.type === "radio" || el.type === "checkbox") selectors.push(`${tag}[name="${CSS_ESCAPE(name)}"][value="${CSS_ESCAPE(el.value)}"]`);
    selectors.push(`${tag}[name="${CSS_ESCAPE(name)}"]`);
  }
  const data = el.getAttributeNames().filter((a) => a.startsWith("data-") && !VOLATILE_DATA.test(a));
  if (data.length) selectors.push(`${tag}${data.map((a) => `[${a}="${CSS_ESCAPE(el.getAttribute(a))}"]`).join("")}`);
  const label = el.getAttribute("aria-label");
  if (label) selectors.push(`${tag}[aria-label="${CSS_ESCAPE(label)}"]`);
  const href = el.getAttribute("href");
  if (tag === "a" && href) selectors.push(`a[href="${CSS_ESCAPE(href)}"]`);
  const sheetEl = el.closest(".sheet");
  return {
    selectors, tag, text: (el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 80),
    sheet: sheetEl ? (sheetEl.querySelector(".sheet-title")?.textContent || "").trim() : null,
  };
}

/**
 * Put the focus back on the element a focusKey() describes, inside `root` (or, for an element of a
 * sheet, inside the open sheet with the same title). Falls back to the view's title, so the focus is
 * never left on <body>. Returns the focused element.
 */
export function refocus(root, key) {
  const active = document.activeElement;
  const lost = !active || active === document.body || !active.isConnected;
  if (!key) {
    if (!lost || !root) return null;
    return focusTitle(root);
  }
  let scopes = [root];
  if (key.sheet !== null) {
    const sheets = [...document.querySelectorAll("body > .overlay .sheet")].reverse();
    scopes = sheets.filter((s) => (s.querySelector(".sheet-title")?.textContent || "").trim() === key.sheet);
    if (!scopes.length) scopes = sheets.slice(0, 1);
  }
  for (const scope of scopes.filter(Boolean)) {
    for (const selector of key.selectors) {
      let found = null;
      try {
        found = [...scope.querySelectorAll(selector)].find(canFocus) || null;
      } catch {
        found = null;
      }
      if (found) {
        found.focus({ preventScroll: true });
        return found;
      }
    }
    if (key.text) {
      const same = [...scope.querySelectorAll(key.tag)].find((el) => canFocus(el) && (el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 80) === key.text);
      if (same) {
        same.focus({ preventScroll: true });
        return same;
      }
    }
  }
  const still = document.activeElement;
  if (still && still !== document.body && still.isConnected) return still;
  return root ? focusTitle(root) : null;
}

/** Focus the title (h1) of a view, or the first heading in a sheet (tabindex=-1, no scrolling). */
export function focusTitle(root) {
  const heading = root.querySelector("h1, .sheet-title, h2");
  if (!heading) return null;
  if (!heading.hasAttribute("tabindex")) heading.setAttribute("tabindex", "-1");
  heading.focus({ preventScroll: true });
  return heading;
}

// ---------------------------------------------------------------------------- empty, skeleton

/**
 * The one card for a page that could not load (FR4-10): a red icon and the title (one sentence, always ending in
 * „."), the reason (the German text of an ApiError with a status, else „Bitte versuch es gleich noch einmal.") and
 * „Erneut versuchen" (data-retry: each page listens to [data-retry]). Only our own German texts reach the screen.
 */
export function errorCard(title, error) {
  const reason = error && error.status !== undefined && typeof error.message === "string" && error.message.trim()
    ? error.message : "Bitte versuch es gleich noch einmal.";
  return html`<div class="card load-error" role="alert">
    <p class="load-error-title">${icon("exclamation-circle", { size: 20 })}<span>${sentence(title)}</span></p>
    <p class="load-error-text">${reason}</p>
    <button type="button" class="btn small" data-retry>${icon("refresh", { size: 16 })}Erneut versuchen</button>
  </div>`;
}

/**
 * Empty state (§4.17): emptyState({icon, title, text, action, level}); action is markup or
 * {label, href | action, primary}; level: heading level of the title (2 by default, 3 inside a
 * section). compat: emptyState(icon, title, text, actionHtml).
 */
export function emptyState(a, b, c, d) {
  const o = a && typeof a === "object" && !isTemplate(a) ? a : { icon: a, title: b, text: c, action: d };
  let action = o.action || "";
  if (action && typeof action === "object" && !isTemplate(action) && action.label) {
    const cls = `btn ${action.primary ? "primary" : ""}`;
    action = action.href ? html`<a class="${cls}" href="${action.href}">${action.label}</a>` : html`<button type="button" class="${cls}" data-action="${action.action || ""}">${action.label}</button>`;
  }
  const level = o.level === 3 ? 3 : 2;
  return html`<div class="empty"><span class="empty-icon" aria-hidden="true">${icon(o.icon || "dots", { size: 28 })}</span>
    ${o.title ? (level === 3 ? html`<h3 class="empty-title">${o.title}</h3>` : html`<h2 class="empty-title">${o.title}</h2>`) : ""}${o.text ? html`<p>${o.text}</p>` : ""}${action ? html`<div class="empty-action">${action}</div>` : ""}</div>`;
}

const skRows = (n) => html`<div class="group sk-group">${Array.from({ length: n }, () => html`<div class="sk-row"><span class="skeleton sk-avatar"></span><span class="sk-lines"><span class="skeleton sk-line w60"></span><span class="skeleton sk-line w40"></span></span></div>`)}</div>`;
const skHero = () => html`<div class="sk-hero"><span class="skeleton sk-line w55"></span><span class="skeleton sk-value"></span><span class="skeleton sk-line w80"></span><span class="skeleton sk-line w60"></span></div>`;

/**
 * Loading placeholder in the shape of the final layout (§4.17): "list" (title + rows), "hero"
 * (title + hero), "start" (title, hero, card, rows) for a whole page; a number n = only n rows,
 * for a part of a page (compat).
 */
export function skeleton(kind = "list") {
  // role="status" with a spoken text, not a bare aria-label on a <div> (axe aria-prohibited-attr, W11).
  const loading = html`<span class="sr-only">Wird geladen</span>`;
  if (isNum(kind)) return html`<div class="skeleton-rows" role="status">${loading}${skRows(Math.max(1, Math.min(8, kind)))}</div>`;
  const title = html`<div class="sk-titlebar"><span class="skeleton sk-title"></span></div>`;
  let content;
  if (kind === "hero") content = html`${title}${skHero()}`;
  else if (kind === "start") content = html`${title}${skHero()}<div class="skeleton sk-card"></div>${skRows(3)}`;
  else content = html`${title}${skRows(5)}`;
  return html`<div class="skeleton-page" role="status">${loading}${content}</div>`;
}
