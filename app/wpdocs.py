"""Cliente del plugin 'Arturia Docs API' instalado en el sitio. Solo lectura (GET) con clave secreta.
La clave (WP_DOCS_CLAVE) vive solo en Render."""
import base64
import os
import re

import requests


def _base():
    return os.environ.get("WOO_URL", "").rstrip("/") + "/wp-json/arturia/v1"


def disponible() -> bool:
    return bool(os.environ.get("WP_DOCS_CLAVE") and os.environ.get("WOO_URL"))


def _get(ruta, **params):
    return requests.get(_base() + ruta, params=params, timeout=120,
                        headers={"X-Arturia-Clave": os.environ.get("WP_DOCS_CLAVE", "")})


def estado() -> dict:
    r = _get("/estado")
    return {"status": r.status_code, **(r.json() if r.status_code == 200 else {"mensaje": r.text[:120]})}


def _crear_garantia(pedido) -> dict:
    """Única escritura: crea la hoja de Garantía (igual que el botón de WordPress) si aún no existe."""
    r = requests.post(_base() + "/garantia/crear", params={"pedido": pedido}, timeout=60,
                      headers={"X-Arturia-Clave": os.environ.get("WP_DOCS_CLAVE", "")})
    if r.status_code != 200:
        raise RuntimeError(f"crear garantia {r.status_code}: {r.text[:120]}")
    return r.json()


def garantia_pdf(pedido, crear=False) -> bytes:
    """crear=True solo en modo real: si la hoja no existe, se crea una vez y se vuelve a pedir."""
    r = _get("/garantia", pedido=pedido)
    if r.status_code == 409 and crear and "no_existe" in r.text:
        _crear_garantia(pedido)
        r = _get("/garantia", pedido=pedido)
    if r.status_code != 200:
        raise RuntimeError(f"garantia {r.status_code}: {r.text[:120]}")
    pdf = base64.b64decode(r.json()["pdf_base64"])
    if pdf[:4] != b"%PDF":
        raise RuntimeError("garantia: no es PDF")
    return pdf


def etiqueta_html(pedido) -> str:
    r = _get("/etiqueta", pedido=pedido)
    if r.status_code != 200:
        raise RuntimeError(f"etiqueta {r.status_code}: {r.text[:120]}")
    return r.json()["html"]


ULTIMO = {"conversor": "", "paginas": 0}


def html_a_pdf(html: str) -> bytes:
    """Convierte la etiqueta (página web del plugin) a PDF de 4x4 pulgadas, igual que Chrome con escala 90 %:
    se maqueta en una hoja de 4/0,9 pulgadas y se reduce a 4. Si aun así se pasara de una hoja, se agranda la hoja
    de maquetación lo mínimo necesario (el contenido se encoge) hasta que quepa en UNA sola página."""
    import io

    from pypdf import PdfReader, PdfWriter
    from weasyprint import HTML
    html = re.sub(r"(?is)<script.*?</script>", "", html)
    base = os.environ.get("WOO_URL", "").rstrip("/") + "/"
    ULTIMO["conversor"] = "weasyprint"
    lado = 4.0 / 0.9
    while True:
        estilo = "<style>@page { size: %.4fin %.4fin; margin: 0 }</style>" % (lado, lado)
        if re.search(r"(?i)</head>", html):
            doc_html = re.sub(r"(?i)</head>", lambda m: estilo + "</head>", html, count=1)
        else:
            doc_html = estilo + html
        doc = HTML(string=doc_html, base_url=base).render()
        if len(doc.pages) == 1 or lado > 7:
            break
        lado += 0.05
    ULTIMO["paginas"] = len(doc.pages)
    ULTIMO["lado"] = round(lado, 2)
    lector, escritor = PdfReader(io.BytesIO(doc.write_pdf())), PdfWriter()
    for pagina in lector.pages:
        nueva = escritor.add_page(pagina)
        nueva.scale_by(4.0 / lado)
    salida = io.BytesIO()
    escritor.write(salida)
    return salida.getvalue()


def etiqueta_pdf(pedido) -> bytes:
    pdf = html_a_pdf(etiqueta_html(pedido))
    if pdf[:4] != b"%PDF":
        raise RuntimeError("etiqueta: no es PDF")
    return pdf


def diagnostico(pedidos):
    """Registra solo estado/tamaños, sin datos de clientes."""
    out = {"estado": estado()}
    for n in pedidos:
        info = {}
        try:
            info["garantia_bytes"] = len(garantia_pdf(n))
        except Exception as e:
            info["garantia_error"] = repr(e)[:160]
        try:
            h = etiqueta_html(n)
            info["etiqueta_chars"] = len(h)
            pdf = html_a_pdf(h)
            info["etiqueta_pdf_paginas"] = ULTIMO["paginas"]
            info["conversor"] = ULTIMO["conversor"]
            info["lado_hoja"] = ULTIMO.get("lado")
        except Exception as e:
            info["etiqueta_error"] = repr(e)[:160]
        out[str(n)] = info
    return out
