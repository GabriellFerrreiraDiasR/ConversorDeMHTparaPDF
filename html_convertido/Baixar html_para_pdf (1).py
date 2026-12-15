from pathlib import Path
from playwright.sync_api import sync_playwright
EDGE = Path(
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
)
PASTA_HTML = Path("html_convertido")
PASTA_PDF = Path("pdf_convertido")
SOBRESCREVER = True
def main():
    print("=" * 65)
    print("CONVERSOR HTML AUTOCONTIDO PARA PDF")
    print("=" * 65)
    if not EDGE.exists():
        print("\nERRO: Microsoft Edge não encontrado:")
        print(EDGE)
        return
    if not PASTA_HTML.exists():
        print("\nERRO: pasta html_convertido não encontrada:")
        print(PASTA_HTML.resolve())
        return
    PASTA_PDF.mkdir(
        parents=True,
        exist_ok=True,
    )
    arquivos_html = sorted(
        PASTA_HTML.glob("*.html")
    )
    print(f"\nHTMLs encontrados: {len(arquivos_html)}")
    print(f"Pasta de saída: {PASTA_PDF.resolve()}\n")
    sucessos = 0
    erros = 0
    ignorados = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=str(EDGE),
            headless=True,
            args=[
                "--disable-extensions",
                "--disable-sync",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )
        contexto = browser.new_context(
            viewport={
                "width": 1600,
                "height": 1000,
            }
        )
        for numero, arquivo_html in enumerate(
            arquivos_html,
            start=1,
        ):
            arquivo_pdf = (
                PASTA_PDF / f"{arquivo_html.stem}.pdf"
            )
            print("-" * 65)
            print(
                f"[{numero}/{len(arquivos_html)}] "
                f"{arquivo_html.name}"
            )
            if arquivo_pdf.exists():
                if not SOBRESCREVER:
                    print("IGNORADO: PDF já existe.")
                    ignorados += 1
                    continue
                try:
                    arquivo_pdf.unlink()
                except PermissionError:
                    print(
                        "ERRO: o PDF está aberto. "
                        "Feche o arquivo e execute novamente."
                    )
                    erros += 1
                    continue
            pagina = contexto.new_page()
            try:
                pagina.goto(
                    arquivo_html.resolve().as_uri(),
                    wait_until="load",
                    timeout=120000,
                )
                # Aguarda as fontes utilizadas pelo documento.
                pagina.evaluate(
                    """
                    async () => {
                        if (document.fonts) {
                            await document.fonts.ready;
                        }
                    }
                    """
                )
                pagina.wait_for_timeout(2000)
                resultado_imagens = pagina.evaluate(
                    """
                    () => {
                        const imagens = Array.from(document.images);
 
                        return {
                            total: imagens.length,
 
                            carregadas: imagens.filter(
                                imagem =>
                                    imagem.complete &&
                                    imagem.naturalWidth > 0
                            ).length,
 
                            quebradas: imagens.filter(
                                imagem =>
                                    !imagem.complete ||
                                    imagem.naturalWidth === 0
                            ).length
                        };
                    }
                    """
                )
                total = resultado_imagens["total"]
                carregadas = resultado_imagens["carregadas"]
                quebradas = resultado_imagens["quebradas"]
                print(
                    f"Imagens carregadas: "
                    f"{carregadas}/{total}"
                )
                if quebradas > 0:
                    print(
                        f"AVISO: {quebradas} imagem(ns) "
                        "não carregaram."
                    )
                if total > 0 and carregadas == 0:
                    raise RuntimeError(
                        "Nenhuma imagem foi carregada. "
                        "O PDF não será criado."
                    )
                pagina.add_style_tag(
                    content="""
                    @page {
                        size: A3 portrait;
                        margin: 8mm;
                    }
                    html,
                    body {
                        max-width: none !important;
                        overflow-x: visible !important;
                    }
                    img {
                        max-width: 100% !important;
                        height: auto !important;
                        object-fit: contain !important;
                        page-break-inside: avoid !important;
                        break-inside: avoid !important;
                    }
                    table {
                        max-width: 100% !important;
                    }
                    td,
                    th {
                        overflow-wrap: anywhere !important;
                        word-break: break-word !important;
                    }
                    pre {
                        white-space: pre-wrap !important;
                    }
                    """
                )
                pagina.wait_for_timeout(1000)
                pagina.emulate_media(
                    media="screen"
                )
                pagina.pdf(
                    path=str(arquivo_pdf.resolve()),
                    format="A3",
                    landscape=False,
                    scale=1,
                    print_background=True,
                    display_header_footer=False,
                    margin={
                        "top": "8mm",
                        "bottom": "8mm",
                        "left": "8mm",
                        "right": "8mm",
                    },
                    prefer_css_page_size=True,
                )
                if (
                    arquivo_pdf.exists()
                    and arquivo_pdf.stat().st_size > 0
                ):
                    tamanho_mb = (
                        arquivo_pdf.stat().st_size
                        / 1024
                        / 1024
                    )
                    print("OK: PDF criado.")
                    print(
                        f"Tamanho: {tamanho_mb:.2f} MB"
                    )
                    sucessos += 1
                else:
                    print("ERRO: PDF não foi criado.")
                    erros += 1
            except Exception as erro:
                print(f"ERRO: {erro}")
                erros += 1
            finally:
                pagina.close()
        contexto.close()
        browser.close()
    print("\n" + "=" * 65)
    print("CONVERSÃO FINALIZADA")
    print(f"PDFs criados: {sucessos}")
    print(f"Ignorados: {ignorados}")
    print(f"Erros: {erros}")
    print(f"Pasta: {PASTA_PDF.resolve()}")
    print("=" * 65)
if __name__ == "__main__":
    main()