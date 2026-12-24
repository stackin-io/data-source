<div align="center">

<img src="https://raw.githubusercontent.com/stackin-io/stackin-python-sdk/master/docs/assets/stackin.png" alt="Stackin, dados fiscais abertos do Brasil" width="120" />

**Dados fiscais abertos do Brasil: NF-e, NFS-e, CEST, CNAE e MEI, sempre atualizados.**

[![Scrape NF-e](https://github.com/stackin-io/data-source/actions/workflows/scrape-nfe.yml/badge.svg)](https://github.com/stackin-io/data-source/actions/workflows/scrape-nfe.yml)
[![Scrape NFS-e](https://img.shields.io/badge/scrape%20NFS--e-di%C3%A1rio-informational?style=flat-square)](data/nfse/)
[![Scrape SVRS](https://github.com/stackin-io/data-source/actions/workflows/scrape-svrs.yml/badge.svg)](https://github.com/stackin-io/data-source/actions/workflows/scrape-svrs.yml)

[![Feed](https://img.shields.io/badge/feed-atom-orange?style=flat-square)](https://raw.githubusercontent.com/stackin-io/data-source/master/data/feed.xml)
[![Manifest](https://img.shields.io/badge/manifest-json-blue?style=flat-square)](https://raw.githubusercontent.com/stackin-io/data-source/master/data/manifest.json)
[![Updates](https://img.shields.io/badge/updates-diário%2009%3A00%20UTC-success?style=flat-square)](.github/workflows)
[![License](https://img.shields.io/badge/license-AGPL--3.0-informational?style=flat-square)](LICENSE)

[Assinar newsletter](https://raw.githubusercontent.com/stackin-io/data-source/master/data/feed.xml) · [Manifest JSON](https://raw.githubusercontent.com/stackin-io/data-source/master/data/manifest.json) · [app.stackin.io](https://app.stackin.io)

</div>

---

# data-source: dados fiscais abertos do Brasil (NF-e, NFS-e, CEST, CNAE, MEI)

Open fiscal data for Brazil: a versioned mirror of the official NF-e and NFS-e publications (XSD schemas, technical notes, manuals), the CEST table (Convênio ICMS 142/2018), CNAE 2.3 and the MEI occupation annex, with an Atom feed and a JSON manifest.

**Em português:** publicações oficiais da **NF-e** (portal SEFAZ), da **NFS-e** (ADN nacional gov.br) e da SVRS (22 UFs), mais a tabela CEST do CONFAZ, as subclasses do CNAE 2.3 do IBGE e as ocupações do MEI, sempre atualizadas e organizadas. Nunca mais entra num portal fiscal pra ver se saiu XSD novo, MOC novo, Nota Técnica nova, anexo novo. A gente monitora, baixa, versiona e avisa.

**Sumário:** [Quickstart](#quickstart) · [Como funciona](#como-funciona) · [Assinar](#como-se-inscrever) · [Formato](#o-que-você-recebe) · [Fontes](#fontes-cobertas) · [Correlação curada](#correlação-curada-mei--ctribnac) · [Por que existe](#por-que-existe) · [Licença](#licença)

## Quickstart

Última publicação em qualquer fonte, via `curl` + `jq`:

```bash
curl -s https://raw.githubusercontent.com/stackin-io/data-source/master/data/manifest.json \
  | jq '.entries[0] | {title, published_at, section, source_url}'
```

Consumir e detectar mudança:

```python
import httpx

MANIFEST = "https://raw.githubusercontent.com/stackin-io/data-source/master/data/manifest.json"

data = httpx.get(MANIFEST).json()
print(data["generated_at"], "→", len(data["entries"]), "docs")
```

## Como funciona

**Duas vezes por dia, a partir das 09:00 e das 21:17 UTC**, um robô varre os portais oficiais, identifica o que é novidade em relação à última passagem, baixa os arquivos, descompacta os ZIPs, e organiza tudo por data de publicação. Cada documento fica numa pasta própria com título completo, data e todos os arquivos que compõem o pacote.

NF-e, SVRS, a tabela de cBenef de SC, a CNAE do IBGE e o Anexo XI do MEI rodam no GitHub Actions (`.github/workflows/`). Cada workflow tem dois crons, com cerca de 12 horas de intervalo, porque o GitHub atrasa ou descarta execuções agendadas; como o scrape pula o que já está espelhado, a segunda passada só baixa o que faltou. Todos compartilham o grupo de concorrência `scrape-data-source`, então duas execuções nunca se sobrepõem. No workflow da NF-e, cada seção roda mesmo se outra falhar: o que foi baixado é commitado e o job termina em falha, apontando a seção que falhou.

O download HTTP verifica TLS contra o bundle do `certifi` mais os certificados intermediários em `data_source/certs/`. Hoje há um: o `Root YR` da Let's Encrypt com assinatura cruzada pela `ISRG Root X1`, que o portal da NF-e não envia na cadeia. A confiança continua ancorada numa raiz do `certifi`; a verificação nunca é desligada. A NFS-e roda num runner próprio, porque o gov.br derruba conexões vindas dos runners do GitHub.

Nenhum scrape escreve direto em `master`. Quando há arquivo novo, o `.github/scripts/commit-data.sh` commita no branch `chore/scrape-<contexto>-<AAAAMMDD-HHMM>` (`chore(data): scheduled <contexto> scrape …`), abre um pull request, liga o auto-merge (squash) e espera o merge, que acontece quando os checks obrigatórios (`gitflow`, `conventional-commit`) passam; depois apaga o branch. Sem arquivo novo, não há pull request. No Actions, o PR é aberto com o `GITHUB_TOKEN`, que não dispara workflows de `pull_request`, então o script dispara `gitflow` e `conventional-commit` no branch por `workflow_dispatch`. Check run de `workflow_dispatch` não entra no PR, então cada um publica o resultado como commit status com o mesmo nome no SHA do branch, que é o que o ruleset lê.

Duas coisas são publicadas todo ciclo:

- Um **feed Atom (XML)** — a lista das últimas publicações, no mesmo formato usado por blogs e sites de notícia. Leitores de RSS entendem, serviços de e-mail marketing entendem, integrações via webhook entendem.
- Um **manifest JSON** — um catálogo estruturado com título, descrição, data de publicação, seção (Guia / Manual / XSD / Anexo etc), link do arquivo original no portal e link direto pro arquivo já espelhado aqui.

Nada muda quando não há novidade: o feed e o manifest continuam válidos, só sem entrada nova. Quando muda, aparece em ambos no mesmo minuto.

### Aviso no Discord de publicação nova

Quando o scrape agendado da NF-e ou da NFS-e baixa uma publicação nova (pacote XSD, nota técnica, anexo, informe técnico, manual ou guia), o `commit-data.sh` posta uma mensagem por publicação num canal do Discord, depois que o pull request do scrape entrou em `master`: tipo, título, ambiente quando o nome diz (produção / produção restrita), data de publicação, link do espelho aqui e link do arquivo no portal.

- Só entram itens que a passagem acabou de gravar (status `ok` ou `partial` no `manifest.json` do contexto). Item já espelhado (`skipped`) nunca é anunciado de novo. A NF-e `diversos` e a SVRS ficam de fora.
- `data-source new-publications <nfe|nfse> --out ./data --to novos.json` grava a lista em JSON, para conferir à mão.
- O webhook vem da variável `DISCORD_WEBHOOK_URL`. Sem ele, ou se o Discord recusar, o scrape segue verde e só registra um aviso.

### Exemplo de entrada no `manifest.json`

```json
{
  "generated_at": "2026-09-07T09:12:44Z",
  "entries": [
    {
      "title": "Nota Técnica 2024.001 v1.20",
      "description": "Nota Técnica 2024.001",
      "published_at": "2026-09-05",
      "section": "Nota Técnica",
      "source_url": "https://www.nfe.fazenda.gov.br/portal/...",
      "mirror_url": "https://raw.githubusercontent.com/stackin-io/data-source/master/data/nfe/notas-tecnicas/2026-09-05-nt-2024-001/NT2024_001_v1.20.pdf",
      "files": ["NT2024_001_v1.20.pdf"]
    }
  ]
}
```

## Como se inscrever

### Newsletter (feed Atom)

Cola a URL do feed em qualquer leitor de RSS/Atom — Feedly, Inoreader, NetNewsWire, Slack, Discord, Notion. Novidade nova = notificação nova.

- **Todas as fontes:** `https://raw.githubusercontent.com/stackin-io/data-source/master/data/feed.xml`

<details>
<summary><b>Feeds por fonte</b> (25 URLs)</summary>

Base: `https://raw.githubusercontent.com/stackin-io/data-source/master/data/`

| Fonte | Path |
|---|---|
| NF-e — Esquemas XML | `nfe/esquemas-xml/feed.xml` |
| NF-e — Notas Técnicas | `nfe/notas-tecnicas/feed.xml` |
| NF-e — Informes Técnicos | `nfe/informes-tecnicos/feed.xml` |
| NF-e — Diversos | `nfe/diversos/feed.xml` |
| NF-e — Manuais | `nfe/manuais/feed.xml` |
| NFS-e | `nfse/feed.xml` |
| SVRS — NF-e | `svrs/nfe/documentos/feed.xml` |
| SVRS — NFC-e | `svrs/nfce/documentos/feed.xml` |
| SVRS — CT-e | `svrs/cte/documentos/feed.xml` |
| SVRS — MDF-e | `svrs/mdfe/documentos/feed.xml` |
| SVRS — BP-e | `svrs/bpe/documentos/feed.xml` |
| SVRS — NF3e | `svrs/nf3e/documentos/feed.xml` |
| SVRS — NFCom | `svrs/nfcom/documentos/feed.xml` |
| SVRS — NFAg | `svrs/nfag/documentos/feed.xml` |
| SVRS — NFGas | `svrs/nfgas/documentos/feed.xml` |
| SVRS — DC-e | `svrs/dce/documentos/feed.xml` |
| SVRS — NFABI | `svrs/nfabi/documentos/feed.xml` |
| SVRS — DIFAL | `svrs/difal/documentos/feed.xml` |
| SVRS — NFF | `svrs/nff/documentos/feed.xml` |
| SVRS — PES | `svrs/pes/documentos/feed.xml` |
| SVRS — ONE | `svrs/one/documentos/feed.xml` |
| SEF/SC — Tabela 5.2 (cBenef) | `sef/sc/cbenef/feed.xml` |
| IBGE — CNAE 2.3 subclasses | `ibge/cnae/feed.xml` |
| Receita — Anexo XI (ocupações do MEI) | `rfb/mei-ocupacoes/feed.xml` |
| NFC-e — web services por UF | `nfce/webservices/feed.xml` |

</details>

**Newsletter por e-mail:** apontar Mailchimp, Buttondown ou Kill the Newsletter pra qualquer URL de feed. Cada publicação nova vira e-mail automático pra sua lista, sem trabalho manual.

### Manifest JSON (integração via código)

Sua aplicação consome o manifest diretamente e reage a mudanças. Recomendado consultar duas vezes por dia, após 12:30 e 00:30 UTC, e comparar `generated_at` com a última leitura.

- **Sitemap geral:** `https://raw.githubusercontent.com/stackin-io/data-source/master/data/manifest.json`
- **Histórico por fonte:** `.../data/<fonte>/history.json`

<details>
<summary><b>Manifests por fonte</b> (25 URLs)</summary>

Base: `https://raw.githubusercontent.com/stackin-io/data-source/master/data/`

| Fonte | Path |
|---|---|
| NF-e — Esquemas XML | `nfe/esquemas-xml/manifest.json` |
| NF-e — Notas Técnicas | `nfe/notas-tecnicas/manifest.json` |
| NF-e — Informes Técnicos | `nfe/informes-tecnicos/manifest.json` |
| NF-e — Diversos | `nfe/diversos/manifest.json` |
| NF-e — Manuais | `nfe/manuais/manifest.json` |
| NFS-e | `nfse/manifest.json` |
| SVRS — NF-e | `svrs/nfe/documentos/manifest.json` |
| SVRS — NFC-e | `svrs/nfce/documentos/manifest.json` |
| SVRS — CT-e | `svrs/cte/documentos/manifest.json` |
| SVRS — MDF-e | `svrs/mdfe/documentos/manifest.json` |
| SVRS — BP-e | `svrs/bpe/documentos/manifest.json` |
| SVRS — NF3e | `svrs/nf3e/documentos/manifest.json` |
| SVRS — NFCom | `svrs/nfcom/documentos/manifest.json` |
| SVRS — NFAg | `svrs/nfag/documentos/manifest.json` |
| SVRS — NFGas | `svrs/nfgas/documentos/manifest.json` |
| SVRS — DC-e | `svrs/dce/documentos/manifest.json` |
| SVRS — NFABI | `svrs/nfabi/documentos/manifest.json` |
| SVRS — DIFAL | `svrs/difal/documentos/manifest.json` |
| SVRS — NFF | `svrs/nff/documentos/manifest.json` |
| SVRS — PES | `svrs/pes/documentos/manifest.json` |
| SVRS — ONE | `svrs/one/documentos/manifest.json` |
| SEF/SC — Tabela 5.2 (cBenef) | `sef/sc/cbenef/manifest.json` |
| IBGE — CNAE 2.3 subclasses | `ibge/cnae/manifest.json` |
| Receita — Anexo XI (ocupações do MEI) | `rfb/mei-ocupacoes/manifest.json` |
| NFC-e — web services por UF | `nfce/webservices/manifest.json` |

</details>

## O que você recebe

Cada item aparece com estrutura completa em ambos os canais:

- **Título** — nome oficial do documento como publicado.
- **Descrição** — versão limpa do título, sem sufixos de data ou formato.
- **Data de publicação** — normalizada em `YYYY-MM-DD`, extraída da própria fonte oficial.
- **Seção** — Guia, Manual, Esquema XSD, Anexo, Nota Técnica etc.
- **URL original** — link direto pro portal SEFAZ, ADN ou SVRS.
- **Arquivos** — PDF, ZIP, XSD, XML, XLSX espelhados aqui, mais o conteúdo já descompactado quando é ZIP.

## Fontes cobertas

Legenda de origem: **SEFAZ** = portal SEFAZ homologação (base normativa nacional). **ADN** = ADN nacional gov.br. **SVRS** = portal DF-e da SEFAZ Virtual RS (22 UFs). **CONFAZ** = Convênio ICMS 142/2018 no site do CONFAZ. **IBGE** = API de serviço de dados do IBGE. **Receita** = site do Simples Nacional na Receita Federal.

| Fonte | Origem | Tipo | O que traz | Formatos |
|---|---|---|---|---|
| NF-e — Esquemas XML | SEFAZ | fiscal | Pacotes de Liberação, XSDs, eventos, cartas de correção | ZIP, XSD, XML |
| NF-e — Notas Técnicas | SEFAZ | fiscal | Notas Técnicas oficiais vigentes e anteriores | PDF, DOC, DOCX |
| NF-e — Informes Técnicos | SEFAZ | fiscal | Informes Técnicos oficiais vigentes | PDF, DOC, DOCX |
| NF-e — Diversos | SEFAZ | fiscal | Publicações avulsas e complementares | PDF, ZIP, DOC |
| NF-e — Manuais | SEFAZ | fiscal | MOC, Manual do Emissor e demais manuais oficiais | PDF, ZIP, DOC |
| NFS-e | ADN | fiscal | Guias, manuais, esquemas XSD, anexos de domínio e layout | PDF, ZIP, XSD, XLSX |
| NF-e | SVRS | fiscal | Publicação da SEFAZ Virtual RS, atende 22 UFs | PDF, ZIP, XLSX |
| NFC-e | SVRS | fiscal | Manuais, notas técnicas e schemas da Nota Fiscal de Consumidor | PDF, ZIP, XLSX |
| CT-e | SVRS | fiscal | Manuais, notas técnicas e schemas do Conhecimento de Transporte | PDF, ZIP, XLSX |
| MDF-e | SVRS | fiscal | Manuais, notas técnicas e schemas do Manifesto de Documentos Fiscais | PDF, ZIP, XLSX |
| BP-e | SVRS | fiscal | Manuais, notas técnicas e schemas do Bilhete de Passagem | PDF, ZIP, XLSX |
| NF3e | SVRS | fiscal | Nota Fiscal de Energia Elétrica | PDF, ZIP, XLSX |
| NFCom | SVRS | fiscal | Nota Fiscal de Serviço de Comunicação | PDF, ZIP, XLSX |
| NFAg | SVRS | fiscal | Nota Fiscal de Produtor Agropecuário | PDF, ZIP, XLSX |
| NFGas | SVRS | fiscal | Nota Fiscal de Gás Canalizado | PDF, ZIP, XLSX |
| DC-e | SVRS | fiscal | Declaração de Conteúdo eletrônica | PDF, ZIP, XLSX |
| NFABI | SVRS | fiscal | Nota Fiscal de Abastecimento | PDF, ZIP, XLSX |
| DIFAL | SVRS | tributário | Diferencial de alíquota — não é documento fiscal emitível | PDF, ZIP, XLSX |
| NFF | SVRS | infra | Nota Fiscal Fácil — meta-documento de infraestrutura | PDF, ZIP, XLSX |
| PES | SVRS | infra | Portal de Entrega Simplificada — meta-documento | PDF, ZIP, XLSX |
| ONE | SVRS | infra | Operador Nacional do Estacionamento — meta-documento | PDF, ZIP, XLSX |
| Tabela CEST | CONFAZ | cadastro | Código Especificador da Substituição Tributária: tabela consolidada dos anexos do Convênio ICMS 142/2018 (`confaz/cest/<data>_convenio-icms-142-2018/tabela-cest.json`) | JSON |
| CNAE 2.3 — subclasses | IBGE | cadastro | As subclasses com classe, grupo, divisão e seção (`ibge/cnae/<data>_cnae-2.3-subclasses/cnae-subclasses.json`); pasta nova só quando o conteúdo muda | JSON |
| MEI — ocupações permitidas | Receita | cadastro | Anexo XI da Resolução CGSN 140/2018, Tabelas A e B: ocupação, subclasse CNAE, ISS e ICMS (`rfb/mei-ocupacoes/<data>_anexo-xi-cgsn-140/anexo-xi.json`, mais o PDF); pasta nova só quando o PDF muda | PDF, JSON |
| NFC-e — web services por UF | SVRS, SEF/MG | cadastro | Autorizador de cada UF (próprio ou SVRS) e os web services da NFC-e (modelo 65) em produção e homologação, com a versão do leiaute; de MG também as URLs de QR Code e de consulta por chave (`nfce/webservices/<data>_nfce-webservices/nfce-webservices.json`); pasta nova só quando o conteúdo muda | JSON |

A NF-e tem **duas origens oficiais** aqui, e as duas ficam: SEFAZ é a base normativa nacional, SVRS é o que 22 UFs publicam. As duas podem divulgar o mesmo documento em datas diferentes, então nada é deduplicado entre elas — o contexto `svrs/` existe justamente pra você escolher qual segue.

Linhas marcadas como `tributário` ou `infra` não são documentos fiscais emitíveis: DIFAL é tributário e NFF/PES/ONE são meta-documentos de infraestrutura da SVRS. Estão aqui porque a fonte é a mesma e a documentação importa para quem integra, mas não têm equivalente na API do Stackin.

Portais estaduais próprios (SP, MG, PR, MT, MS) entram sob demanda.

## Correlação curada MEI × cTribNac

> **Curada pela Stackin, não oficial.** Nenhum órgão publica uma correlação entre CNAE e código de tributação nacional (cTribNac) da NFS-e. Esta foi escrita à mão e ainda não passou por revisão de contador.

`data/curated/mei-ctribnac/<data da revisão>/mei-ctribnac.json` liga cada subclasse CNAE das ocupações do MEI com ISS = S (Anexo XI da Resolução CGSN 140/2018) aos cTribNac do Anexo B da NFS-e cuja descrição cobre o serviço da ocupação.

- Cabeçalho: `curated: true`, `official: false`, `reviewed_at`, `notes` e `sources` (Anexo XI, CNAE do IBGE e Anexo B, com o caminho neste repositório e o `sha256` desse arquivo).
- `ctribnac`: índice código → descrição do Anexo B dos códigos usados.
- `entries`: uma entrada por subclasse CNAE com `formatted`, `cnae_description`, `occupations`, `ctribnac` (lista de códigos de 6 dígitos, possivelmente vazia), `reason` e `needs_review` (os vínculos, ou a falta deles, dependem de uma leitura do texto da LC 116, não de menção explícita).
- Um teste (`tests/test_curated_mei_ctribnac.py`) confere que todo cTribNac existe no Anexo B espelhado, que as subclasses são exatamente as do Anexo XI com ISS = S e existem no IBGE, e que 01.06.01 (assessoria e consultoria em informática) e 01.01/01.02 (desenvolvimento de software) não estão ligados a nenhuma ocupação.

Não é atualizada pelo robô: uma revisão nova vira uma pasta nova com a data dela.

## Dados curados da NFC-e

> **Curados pela Stackin, não oficiais.** Cada valor foi copiado de uma página ou norma oficial, citada na própria linha. Valor que não foi achado em fonte oficial fica `null` com status `unconfirmed`.

- `data/curated/nfce-uf/<data>/nfce-qrcode-urls.json`: URL de consulta por QR Code e por chave (`urlChave`) por UF e ambiente.
- `data/curated/nfce-uf/<data>/nfce-uf-rules.json`: contingência off-line (`tpEmis=9`) e prazo de cancelamento por UF, com a regra nacional do Ajuste SINIEF 19/16 no cabeçalho.
- `data/curated/xml-retention/<data>/xml-retention.json`: prazo de guarda do XML, com os dispositivos do Ajuste SINIEF 07/05, do Ajuste SINIEF 19/16 e do CTN.

Um teste (`tests/test_curated_nfce_uf.py`) confere que cada arquivo cobre as 27 UFs uma vez e que todo valor tem fonte. Não são atualizados pelo robô: uma revisão nova vira uma pasta nova com a data dela.

## Por que existe

Todo integrador fiscal brasileiro repete o mesmo trabalho: monitorar dois portais, baixar zip, descompactar, comparar, guardar, avisar o time. Manualmente. Todo mês, todo trimestre, toda Nota Técnica.

Isso não é diferencial de produto. É custo compartilhado que ninguém precisa pagar duas vezes. O `data-source` resolve uma vez pra todo mundo, em código aberto.

Feito pela [Stackin](https://app.stackin.io). Precisa SLA, mirror privado ou webhook direto? [support@stackin.io](mailto:support@stackin.io).

## Licença

- **Código** (scrapers, geração de feed/manifest, workflows): [AGPL-3.0](LICENSE). Rehost como serviço, mesmo sem redistribuir binário, exige publicar código-fonte de qualquer modificação (§13 — cláusula "SaaS").
- **Feed Atom e Manifest JSON** (estruturas geradas por este projeto): [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/). Exige atribuição visível a `stackin-io/data-source` em qualquer app que consuma.
- **Arquivos oficiais em `data/**`** (PDFs, ZIPs, XSDs, XMLs): domínio público, mantêm autoria dos órgãos originais (SEFAZ, ADN gov.br, SVRS). Este projeto apenas espelha.

Para uso comercial fora da AGPL, contatar [support@stackin.io](mailto:support@stackin.io) — exceções comerciais podem ser negociadas.

---

<sub>**Keywords:** dados fiscais abertos, open data, tabela CEST, Convênio ICMS 142, CNAE, MEI, NF-e, NFe, NFS-e, NFSe, NFC-e, CT-e, MDF-e, BP-e, NF3e, NFCom, SEFAZ, ADN, gov.br, SVRS, Brasil, Nota Fiscal Eletrônica, Nota Fiscal de Serviços, MOC, Manual de Orientação do Contribuinte, Nota Técnica, XSD, XML schema, Pacote de Liberação, fiscal, tax, invoicing, stackin, atom, RSS feed, newsletter fiscal.</sub>
