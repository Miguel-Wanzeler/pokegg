"use strict";
const ROTULOS = { hp: "HP", attack: "Ataque", defense: "Defesa",
  "special-attack": "At. Especial", "special-defense": "Def. Especial", speed: "Velocidade" };
function listaDefesa(itens, classe) {
  if (!itens.length) return `<span class="sub">nenhum</span>`;
  return itens.map((i) => `<span class="tipo ${classe}">${esc(i.tipo_pt)} x${i.mult}</span>`).join(" ");
}
async function carregar() {
  const nome = new URLSearchParams(location.search).get("nome") || "rillaboom";
  const p = await api(`/api/pokemon/${encodeURIComponent(nome)}`);
  document.title = `${nomeBonito(p.nome)} — PokeGG`;
  const stats = Object.entries(p.stats).map(([k, v]) => `<tr>
    <td>${ROTULOS[k] || esc(k)}</td><td><strong>${v}</strong></td>
    <td><div class="barra"><i style="width:${Math.min(100, v / 1.8)}%"></i></div></td></tr>`).join("");
  $("#conteudo").innerHTML = `
    <div class="card poke" style="max-width:320px;margin:0 auto">
      ${p.sprite ? `<img src="${esc(p.sprite)}" alt="${esc(nomeBonito(p.nome))}" style="width:160px;height:160px">` : ""}
      <span class="nome" style="font-size:1.4rem">${esc(nomeBonito(p.nome))}</span>${tiposHtml(p.tipos_pt)}
      <span class="rotulo">${p.altura_m} m · ${p.peso_kg} kg · total de stats ${p.total_stats}</span>
    </div>
    <h2>Guia em 30 segundos</h2>
    <div class="card">
      <p><strong>Papel:</strong> ${esc(p.guia_30s.papel)} · <strong>Velocidade base:</strong> ${p.guia_30s.velocidade_base}</p>
      <p><strong>Habilidades:</strong> ${p.guia_30s.habilidades.map((h) =>
        `${esc(nomeBonito(h.nome))}${h.oculta ? " (oculta)" : ""}`).join(", ")}</p>
      <p><strong>Cuidado com:</strong> ${esc(p.guia_30s.cuidado_com)}</p>
      <p class="sub">${esc(p.guia_30s.leitura)}</p>
      <p><a href="/counter.html?nome=${encodeURIComponent(p.nome)}"><button>Quem countera ele?</button></a></p>
    </div>
    <h2>Stats base</h2><div class="card"><table>${stats}</table></div>
    <h2>Defesa por tipo</h2>
    <div class="card">
      <p><strong>Fraco a:</strong> ${listaDefesa(p.defesa.fraco_a, "fraco")}</p>
      <p><strong>Resiste a:</strong> ${listaDefesa(p.defesa.resiste_a, "resiste")}</p>
      <p><strong>Imune a:</strong> ${listaDefesa(p.defesa.imune_a, "")}</p>
    </div>`;
}
carregar().catch(() => { $("#conteudo").innerHTML = `<p class="sub">Pokémon não encontrado. <a href="/">Voltar ao meta</a></p>`; });
