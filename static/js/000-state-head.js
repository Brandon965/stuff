"use strict";
const $ = (s, r = document) => r.querySelector(s);
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const k of kids.flat()) { if (k == null || k === false) continue; e.append(k.nodeType ? k : document.createTextNode(String(k))); }
  return e;
}
async function api(path, opts = {}) {
  const o = { headers: { "Content-Type": "application/json" }, ...opts };
  if (o.body && typeof o.body !== "string" && !(o.body instanceof FormData)) o.body = JSON.stringify(o.body);
  if (o.body instanceof FormData) delete o.headers;
  const r = await fetch(path, o);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
function fillSelect(sel, options, value) {
  sel.replaceChildren(...options.map(o => typeof o === "object" ? el("option", { value: o.value }, o.label) : el("option", { value: o }, o)));
  if (value !== undefined) sel.value = value;
}

let S = null;        // server state
let cfg = null;      // current config
let uid = 1;
let jobs = [];
let selJob = null;
const pvPending = new Map();   // preview job id -> {label, frame}
const pvHist = [];             // finished previews, oldest first: {id,label,frame,img,size,srcImg,srcSize}
let pvA = "src", pvB = null, pvActual = false;
const pvPick = new Set();      // model paths ticked for "render several models"
let saveT = null, scriptT = null;
