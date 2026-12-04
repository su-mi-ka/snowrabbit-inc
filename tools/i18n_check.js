#!/usr/bin/env node
// Checks that the Japanese and English UI texts match: same keys in both,
// no empty strings, and every t("key") used in public/*.js and index.html
// exists in both. Prints a JSON report; exit code 0 when everything matches.
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const pub = path.join(__dirname, "..", "public");
const src = fs.readFileSync(path.join(pub, "i18n.js"), "utf8");
const store = {};
const el = () => ({ setAttribute() {}, textContent: "", innerHTML: "", dataset: {}, classList: { toggle() {}, add() {}, remove() {} } });
const sandbox = {
  console,
  localStorage: { getItem: (k) => store[k] || null, setItem: (k, v) => { store[k] = String(v); } },
  navigator: { language: "ja-JP", languages: ["ja-JP"] },
  document: { documentElement: { lang: "ja", setAttribute() {} }, querySelectorAll: () => [], getElementById: () => null, title: "", createElement: el },
  window: {},
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(src + "\n;globalThis.__I18N = I18N;", sandbox);
const I18N = sandbox.__I18N;
const ja = Object.keys(I18N.ja || {});
const en = Object.keys(I18N.en || {});
const onlyJa = ja.filter((k) => !(k in I18N.en));
const onlyEn = en.filter((k) => !(k in I18N.ja));
const empty = [];
for (const lang of ["ja", "en"]) {
  for (const [k, v] of Object.entries(I18N[lang])) {
    if (typeof v === "string" && v.trim() === "") empty.push(lang + ":" + k);
  }
}
const used = new Set();
for (const f of fs.readdirSync(pub)) {
  if (!/\.(js|html)$/.test(f)) continue;
  const text = fs.readFileSync(path.join(pub, f), "utf8");
  for (const m of text.matchAll(/\bt\(\s*["']([A-Za-z0-9_]+)["']\s*\)/g)) used.add(m[1]);
  for (const m of text.matchAll(/data-i18n(?:-[a-z]+)?=["']([A-Za-z0-9_]+)["']/g)) used.add(m[1]);
}
const missing = [...used].filter((k) => !(k in I18N.ja) || !(k in I18N.en)).sort();
const report = { ja: ja.length, en: en.length, used: used.size, onlyJa, onlyEn, empty, missing };
console.log(JSON.stringify(report, null, 1));
process.exit(onlyJa.length || onlyEn.length || empty.length || missing.length ? 1 : 0);
