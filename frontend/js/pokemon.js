"use strict";
const ROTULOS = { hp: "HP", attack: "Ataque", defense: "Defesa",
  "special-attack": "At. Especial", "special-defense": "Def. Especial", speed: "Velocidade" };
function listaDefesa(itens, classe) {
  if (!itens.length) return `<span class="sub">nenhum</span>`;
  return itens.map((i) =>
    `<span class="tipo ${classe}" data-tipo="${esc(slugTipo(i.tipo_pt))}">${esc(i.tipo_pt)} x${String(i.mult).replace(".", ",")}</span>`).join(" ");
}
function decimal(v) { return Number(v).toLocaleString("pt-BR"); }
async function carregar() {
  $("#conteudo").innerHTML = carregandoHtml("Carregando o Pokémon…", 1);
  const nome = new URLSearchParams(location.search).get("nome") || "rillaboom";
  let p;
  try {
    p = await api(`/api/pokemon/${encodeURIComponent(nome)}`);
  } catch (e) {
    const naoAchou = /não encontrado/i.test(e.message);
    $("#conteudo").innerHTML = naoAchou
      ? `${vazioHtml(`Pokémon “${nomeBonito(nome)}” não encontrado.`,
          "Ele pode estar fora do roster da Regulation atual.")}
         <p class="centro"><a class="btn" href="/">Voltar ao meta</a></p>`
      : erroHtml(e.message, "poke-retry");
    const retry = $("#poke-retry");
    if (retry) retry.addEventListener("click", carregar);
    return;
  }
  document.title = `${nomeBonito(p.nome)} — PokeGG`;
  const stats = Object.entries(p.stats).map(([k, v]) => `<tr>
    <th scope="row">${ROTULOS[k] || esc(nomeBonito(k))}</th><td><strong>${v}</strong></td>
    <td><div class="barra" aria-hidden="true"><i data-largura="${Math.min(100, v / 1.8)}"></i></div></td></tr>`).join("");
  $("#conteudo").innerHTML = `
    <div class="card poke card-poke-topo">
      ${spriteImg(p, { animado: true, tamanho: 160, classe: "grande" })}
      <h1 class="nome nome-grande">${esc(nomeBonito(p.nome))}</h1>${tiposHtml(p.tipos_pt)}
      <span class="rotulo">${decimal(p.altura_m)} m · ${decimal(p.peso_kg)} kg · total de stats ${p.total_stats}</span>
    </div>
    <h2>Guia em 30 segundos</h2>
    <div class="card">
      <p><strong>Papel:</strong> ${esc(p.guia_30s.papel)} · <strong>Velocidade base:</strong> ${p.guia_30s.velocidade_base}</p>
      <p><strong>Habilidades:</strong> ${p.guia_30s.habilidades.map((h) =>
        `${esc(nomeBonito(h.nome))}${h.oculta ? " (oculta)" : ""}`).join(", ")}</p>
      <p><strong>Cuidado com:</strong> ${esc(p.guia_30s.cuidado_com)}</p>
      <p class="sub">${esc(p.guia_30s.leitura)}</p>
      <p><a class="btn" href="/counter.html?nome=${encodeURIComponent(p.nome)}">Quem countera ${esc(nomeBonito(p.nome))}?</a>
      <a class="btn" href="/time.html">Montar time</a></p>
    </div>
    <h2>Stats base</h2><div class="card tabela-wrap"><table>
      <caption class="sr-only">Stats base de ${esc(nomeBonito(p.nome))}</caption>${stats}</table></div>
    <h2>Defesa por tipo</h2>
    <div class="card">
      <p><strong>Fraco a:</strong> ${listaDefesa(p.defesa.fraco_a, "fraco")}</p>
      <p><strong>Resiste a:</strong> ${listaDefesa(p.defesa.resiste_a, "resiste")}</p>
      <p><strong>Imune a:</strong> ${listaDefesa(p.defesa.imune_a, "")}</p>
    </div>`;
  document.querySelectorAll(".barra i").forEach((i) => { i.style.width = `${i.dataset.largura}%`; });
}
carregar();
