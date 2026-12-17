"""Etiqueta (4x4 pulgadas) y hoja del pedido en PDF, y envío a la impresora por PrintNode."""
import base64
import io

import requests
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas

from .config import Config


def pdf_etiqueta(guia: dict, wc: dict, numero_pedido: str) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(4 * inch, 4 * inch))
    y = 3.8 * inch
    def linea(txt, tam=10, negrita=False, paso=0.2):
        nonlocal y
        c.setFont("Helvetica-Bold" if negrita else "Helvetica", tam)
        c.drawString(0.2 * inch, y, str(txt or "")[:48])
        y -= paso * inch
    linea("REMITENTE", 8, True, 0.16); linea(Config.REMITENTE, 10, False, 0.3)
    linea("DESTINATARIO", 8, True, 0.16)
    linea(guia.get("destinatario") or "", 14, True, 0.28)
    linea(guia.get("direccion"), 10); linea(guia.get("ciudad"), 12, True, 0.24); linea(guia.get("telefono"), 10, False, 0.3)
    linea(f"Transportadora: {guia.get('transportadora') or ''}", 10)
    linea(f"GUIA: {guia.get('numero_guia') or ''}", 16, True, 0.3)
    linea(f"Pedido #{numero_pedido}", 12, True)
    c.showPage(); c.save()
    return buf.getvalue()


def pdf_pedido(wc: dict, numero_pedido: str, guia: dict) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    y = 10.3 * inch
    def linea(txt, tam=11, negrita=False, paso=0.25):
        nonlocal y
        c.setFont("Helvetica-Bold" if negrita else "Helvetica", tam)
        c.drawString(0.8 * inch, y, str(txt)[:95])
        y -= paso * inch
    linea(f"Pedido #{numero_pedido}", 18, True, 0.4)
    env = wc.get("shipping") or {}
    linea(f"Cliente: {env.get('first_name', '')} {env.get('last_name', '')}".strip(), 12, True)
    linea(f"Guia: {guia.get('numero_guia') or ''}   Transportadora: {guia.get('transportadora') or ''}", 11, False, 0.4)
    linea("Producto / cantidad", 11, True, 0.3)
    for it in wc.get("line_items") or []:
        linea(f"{it.get('quantity')} x {it.get('name')}", 11)
        if y < 1 * inch:
            c.showPage(); y = 10.3 * inch
    linea(f"Total: {wc.get('total')}", 12, True)
    c.showPage(); c.save()
    return buf.getvalue()


def imprimir(pdf: bytes, impresora, titulo: str):
    r = requests.post("https://api.printnode.com/printjobs", auth=(Config.PRINTNODE_KEY, ""), timeout=30, json={
        "printerId": int(impresora), "title": titulo, "contentType": "pdf_base64",
        "content": base64.b64encode(pdf).decode(), "source": "arturia-pedidos"})
    r.raise_for_status()
    return r.json()


def impresoras() -> list:
    """Impresoras que PrintNode ve en la cuenta (id, nombre, estado, computador). Sirve para ver los números."""
    r = requests.get("https://api.printnode.com/printers", auth=(Config.PRINTNODE_KEY, ""), timeout=30)
    r.raise_for_status()
    return [{"id": x.get("id"), "nombre": x.get("name"), "estado": x.get("state"),
             "computador": (x.get("computer") or {}).get("name")} for x in r.json()]
