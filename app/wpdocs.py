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
    return requests.get(_base() + ruta, params=params, timeout=60,
                        headers={"X-Arturia-Clave": os.environ.get("WP_DOCS_CLAVE", "")})


def estado() -> dict:
    r = _get("/estado")
    return {"status": r.status_code, **(r.json() if r.status_code == 200 else {"mensaje": r.text[:120]})}


def garantia_pdf(pedido) -> bytes:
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
    """Convierte la etiqueta (página web del plugin) a PDF de 4x4 pulgadas, márgenes predeterminados de Chrome (10 mm) y escala 90 %, como la imprime la bodega."""
    from weasyprint import CSS, HTML
    html = re.sub(r"(?is)<script.*?</script>", "", html)
    base = os.environ.get("WOO_URL", "").rstrip("/") + "/"
    # el tamaño de la etiqueta se pone DENTRO de la página (al final del <head>) para que gane sobre el estilo propio del plugin
    estilo = "<style>@page { size: 4in 4in; margin: 10mm } html { zoom: 0.9; width: 3.57in }</style>"
    if re.search(r"(?i)</head>", html):
        html = re.sub(r"(?i)</head>", lambda m: estilo + "</head>", html, count=1)
    else:
        html = estilo + html
    css = CSS(string="@page { size: 4in 4in; margin: 10mm } html { zoom: 0.9; width: 3.57in }")
    ULTIMO["conversor"] = "weasyprint"
    doc = HTML(string=html, base_url=base).render(stylesheets=[css])
    ULTIMO["paginas"] = len(doc.pages)
    return doc.write_pdf()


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
        except Exception as e:
            info["etiqueta_error"] = repr(e)[:160]
        out[str(n)] = info
    return out
