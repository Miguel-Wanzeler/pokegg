"use strict";
const $ = (s) => document.querySelector(s);
function esc(t) {
  return String(t ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Nome de exibição capitalizado a partir do slug da PokéAPI ("mr-mime" -> "Mr. Mime").
// Todo nome exibido passa por aqui: cards, selects, título, alt, habilidades, times.
const NOMES_ESPECIAIS = {
  "mr-mime": "Mr. Mime", "mr-rime": "Mr. Rime", "mime-jr": "Mime Jr.",
  "farfetchd": "Farfetch'd", "sirfetchd": "Sirfetch'd", "ho-oh": "Ho-Oh",
  "porygon-z": "Porygon-Z", "porygon2": "Porygon2", "type-null": "Type: Null",
  "jangmo-o": "Jangmo-o", "hakamo-o": "Hakamo-o", "kommo-o": "Kommo-o",
  "tapu-koko": "Tapu Koko", "tapu-lele": "Tapu Lele",
  "tapu-bulu": "Tapu Bulu", "tapu-fini": "Tapu Fini",
  "tauros-paldea-combat-breed": "Tauros de Paldea (Combat)",
  "tauros-paldea-blaze-breed": "Tauros de Paldea (Blaze)",
  "tauros-paldea-aqua-breed": "Tauros de Paldea (Aqua)",
};
const REGIOES = { alola: "de Alola", galar: "de Galar", hisui: "de Hisui", paldea: "de Paldea" };
const PALAVRAS_MENORES = new Set(["of", "the", "de"]);
function nomeBonito(nome) {
  const slug = String(nome ?? "").trim().toLowerCase();
  if (!slug) return "";
  if (NOMES_ESPECIAIS[slug]) return NOMES_ESPECIAIS[slug];
  const partes = slug.split("-");
  // Forma regional no fim: "raichu-alola" -> "Raichu de Alola".
  const regiao = partes.length > 1 ? REGIOES[partes[partes.length - 1]] : null;
  const base = regiao ? partes.slice(0, -1) : partes;
  const bonito = base.map((p, i) => {
    if (p === "male") return "♂";
    if (p === "female") return "♀";
    if (i > 0 && PALAVRAS_MENORES.has(p)) return p;
    return p.charAt(0).toUpperCase() + p.slice(1);
  }).join(" ");
  return regiao ? `${bonito} ${regiao}` : bonito;
}

function slugTipo(tipoPt) {
  return String(tipoPt).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}
function tiposHtml(tiposPt) {
  return `<span class="tipos">${(tiposPt || []).map((t) =>
    `<span class="tipo" data-tipo="${esc(slugTipo(t))}">${esc(t)}</span>`).join("")}</span>`;
}

async function api(caminho, opcoes) {
  const controle = new AbortController();
  const timer = setTimeout(() => controle.abort(), 20000);
  let resp;
  try {
    resp = await fetch(caminho, { ...opcoes, signal: controle.signal });
  } catch {
    throw new Error("Sem conexão com o servidor. Confere sua internet e tenta de novo.");
  } finally {
    clearTimeout(timer);
  }
  if (!resp.ok) {
    let detalhe = "";
    try { detalhe = (await resp.json()).detail || ""; } catch { /* sem corpo JSON */ }
    const erro = new Error(detalhe || `HTTP ${resp.status}`);
    erro.status = resp.status;
    throw erro;
  }
  return resp.json();
}

// Sprite animado estilo batalha (GIF via backend, mesma origem p/ CSP).
// Fallback em cadeia: animado -> arte oficial parada -> placeholder local.
// Quem pede menos movimento no sistema recebe direto a arte parada.
const SEM_ANIMACAO = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
function spriteImg(p, { animado = false, tamanho = 96, classe = "" } = {}) {
  const nome = esc(nomeBonito(p.nome));
  const parado = p.sprite || "/img/sem-sprite.svg";
  if (animado && p.id && !SEM_ANIMACAO) {
    return `<img class="sprite animado ${classe}" src="/api/sprite-animado/${Number(p.id)}.gif"
      data-fallback="${esc(parado)}" alt="${nome}" width="${tamanho}" height="${tamanho}" loading="lazy">`;
  }
  return `<img class="sprite ${classe}" src="${esc(parado)}" alt="${nome}"
    width="${tamanho}" height="${tamanho}" loading="lazy">`;
}
// GIF inexistente / sprite fora do ar: desce a cadeia de fallback.
document.addEventListener("error", (ev) => {
  const img = ev.target;
  if (img.tagName !== "IMG") return;
  const fallback = img.dataset.fallback;
  if (fallback && !img.src.endsWith(fallback)) {
    img.removeAttribute("data-fallback");
    img.classList.remove("animado");
    img.src = fallback;
  } else if (!img.src.endsWith("/img/sem-sprite.svg")) {
    img.src = "/img/sem-sprite.svg";
  }
}, true);

function cardPoke(p, extra = "", opcoes = {}) {
  return `<a class="card poke" href="/pokemon.html?nome=${encodeURIComponent(p.nome)}"
      aria-label="Ver ${esc(nomeBonito(p.nome))}">
    ${spriteImg(p, opcoes)}
    <span class="nome">${esc(nomeBonito(p.nome))}</span>${tiposHtml(p.tipos_pt)}${extra}</a>`;
}

// Estados de carregamento / vazio / erro, iguais em todas as páginas.
function carregandoHtml(texto = "Carregando…", quantos = 4) {
  return `<div class="grade" role="status" aria-label="${esc(texto)}">${'<div class="card esqueleto" aria-hidden="true"></div>'.repeat(quantos)}</div>`;
}
function vazioHtml(titulo, texto = "") {
  return `<div class="estado" role="status"><strong>${esc(titulo)}</strong>${texto ? `<p class="sub">${esc(texto)}</p>` : ""}</div>`;
}
function erroHtml(mensagem, idBotao) {
  return `<div class="estado erro" role="alert"><strong>Ops, algo deu errado.</strong>
    <p class="sub">${esc(mensagem)}</p>
    ${idBotao ? `<button type="button" id="${esc(idBotao)}">Tentar de novo</button>` : ""}</div>`;
}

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
