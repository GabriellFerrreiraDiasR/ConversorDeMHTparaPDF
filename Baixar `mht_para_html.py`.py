import base64
import html as html_lib
import logging
import mimetypes
import re
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

PASTA_MHT = Path("docs")
PASTA_SAIDA = Path("html_convertido")
PASTA_LOGS = Path("logs")
ESCALA = 60
PAPEL = "A3"
ORIENTACAO = "portrait"
MARGEM = "8mm"
SOBRESCREVER = True
REMOVER_SCRIPTS = True
EXTENSOES_VISUAIS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico", ".tif", ".tiff", ".avif"}
AMBIGUO = object()


def configurar_logging():
    PASTA_LOGS.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s", handlers=[logging.FileHandler(PASTA_LOGS / "mht_para_html.log", encoding="utf-8"), logging.StreamHandler(sys.stdout)], force=True)


def normalizar_referencia(valor):
    if valor is None:
        return ""
    valor = html_lib.unescape(str(valor)).strip()
    valor = unquote(valor).strip("\"'").strip("<>").replace("\\", "/")
    if valor.lower().startswith("cid:"):
        valor = valor[4:]
    return valor.split("#", 1)[0].split("?", 1)[0].strip().lower()


def obter_nome_final(valor):
    valor = normalizar_referencia(valor)
    if not valor:
        return ""
    try:
        valor = urlsplit(valor).path or valor
    except ValueError:
        pass
    return valor.replace("\\", "/").rsplit("/", 1)[-1].lower()


def detectar_codificacao_html(dados, charset_declarado=None):
    """Detecta BOM e UTF-16 antes de confiar no charset declarado pelo MHT."""
    if dados.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if dados.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    if dados.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"

    amostra = dados[:4096]
    if amostra:
        pares = max(1, len(amostra) // 2)
        nulos_pares = amostra[0::2].count(0) / pares
        nulos_impares = amostra[1::2].count(0) / pares
        if nulos_impares > 0.30 and nulos_pares < 0.05:
            return "utf-16-le"
        if nulos_pares > 0.30 and nulos_impares < 0.05:
            return "utf-16-be"

    declarado = (charset_declarado or "").strip().lower()
    aliases = {"unicode": "utf-16", "unicodefffe": "utf-16-be"}
    return aliases.get(declarado, declarado) or None


def decodificar_html(parte):
    dados = parte.get_payload(decode=True)
    if dados is None:
        payload = parte.get_payload()
        return payload if isinstance(payload, str) else ""

    detectada = detectar_codificacao_html(dados, parte.get_content_charset())
    candidatas = [detectada, parte.get_content_charset(), "utf-8", "windows-1252", "latin-1"]
    tentadas = set()
    for codificacao in candidatas:
        if not codificacao:
            continue
        chave = codificacao.lower()
        if chave in tentadas:
            continue
        tentadas.add(chave)
        try:
            texto = dados.decode(codificacao)
            # NULs indicam que bytes UTF-16 foram decodificados como charset de 8 bits.
            if texto.count("\x00") > max(8, len(texto) // 20):
                continue
            return texto.lstrip("\ufeff")
        except (UnicodeDecodeError, LookupError):
            pass
    return dados.decode("utf-8", errors="replace").replace("\x00", "")


def corrigir_texto_corrompido(conteudo):
    """Corrige uma ou mais camadas de mojibake sem alterar as tags HTML."""
    marcadores = ("Ã", "Â", "â€", "â€™", "â€œ", "â€˜", "ðŸ", "ï»¿", "�")

    def pontuacao(texto):
        pontos = sum(texto.count(marcador) for marcador in marcadores)
        pontos += sum(1 for caractere in texto if 0x80 <= ord(caractere) <= 0x9F)
        return pontos

    def uma_passagem(texto):
        melhor = texto
        for origem in ("windows-1252", "latin-1"):
            try:
                candidato = texto.encode(origem).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
            if pontuacao(candidato) < pontuacao(melhor):
                melhor = candidato
        return melhor

    def corrigir_no_texto(texto):
        # Decodifica primeiro entidades HTML. Alguns MHTs guardam a corrupcao
        # como voc26Atilde;26ordf;, que o navegador exibiria como vocÃª.
        atual = html_lib.unescape(texto)

        # Corrige ate quatro camadas sucessivas de UTF-8/Windows-1252.
        for _ in range(4):
            proximo = uma_passagem(atual)
            if proximo == atual:
                break
            atual = proximo

        atual = atual.replace("\u00c2\u00a0", "\u00a0")
        atual = re.sub(r"\u00c2(?=\s)", "", atual)
        atual = re.sub(r"\u00a0{2,}", " ", atual)
        return atual

    # Processa somente o texto entre tags. Atributos, CSS e Data URI ficam intactos.
    partes = re.split(r"(<[^>]*>)", conteudo)
    for indice in range(0, len(partes), 2):
        partes[indice] = corrigir_no_texto(partes[indice])
    return "".join(partes)


def obter_dados(parte):
    dados = parte.get_payload(decode=True)
    if dados is not None:
        return dados
    payload = parte.get_payload()
    if not isinstance(payload, str):
        return b""
    try:
        return payload.encode(parte.get_content_charset() or "utf-8", errors="replace")
    except LookupError:
        return payload.encode("utf-8", errors="replace")


def criar_data_uri(tipo_mime, dados):
    return f"data:{tipo_mime or 'application/octet-stream'};base64,{base64.b64encode(dados).decode('ascii')}"


def registrar_referencia(indice, referencia, data_uri):
    if not referencia:
        return
    normalizada = normalizar_referencia(referencia)
    variantes = {normalizada, obter_nome_final(referencia)}
    if normalizada:
        variantes.add(f"cid:{normalizada}")
    for chave in filter(None, variantes):
        atual = indice.get(chave)
        if atual is None:
            indice[chave] = data_uri
        elif atual != data_uri:
            indice[chave] = AMBIGUO


def criar_indice_recursos(partes, parte_html):
    indice, total = {}, 0
    for numero, parte in enumerate(partes, 1):
        if parte is parte_html or parte.is_multipart():
            continue
        dados = obter_dados(parte)
        tipo_mime = parte.get_content_type().lower()
        if not dados or tipo_mime in {"text/html", "text/plain"}:
            continue
        data_uri = criar_data_uri(tipo_mime, dados)
        for referencia in (parte.get("Content-ID"), parte.get("Content-Location"), parte.get_filename()):
            registrar_referencia(indice, referencia, data_uri)
        registrar_referencia(indice, f"recurso_{numero:04d}{mimetypes.guess_extension(tipo_mime) or '.bin'}", data_uri)
        total += 1
    return indice, total


def procurar_recurso(endereco, indice, base_url=""):
    if not endereco:
        return None
    endereco = html_lib.unescape(str(endereco)).strip()
    if endereco.lower().startswith("data:"):
        return endereco
    absoluto = urljoin(base_url, endereco) if base_url else endereco
    normalizado = normalizar_referencia(endereco)
    normalizado_absoluto = normalizar_referencia(absoluto)
    nome = obter_nome_final(endereco)
    candidatos = [normalizado, normalizado_absoluto, f"cid:{normalizado}" if normalizado else "", f"cid:{normalizado_absoluto}" if normalizado_absoluto else "", nome]
    for candidato in dict.fromkeys(filter(None, candidatos)):
        resultado = indice.get(candidato)
        if resultado is not None and resultado is not AMBIGUO:
            return resultado
    resultados = {valor for referencia, valor in indice.items() if nome and referencia.endswith(nome) and valor is not AMBIGUO}
    return resultados.pop() if len(resultados) == 1 else None


def referencia_visual(endereco):
    return Path(obter_nome_final(endereco)).suffix.lower() in EXTENSOES_VISUAIS


def incorporar_atributos(conteudo, indice, base_url):
    total, ausentes = 0, []
    padrao = re.compile(r'''(?P<inicio>\b(?:src|background|poster)\s*=\s*)(?P<aspas>["'])(?P<endereco>.*?)(?P=aspas)''', re.I)
    def substituir(match):
        nonlocal total
        endereco = match.group("endereco")
        uri = procurar_recurso(endereco, indice, base_url)
        if not uri:
            if referencia_visual(endereco):
                ausentes.append(endereco)
            return match.group(0)
        if uri == endereco:
            return match.group(0)
        total += 1
        return f'{match.group("inicio")}{match.group("aspas")}{uri}{match.group("aspas")}'
    return padrao.sub(substituir, conteudo), total, ausentes


def incorporar_css(conteudo, indice, base_url):
    total, ausentes = 0, []
    padrao = re.compile(r'''url\(\s*(?P<aspas>["']?)(?P<endereco>.*?)(?P=aspas)\s*\)''', re.I)
    def substituir(match):
        nonlocal total
        endereco = match.group("endereco").strip()
        uri = procurar_recurso(endereco, indice, base_url)
        if not uri:
            if referencia_visual(endereco):
                ausentes.append(endereco)
            return match.group(0)
        if uri == endereco:
            return match.group(0)
        total += 1
        return f'url("{uri}")'
    return padrao.sub(substituir, conteudo), total, ausentes


def sanitizar_html(conteudo):
    if not REMOVER_SCRIPTS:
        return conteudo
    conteudo = re.sub(r"<script\b[^>]*>.*?</script\s*>", "", conteudo, flags=re.I | re.S)
    conteudo = re.sub(r"<(?:iframe|object|embed)\b[^>]*>.*?</(?:iframe|object|embed)\s*>", "", conteudo, flags=re.I | re.S)
    conteudo = re.sub(r'''\s+on[a-z]+\s*=\s*(["']).*?\1''', "", conteudo, flags=re.I | re.S)
    return re.sub(r'''\s+(?:src|href)\s*=\s*(["'])\s*javascript:.*?\1''', "", conteudo, flags=re.I | re.S)


def garantir_charset_utf8(conteudo):
    """Remove declaracoes antigas e grava UTF-8 no inicio do head."""
    padrao_meta = r"<meta\s+[^>]*(?:charset\s*=|http-equiv\s*=\s*['\"]?content-type)[^>]*>"
    conteudo = re.sub(padrao_meta, "", conteudo, flags=re.IGNORECASE)
    meta = '<meta charset="utf-8">\n'
    if re.search(r"<head(?:\s[^>]*)?>", conteudo, flags=re.IGNORECASE):
        return re.sub(r"(<head(?:\s[^>]*)?>)", r"\1\n" + meta, conteudo, count=1, flags=re.IGNORECASE)
    if re.search(r"<html(?:\s[^>]*)?>", conteudo, flags=re.IGNORECASE):
        return re.sub(r"(<html(?:\s[^>]*)?>)", r"\1\n<head>\n" + meta + "</head>", conteudo, count=1, flags=re.IGNORECASE)
    return meta + conteudo


def inserir_configuracao_impressao(conteudo):
    conteudo = garantir_charset_utf8(conteudo)
    css = f'''\n<style id="configuracao-pdf-automatica">
@page {{ size: {PAPEL} {ORIENTACAO}; margin: {MARGEM}; }}
html, body {{ max-width: none !important; overflow-x: visible !important; }}
body {{ zoom: {ESCALA}% !important; }}
img {{ max-width: 100% !important; height: auto !important; object-fit: contain !important; break-inside: avoid !important; page-break-inside: avoid !important; }}
table {{ max-width: 100% !important; }}
td, th {{ overflow-wrap: anywhere !important; word-break: break-word !important; }}
pre {{ white-space: pre-wrap !important; }}
svg, canvas, video {{ max-width: 100% !important; height: auto !important; }}
</style>'''
    conteudo = re.sub(r'''<style\s+id=["']configuracao-pdf-automatica["'].*?</style>''', "", conteudo, flags=re.I | re.S)
    if re.search(r"</head\s*>", conteudo, re.I):
        return re.sub(r"</head\s*>", css + "\n</head>", conteudo, count=1, flags=re.I)
    if re.search(r"<body[^>]*>", conteudo, re.I):
        return re.sub(r"(<body[^>]*>)", r"\1" + css, conteudo, count=1, flags=re.I)
    return f'<!DOCTYPE html>\n<html><head><meta charset="utf-8">{css}</head><body>{conteudo}</body></html>'


def escrever_atomicamente(caminho, conteudo):
    temporario = caminho.with_name(caminho.name + ".tmp")
    try:
        temporario.write_text(conteudo, encoding="utf-8", errors="replace")
        temporario.replace(caminho)
    finally:
        temporario.unlink(missing_ok=True)


def converter_mht(arquivo_mht):
    caminho_saida = PASTA_SAIDA / f"{arquivo_mht.stem.rstrip(' .')}.html"
    with arquivo_mht.open("rb") as arquivo:
        mensagem = BytesParser(policy=policy.default).parse(arquivo)
    partes = list(mensagem.walk())
    partes_html = [p for p in partes if p.get_content_type().lower() == "text/html"]
    if not partes_html:
        raise RuntimeError("Nenhuma parte text/html encontrada.")
    parte_html = max(partes_html, key=lambda p: len(obter_dados(p)))
    conteudo = corrigir_texto_corrompido(decodificar_html(parte_html))
    base_url = parte_html.get("Content-Location") or mensagem.get("Content-Location") or ""
    indice, recursos = criar_indice_recursos(partes, parte_html)
    conteudo, n1, a1 = incorporar_atributos(conteudo, indice, base_url)
    conteudo, n2, a2 = incorporar_css(conteudo, indice, base_url)
    conteudo = inserir_configuracao_impressao(sanitizar_html(conteudo))
    escrever_atomicamente(caminho_saida, conteudo)
    return {"saida": caminho_saida, "recursos_mime": recursos, "incorporados": n1 + n2, "ausentes": sorted(set(a1 + a2))}


def main():
    configurar_logging()
    logging.info("MHT PARA HTML AUTOCONTIDO COM IMAGENS")
    if not PASTA_MHT.exists():
        logging.error("Pasta docs nao encontrada: %s", PASTA_MHT.resolve())
        return
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)
    arquivos = sorted([*PASTA_MHT.glob("*.mht"), *PASTA_MHT.glob("*.mhtml")])
    sucessos = erros = ignorados = total = 0
    for numero, arquivo in enumerate(arquivos, 1):
        logging.info("[%d/%d] %s", numero, len(arquivos), arquivo.name)
        saida = PASTA_SAIDA / f"{arquivo.stem.rstrip(' .')}.html"
        if saida.exists() and not SOBRESCREVER:
            ignorados += 1
            continue
        try:
            resultado = converter_mht(arquivo)
            logging.info("OK: %s | recursos=%d | incorporados=%d | ausentes=%d", resultado["saida"].name, resultado["recursos_mime"], resultado["incorporados"], len(resultado["ausentes"]))
            for referencia in resultado["ausentes"][:8]:
                logging.warning("Recurso ausente: %s", referencia)
            sucessos += 1
            total += resultado["incorporados"]
        except Exception:
            logging.exception("Falha ao converter %s", arquivo)
            erros += 1
    logging.info("Finalizado: criados=%d ignorados=%d erros=%d incorporados=%d", sucessos, ignorados, erros, total)


if __name__ == "__main__":
    main()
