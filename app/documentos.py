"""Etiqueta Remitente/Destinatario (4x4) y hoja GARANTÍA (carta), armadas igual que las de WordPress."""
import io
import re as _re
from datetime import datetime as _dt

import requests
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

LOGO_URL = "https://importacionesarturia.com/wp-content/uploads/2016/01/Logo-importaciones-arturia.png"
_logo_cache = {}


def _logo():
    """Logo de la página (se baja una vez). Si no se puede, la hoja sale con el nombre en texto."""
    if "img" not in _logo_cache:
        try:
            r = requests.get(LOGO_URL, timeout=20)
            r.raise_for_status()
            _logo_cache["img"] = ImageReader(io.BytesIO(r.content))
        except Exception:
            _logo_cache["img"] = None
    return _logo_cache["img"]


_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]


def _dinero(x) -> str:
    try:
        return "$" + format(int(round(float(str(x).replace(",", "") or 0))), ",")
    except ValueError:
        return "$0"


def _telefono(t) -> str:
    d = _re.sub(r"\D", "", str(t or ""))
    if len(d) == 10 and d.startswith("3"):
        return "+57" + d
    if len(d) == 12 and d.startswith("57"):
        return "+" + d
    return str(t or "").strip()


def _lineas_direccion(b: dict):
    return [x for x in (b.get("address_1"), b.get("address_2")) if x]


def pdf_etiqueta_envio(wc: dict, numero_pedido: str) -> bytes:
    """Etiqueta Remitente / Destinatario, 4x4 pulgadas, como la del icono de la impresora en WordPress.
    Destinatario = datos de ENVÍO; el correo es el de facturación. Si hay mucho texto, baja el tamaño de letra."""
    env, fact = wc.get("shipping") or {}, wc.get("billing") or {}
    nombre = f"{env.get('first_name', '')} {env.get('last_name', '')}".strip() or \
             f"{fact.get('first_name', '')} {fact.get('last_name', '')}".strip()
    tel = env.get("phone") or fact.get("phone")
    dest = [("t", "Destinatario:"), ("n", nombre)]
    dest += [("n", x) for x in _lineas_direccion(env)]
    dest += [("n", env.get("city") or ""), ("n", env.get("state") or "")]
    dest.append(("n", _telefono(tel)))
    dest.append(("b", _telefono(tel)))
    dest.append(("t", "Correo electrónico:"))
    dest.append(("b", fact.get("email") or env.get("email") or ""))
    rem = ["Remitente:", "Carlos Arango -", "3137026707", "Cra 52 # 14-30 Of 409", "Centro Empresarial",
           "Olaya Herrera", "Medellin", "Antioquia", "050023"]
    ancho, alto, m = 4 * inch, 4 * inch, 0.18 * inch
    for tam in (11, 10, 9, 8, 7, 6.5, 6):
        paso = tam * 1.22
        ancho_dest = ancho - 2 * m - 1.05 * inch
        total_dest = 0
        lineas = []
        for tipo, txt in dest:
            fuente = "Helvetica-Bold" if tipo in ("t", "b") else "Helvetica"
            partes = simpleSplit(str(txt), fuente, tam, ancho_dest) or [""]
            lineas += [(fuente, p) for p in partes]
            if tipo == "b":
                lineas.append(("Helvetica", ""))
        alto_rem = len(rem) * paso
        alto_dest = len(lineas) * paso
        if alto_rem + alto_dest + 2 * m <= alto:
            break
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(ancho, alto))
    y = alto - m - tam
    for i, t in enumerate(rem):
        c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", tam)
        c.drawString(m, y, t)
        y -= paso
    num = str(numero_pedido)
    c.setFont("Helvetica-Bold", tam)
    c.drawRightString(ancho - m, alto - m - tam, num)
    c.setFont("Helvetica", tam)
    c.drawRightString(ancho - m - c.stringWidth(num, "Helvetica-Bold", tam), alto - m - tam, "Pedido Nº: ")
    y -= paso * 0.4
    x = m + 1.05 * inch
    for fuente, t in lineas:
        c.setFont(fuente, tam)
        c.drawString(x, y, t)
        y -= paso
    c.showPage(); c.save()
    return buf.getvalue()


def pdf_garantia(wc: dict, numero_pedido: str) -> bytes:
    """Hoja 'GARANTÍA' (carta) igual a la de WordPress: datos de FACTURACIÓN, productos y totales."""
    fact = wc.get("billing") or {}
    W, H = letter
    k = 0.72  # el diseño original está medido en píxeles de 850 de ancho
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    top = lambda py: H - py * k
    logo = _logo()
    if logo is not None:
        iw, ih = logo.getSize()
        ancho_logo = 315 * k
        c.drawImage(logo, 80 * k, top(125), width=ancho_logo, height=ancho_logo * ih / iw, mask="auto")
    else:
        c.setFont("Helvetica-Bold", 20); c.drawString(80 * k, top(95), "ARTURIA IMPORTACIONES")
    c.setFont("Helvetica-Bold", 9); c.drawString(496 * k, top(54), "Importaciones Arturia")
    c.setFont("Helvetica", 9); c.drawString(496 * k, top(73), "Medellin, Antioquia")
    c.setFont("Helvetica-Bold", 17); c.drawString(80 * k, top(215), "GARANTÍA")
    c.setFont("Helvetica", 9)
    y = 252
    nombre = f"{fact.get('first_name', '')} {fact.get('last_name', '')}".strip()
    for t in (nombre, fact.get("company"), fact.get("address_1"), fact.get("address_2"), fact.get("city"),
              fact.get("state"), fact.get("email"), fact.get("phone")):
        if t:
            c.drawString(80 * k, top(y + 4), str(t)); y += 18.7
    try:
        f = _dt.fromisoformat((wc.get("fecha_completa") or wc.get("fecha") or "")[:19])
        fecha = f"{_MESES[f.month - 1]} {f.day}, {f.year}"
    except ValueError:
        fecha = wc.get("fecha") or ""
    y = 252
    for et, val in (("Número de pedido:", str(numero_pedido)), ("Fecha de pedido:", fecha)):
        c.drawString(497 * k, top(y + 4), et); c.drawString(634 * k, top(y + 4), val); y += 21
    c.drawString(497 * k, top(y + 4), "Método de pago:")
    for linea in simpleSplit(str(wc.get("payment_method_title") or ""), "Helvetica", 9, 100):
        c.drawString(634 * k, top(y + 4), linea); y += 18
    # tabla de productos
    c.setFillColorRGB(0, 0, 0); c.rect(80 * k, top(459), 691 * k, 30 * k, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1); c.setFont("Helvetica-Bold", 9)
    for x, t in ((84, "Producto"), (499, "Cantidad"), (637, "Precio")):
        c.drawString(x * k, top(449), t)
    c.setFillColorRGB(0, 0, 0)
    y = 459
    for it in wc.get("line_items") or []:
        c.setFont("Helvetica", 9.5)
        nombre_p = simpleSplit(str(it.get("name") or ""), "Helvetica", 9.5, 400 * k)
        yy = y + 22
        for ln in nombre_p:
            c.drawString(84 * k, top(yy), ln); yy += 15
        c.drawString(499 * k, top(y + 22), str(it.get("quantity") or ""))
        c.drawString(637 * k, top(y + 22), _dinero(it.get("total")))
        if it.get("sku"):
            c.setFont("Helvetica-Bold", 6.5); c.drawString(84 * k, top(yy + 6), "SKU:")
            c.setFont("Helvetica", 6.5); c.drawString(84 * k + 18, top(yy + 6), str(it["sku"]))
            yy += 14
        y = max(y + 56, yy + 6)
        c.setStrokeColorRGB(.8, .8, .8); c.line(80 * k, top(y), 771 * k, top(y))
        if y > 880:
            break
    filas = [("Subtotal", _dinero(sum(float(i.get("total") or 0) for i in wc.get("line_items") or [])), "")]
    for s in wc.get("shipping_lines") or []:
        filas.append(("Envío", _dinero(s.get("total")), f" vía {s.get('method_title')}" if s.get("method_title") else ""))
    for fl in wc.get("fee_lines") or []:
        filas.append((fl.get("name") or "Cargo", _dinero(fl.get("total")), ""))
    try:
        if float(wc.get("discount_total") or 0) > 0:
            filas.append(("Descuento", "-" + _dinero(wc.get("discount_total")), ""))
    except ValueError:
        pass
    for et, val, extra in filas:
        c.setFont("Helvetica-Bold", 9)
        lin_et = simpleSplit(et, "Helvetica-Bold", 9, 130 * k)
        for i, ln in enumerate(lin_et):
            c.drawString(499 * k, top(y + 20 + 15 * i), ln)
        c.setFont("Helvetica", 9); c.drawString(637 * k, top(y + 20), val)
        n = len(lin_et)
        if extra:
            c.setFont("Helvetica", 7)
            libre = 771 * k - (637 * k + c.stringWidth(val, "Helvetica", 9)) - 3
            l1, l2 = "", ""
            for pal in extra.split():
                if not l2 and c.stringWidth((l1 + " " + pal).strip(), "Helvetica", 7) + 3 <= libre:
                    l1 = (l1 + " " + pal).strip()
                else:
                    l2 = (l2 + " " + pal).strip()
            c.drawString(637 * k + c.stringWidth(val, "Helvetica", 9) + 3, top(y + 20), l1)
            if l2:
                c.drawString(637 * k, top(y + 32), l2); n = max(n, 2)
        y += 12 + 16 * n + 8
        c.setStrokeColorRGB(.8, .8, .8); c.line(494 * k, top(y), 771 * k, top(y))
    c.setStrokeColorRGB(0, 0, 0); c.setLineWidth(1.6); c.line(494 * k, top(y), 771 * k, top(y))
    c.setFont("Helvetica-Bold", 9); c.drawString(499 * k, top(y + 18), "Total")
    c.drawString(637 * k, top(y + 18), _dinero(wc.get("total")))
    c.line(494 * k, top(y + 28), 771 * k, top(y + 28))
    c.setStrokeColorRGB(.9, .9, .9); c.setLineWidth(0.6); c.line(80 * k, top(974), 771 * k, top(974))
    c.setFillColorRGB(0, 0, 0); c.setFont("Helvetica", 9)
    c.drawCentredString(W / 2, top(995), "www.importacionesarturia.com")
    c.showPage(); c.save()
    return buf.getvalue()
