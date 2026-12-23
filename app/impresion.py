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


def cuadro_4x4(pdf: bytes) -> bytes:
    """Deja cada página en una hoja de exactamente 4x4 pulgadas (un cuadrito de la TSC): la reduce sin deformarla
    hasta que quepa entera y la centra. Así la guía de la transportadora (que puede ser más alta) no se parte."""
    from pypdf import PageObject, PdfReader, PdfWriter, Transformation
    lado = 288.0  # 4 pulgadas en puntos
    lector, escritor = PdfReader(io.BytesIO(pdf)), PdfWriter()
    for pag in lector.pages:
        if pag.rotation:
            pag.transfer_rotation_to_content()
        x0, y0 = float(pag.mediabox.left), float(pag.mediabox.bottom)
        w, h = float(pag.mediabox.width), float(pag.mediabox.height)
        k = min(lado / w, lado / h)
        nueva = PageObject.create_blank_page(width=lado, height=lado)
        nueva.merge_transformed_page(pag, Transformation().translate(-x0, -y0).scale(k, k)
                                     .translate((lado - w * k) / 2, (lado - h * k) / 2))
        escritor.add_page(nueva)
    salida = io.BytesIO()
    escritor.write(salida)
    return salida.getvalue()


def papeles(impresora) -> dict:
    """Tamaños de papel que la impresora ofrece en PrintNode (nombre -> [ancho, alto] en décimas de milímetro)."""
    r = requests.get(f"https://api.printnode.com/printers/{int(impresora)}", auth=(Config.PRINTNODE_KEY, ""), timeout=30)
    r.raise_for_status()
    datos = r.json()
    datos = datos[0] if isinstance(datos, list) and datos else datos
    return (datos.get("capabilities") or {}).get("papers") or {}


_PAPEL = {}


def papel_cuadrado(impresora):
    """Nombre del papel de 4x4 pulgadas (100x100 mm) que ofrece la impresora, o None si no lo tiene."""
    clave = int(impresora)
    if clave not in _PAPEL:
        nombre = None
        try:
            for n, med in papeles(clave).items():
                a, b = float(med[0]), float(med[1])
                if any(abs(a - ref) <= 25 and abs(b - ref) <= 25 for ref in (1016.0, 1000.0)):
                    nombre = n
                    break
        except Exception:
            nombre = None
        _PAPEL[clave] = nombre
    return _PAPEL[clave]


def imprimir(pdf: bytes, impresora, titulo: str, cuadro: bool = False):
    """cuadro=True: etiquetas de la TSC; se ajusta a 4x4 y, si la impresora tiene ese papel, se pide ese papel sin estirar."""
    trabajo = {"printerId": int(impresora), "title": titulo, "contentType": "pdf_base64", "source": "arturia-pedidos"}
    if cuadro:
        pdf = cuadro_4x4(pdf)
        papel = papel_cuadrado(impresora)
        if papel:
            trabajo["options"] = {"paper": papel, "fit_to_page": False}
    trabajo["content"] = base64.b64encode(pdf).decode()
    r = requests.post("https://api.printnode.com/printjobs", auth=(Config.PRINTNODE_KEY, ""), timeout=30, json=trabajo)
    r.raise_for_status()
    return r.json()


def impresoras() -> list:
    """Impresoras que PrintNode ve en la cuenta (id, nombre, estado, computador). Sirve para ver los números."""
    r = requests.get("https://api.printnode.com/printers", auth=(Config.PRINTNODE_KEY, ""), timeout=30)
    r.raise_for_status()
    return [{"id": x.get("id"), "nombre": x.get("name"), "estado": x.get("state"),
             "computador": (x.get("computer") or {}).get("name")} for x in r.json()]


def computador_conectado(impresora) -> bool:
    """True si el computador donde está la impresora (el PC de la bodega) está encendido y conectado a PrintNode."""
    r = requests.get(f"https://api.printnode.com/printers/{int(impresora)}", auth=(Config.PRINTNODE_KEY, ""), timeout=20)
    r.raise_for_status()
    datos = r.json()
    datos = datos[0] if isinstance(datos, list) and datos else datos
    return ((datos or {}).get("computer") or {}).get("state") == "connected"


def ya_impreso(impresora, titulo: str, limite: int = 100, paginas: int = 15) -> bool:
    """True si en PrintNode ya hay un trabajo con ese título en esa impresora. Recorre hasta `paginas` páginas de `limite`
    trabajos (unos 1.500), para cubrir todo un día aunque haya muchos despachos. Evita repetir una hoja después de un
    reinicio. Si PrintNode no responde, lanza error (no se imprime a ciegas)."""
    despues = None
    for _ in range(paginas):
        params = {"limit": limite}
        if despues:
            params["after"] = despues
        r = requests.get(f"https://api.printnode.com/printers/{int(impresora)}/printjobs", params=params,
                         auth=(Config.PRINTNODE_KEY, ""), timeout=30)
        r.raise_for_status()
        trabajos = r.json()
        if any((j.get("title") or "") == titulo for j in trabajos):
            return True
        if len(trabajos) < limite:
            return False
        despues = trabajos[-1].get("id")
        if not despues:
            return False
    return False
