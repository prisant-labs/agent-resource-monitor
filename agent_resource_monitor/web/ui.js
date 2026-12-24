// Small helpers that every part of the page uses.
"use strict";

const $ = (id) => document.getElementById(id);

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "class") node.className = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

const gb = (mb) => (mb >= 1024 ? (mb / 1024).toFixed(1) + " GB" : mb > 0 && mb < 1 ? "<1 MB" : Math.round(mb) + " MB");
const pct = (v) => (v === null ? "–" : v.toFixed(1) + "%");
const plain = (n) => n.toLocaleString("en-US");
const many = (n, one, more) => n + " " + (n === 1 ? one : more || one + "s");

function span(ms) {
  if (ms === null || ms === undefined) return "–";
  const min = ms / 60_000;
  if (min < 1) return "under a minute";
  if (min < 90) return Math.round(min) + " min";
  if (min < 48 * 60) return Math.round(min / 60) + " h";
  return Math.round(min / 1440) + " days";
}
