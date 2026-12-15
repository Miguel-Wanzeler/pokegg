"use strict";
async function mostrar(nome) {
  $("#resultado").innerHTML = carregandoHtml(`Procurando counters de ${nomeBonito(nome)}…`, 4);
  try {
    const dados = await api(`/api/counter/${encodeURIComponent(nome)}`);
    history.replaceState(null, "", `/counter.html?nome=${encodeURIComponent(nome)}`);
    $("#resultado").innerHTML = `
      <h2>Counters de <span class="nome">${esc(nomeBonito(dados.alvo.nome))}</span></h2>
      <div class="card poke card-alvo">
        ${spriteImg(dados.alvo, { animado: true })}
        <span class="nome">${esc(nomeBonito(dados.alvo.nome))}</span>${tiposHtml(dados.alvo.tipos_pt)}
      </div>
      ${dados.counters.length
        ? `<div class="grade">${dados.counters.map((c) => cardPoke(c,
            `<span class="rotulo">${esc(c.porque)}</span>`)).join("")}</div>`
        : vazioHtml("Nenhum counter claro no roster.",
            "Ninguém bate super efetivo nele com folga — tenta trocar o alvo.")}
      <p class="sub">${esc(dados.nota)}</p>`;
  } catch (e) {
    $("#resultado").innerHTML = erroHtml(e.message, "counter-retry");
    $("#counter-retry").addEventListener("click", () => mostrar(nome));
  }
}
async function iniciar() {
  const sel = $("#alvo");
  sel.disabled = true;
  try {
    const dados = await api("/api/pokemon");
    sel.innerHTML = dados.pokemon.map((p) =>
      `<option value="${esc(p.nome)}">${esc(nomeBonito(p.nome))}</option>`).join("");
    const inicial = new URLSearchParams(location.search).get("nome") || "rillaboom";
    sel.value = dados.pokemon.some((p) => p.nome === inicial) ? inicial : dados.pokemon[0]?.nome;
    sel.disabled = false;
    sel.addEventListener("change", () => mostrar(sel.value));
    if (sel.value) await mostrar(sel.value);
    else $("#resultado").innerHTML = vazioHtml("Roster vazio por enquanto.");
  } catch (e) {
    $("#resultado").innerHTML = erroHtml(e.message, "counter-iniciar-retry");
    $("#counter-iniciar-retry").addEventListener("click", iniciar);
  }
}
iniciar();
