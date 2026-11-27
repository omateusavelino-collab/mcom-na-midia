# MCom · Na Mídia

Radar diário de notícias **positivas** sobre o Ministério das Comunicações, em fontes confiáveis.
Alimenta o box **Na Mídia** da página Em Pauta (Painel MCom).

## Como funciona

1. Todo dia às 7h (Brasília) o workflow `Na Mídia - radar diário` roda `scripts/na_midia.py`.
2. O script busca no **Google Notícias** (consultas sobre o MCom e os programas) e nos **feeds** de TELETIME, Tele.Síntese e Mobile Time.
3. Só fica o que vem de um veículo da lista `fontes` em `config/na-midia.json`.
4. Classificação do tom:
   - só termos positivos (entrega, investimento, anúncio, aprovação...) → **publica**;
   - canal oficial (gov.br, agências do Congresso) sem termo negativo → **publica**;
   - positivos e negativos juntos (ex.: "anuncia, mas emissoras criticam") → **fila de revisão**;
   - só negativos ou neutros → **descarta**.
5. A mesma pauta em vários veículos vira **uma** notícia, com a lista de "Repercussão".
6. Grava `dados/na-midia.json` (lido pelo painel) e `dados/na-midia-revisar.json` (casos duvidosos).

## Primeira execução

1. Crie o repositório **público** `mcom-na-midia` e suba estes arquivos.
2. Em *Actions*, abra **Na Mídia - radar diário** → *Run workflow* → `dias = 30` (carga inicial).
3. Confira o resumo da execução (aparece na própria página do workflow).

## Curadoria (sem mexer em código)

| Quero... | Faça |
|---|---|
| Aprovar um item da fila de revisão | Copie o `id` do resumo da execução para `config/aprovar.txt` |
| Tirar uma notícia do painel | Coloque o `id` (ou um trecho do link) em `config/excluir.txt` |
| Acompanhar um novo programa | Acrescente a consulta em `consultas_google_news` e o termo em `termos_fortes` e `programas` |
| Incluir ou tirar um veículo | Edite `fontes` (domínio, nome, tipo `imprensa`/`oficial`, peso) |
| Ajustar o que conta como positivo/negativo | Edite as expressões `positivos` e `negativos` |

As mudanças valem a partir da próxima execução (ou rode o workflow na mão).

## Classificação por IA (opcional)

Sem configuração, a classificação é por palavras. Para refinar com um modelo de linguagem
(Microsoft Foundry / Azure OpenAI ou outro compatível com a API OpenAI), crie em *Settings → Secrets and variables → Actions*:

- secret `LLM_URL`: endereço completo de *chat/completions* do seu recurso;
- secret `LLM_KEY`: chave do recurso;
- variável `LLM_MODEL`: nome do modelo/implantação.

Se o modelo falhar, o script segue com a classificação por palavras.

## Direitos autorais

O painel mostra só título, veículo, data e um resumo curto (o que o próprio feed distribui), sempre com link
para a matéria original. As imagens são ilustrações por área, sem reproduzir fotos dos veículos.
