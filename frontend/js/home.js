"use strict";
async function carregarMeta() {
  const dados = await api("/api/meta");
  $("#reg").textContent = dados.regulation;
  $("#meta-info").innerHTML =
    `${esc(dados.periodo)} · atualizado em ${esc(dados.atualizado_em)}<br>` +
    `<span class="selo">meta curado manual</span> ${esc(dados.amostra_nota)}<br>${esc(dados.fonte)}`;
  $("#meta").innerHTML = dados.entradas.map((e) => cardPoke(e, e.sem_leitura
    ? `<span class="selo cinza">sem leitura ainda</span>`
    : `<span class="numero">${e.uso_pct.toLocaleString("pt-BR")}%</span>
       <span class="rotulo">de uso · ${e.win_pct.toLocaleString("pt-BR")}% win<br>leitura ${esc(e.leitura)}</span>`)).join("");
}
let timer;
async function buscar() {
  const q = $("#busca").value.trim();
  const dados = await api(`/api/pokemon?q=${encodeURIComponent(q)}`);
  $("#lista").innerHTML = dados.pokemon.length
    ? dados.pokemon.map((p) => cardPoke(p)).join("")
    : `<p class="sub">Nenhum Pokémon do roster com esse nome.</p>`;
}
$("#busca").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(buscar, 250); });
carregarMeta().catch(() => { $("#meta-info").textContent = "Não consegui carregar o meta agora."; });
buscar().catch(() => { $("#lista").innerHTML = `<p class="sub">Não consegui carregar a lista agora.</p>`; });
