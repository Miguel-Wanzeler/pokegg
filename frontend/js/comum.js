"use strict";
const $ = (s) => document.querySelector(s);
function esc(t) {
  return String(t ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function nomeBonito(nome) { return nome.replace(/-/g, " "); }
function tiposHtml(tiposPt) {
  return `<span class="tipos">${tiposPt.map((t) => `<span class="tipo">${esc(t)}</span>`).join("")}</span>`;
}
async function api(caminho, opcoes) {
  const resp = await fetch(caminho, opcoes);
  if (!resp.ok) {
    let detalhe = "";
    try { detalhe = (await resp.json()).detail || ""; } catch { /* sem corpo JSON */ }
    throw new Error(detalhe || `HTTP ${resp.status}`);
  }
  return resp.json();
}
function cardPoke(p, extra = "") {
  return `<a class="card poke" href="/pokemon.html?nome=${encodeURIComponent(p.nome)}">
    ${p.sprite ? `<img src="${esc(p.sprite)}" alt="${esc(nomeBonito(p.nome))}" loading="lazy">` : ""}
    <span class="nome">${esc(nomeBonito(p.nome))}</span>${tiposHtml(p.tipos_pt || [])}${extra}</a>`;
}
// Sprite externo fora do ar / bloqueado: troca pelo placeholder local.
document.addEventListener("error", (ev) => {
  const img = ev.target;
  if (img.tagName === "IMG" && !img.src.endsWith("/img/sem-sprite.svg")) {
    img.src = "/img/sem-sprite.svg";
  }
}, true);
// Nav de conta: "Entrar" deslogado; e-mail + Sair logado.
async function montarNavConta() {
  const nav = document.querySelector("header nav");
  if (!nav) return;
  const item = document.createElement("span");
  item.className = "conta-nav";
  nav.appendChild(item);
  try {
    const eu = await api("/api/auth/eu");
    item.innerHTML = `<span class="conta-email" title="${esc(eu.email)}">${esc(eu.email)}</span>
      <button type="button" id="sair">Sair</button>`;
    $("#sair").addEventListener("click", async () => {
      await api("/api/auth/logout", { method: "POST" }).catch(() => {});
      location.reload();
    });
  } catch {
    item.innerHTML = `<a href="/login.html">Entrar</a>`;
  }
}
montarNavConta();
