"use strict";
async function carregarMeta() {
  $("#meta").innerHTML = carregandoHtml("Carregando o meta…", 8);
  try {
    const dados = await api("/api/meta");
    $("#reg").textContent = dados.regulation;
    $("#meta-info").innerHTML =
      `${esc(dados.periodo)} · atualizado em ${esc(dados.atualizado_em)}<br>` +
      `<span class="selo">meta curado manual</span> ${esc(dados.amostra_nota)}<br>${esc(dados.fonte)}`;
    $("#meta").innerHTML = dados.entradas.length
      ? dados.entradas.map((e) => cardPoke(e, e.sem_leitura
        ? `<span class="selo cinza">sem leitura ainda</span>`
        : `<span class="numero">${e.uso_pct.toLocaleString("pt-BR")}%</span>
           <span class="rotulo">de uso · ${e.win_pct.toLocaleString("pt-BR")}% win<br>leitura ${esc(e.leitura)}</span>`,
        { animado: true })).join("")
      : vazioHtml("Meta ainda sem entradas.", "Volta daqui a pouco que a leitura aparece aqui.");
  } catch (e) {
    $("#meta-info").textContent = "";
    $("#meta").innerHTML = erroHtml(e.message, "meta-retry");
    $("#meta-retry").addEventListener("click", carregarMeta);
  }
}

// Busca tolerante: "Mr Mime", "farfetch'd" e "ho oh" acham o slug certo.
function normalizarBusca(q) {
  return q.trim().toLowerCase().replace(/['.]/g, "").replace(/\s+/g, "-");
}
let timer;
let buscaSeq = 0;
async function buscar() {
  const seq = ++buscaSeq;
  const q = normalizarBusca($("#busca").value);
  $("#lista").setAttribute("aria-busy", "true");
  try {
    const dados = await api(`/api/pokemon?q=${encodeURIComponent(q)}`);
    if (seq !== buscaSeq) return; // resposta velha de uma busca anterior
    $("#busca-info").textContent = q
      ? `${dados.pokemon.length} resultado(s) para “${$("#busca").value.trim()}”`
      : `${dados.pokemon.length} Pokémon no roster`;
    if (!dados.pokemon.length) {
      $("#lista").innerHTML = vazioHtml("Nenhum Pokémon com esse nome no roster.",
        "Confere a grafia ou limpa a busca para ver todos.");
    } else {
      // Roster inteiro de uma vez = centenas de sprites; mostra em levas.
      const LIMITE = 48;
      const mostrar = (quantos) => {
        $("#lista").innerHTML = dados.pokemon.slice(0, quantos).map((p) => cardPoke(p)).join("")
          + (quantos < dados.pokemon.length
            ? `<button type="button" class="mostrar-mais" id="mostrar-mais">
                 Mostrar mais (${dados.pokemon.length - quantos} restantes)</button>` : "");
        const botao = $("#mostrar-mais");
        if (botao) botao.addEventListener("click", () => mostrar(quantos + LIMITE));
      };
      mostrar(LIMITE);
    }
  } catch (e) {
    if (seq !== buscaSeq) return;
    $("#busca-info").textContent = "";
    $("#lista").innerHTML = erroHtml(e.message, "lista-retry");
    $("#lista-retry").addEventListener("click", buscar);
  } finally {
    if (seq === buscaSeq) $("#lista").removeAttribute("aria-busy");
  }
}
$("#busca").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(buscar, 250); });
carregarMeta();
buscar();
