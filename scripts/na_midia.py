#!/usr/bin/env python3
"""Na Mídia · radar diário de notícias positivas sobre o MCom.

Coleta notícias do Google Notícias (consultas sobre o MCom) e de feeds diretos de veículos
especializados, mantém só fontes confiáveis, classifica o tom (positivo, a revisar ou descartado),
agrupa a mesma pauta publicada por vários veículos e grava:

  dados/na-midia.json          -> lido pelo painel (box "Na Mídia")
  dados/na-midia-revisar.json  -> casos duvidosos, para aprovação manual (config/aprovar.txt)

Só usa a biblioteca padrão do Python. Opcional: classificação por modelo de linguagem
compatível com a API OpenAI (Microsoft Foundry / Azure OpenAI), pelas variáveis LLM_URL, LLM_KEY e LLM_MODEL.
"""
import base64
import hashlib
import html
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRT = timezone(timedelta(hours=-3))
UA = 'Mozilla/5.0 (X11; Linux x86_64) MCom-NaMidia/1.0'
SAIDA = os.path.join(RAIZ, 'dados', 'na-midia.json')
REVISAR = os.path.join(RAIZ, 'dados', 'na-midia-revisar.json')


# ---------------------------------------------------------------- utilitários
def caminho(*p):
    return os.path.join(RAIZ, *p)


def ler_json(arq, padrao):
    try:
        with open(arq, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return padrao


def ler_lista(arq):
    try:
        with open(arq, encoding='utf-8') as f:
            return [l.strip() for l in f if l.strip() and not l.lstrip().startswith('#')]
    except OSError:
        return []


def norm(t):
    t = unicodedata.normalize('NFD', str(t or '')).encode('ascii', 'ignore').decode()
    return re.sub(r'\s+', ' ', t.lower()).strip()


def limpa_html(t):
    t = re.sub(r'<[^>]+>', ' ', str(t or ''))
    return re.sub(r'\s+', ' ', html.unescape(t)).strip()


def corta(t, n):
    t = (t or '').strip()
    if len(t) <= n:
        return t
    return t[:n].rsplit(' ', 1)[0].rstrip(',.;:–- ') + '…'


def baixar(url, tempo=25):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/rss+xml, application/xml, text/xml, */*'})
    with urllib.request.urlopen(req, timeout=tempo) as r:
        return r.read()


def dominio(url):
    try:
        h = urllib.parse.urlparse(url).hostname or ''
    except ValueError:
        return ''
    return h.lower().removeprefix('www.')


def fonte_de(dom, fontes):
    """Casa o domínio com a lista de fontes confiáveis (o mais específico vence)."""
    melhor = None
    for chave, info in fontes.items():
        if dom == chave or dom.endswith('.' + chave):
            if melhor is None or len(chave) > len(melhor[0]):
                melhor = (chave, info)
    return melhor


def data_de(txt):
    try:
        d = parsedate_to_datetime(txt)
    except (TypeError, ValueError):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(BRT)


def segunda(d):
    return (d - timedelta(days=d.weekday())).strftime('%Y-%m-%d')


def tokens(t):
    return {w for w in re.findall(r'[a-z0-9]+', norm(t)) if len(w) >= 4}


def ident(link, titulo):
    base = norm(titulo)[:90] or link
    return hashlib.sha1(base.encode()).hexdigest()[:10]


# ---------------------------------------------------------------- imagens
def resolver_google(url):
    """Converte o link intermediário do Google Notícias no endereço real da matéria."""
    if 'news.google.com' not in url:
        return url
    m = re.search(r'/articles/([^?/]+)', url)
    if not m:
        return url
    gid = m.group(1)
    try:  # formato antigo: o endereço vem codificado no próprio id
        bruto = base64.urlsafe_b64decode(gid + '=' * (-len(gid) % 4))
        achou = re.search(rb'https?://[\x21-\x7e]+', bruto)
        if achou and not bruto[4:].startswith(b'AU_yqL'):
            return achou.group(0).decode('ascii', 'ignore').rstrip('\x01\xd2')
    except (ValueError, TypeError):
        pass
    try:  # formato atual: pede ao Google a decodificação
        pg = baixar(f'https://news.google.com/rss/articles/{gid}', 20).decode('utf-8', 'ignore')
        sg = re.search(r'data-n-a-sg="([^"]+)"', pg).group(1)
        ts = re.search(r'data-n-a-ts="([^"]+)"', pg).group(1)
        req_obj = ['garturlreq', [['X', 'X', ['X', 'X'], None, None, 1, 1, 'US:en', None, 1, None, None, None, None, None, 0, 1],
                                  'X', 'X', 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0], gid, int(ts), sg]
        corpo = urllib.parse.urlencode({'f.req': json.dumps([[['Fbv4je', json.dumps(req_obj), None, 'generic']]])}).encode()
        req = urllib.request.Request('https://news.google.com/_/DotsSplashUi/data/batchexecute', data=corpo, method='POST',
                                     headers={'User-Agent': UA, 'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'})
        with urllib.request.urlopen(req, timeout=20) as r:
            txt = r.read().decode('utf-8', 'ignore')
        bloco = json.loads(txt.split('\n\n')[1])
        return json.loads(bloco[0][2])[1]
    except Exception:  # noqa: BLE001 - sem decodificar, fica sem foto
        return url


def meta(html_txt, nome):
    for padrao in (rf'<meta[^>]+(?:property|name)=["\']{nome}["\'][^>]*content=["\']([^"\']+)',
                   rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']{nome}["\']'):
        m = re.search(padrao, html_txt, re.I)
        if m:
            return html.unescape(m.group(1)).strip()
    return ''


GENERICA = re.compile(r'logo|marca|brasao|default|padrao|placeholder|og-image|share|favicon|sprite', re.I)


def buscar_imagem(it, rx_bloq):
    """Pega a foto de capa (og:image) e o crédito. Só é chamada para fontes de licença livre."""
    real = resolver_google(it['link'])
    if 'news.google.com' in real:
        return None
    try:
        pg = baixar(real, 20)[:800_000].decode('utf-8', 'ignore')
    except Exception:  # noqa: BLE001
        return None
    img = meta(pg, 'og:image') or meta(pg, 'twitter:image')
    if not img or GENERICA.search(img.rsplit('/', 1)[-1]):
        return None
    img = urllib.parse.urljoin(real, img)
    if not img.startswith('https://'):
        return None
    cred = ''
    m = re.search(r'(?:Foto|Fotos|Imagem|Cr[ée]dito)\s*:\s*([^<\n"]{3,90})', pg)
    if m:
        cred = limpa_html(m.group(1)).strip(' .')
    if cred and rx_bloq.search(norm(cred)):
        return None  # foto de agência privada ou com direitos reservados
    return {'link_real': real, 'imagem': img, 'credito_imagem': cred or f'Divulgação/{it["veiculo"]}'}


def enriquecer_imagens(itens, cfg, log, limite=40):
    livres = cfg.get('fontes_imagem_livre', [])
    rx_bloq = re.compile(cfg.get('imagem_bloqueio') or r'$^')
    alvo = [x for x in itens if not x.get('imagem_verificada')
            and any(x.get('dominio', '') == d or x.get('dominio', '').endswith('.' + d) for d in livres)][:limite]
    ok = 0
    for x in alvo:
        r = buscar_imagem(x, rx_bloq)
        x['imagem_verificada'] = True
        if r:
            x['link'] = r['link_real']
            x['imagem'], x['credito_imagem'] = r['imagem'], r['credito_imagem']
            ok += 1
    if alvo:
        log.append(f'Fotos: {ok} de {len(alvo)} notícias de fontes livres')


# ---------------------------------------------------------------- coleta
def ler_rss(conteudo):
    raiz = ET.fromstring(conteudo)
    for item in raiz.iter('item'):
        src = item.find('source')
        yield {
            'titulo': limpa_html(item.findtext('title')),
            'link': (item.findtext('link') or '').strip(),
            'data': data_de(item.findtext('pubDate')),
            'desc': limpa_html(item.findtext('description')),
            'fonte_url': src.get('url') if src is not None else '',
            'fonte_nome': (src.text or '').strip() if src is not None else '',
        }


def coletar_google(cfg, dias, log):
    for q in cfg['consultas_google_news']:
        url = 'https://news.google.com/rss/search?' + urllib.parse.urlencode(
            {'q': f'{q} when:{dias}d', 'hl': 'pt-BR', 'gl': 'BR', 'ceid': 'BR:pt-419'})
        try:
            itens = list(ler_rss(baixar(url)))
        except Exception as e:  # noqa: BLE001 - uma consulta com erro não derruba a coleta
            log.append(f'Google Notícias {q}: erro ({e.__class__.__name__})')
            continue
        log.append(f'Google Notícias {q}: {len(itens)} itens')
        for it in itens:
            nome = it['fonte_nome']
            # o Google acrescenta " - Veículo" ao fim do título
            if nome and it['titulo'].endswith(' - ' + nome):
                it['titulo'] = it['titulo'][: -len(nome) - 3].strip()
            it['dom'] = dominio(it['fonte_url'])
            it['origem'] = 'google'
            it['desc'] = ''  # no Google Notícias a descrição só repete o título
            yield it


def coletar_feeds(cfg, log):
    for f in cfg.get('feeds_diretos', []):
        try:
            itens = list(ler_rss(baixar(f['url'])))
        except Exception as e:  # noqa: BLE001
            log.append(f'Feed {f["nome"]}: erro ({e.__class__.__name__})')
            continue
        log.append(f'Feed {f["nome"]}: {len(itens)} itens')
        for it in itens:
            it['dom'] = dominio(it['link'])
            it['origem'] = 'feed'
            yield it


# ---------------------------------------------------------------- classificação
def classificar(it, cfg, rx):
    texto = norm(it['titulo'] + ' ' + it.get('desc', ''))
    pos = len(rx['pos'].findall(texto))
    neg = len(rx['neg'].findall(texto))
    if neg and not pos:
        tom = 'negativo'
    elif neg and pos:
        tom = 'revisar'
    elif pos or it['tipo_fonte'] == 'oficial':
        tom = 'positivo'
    else:
        tom = 'neutro'
    area = next((a for a, r in rx['areas'] if r.search(texto)), 'institucional')
    destaque = next((n for n, r in rx['dest'] if r.search(texto)), 'Notícia')
    programa = next((n for n, r in rx['prog'] if r.search(texto)), '')
    return tom, area, destaque, programa


def refinar_com_llm(itens, log):
    """Opcional: revisa o tom, a área e o destaque com um modelo compatível com a API OpenAI."""
    url, chave = os.environ.get('LLM_URL'), os.environ.get('LLM_KEY')
    if not url or not chave or not itens:
        return
    areas = 'telecom, radiodifusao, inclusao, postal, internacional, seguranca, institucional'
    destaques = 'Entrega, Investimento, Aprovação, Anúncio, Reconhecimento, Avanço, Notícia'
    for i in range(0, len(itens), 25):
        lote = itens[i:i + 25]
        pedido = '\n'.join(f'{it["id"]} | {it["veiculo"]} | {it["titulo"]} | {it.get("desc", "")[:300]}' for it in lote)
        corpo = {
            'model': os.environ.get('LLM_MODEL', 'gpt-4o-mini'),
            'temperature': 0,
            'response_format': {'type': 'json_object'},
            'messages': [
                {'role': 'system', 'content': (
                    'Você classifica manchetes para o clipping do Ministério das Comunicações (MCom). '
                    'Para cada linha (id | veículo | título | resumo), diga se a notícia é POSITIVA para a imagem do MCom '
                    '(entregas, investimentos, avanços de programas, reconhecimentos), NEUTRA ou NEGATIVA (críticas, falhas, '
                    'investigações, atrasos, cortes). Se não for sobre o MCom ou seus programas, use "fora". '
                    f'Escolha a área entre: {areas}. Escolha o destaque entre: {destaques}. '
                    'Use só o que está no texto. Responda em JSON: {"itens":[{"id":"...","tom":"positivo|neutro|negativo|fora",'
                    '"area":"...","destaque":"..."}]}')},
                {'role': 'user', 'content': pedido},
            ],
        }
        req = urllib.request.Request(url, data=json.dumps(corpo).encode(), method='POST', headers={
            'Content-Type': 'application/json', 'Authorization': f'Bearer {chave}', 'api-key': chave})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                resp = json.loads(r.read())
            resultado = json.loads(resp['choices'][0]['message']['content']).get('itens', [])
        except Exception as e:  # noqa: BLE001 - sem o modelo, vale a classificação por palavras
            log.append(f'Modelo de linguagem: erro ({e.__class__.__name__}); mantida a classificação por palavras')
            return
        por_id = {r.get('id'): r for r in resultado}
        for it in lote:
            r = por_id.get(it['id'])
            if not r:
                continue
            it['tom'] = {'positivo': 'positivo', 'negativo': 'negativo', 'fora': 'negativo'}.get(r.get('tom'), 'neutro')
            if r.get('area') in areas.split(', '):
                it['area'] = r['area']
            if r.get('destaque') in destaques.split(', '):
                it['destaque'] = r['destaque']
    log.append(f'Modelo de linguagem: {len(itens)} itens revisados')


# ---------------------------------------------------------------- agrupamento
def mesma_pauta(a, b):
    ta, tb = a['_tok'], b['_tok']
    if not ta or not tb:
        return False
    if abs((datetime.fromisoformat(a['quando']) - datetime.fromisoformat(b['quando'])).days) > 3:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.5


def agrupar(itens):
    """Junta a mesma pauta de vários veículos: fica a do veículo de maior peso, os outros vão em 'tambem'."""
    itens.sort(key=lambda x: (-x['_peso'], x['quando'] + x['hora']))
    final = []
    for it in itens:
        it['_tok'] = it.get('_tok') or tokens(it['titulo'])
        par = next((f for f in final if mesma_pauta(f, it)), None)
        if par is None:
            it.setdefault('tambem', [])
            final.append(it)
            continue
        if not par.get('imagem') and it.get('imagem'):
            par['imagem'], par['credito_imagem'] = it['imagem'], it.get('credito_imagem', '')
        vistos = {par['veiculo']} | {t['veiculo'] for t in par['tambem']}
        for t in [{'veiculo': it['veiculo'], 'link': it['link']}] + it.get('tambem', []):
            if t['veiculo'] not in vistos:
                par['tambem'].append(t)
                vistos.add(t['veiculo'])
    return final


# ---------------------------------------------------------------- principal
def main():
    cfg = ler_json(caminho('config', 'na-midia.json'), None)
    if not cfg:
        sys.exit('config/na-midia.json não encontrado ou inválido')
    dias = int(os.environ.get('DIAS') or cfg.get('dias_padrao', 2))
    agora = datetime.now(BRT)
    limite_coleta = agora - timedelta(days=dias + 1)
    limite_ret = (agora - timedelta(days=cfg.get('reter_dias', 120))).strftime('%Y-%m-%d')
    rx = {
        'pos': re.compile(cfg['positivos']),
        'neg': re.compile(cfg['negativos']),
        'areas': [(a, re.compile(r)) for a, r in cfg['areas'].items()],
        'dest': [(n, re.compile(r)) for n, r in cfg['destaques']],
        'prog': [(n, re.compile(r)) for n, r in cfg['programas'].items()],
        'forte': re.compile('|'.join(re.escape(t) for t in cfg['termos_fortes'])),
        'fora': re.compile(cfg['excluir_se']) if cfg.get('excluir_se') else None,
        'bloq': re.compile(cfg['bloqueio_sempre']) if cfg.get('bloqueio_sempre') else None,
    }
    aprovar, excluir = ler_lista(caminho('config', 'aprovar.txt')), ler_lista(caminho('config', 'excluir.txt'))

    def bloqueado(it):
        return any(x == it['id'] or x in it['link'] for x in excluir)

    log, novos, vistos, bloqueados_tema = [], [], set(), []
    for it in list(coletar_google(cfg, dias, log)) + list(coletar_feeds(cfg, log)):
        if not it['titulo'] or not it['data'] or it['data'] < limite_coleta:
            continue
        f = fonte_de(it['dom'], cfg['fontes'])
        if not f:
            continue  # fora da lista de fontes confiáveis
        if it['origem'] == 'feed' and not rx['forte'].search(norm(it['titulo'] + ' ' + it['desc'])):
            continue  # feed direto: só entra se tratar do MCom ou de um programa
        tn = norm(it['titulo'])
        if rx['fora'] and rx['fora'].search(tn) and not rx['forte'].search(tn):
            continue  # notícia de outro ministério (ex.: MEC) que veio na busca
        if rx['bloq'] and rx['bloq'].search(norm(it['titulo'] + ' ' + it['desc'])):
            bloqueados_tema.append(it['titulo'])
            continue  # tema impróprio: nunca entra, nem na revisão
        chave_id = ident(it['link'], it['titulo'])
        if chave_id in vistos:
            continue
        vistos.add(chave_id)
        info = f[1]
        n = {
            'id': chave_id,
            'quando': it['data'].strftime('%Y-%m-%d'),
            'hora': it['data'].strftime('%H:%M'),
            'semana': segunda(it['data']),
            'titulo': corta(it['titulo'], 160),
            'desc': it['desc'],
            'link': it['link'],
            'veiculo': info['nome'],
            'dominio': f[0],
            'tipo_fonte': info.get('tipo', 'imprensa'),
            '_peso': info.get('peso', 3),
            'coletado_em': agora.isoformat(timespec='minutes'),
        }
        n['tom'], n['area'], n['destaque'], n['programa'] = classificar(n, cfg, rx)
        novos.append(n)

    refinar_com_llm([n for n in novos if n['tom'] != 'negativo'], log)

    for n in novos:
        # lide: resumo do próprio feed (curto, com crédito) ou texto padrão
        resumo = n.pop('desc', '')
        if resumo and norm(resumo)[:60] != norm(n['titulo'])[:60] and len(resumo) > 60:
            n['lide'] = corta(resumo, 220)
        else:
            d = datetime.fromisoformat(n['quando'])
            n['lide'] = (f'Matéria publicada em {d:%d/%m/%Y} ({n["veiculo"]})'
                         + (f', sobre o programa {n["programa"]}.' if n['programa'] else '.') + ' Leia a íntegra no veículo.')

    # junta com o que já estava publicado e com a fila de revisão
    pub_ant = ler_json(SAIDA, {}).get('itens', [])
    rev_ant = ler_json(REVISAR, {}).get('itens', [])
    ids_pub = {x['id'] for x in pub_ant}
    links_ant = {t['link'] for x in pub_ant for t in x.get('tambem', [])}  # já agrupados em outra pauta
    novos = [n for n in novos if n['link'] not in links_ant]
    publicar = [x for x in pub_ant]
    revisar = [x for x in rev_ant if x['id'] not in ids_pub]
    ids_rev = {x['id'] for x in revisar}
    for n in novos:
        if n['id'] in ids_pub or n['id'] in ids_rev:
            continue
        if n['tom'] == 'positivo':
            publicar.append(n)
        elif n['tom'] == 'revisar':
            n['motivo'] = 'Mistura termos positivos e negativos'
            revisar.append(n)

    # aprovação manual: move da revisão para o publicado
    aprovados = [x for x in revisar if any(a == x['id'] or a in x['link'] for a in aprovar)]
    for x in aprovados:
        x.pop('motivo', None)
        x['tom'] = 'positivo'
        x['aprovado_manual'] = True
    publicar += aprovados
    revisar = [x for x in revisar if x not in aprovados]

    def outro_orgao(x):
        tn = norm(x['titulo'])
        if rx['bloq'] and rx['bloq'].search(norm(x['titulo'] + ' ' + x.get('lide', ''))):
            return True
        return bool(rx['fora'] and rx['fora'].search(tn) and not rx['forte'].search(tn))

    publicar = [x for x in publicar if x['quando'] >= limite_ret and not bloqueado(x) and not outro_orgao(x)]
    revisar = [x for x in revisar if x['quando'] >= limite_ret and not bloqueado(x) and not outro_orgao(x)]
    enriquecer_imagens(publicar, cfg, log)
    for x in publicar:
        x.setdefault('_peso', cfg['fontes'].get(x.get('dominio', ''), {}).get('peso', 3))
    publicar = agrupar(publicar)

    def ordem(x):
        return x['quando'] + x['hora']

    publicar.sort(key=ordem, reverse=True)
    revisar.sort(key=ordem, reverse=True)
    publicar = publicar[: cfg.get('max_itens', 400)]
    for x in publicar + revisar:
        x.pop('_peso', None)
        x.pop('_tok', None)

    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    meta = {'atualizado_em': agora.isoformat(timespec='minutes'), 'janela_dias': dias}
    with open(SAIDA, 'w', encoding='utf-8') as f:
        json.dump({**meta, 'total': len(publicar), 'itens': publicar}, f, ensure_ascii=False, indent=1)
    with open(REVISAR, 'w', encoding='utf-8') as f:
        json.dump({**meta, 'total': len(revisar), 'itens': revisar}, f, ensure_ascii=False, indent=1)

    novos_pub = len([n for n in novos if n['tom'] == 'positivo' and n['id'] not in ids_pub])
    resumo = [f'## Na Mídia · {agora:%d/%m/%Y %H:%M}', '',
              f'- Coletados (fontes confiáveis): **{len(novos)}**',
              f'- Notícias positivas novas: **{novos_pub}**  ·  Total no painel: **{len(publicar)}**',
              f'- Na fila de revisão: **{len(revisar)}** (aprove pelo id em `config/aprovar.txt`)', '',
              f'- Bloqueados por tema impróprio: **{len(bloqueados_tema)}**', '',
              '### Fontes consultadas'] + [f'- {l}' for l in log]
    if bloqueados_tema:
        resumo += ['', '### Bloqueados por tema'] + [f'- {t[:110]}' for t in bloqueados_tema[:20]]
    if revisar:
        resumo += ['', '### A revisar', '| id | data | veículo | título |', '|---|---|---|---|']
        resumo += [f'| `{x["id"]}` | {x["quando"]} | {x["veiculo"]} | {x["titulo"][:90]} |' for x in revisar[:20]]
    texto = '\n'.join(resumo)
    print(texto)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(texto + '\n')


if __name__ == '__main__':
    main()
