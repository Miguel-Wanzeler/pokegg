"use strict";
async function mostrar(nome) {
  const dados = await api(`/api/counter/${encodeURIComponent(nome)}`);
  history.replaceState(null, "", `/counter.html?nome=${encodeURIComponent(nome)}`);
  $("#resultado").innerHTML = `
    <h2>Counters de <span class="nome">${esc(nomeBonito(dados.alvo.nome))}</span> ${tiposHtml(dados.alvo.tipos_pt)}</h2>
    <div class="grade">${dados.counters.map((c) => cardPoke(c,
      `<span class="rotulo">${esc(c.porque)}</span>`)).join("")}</div>
    <p class="sub">${esc(dados.nota)}</p>`;
}
async function iniciar() {
  const dados = await api("/api/pokemon");
  const sel = $("#alvo");
  sel.innerHTML = dados.pokemon.map((p) =>
    `<option value="${esc(p.nome)}">${esc(nomeBonito(p.nome))}</option>`).join("");
  const inicial = new URLSearchParams(location.search).get("nome") || "rillaboom";
  sel.value = dados.pokemon.some((p) => p.nome === inicial) ? inicial : "rillaboom";
  sel.addEventListener("change", () => mostrar(sel.value));
  await mostrar(sel.value);
}
iniciar().catch(() => { $("#resultado").innerHTML = `<p class="sub">Não consegui carregar agora.</p>`; });
