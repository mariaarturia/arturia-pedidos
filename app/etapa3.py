"""Etapa 3: pedidos que una persona dejó en REVISA SANDRA (pago validado y guía creada en Effi).

Valida la guía contra WooCommerce, imprime etiqueta y pedido, y cierra: correo a despachos y etiqueta
PRODUCTOS DESPACHADOS. Si algo no coincide no envía nada y deja el hilo en INCONSISTENCIAS ENVIOS.

ETAPA3=shadow (por defecto): valida y registra lo que haría, sin imprimir ni escribir.
"""
import hashlib
import logging
import os
import re
import time
from datetime import datetime, timezone

from . import documentos, effi, impresion, reglas, woo, wpdocs
from .config import Config
from .etapa1 import _registrar, numero_de_pedido as _numero_etapa1
from .reglas import TZ, norm


_RE_PEDIDO_N = re.compile(r"pedido\s*n\s*[.\u00ba\u00b0o]*\s*[:#]?\s*(\d{4,8})", re.I)


def numero_de_pedido(asunto: str):
    """Número de pedido del asunto: "Nuevo pedido #N", "Número de pedido: N" o "Pedido n.º N"."""
    n = _numero_etapa1(asunto)
    if n:
        return n
    m = _RE_PEDIDO_N.search(asunto or "")
    return m.group(1) if m else None

log = logging.getLogger("etapa3")
_hechos = {}    # hilo -> versión ya evaluada
_espera = {"hasta": 0.0, "transitorio": False}   # si la página de la tienda va lenta: se espera y se reintenta (el orden de Effi no se rompe)
_intentos_red = {}   # hilo -> intentos por lentitud de la página
MAX_INTENTOS_RED = 4
ESPERA_RED = 60     # segundos entre reintentos


def _es_transitorio(e) -> bool:
    """Fallo de red/lentitud de la página (no es un problema del pedido): se puede reintentar sin riesgo."""
    t = repr(e)
    if re.search(r"\b50[234]\b", t):  # código HTTP como palabra suelta (un número de pedido como 224504 NO cuenta)
        return True
    return any(x in t for x in ("Timeout", "timed out", "ConnectionError", "ConnectionPool", "Max retries", "Just a moment"))

_errores = {}
_cache_guias = {"t": 0, "datos": []}
_despacho = {"hecho": False, "sticker": False}  # se activa cuando un pedido terminó (imprimió y cerró) para hacer una pausa antes del siguiente


def _tokens(nombre):
    return {t for t in norm(nombre).split() if len(t) > 2}


def _nombre_compatible(pedido: set, guia: set) -> bool:
    """El nombre del pedido cabe en el de la guía, o el de la guía (mínimo 2 palabras) cabe en el del pedido
    (p. ej. pedido «María Dahiana Restrepo» y guía «Dahiana Restrepo»). Dirección y ciudad se siguen exigiendo iguales."""
    if not pedido or not guia:
        return False
    return pedido <= guia or (len(guia) >= 2 and guia <= pedido)


def _telefonos(texto) -> set:
    """Cada número de teléfono por separado (la guía puede traer varios separados por | o coma), últimos 10 dígitos."""
    return {n[-10:] for n in re.findall(r"\d{7,}", re.sub(r"[ .\-()]", "", str(texto or "")))}


_RUIDO_CIUDAD = {"de", "del", "la", "el", "los", "las", "d", "c", "dc", "distrito", "capital", "colombia"}


def _ciudad(texto) -> set:
    """Palabras de la ciudad sin acentos ni ruido (de/del/la, D.C., distrito capital). Bogotá D.C. = Bogotá."""
    t = re.sub(r"[^a-z0-9 ]", " ", norm(texto))
    return {w for w in t.split() if w not in _RUIDO_CIUDAD}


def _misma_ciudad(a: set, b: set) -> bool:
    """Iguales, o todas las palabras de una están en la otra (Pasto = San Juan de Pasto; Bogotá = Usaquén Bogotá)."""
    return bool(a and b and (a <= b or b <= a))


_ABREV_DIR = {"cll": "calle", "cl": "calle", "cra": "carrera", "kr": "carrera", "cr": "carrera", "carr": "carrera",
              "av": "avenida", "avda": "avenida", "diag": "diagonal", "dg": "diagonal", "tv": "transversal",
              "trans": "transversal", "apto": "apartamento", "apt": "apartamento", "ap": "apartamento", "no": "", "nro": "", "num": ""}
_RUIDO_DIR = {"de", "del", "la", "el", "los", "las", "y", "en", "barrio", "int", "interior"}


def _dir_tokens(texto) -> list:
    t = re.sub(r"[^a-z0-9 ]", " ", norm(texto))
    out = []
    for w in t.split():
        w = _ABREV_DIR.get(w, w)
        if w and w not in _RUIDO_DIR:
            out.append(w)
    return out


def _misma_direccion(a, b) -> bool:
    """Todos los números de la dirección del pedido están en la de la guía y casi todas las palabras coinciden."""
    ta, tb = _dir_tokens(a), _dir_tokens(b)
    if not ta or not tb:
        return False
    sb = set(tb)
    nums_a = [w for w in ta if any(c.isdigit() for c in w)]
    if any(n not in sb for n in nums_a):
        return False
    return sum(1 for w in ta if w in sb) / len(ta) >= 0.6


def validar(wc, guia, numero) -> list:
    """Lista de problemas; vacía si todo coincide. La guía de Effi no trae correo ni número de pedido:
    se cruza por nombre, teléfono y ciudad contra WooCommerce."""
    problemas = []
    if not wc:
        return [f"el pedido {numero} no existe en WooCommerce"]
    if reglas.pedido_no_procesable(wc.get("status")):
        problemas.append(f"el pedido está {wc.get('status')} en WooCommerce")
    if not guia.get("numero_guia"):
        problemas.append("la guía de Effi no tiene número de guía")
    if not guia.get("transportadora"):
        problemas.append("la guía no indica la transportadora")
    envio, fact = wc.get("shipping") or {}, wc.get("billing") or {}
    nombres = [f"{x.get('first_name', '')} {x.get('last_name', '')}" for x in (envio, fact)]
    # Regla estricta: nombre, teléfono y ciudad deben coincidir tal cual; si no, el pedido NO se procesa.
    dest = _tokens(guia.get("destinatario"))
    if not dest or not any(_nombre_compatible(_tokens(n), dest) for n in nombres):
        problemas.append(f"el destinatario de la guía ({guia.get('destinatario')}) no coincide con el nombre del pedido")
    # El teléfono NO se compara (puede venir mal escrito); se valida nombre + dirección + ciudad.
    dir_pedido = " ".join(str(x.get(k) or "") for x in (envio,) for k in ("address_1", "address_2")).strip() or \
        " ".join(str(fact.get(k) or "") for k in ("address_1", "address_2")).strip()
    if not _misma_direccion(dir_pedido, guia.get("direccion")):
        problemas.append(f"la dirección de la guía ({guia.get('direccion')}) no coincide con la del pedido")
    ciudad_guia, ciudad_woo = _ciudad(guia.get("ciudad")), _ciudad(envio.get("city") or fact.get("city"))
    if not ciudad_guia:
        problemas.append("no se pudo comparar la ciudad (falta en la guía)")
    elif not ciudad_woo:
        # El cliente dejó vacío el campo ciudad (p. ej. recoge en oficina de la transportadora): se acepta solo
        # si la ciudad de la guía aparece escrita en la dirección del pedido.
        direccion = " ".join(str(x.get(k) or "") for x in (envio, fact) for k in ("address_1", "address_2"))
        if not ciudad_guia <= _ciudad(direccion):
            problemas.append("no se pudo comparar la ciudad (el pedido no la trae ni aparece en la dirección)")
    elif not _misma_ciudad(ciudad_guia, ciudad_woo):
        problemas.append(f"la ciudad de la guía ({guia.get('ciudad')}) no es igual a la del pedido")
    return problemas


def _num(x):
    try:
        return float(str(x).replace("$", "").replace(".", "").replace(",", ".")) if x not in (None, "") else None
    except ValueError:
        return None


def _cerca(valor, total, tol=0.02):
    v = _num(valor)
    return v is not None and total and abs(v - total) <= tol * total


def afinar(candidatas, wc):
    """Varias guías de la misma persona (p. ej. dos compras distintas el mismo día): se queda con la que
    corresponde a ESTE pedido. Primero por teléfono, luego se descartan las no vigentes o sin número y,
    por último, por valor declarado = total del pedido. Si aun así hay duda, devuelve varias (-> revisión humana)."""
    if len(candidatas) < 2 or not wc:
        return candidatas
    envio, fact = wc.get("shipping") or {}, wc.get("billing") or {}
    tels = {effi.solo_digitos(x) for x in (envio.get("phone"), fact.get("phone")) if x}
    if tels:
        con_tel = [g for g in candidatas if effi.solo_digitos(effi.resumen_guia(g).get("telefono")) in tels]
        candidatas = con_tel or candidatas
    if len(candidatas) > 1:
        buenas = [g for g in candidatas if effi.resumen_guia(g).get("numero_guia") and effi.resumen_guia(g).get("vigente") != "0"]
        candidatas = buenas or candidatas
    if len(candidatas) > 1:
        por_valor = [g for g in candidatas if _cerca(effi.resumen_guia(g).get("valor_declarado"), wc.get("total"))]
        if len(por_valor) == 1:
            candidatas = por_valor
    return candidatas


def _descargar_pdf(url) -> bytes:
    """Baja el PDF de la etiqueta que Effi YA generó (no genera nada nuevo en Effi)."""
    import requests
    if not url:
        raise ValueError("la guía de Effi no tiene PDF de etiqueta")
    r = requests.get(url, timeout=60)
    if r.status_code != 200 or r.content[:4] != b"%PDF":
        raise ValueError(f"el PDF de la etiqueta no se pudo bajar (status {r.status_code})")
    return r.content


def _guias():
    if time.time() - _cache_guias["t"] > 120:  # una sola consulta a Effi cada 2 minutos para todos los pedidos
        _cache_guias["datos"], _cache_guias["t"] = effi.guias_recientes(10), time.time()
    return _cache_guias["datos"]


TOLERANCIA_PAGO = 3500  # pesos: diferencias de hasta $3.500 entre pagos y pedido se aceptan
_cache_comprobantes = {}  # (mensaje, adjunto) -> lectura, para no leer dos veces el mismo comprobante
_hash_adjuntos = {}       # (mensaje, adjunto) -> huella de la imagen, para no contar dos veces la misma imagen repetida en el hilo


def comparar_pagos(suma, total, tol=TOLERANCIA_PAGO):
    """None si coincide (dentro de la tolerancia); texto del problema si no."""
    if suma is None or not suma:
        return "no se encontró ningún comprobante de pago legible en el hilo"
    dif = abs(float(suma) - float(total))
    if dif > tol:
        return f"los pagos suman {suma:,.0f} y el pedido es {total:,.0f} (diferencia {dif:,.0f}, más de {tol:,})"
    return None


def _es_factura_de_la_tienda(nombre) -> bool:
    return bool(re.match(r"\s*factura[-_ ]?\d+", nombre or "", re.I))


def validar_pagos(gmail, hilo, wc, reg):
    """Lista de problemas de pago. Transferencia/consignación: la suma de los comprobantes del hilo debe
    igualar el total del pedido (tolerancia $3.500). Tarjeta/Wompi/Addi: lo aprueba la pasarela, se anota."""
    medio = norm(f"{wc.get('payment_method') or ''} {wc.get('payment_method_title') or ''}")
    total = float(wc.get("total") or 0)
    reg["medio_pago"] = (wc.get("payment_method_title") or wc.get("payment_method") or "")[:40]
    if any(x in medio for x in ("wompi", "addi", "tarjeta", "card", "credito", "debito", "pse")) and "transfer" not in medio:
        reg["pago"] = "pasarela: no se compara contra comprobantes"
        return []
    vistos, suma, leidos, leidos_total = set(), 0.0, 0, 0
    imagenes_vistas, nombres_vistos = set(), set()
    for m in hilo["mensajes"]:
        if m.get("bot"):  # solo se descartan los correos del propio bot; el comprobante suele venir en el primer correo
            continue
        for a in m["adjuntos"]:
            if _es_factura_de_la_tienda(a.get("nombre")):  # "factura-223930.pdf" es la factura del pedido, no un pago
                continue
            if len(_cache_comprobantes) > 400:
                _cache_comprobantes.clear()
                _hash_adjuntos.clear()
            if leidos_total >= 8:
                break
            clave = (a["mensaje"], a.get("attachment_id") or a["nombre"])
            if clave not in _cache_comprobantes:
                try:
                    from . import lectura
                    datos = gmail.bajar_adjunto(a)
                    _hash_adjuntos[clave] = hashlib.sha256(datos).hexdigest()
                    _cache_comprobantes[clave] = lectura.leer_comprobante(datos, a["mime"])
                except Exception as e:
                    _cache_comprobantes[clave] = {"legible": False, "error": repr(e)[:80]}
            huella = _hash_adjuntos.get(clave)
            if huella and huella in imagenes_vistas:
                # la MISMA imagen (idéntica byte a byte) repetida en otro correo del hilo (respuestas, reenvíos): es un solo pago
                reg["repetidos"] = reg.get("repetidos", 0) + 1
                continue
            if huella:
                imagenes_vistas.add(huella)
            leidos_total += 1
            c = _cache_comprobantes[clave]
            if c.get("legible") and c.get("valor"):
                # mismo archivo (mismo nombre) con el mismo valor, fecha y medio: es el mismo comprobante, aunque la imagen venga re-codificada
                firma = (norm(a.get("nombre") or ""), c.get("valor"), c.get("fecha"), c.get("medio"))
                if firma in nombres_vistos:
                    reg["repetidos"] = reg.get("repetidos", 0) + 1
                    continue
                nombres_vistos.add(firma)
            reg.setdefault("lecturas", []).append({k: (c.get(k) if k != "error" else str(c.get(k))[:80])
                                                    for k in ("legible", "valor", "medio", "fecha", "error") if k in c})
            if not c.get("legible") or not c.get("valor"):
                continue
            ref = c.get("referencia") or f"{c.get('valor')}-{c.get('fecha')}-{c.get('origen')}"
            if ref in vistos:
                continue
            vistos.add(ref)
            suma += float(c["valor"])
            leidos += 1
    reg["pago"] = f"{leidos} comprobante(s), suma {suma:,.0f} vs pedido {total:,.0f}"
    if not leidos:  # sin soporte de pago (garantía, cambio o pago sin comprobante): no se cierra, solo se saca la guía
        reg["sin_soporte"] = True
        return []
    p = comparar_pagos(suma, total)
    return [p] if p else []


def evaluar(gmail, hilo, thread_id):
    primero = hilo["mensajes"][0]
    numero = numero_de_pedido(primero["asunto"])
    wc = woo.obtener_pedido(numero)
    reg = {"etapa": 3, "hilo": thread_id, "pedido": numero, "modo": Config.ETAPA3}
    if not Config.EFFI_KEY:
        reg.update(accion="sin_configurar", razon="falta EFFI_KEY en Render")
        _registrar(reg)
        return None
    nombre = ""
    if wc:
        e = wc.get("shipping") or {}
        nombre = f"{e.get('first_name', '')} {e.get('last_name', '')}".strip()
    if wc and wc.get("guia_wp"):
        gw = effi.solo_digitos(wc["guia_wp"])
        candidatas = [g for g in _guias() if effi.solo_digitos(effi.resumen_guia(g).get("numero_guia")) == gw]
        reg["union"] = "guia_en_wordpress"
    else:
        candidatas = effi.buscar_guia(_guias(), numero, nombre)
        if not candidatas and wc:
            f = wc.get("billing") or {}
            candidatas = effi.buscar_guia(_guias(), numero, f"{f.get('first_name', '')} {f.get('last_name', '')}".strip())
        candidatas = afinar(candidatas, wc)
        reg["union"] = "nombre_telefono_ciudad"
    if len(candidatas) != 1:
        reg.update(accion="inconsistencia", razon=f"se encontraron {len(candidatas)} guías en Effi para el pedido {numero}")
        return reg, None, wc, None
    guia = effi.resumen_guia(candidatas[0])
    problemas = validar(wc, guia, numero)
    try:
        problemas += validar_pagos(gmail, hilo, wc, reg)
    except Exception as e:
        problemas.append(f"no se pudo validar el pago: {repr(e)[:100]}")
    reg.update(guia=guia.get("numero_guia"), transportadora=guia.get("transportadora"), problemas=problemas,
               estado_guia=guia.get("estado"), vigente=guia.get("vigente"), contenido=guia.get("contenido"))
    if problemas:
        reg["accion"] = "inconsistencia"
    elif reg.get("sin_soporte"):
        reg["accion"] = "solo_guia"
    else:
        reg["accion"] = "cerrar"
    reg["razon"] = "; ".join(problemas) if problemas else ("todo coincide, pero sin soporte de pago: solo se saca la guía" if reg.get("sin_soporte") else "todo coincide")
    if not problemas and not guia.get("numero_guia"):
        reg["campos_effi"] = sorted({r for r, _ in effi._planos(candidatas[0])})[:60]  # para mapear los campos reales
    return reg, guia, wc, numero


def lista_productos(wc):
    """Texto 'cantidad x producto (SKU)' por cada línea del pedido, para sacar el inventario."""
    filas = []
    for it in (wc or {}).get("line_items") or []:
        sku = f" (SKU {it['sku']})" if it.get("sku") else ""
        filas.append(f"- {it.get('quantity', 1)} x {it.get('name', '')}{sku}")
    return "\n".join(filas) or "- (sin productos en el pedido)"


def _marcar_inconsistencia(gmail, thread_id):
    """Por ahora NO se mueve nada cuando algo no coincide: el hilo se queda en REVISA SANDRA y solo se registra en el log.
    Para volver a marcarlos con INCONSISTENCIAS ENVIOS: variable ETAPA3_MARCAR = si."""
    if os.environ.get("ETAPA3_MARCAR", "no").strip().lower() in ("si", "sí", "1", "true"):
        gmail.pasar_a(thread_id, "INCONSISTENCIAS ENVIOS", "REVISA SANDRA")


def _remitente_valido(de: str) -> bool:
    de = (de or "").lower()
    return de == Config.CORREO_PEDIDOS or de.endswith("@importacionesarturia.com")


def procesar(gmail, thread_id):
    hilo = gmail.hilo(thread_id)
    primero = hilo["mensajes"][0]
    # el hilo puede empezar con el aviso "Nuevo pedido" de la tienda o con un correo del equipo ("PAGO Número de pedido: N")
    if not _remitente_valido(primero["de"]) or not numero_de_pedido(primero["asunto"]):
        return
    if any(m.get("bot") == "cierre" for m in hilo["mensajes"]):
        return
    # prueba controlada en vivo: si ETAPA3_SOLO trae números de pedido, en live solo se toca ese pedido
    solo = {x.strip() for x in os.environ.get("ETAPA3_SOLO", "").split(",") if x.strip()}
    if Config.ETAPA3 == "live" and solo and str(numero_de_pedido(primero["asunto"])) not in solo:
        return
    r = evaluar(gmail, hilo, thread_id)
    if not r:
        return
    reg, guia, wc, numero = r
    if Config.ETAPA3 != "live":
        if reg.get("accion") == "cerrar" and guia:  # ensayo: ¿se podrían armar los 3 documentos? (no imprime nada)
            try:
                _descargar_pdf(guia.get("url_sticker"))
                wpdocs.etiqueta_pdf(numero)
                wpdocs.garantia_pdf(numero)
                reg["documentos"] = "listos (no se imprimió: modo prueba)"
            except Exception as e:
                reg["documentos"] = f"error: {repr(e)[:120]}"
        _registrar(reg)
        return

    if reg["accion"] == "inconsistencia":
        _marcar_inconsistencia(gmail, thread_id)
        _registrar(reg)
        return

    if reg["accion"] == "solo_guia":
        # Sin comprobante de pago (garantía, cambio...): solo se imprime la guía de Effi para no perder la secuencia.
        # No se manda correo ni se mueve el hilo: queda en REVISA SANDRA para que lo cierren a mano.
        if "imprimir" in Config.ETAPA3_PASOS and Config.PRINTNODE_KEY and Config.PRINTER_ETIQUETA:
            titulo = f"Guia {numero}"
            if (impresion.ya_impreso(Config.PRINTER_ETIQUETA, titulo)
                    or impresion.ya_impreso(Config.PRINTER_ETIQUETA, f"Guia {guia.get('numero_guia')}")):
                reg["impreso"] = "la guía ya estaba impresa"
                _despacho["sticker"] = True
            else:
                try:
                    sticker = _descargar_pdf(guia.get("url_sticker"))
                except Exception as e:
                    reg.update(accion="inconsistencia", razon=f"no se pudo bajar la guía: {repr(e)[:150]}")
                    _marcar_inconsistencia(gmail, thread_id)
                    _registrar(reg)
                    return
                impresion.imprimir(sticker, Config.PRINTER_ETIQUETA, titulo, cuadro=True)
                reg["impreso"] = "solo la guía"
                _despacho["hecho"] = True
                _despacho["sticker"] = True
        _registrar(reg)
        return

    # --- todo coincide: imprimir, cerrar
    if "imprimir" in Config.ETAPA3_PASOS:
        if not (Config.PRINTNODE_KEY and Config.PRINTER_ETIQUETA and Config.PRINTER_PEDIDO):
            reg.update(accion="sin_configurar", razon="falta PRINTNODE_KEY o las impresoras")
            _registrar(reg)
            return
        try:  # primero se arman las tres piezas; si alguna falla, no se imprime NINGUNA
            sticker = _descargar_pdf(guia.get("url_sticker"))
            pdf_envio = wpdocs.etiqueta_pdf(numero)
            pdf_gar = wpdocs.garantia_pdf(numero, crear=True)
        except Exception as e:
            reg.update(accion="inconsistencia", razon=f"no se pudieron preparar los documentos: {repr(e)[:150]}")
            _espera["transitorio"] = _es_transitorio(e)
            _registrar(reg)
            if Config.ETAPA3 == "live":
                _marcar_inconsistencia(gmail, thread_id)
            return
        # orden: 1) etiqueta de la transportadora, 2) etiqueta remitente/destinatario (TSC), 3) hoja Garantía (impresora normal)
        if not (impresion.ya_impreso(Config.PRINTER_ETIQUETA, f"Guia {numero}")
                or impresion.ya_impreso(Config.PRINTER_ETIQUETA, f"Guia {guia.get('numero_guia')}")):  # si ya salió sola, no se repite
            impresion.imprimir(sticker, Config.PRINTER_ETIQUETA, f"Guia {numero}", cuadro=True)
        _despacho["sticker"] = True
        # cada hoja sale UNA sola vez por pedido: si ya hay un trabajo con ese título en la impresora, no se repite
        if not impresion.ya_impreso(Config.PRINTER_ETIQUETA, f"Etiqueta envio {numero}"):
            impresion.imprimir(pdf_envio, Config.PRINTER_ETIQUETA, f"Etiqueta envio {numero}", cuadro=True)
        if not impresion.ya_impreso(Config.PRINTER_PEDIDO, f"Garantia {numero}"):
            impresion.imprimir(pdf_gar, Config.PRINTER_PEDIDO, f"Garantia {numero}")
        reg["impreso"] = True
    if "cierre" in Config.ETAPA3_PASOS:
        asunto = f"Despacho pedido #{numero}"
        cuerpo = (f"Pedido: #{numero}\nTransportadora: {guia.get('transportadora') or ''}\n"
                  f"Cliente: {guia.get('destinatario') or ''}\nGuía: {guia.get('numero_guia')}\n\n"
                  f"PRODUCTOS PARA SACAR DE INVENTARIO:\n{lista_productos(wc)}\n\nImportaciones Arturia")
        gmail.enviar(Config.CORREO_DESPACHOS, asunto, cuerpo, thread_id=thread_id,
                     responde_a=hilo["mensajes"][-1], marca="cierre")
        # despacho listo: se agrega DESPACHADOS y se quitan SOLO las etiquetas exactas REVISA SANDRA y PAGO (nunca sus subcarpetas)
        gmail.cerrar_revision(thread_id, "PRODUCTOS DESPACHADOS",
                              quitar_pago=os.environ.get("ETAPA3_QUITAR_PAGO", "si").strip().lower() in ("si", "sí", "1", "true"))
        reg["cerrado"] = True
        _despacho["hecho"] = True
    _registrar(reg)


_ensayo = {"hecho": False}
RE_PEDIDO = re.compile(r"(?<!\d)(22\d{4})(?!\d)")


def ensayo():
    """Una sola vez al arrancar: lee las últimas guías de Effi y las cruza con WooCommerce SIN tocar nada
    (ni correos, ni etiquetas, ni impresoras). Sirve para comprobar la lectura con pedidos ya procesados."""
    guias = _guias()
    _registrar({"etapa": 3, "ensayo": "resumen", "guias_leidas": len(guias),
                "campos_effi": sorted({r for r, _ in effi._planos(guias[0])})[:80] if guias else []})
    for g in guias[:15]:
        res = effi.resumen_guia(g)
        nums = sorted({n for _, v in effi._planos(g) for n in RE_PEDIDO.findall(v)})
        reg = {"etapa": 3, "ensayo": "guia", "guia": res.get("numero_guia"), "destinatario": res.get("destinatario"),
               "transportadora": res.get("transportadora"), "pedidos_mencionados": nums}
        reg.update(ciudad=res.get("ciudad"), contenido=res.get("contenido"), estado_guia=res.get("estado"), vigente=res.get("vigente"))
        if len(nums) == 1:
            wc = woo.obtener_pedido(nums[0])
            reg["pedido"] = nums[0]
            reg["problemas"] = validar(wc, res, nums[0])
            reg["resultado"] = "coincide" if not reg["problemas"] else "no coincide"
        else:
            # sin número de pedido en la guía: se busca en WooCommerce el pedido de ese nombre y teléfono
            toks = _tokens(res.get("destinatario"))
            tel = effi.solo_digitos(res.get("telefono"))
            posibles = []
            for o in woo.pedidos_recientes(10):
                for x in (o.get("shipping") or {}, o.get("billing") or {}):
                    n = _tokens(f"{x.get('first_name', '')} {x.get('last_name', '')}")
                    if n and len(toks & n) >= min(2, len(n)):
                        posibles.append(o)
                        break
            posibles = [o for o in posibles if not tel or effi.solo_digitos((o.get("billing") or {}).get("phone")) == tel] or posibles
            if len(posibles) > 1:
                ciu = _tokens(res.get("ciudad"))
                por_ciudad = [o for o in posibles if ciu and ciu & _tokens((o.get("shipping") or {}).get("city"))]
                posibles = por_ciudad or posibles
            if len(posibles) > 1:
                por_valor = [o for o in posibles if _cerca(res.get("valor_declarado"), o.get("total"))]
                if len(por_valor) == 1:
                    posibles = por_valor
            reg["valor_guia"] = res.get("valor_declarado")
            reg["pedidos_posibles"] = [o["id"] for o in posibles][:5]
            reg["totales"] = [o.get("total") for o in posibles][:5]
            if len(posibles) == 1:
                reg["pedido"] = posibles[0]["id"]
                reg["problemas"] = validar(posibles[0], res, posibles[0]["id"])
                reg["resultado"] = "coincide" if not reg["problemas"] else "no coincide"
            else:
                reg["resultado"] = f"{len(posibles)} pedidos posibles en WooCommerce"
        _registrar(reg)


def diag_documentos():
    """Solo lectura: mira de dónde se bajarían los documentos reales (etiquetas de Effi y hoja del pedido de WooCommerce).
    No imprime ni envía nada; registra tipo, tamaño y páginas de cada documento."""
    import urllib.parse
    import requests
    guias = [g for g in _guias() if isinstance(g, dict) and g.get("guia")][:3]
    for g in guias:
        reg = {"etapa": 3, "ensayo": "documentos", "guia": g.get("guia"), "destinatario": g.get("nombre_destinatario")}
        for campo in ("url_guia_transportadora", "url_sticker_transportadora"):
            url = g.get(campo)
            if not url:
                reg[campo] = "vacío"
                continue
            u = urllib.parse.urlparse(str(url))
            info = {"host": u.netloc, "ruta": u.path[:80], "con_parametros": bool(u.query)}
            try:
                h = {"Authorization": f"Bearer {Config.EFFI_KEY}"} if u.netloc.endswith("effi.com.co") else {}
                r = requests.get(url, headers=h, timeout=30)
                info.update(status=r.status_code, tipo=r.headers.get("content-type"), bytes=len(r.content),
                            paginas=r.content.count(b"/Type /Page") - r.content.count(b"/Type /Pages"), pdf=r.content[:4] == b"%PDF")
            except Exception as e:
                info["error"] = repr(e)[:150]
            reg[campo] = info
        _registrar(reg)
    # campo "Guía" de Arturia Envíos: en pedidos ya despachados, ¿con qué nombre lo guarda WordPress?
    import re as _re
    for num in (223316, 223588, 223587, 223581):
        try:
            r = woo._get(f"orders/{num}")
            o = r.json() if r.status_code == 200 else {}
            metas = o.get("meta_data", []) or []
            claves = sorted({str(m.get("key")) for m in metas if not str(m.get("key")).startswith(("_cwcam_effi_audit", "_wc_order_attribution"))})
            valores = {str(m.get("key")): str(m.get("value"))[:40] for m in metas
                       if _re.search(r"gu[ií]a|guide|transport|envio|tracking|carrier", str(m.get("key")), _re.I)}
            _registrar({"etapa": 3, "ensayo": "woo_guia", "pedido": num, "status": r.status_code,
                        "meta_claves": claves[:60], "campos_guia": valores})
        except Exception as e:
            _registrar({"etapa": 3, "ensayo": "woo_guia_error", "pedido": num, "razon": repr(e)[:150]})


def prueba_impresion():
    """Imprime UNA vez una etiqueta y una hoja de pedido de PRUEBA (datos inventados) en las impresoras configuradas.
    Solo corre si en Render se pone PRUEBA_IMPRESION=si; sirve para probar PrintNode sin tocar pedidos reales."""
    if not (Config.PRINTNODE_KEY and (Config.PRINTER_ETIQUETA or Config.PRINTER_PEDIDO)):
        _registrar({"etapa": 3, "ensayo": "prueba_impresion", "razon": "falta PRINTNODE_KEY o el número de impresora"})
        return
    ped = os.environ.get("PRUEBA_PEDIDO", "").strip()
    if ped.isdigit():  # prueba con los documentos ORIGINALES de un pedido ya despachado (solo se imprimen, no se envía nada)
        hecho = []
        wc0 = woo.obtener_pedido(ped)
        cand = []
        if wc0 and wc0.get("guia_wp"):
            gw = effi.solo_digitos(wc0["guia_wp"])
            cand = [g for g in _guias() if effi.solo_digitos(effi.resumen_guia(g).get("numero_guia")) == gw]
        elif wc0:
            for sec in ("shipping", "billing"):
                d = wc0.get(sec) or {}
                nom = f"{d.get('first_name', '')} {d.get('last_name', '')}".strip()
                cand = afinar(effi.buscar_guia(_guias(), ped, nom), wc0)
                if cand:
                    break
        if len(cand) == 1 and Config.PRINTER_ETIQUETA:  # 1) etiqueta de la transportadora (original de Effi)
            impresion.imprimir(_descargar_pdf(effi.resumen_guia(cand[0]).get("url_sticker")), Config.PRINTER_ETIQUETA,
                               f"PRUEBA original guia {ped}", cuadro=True)
            hecho.append("guia transportadora original")
        else:
            hecho.append(f"guia transportadora NO impresa: {len(cand)} guias encontradas")
        if Config.PRINTER_ETIQUETA:
            impresion.imprimir(wpdocs.etiqueta_pdf(ped), Config.PRINTER_ETIQUETA, f"PRUEBA original etiqueta {ped}", cuadro=True)
            hecho.append("etiqueta original")
        if Config.PRINTER_PEDIDO:
            impresion.imprimir(wpdocs.garantia_pdf(ped), Config.PRINTER_PEDIDO, f"PRUEBA original garantia {ped}")
            hecho.append("garantia original")
        _registrar({"etapa": 3, "ensayo": "prueba_impresion_original", "pedido": ped, "impreso": hecho})
        return
    wc = {"id": 999999, "total": 100000.0, "status": "processing", "payment_method_title": "PRUEBA",
          "shipping": {"first_name": "PRUEBA", "last_name": "NO ENVIAR", "address_1": "Calle 1 # 2 - 3",
                       "city": "Bogotá", "state": "Cundinamarca", "phone": "3000000000"},
          "billing": {"first_name": "PRUEBA", "last_name": "NO ENVIAR", "address_1": "Calle 1 # 2 - 3", "city": "Bogotá",
                      "state": "Cundinamarca", "email": "prueba@example.com", "phone": "3000000000"},
          "fecha_completa": "2026-12-17T10:00:00", "shipping_lines": [{"method_title": "PRUEBA", "total": "0"}],
          "line_items": [{"name": "Producto de prueba", "sku": "PRUEBA", "quantity": 1, "total": "100000"}]}
    g = {"numero_guia": "000000000000", "destinatario": "PRUEBA NO ENVIAR", "transportadora": "Interrapidísimo",
         "direccion": "Calle 1 # 2 - 3", "ciudad": "Bogotá", "telefono": "3000000000", "contenido": "PRUEBA"}
    hecho = []
    if Config.PRINTER_ETIQUETA:
        impresion.imprimir(documentos.pdf_etiqueta_envio(wc, "999999"), Config.PRINTER_ETIQUETA, "PRUEBA etiqueta")
        hecho.append("etiqueta")
    if Config.PRINTER_PEDIDO:
        impresion.imprimir(documentos.pdf_garantia(wc, "999999"), Config.PRINTER_PEDIDO, "PRUEBA garantia")
        hecho.append("pedido")
    _registrar({"etapa": 3, "ensayo": "prueba_impresion", "impreso": hecho})


def ensayo_flujo(gmail, pedido):
    """SIMULACIÓN de todo el flujo con un pedido real ya existente (por ejemplo, uno ya despachado): valida la guía,
    arma los 3 documentos y cuenta qué haría. NO imprime, NO envía, NO mueve ni etiqueta nada."""
    hilos = gmail.buscar_versiones(f'from:{Config.CORREO_PEDIDOS} "{pedido}" newer_than:90d')
    if not hilos:
        _registrar({"etapa": 3, "ensayo": "flujo", "pedido": pedido, "razon": "no encontré el correo del pedido"})
        return
    tid = next(iter(hilos))
    hilo = gmail.hilo(tid)
    r = evaluar(gmail, hilo, tid)
    if not r:
        return
    reg, guia, wc, numero = r
    reg.update(ensayo="flujo", modo="SIMULACION: no se imprimió, no se envió, no se movió nada")
    if reg.get("accion") == "cerrar" and guia:
        try:
            a = len(_descargar_pdf(guia.get("url_sticker")))
            b = len(wpdocs.etiqueta_pdf(numero))
            c = len(wpdocs.garantia_pdf(numero))
            reg["documentos"] = f"listos: etiqueta transportadora {a} B, etiqueta remitente {b} B, garantia {c} B"
        except Exception as e:
            reg["documentos"] = f"error: {repr(e)[:120]}"
        reg["haria"] = ["imprimir etiqueta transportadora (TSC)", "imprimir etiqueta remitente/destinatario (TSC)",
                        "imprimir garantia (impresora normal)",
                        f"correo a {Config.CORREO_DESPACHOS} con pedido {numero}, {guia.get('transportadora')}, "
                        f"{guia.get('destinatario')}, guia {guia.get('numero_guia')}",
                        "etiqueta PRODUCTOS DESPACHADOS"]
        if os.environ.get("PRUEBA_CORREO_DESPACHOS", "").strip().lower() in ("si", "sí", "1", "true"):
            # igual que el cierre real (respuesta dentro del hilo, a despachos, mismo asunto) pero con PRUEBA en el cuerpo
            cuerpo = (f"PRUEBA: este correo es de prueba, no es un despacho real.\n\nPedido: #{numero}\n"
                      f"Transportadora: {guia.get('transportadora') or ''}\n"
                      f"Cliente: {guia.get('destinatario') or ''}\nGuía: {guia.get('numero_guia')}\n\nImportaciones Arturia")
            gmail.enviar(Config.CORREO_DESPACHOS, f"Despacho pedido #{numero}", cuerpo, thread_id=tid,
                         responde_a=hilo["mensajes"][-1], marca="prueba")
            reg["correo_prueba"] = f"enviado a {Config.CORREO_DESPACHOS} dentro del hilo, con PRUEBA en el cuerpo; etiquetas sin tocar"
    else:
        reg["haria"] = ["no enviar nada", "etiqueta INCONSISTENCIAS ENVIOS"]
    _registrar(reg)


_prueba = {"hecha": False}


def _en_ventana(valor) -> bool:
    """Las pruebas con impresión/correo solo se disparan si la hora de PRUEBA_HORA (formato HH:MM, hora de Colombia)
    acaba de llegar (ventana de 10 minutos). Así un reinicio posterior de Render NUNCA repite una prueba."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (valor or "").strip())
    if not m:
        return False
    ahora = datetime.now(TZ)
    try:
        ini = ahora.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    except ValueError:
        return False
    return 0 <= (ahora - ini).total_seconds() < 600


_reimpresion = {"hecha": False}


def reimprimir_tsc():
    """Reimpresión puntual SOLO de las etiquetas de la TSC (guía de la transportadora + etiqueta remitente/destinatario)
    de los pedidos de REIMPRIMIR_TSC (números separados por coma). No manda correos, no toca etiquetas de Gmail
    ni imprime la Garantía. Se dispara una sola vez, dentro de los 10 minutos que empiezan en REIMPRIMIR_HORA."""
    pedidos = [x.strip() for x in os.environ.get("REIMPRIMIR_TSC", "").split(",") if x.strip().isdigit()]
    if not pedidos or not (Config.PRINTNODE_KEY and Config.PRINTER_ETIQUETA and Config.EFFI_KEY):
        _registrar({"etapa": 3, "reimpresion": "no_configurada", "pedidos": pedidos})
        return
    for numero in pedidos:
        reg = {"etapa": 3, "reimpresion": numero}
        try:
            wc = woo.obtener_pedido(numero)
            if wc and wc.get("guia_wp"):
                gw = effi.solo_digitos(wc["guia_wp"])
                cand = [g for g in _guias() if effi.solo_digitos(effi.resumen_guia(g).get("numero_guia")) == gw]
            else:
                e = (wc or {}).get("shipping") or {}
                nombre = f"{e.get('first_name', '')} {e.get('last_name', '')}".strip()
                cand = afinar(effi.buscar_guia(_guias(), numero, nombre), wc)
            if len(cand) != 1:
                reg["resultado"] = f"omitido: {len(cand)} guías encontradas en Effi"
                _registrar(reg)
                continue
            guia = effi.resumen_guia(cand[0])
            sticker = _descargar_pdf(guia.get("url_sticker"))
            pdf_envio = wpdocs.etiqueta_pdf(numero)  # si algo falla antes de imprimir, no sale NINGUNA de este pedido
            impresion.imprimir(sticker, Config.PRINTER_ETIQUETA, f"Reimpresion guia {numero}", cuadro=True)
            impresion.imprimir(pdf_envio, Config.PRINTER_ETIQUETA, f"Reimpresion etiqueta {numero}", cuadro=True)
            reg["resultado"] = "impresas las 2 etiquetas en la TSC"
        except Exception as e:
            reg["resultado"] = f"error: {repr(e)[:150]}"
        _registrar(reg)


_reimpresion_gar = {"hecha": False}


def reimprimir_garantia():
    """Reimpresión puntual SOLO de la Garantía (EPSON) de los pedidos de REIMPRIMIR_GARANTIA (números separados por coma,
    se imprimen en ese orden). Usa la hoja que ya existe (nunca crea una nueva). No manda correos ni toca Gmail ni la TSC.
    Se dispara una sola vez, dentro de los 10 minutos que empiezan en REIMPRIMIR_GARANTIA_HORA."""
    pedidos = [x.strip() for x in os.environ.get("REIMPRIMIR_GARANTIA", "").split(",") if x.strip().isdigit()]
    if not pedidos or not (Config.PRINTNODE_KEY and Config.PRINTER_PEDIDO):
        _registrar({"etapa": 3, "reimpresion_garantia": "no_configurada", "pedidos": pedidos})
        return
    for numero in pedidos:
        reg = {"etapa": 3, "reimpresion_garantia": numero}
        try:
            pdf = wpdocs.garantia_pdf(numero)  # crear=False: si no existe, falla y no imprime
            impresion.imprimir(pdf, Config.PRINTER_PEDIDO, f"Reimpresion garantia {numero}")
            reg["resultado"] = "garantia impresa en la EPSON"
        except Exception as e:
            reg["resultado"] = f"error: {repr(e)[:150]}"
        _registrar(reg)


# ---- horario de despacho: el bot solo saca pedidos dentro de este horario y con el PC de la bodega encendido.
# lunes a viernes de 9:20 a 17:00 (a esa hora ya no se crean guías; lo que quede espera en REVISA SANDRA al día siguiente),
# sábados desde las 9:30 hasta que no quede nada (sin hora de cierre), domingos nunca. Hora de Colombia.
HORARIO = {0: (9, 20), 1: (9, 20), 2: (9, 20), 3: (9, 20), 4: (9, 20), 5: (9, 30)}
CIERRE_SEMANA = (17, 0)


# Días festivos (el bot no saca nada). Se pueden agregar más sin tocar el programa con la variable
# ETAPA3_DIAS_CERRADOS en Render: fechas AAAA-MM-DD separadas por coma (ej. 2027-01-11,2027-03-22).
DIAS_CERRADOS = {"2026-12-25", "2027-01-01"}


def _hora_cierre():
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", os.environ.get("ETAPA3_CIERRE_SEMANA", "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else CIERRE_SEMANA


def _dias_cerrados() -> set:
    extra = {x.strip() for x in os.environ.get("ETAPA3_DIAS_CERRADOS", "").split(",") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", x.strip())}
    return DIAS_CERRADOS | extra


def horario_abierto(ahora=None) -> bool:
    """True si a esta hora (Colombia) se pueden sacar pedidos. ETAPA3_HORARIO=off apaga la regla;
    ETAPA3_CIERRE_SEMANA=HH:MM cambia la hora de cierre de lunes a viernes (por defecto 17:00).
    Festivos (no se saca nada): DIAS_CERRADOS + la variable ETAPA3_DIAS_CERRADOS."""
    if os.environ.get("ETAPA3_HORARIO", "").strip().lower() == "off":
        return True
    ahora = ahora or datetime.now(TZ)
    fecha = ahora.strftime("%Y-%m-%d")
    if fecha in _dias_cerrados():
        return False                                          # festivo: no se saca nada
    desde = HORARIO.get(ahora.weekday())  # 6 = domingo: no está en la tabla
    if not desde:
        return False
    hora = (ahora.hour, ahora.minute)
    if hora < desde:
        return False
    return ahora.weekday() == 5 or hora < _hora_cierre()    # el sábado no hay cierre


def pc_encendido() -> bool:
    """True si el PC de las impresoras está conectado a PrintNode. Si no se puede saber, se espera (no se saca nada)."""
    try:
        for impresora in {Config.PRINTER_ETIQUETA, Config.PRINTER_PEDIDO} - {""}:
            if not impresion.computador_conectado(impresora):
                return False
        return True
    except Exception as e:
        log.warning("no pude consultar PrintNode: %r", e)
        return False


_estado_puerta = {"motivo": None}


def puede_procesar(ahora=None) -> bool:
    """Puerta de la etapa 3 en vivo: dentro de horario y con el PC encendido. Lo que llegue antes queda esperando
    en REVISA SANDRA (no se evalúa ni se toca) y sale solo cuando se cumplan las dos condiciones."""
    if not horario_abierto(ahora):
        motivo = "fuera_de_horario"
    elif not pc_encendido():
        motivo = "pc_apagado"
    else:
        motivo = None
    if motivo != _estado_puerta["motivo"]:
        _estado_puerta["motivo"] = motivo
        _registrar({"etapa": 3, "horario": motivo or "abierto", "cuando": datetime.now(TZ).isoformat(timespec="seconds")})
    return motivo is None


_escaneo = {"t": 0.0}


def _pedidos_de_guia(res, pedidos) -> list:
    """Números de TODOS los pedidos de WooCommerce con el mismo nombre y la misma ciudad que esta guía de Effi."""
    dest, ciu = _tokens(res.get("destinatario")), _ciudad(res.get("ciudad"))
    if not dest:
        return []
    ids = []
    mia = effi.solo_digitos(res.get("numero_guia"), 20)
    for o in pedidos:
        gw = effi.solo_digitos(o.get("guia_wp"), 20) if o.get("guia_wp") else ""
        if gw and mia and gw != mia:
            continue  # ese pedido ya tiene OTRA guía: no es el de esta
        for x in (o.get("shipping") or {}, o.get("billing") or {}):
            n = _tokens(f"{x.get('first_name', '')} {x.get('last_name', '')}")
            if n and _nombre_compatible(n, dest) and (not ciu or not _ciudad(x.get("city")) or _misma_ciudad(ciu, _ciudad(x.get("city")))):
                if str(o.get("id") or "?") not in ids:
                    ids.append(str(o.get("id") or "?"))
                break
    return ids


def _guia_es_de_pedido(res, pedidos) -> bool:
    """¿Hay un pedido de WooCommerce con el mismo nombre y la misma ciudad que esta guía de Effi?"""
    return bool(_pedidos_de_guia(res, pedidos))


def escanear_effi(guias=None, pedidos=None) -> dict:
    """SOLO LECTURA (no imprime, no manda nada): mira SOLO las guías de Effi de HOY (por fecha), de la más antigua a la
    más nueva, y separa las que NO corresponden a ningún pedido de WooCommerce (garantías, cambios...). Se anota en el
    registro para revisarlo antes de activar la impresión de esas guías. Nunca mira guías de días anteriores."""
    guias = effi.guias_recientes(0) if guias is None else guias
    tienda_ok = True
    if pedidos is None:
        try:
            pedidos = woo.pedidos_recientes(7)
        except Exception as e:  # la tienda va lenta: el escaneo sigue, pero NO se imprime nada sin saber de qué pedido es cada guía
            log.warning("escaneo Effi sin pedidos de la tienda: %r", e)
            pedidos = []
            tienda_ok = False
    filas = []
    for g in guias:
        res = effi.resumen_guia(g)
        if not res.get("numero_guia") or str(res.get("vigente")) == "0":
            continue
        try:
            orden = int(res.get("guia_id") or 0)
        except ValueError:
            orden = 0
        res["fecha"] = effi._primero(g, "fecha", excluir=("venc", "entrega", "recog")) or ""
        filas.append((orden, res))
    de_pedido, sin_pedido = 0, []
    for orden, res in sorted(filas, key=lambda x: x[0]):  # id menor primero = la más antigua = de abajo hacia arriba en Effi
        if _guia_es_de_pedido(res, pedidos):
            de_pedido += 1
        else:
            sin_pedido.append({"guia_id": orden, "guia": res.get("numero_guia"), "destinatario": res.get("destinatario"),
                               "ciudad": res.get("ciudad"), "estado": res.get("estado"), "fecha": res.get("fecha"),
                               "url_sticker": res.get("url_sticker")})
    todas = [{"guia_id": o, "guia": r.get("numero_guia"), "destinatario": r.get("destinatario"), "ciudad": r.get("ciudad"),
              "estado": r.get("estado"), "fecha": r.get("fecha"), "url_sticker": r.get("url_sticker"),
              "pedidos": _pedidos_de_guia(r, pedidos), "tienda_ok": tienda_ok}
             for o, r in sorted(filas, key=lambda x: x[0])]
    return {"guias_hoy": len(filas), "de_pedido": de_pedido, "sin_pedido": sin_pedido, "todas": todas, "tienda_ok": tienda_ok}


SIN_PEDIDO_MODO = os.environ.get("ETAPA3_SIN_PEDIDO", "imprimir").strip().lower()  # "imprimir" = saca el sticker (por defecto); "log" = solo anota
_sinped_hechos = set()   # números de guía sin pedido ya atendidas (sticker impreso o ya existente)
_cache_hoy = {"t": 0.0, "r": None}


# Punto de partida: la guía de Jhon Florez (23-dic, 9:18 a. m.) ya salió; el sticker solo se saca de las guías POSTERIORES.
# Lo que se imprimió a mano no se puede ver en la impresora, por eso hay un punto de partida fijo.
SIN_PEDIDO_DESDE_GUIA = int(effi.solo_digitos(os.environ.get("ETAPA3_SIN_PEDIDO_DESDE", "240069273489"), 20) or 0)


def _despues_de_partida(guia) -> bool:
    try:
        return int(effi.solo_digitos(guia, 20)) > SIN_PEDIDO_DESDE_GUIA
    except ValueError:
        return False


def _guias_sin_pedido_hoy() -> list:
    """TODAS las guías vigentes de Effi de HOY, de la más antigua a la más nueva (luego se quitan las que son de un hilo
    de REVISA SANDRA: esas las gestiona el proceso normal; las demás solo sacan el sticker)."""
    if time.time() - _cache_hoy["t"] > 120 or _cache_hoy["r"] is None:
        _cache_hoy["r"], _cache_hoy["t"] = escanear_effi(), time.time()
    return [x for x in _cache_hoy["r"]["todas"] if x["guia"] not in _sinped_hechos and _despues_de_partida(x["guia"])]


def _piso_id():
    """id interno de la última guía de HOY que está en el punto de partida o antes (esas ya salieron: ni pedidos ni stickers).
    None si todavía no se pudo leer Effi (entonces no se toca nada); 0 si ninguna guía de hoy queda por debajo."""
    r = _cache_hoy["r"]
    if not r:
        return None
    ids = [int(x["guia_id"]) for x in r["todas"] if not _despues_de_partida(x["guia"])]
    return max(ids) if ids else 0


def _atender_guia_sin_pedido(x, gmail=None) -> bool:
    """Saca SOLO el sticker de la guía (la bodega mira si es garantía o cambio y gestiona el correo a mano).
    Una sola vez por guía: si ya hay un trabajo con ese título en la impresora, no se repite. Devuelve True si imprimió."""
    titulo = f"Guia {x['guia']}"
    reg = {"etapa": 3, "sin_pedido": x["guia"], "destinatario": x.get("destinatario"), "ciudad": x.get("ciudad"), "modo": SIN_PEDIDO_MODO}
    if SIN_PEDIDO_MODO != "imprimir":
        reg["accion"] = "solo_anotada (modo prueba, no se imprimió)"
        _registrar(reg)
        _sinped_hechos.add(x["guia"])
        return False
    if not (Config.PRINTNODE_KEY and Config.PRINTER_ETIQUETA):
        reg["accion"] = "sin_configurar"
        _registrar(reg)
        return False
    if not x.get("tienda_ok", True):
        # sin la lista de pedidos no se sabe si esta guía ya salió con el proceso normal (ahí el título lleva el nº de pedido)
        raise RuntimeError("la tienda no respondió: no se imprime sin saber si la guía ya salió")
    ya = impresion.ya_impreso(Config.PRINTER_ETIQUETA, titulo)
    if not ya and gmail is not None:
        # segundo seguro, independiente de la tienda: el correo de cierre "Despacho pedido #N" lleva el número de guía
        ya = bool(gmail.buscar(f'subject:"Despacho pedido" "{x["guia"]}" newer_than:3d', max_resultados=1))
    for ped in x.get("pedidos") or []:  # el proceso normal titula las hojas con el número de PEDIDO
        if ya:
            break
        ya = (impresion.ya_impreso(Config.PRINTER_ETIQUETA, f"Guia {ped}")
              or impresion.ya_impreso(Config.PRINTER_ETIQUETA, f"Etiqueta envio {ped}")
              or impresion.ya_impreso(Config.PRINTER_PEDIDO, f"Garantia {ped}"))
    if ya:
        reg["accion"] = "ya_impresa"
        _registrar(reg)
        _sinped_hechos.add(x["guia"])
        return False
    sticker = _descargar_pdf(x.get("url_sticker"))
    impresion.imprimir(sticker, Config.PRINTER_ETIQUETA, titulo, cuadro=True)
    reg["accion"] = "sticker_impreso"
    _registrar(reg)
    _sinped_hechos.add(x["guia"])
    return True


def _escaneo_effi_log():
    """Cada 10 minutos, como máximo, anota el resultado de escanear_effi (modo prueba: no imprime nada)."""
    if time.time() - _escaneo["t"] < 600:
        return
    _escaneo["t"] = time.time()
    try:
        r = escanear_effi()  # SOLO las guías de HOY (por fecha), nunca las de días atrás
        _registrar({"etapa": 3, "escaneo_effi": "solo_lectura", "guias_hoy": r["guias_hoy"], "de_pedido": r["de_pedido"],
                    "sin_pedido_total": len(r["sin_pedido"]), "sin_pedido": [{k: v for k, v in x.items() if k != "url_sticker"} for x in r["sin_pedido"][-40:]]})
    except Exception as e:
        _registrar({"etapa": 3, "escaneo_effi": "error", "razon": repr(e)[:150]})


_claves_effi = {}
_ultimo_orden = {"v": None}
_fallos_clave = {}   # hilo -> veces seguidas que no se pudo averiguar su guía por un error (tienda, Effi o Gmail lentos)
MAX_FALLOS_CLAVE = 3  # ~2 minutos (1 intento por minuto) de espera para no saltar guías; después ese hilo se deja al final y se sigue


def _clave_effi(gmail, tid) -> int:
    """id interno de la guía de Effi del hilo (menor = creada antes). Sin guía: un número enorme (va al final)."""
    if tid in _claves_effi:
        _c, _t = _claves_effi[tid]
        # una guía encontrada se guarda; "sin guía todavía" solo 90 s, para ver la guía apenas la creen
        if _c < 10 ** 12 or time.time() - _t < 90:
            return _c
    clave = 10 ** 12
    try:
        h = gmail.api.users().threads().get(userId="me", id=tid, format="metadata", metadataHeaders=["Subject"]).execute()
        asunto = ""
        for m in h.get("messages", []):
            for x in m.get("payload", {}).get("headers", []):
                if x["name"].lower() == "subject":
                    asunto = x["value"]
                    break
            if asunto:
                break
        numero = numero_de_pedido(asunto)
        wc = woo.obtener_pedido(numero) if numero else None
        if wc:
            if wc.get("guia_wp"):
                gw = effi.solo_digitos(wc["guia_wp"])
                c = [g for g in _guias() if effi.solo_digitos(effi.resumen_guia(g).get("numero_guia")) == gw]
            else:
                e = wc.get("shipping") or {}
                f = wc.get("billing") or {}
                c = effi.buscar_guia(_guias(), numero, f"{e.get('first_name', '')} {e.get('last_name', '')}".strip()) or \
                    effi.buscar_guia(_guias(), numero, f"{f.get('first_name', '')} {f.get('last_name', '')}".strip())
                c = afinar(c, wc)
            if len(c) == 1:
                gid = effi.resumen_guia(c[0]).get("guia_id")
                if gid and str(gid).isdigit():
                    clave = int(gid)
    except Exception:
        _fallos_clave[tid] = _fallos_clave.get(tid, 0) + 1
        return clave  # no se guarda: se reintenta en el próximo ciclo
    if clave >= 10 ** 12 and wc and wc.get("guia_wp"):
        # la guía está escrita en WordPress pero no se pudo ubicar en Effi: NO es "sin guía todavía", es que no se sabe aún.
        _fallos_clave[tid] = _fallos_clave.get(tid, 0) + 1
        return clave  # no se guarda
    _fallos_clave.pop(tid, None)
    _claves_effi[tid] = (clave, time.time())
    return clave


def ciclo3(gmail):
    if Config.ETAPA3 == "off":
        return
    if _en_ventana(os.environ.get("PRUEBA_HORA")) and not _prueba["hecha"]:
        _prueba["hecha"] = True
        try:
            prueba_impresion()
        except Exception as e:
            _registrar({"etapa": 3, "ensayo": "prueba_impresion_error", "razon": repr(e)})
    if _en_ventana(os.environ.get("PRUEBA_HORA")) and os.environ.get("PRUEBA_FLUJO", "").strip().isdigit() and not _prueba.get("flujo"):
        _prueba["flujo"] = True
        try:
            ensayo_flujo(gmail, os.environ["PRUEBA_FLUJO"].strip())
        except Exception as e:
            _registrar({"etapa": 3, "ensayo": "flujo_error", "razon": repr(e)[:200]})
    if _en_ventana(os.environ.get("REIMPRIMIR_GARANTIA_HORA")) and not _reimpresion_gar["hecha"]:
        _reimpresion_gar["hecha"] = True
        try:
            reimprimir_garantia()
        except Exception as e:
            _registrar({"etapa": 3, "reimpresion_garantia": "error", "detalle": repr(e)[:150]})
    if _en_ventana(os.environ.get("REIMPRIMIR_HORA")) and not _reimpresion["hecha"]:
        _reimpresion["hecha"] = True
        try:
            reimprimir_tsc()
        except Exception as e:
            _registrar({"etapa": 3, "reimpresion": "error", "razon": repr(e)[:200]})
    if not _ensayo["hecho"] and Config.EFFI_KEY and Config.ETAPA3 != "live":
        _ensayo["hecho"] = True
        if Config.PRINTNODE_KEY:
            try:
                _registrar({"etapa": 3, "ensayo": "printnode", "impresoras": impresion.impresoras()})
                if Config.PRINTER_ETIQUETA:
                    _registrar({"etapa": 3, "ensayo": "papel_tsc", "papeles": impresion.papeles(Config.PRINTER_ETIQUETA),
                                "elegido": impresion.papel_cuadrado(Config.PRINTER_ETIQUETA)})
            except Exception as e:
                _registrar({"etapa": 3, "ensayo": "printnode_error", "razon": repr(e)})
        try:
            ensayo()
        except Exception as e:
            _registrar({"etapa": 3, "ensayo": "error", "razon": repr(e)})
        try:
            diag_documentos()
        except Exception as e:
            _registrar({"etapa": 3, "ensayo": "documentos_error", "razon": repr(e)[:200]})
        if wpdocs.disponible():
            try:
                _registrar({"etapa": 3, "ensayo": "wp_docs", **wpdocs.diagnostico([223316, 223588, 223587])})
            except Exception as e:
                _registrar({"etapa": 3, "ensayo": "wp_docs_error", "razon": repr(e)[:200]})
    id_rs = gmail.etiquetas().get("REVISA SANDRA")
    if not id_rs:
        return
    # ojo: REVISA SANDRA tiene subcarpetas (PENDIENTES SANDRA...) que son otros trabajos: se exige la etiqueta exacta
    hilos = gmail.buscar_versiones(f'label:"revisa sandra" (from:{Config.CORREO_PEDIDOS} OR from:me) newer_than:{Config.DIAS_ATRAS + 5}d '
                                   "-label:productos-despachados -label:inconsistencias-envios")
    # Pedidos que quedaron en la carpeta PAGO (etiqueta exacta, sin sus subcarpetas) y YA tienen guía en Effi: se procesan igual
    # que los de REVISA SANDRA. Sin guía no se tocan.
    id_pago = gmail.etiquetas().get("PAGO")
    de_pago = set()
    if id_pago and os.environ.get("ETAPA3_PAGO", "si").strip().lower() not in ("no", "0", "off"):
        try:
            hp = gmail.buscar_versiones_exacta(id_pago, f'(from:{Config.CORREO_PEDIDOS} OR from:me) newer_than:{Config.DIAS_ATRAS + 5}d '
                                               "-label:productos-despachados -label:inconsistencias-envios")
            for t, v in hp.items():
                if t not in hilos and _clave_effi(gmail, t) < 10 ** 12:
                    hilos[t] = v
                    de_pago.add(t)
        except Exception as e:
            _registrar({"etapa": 3, "pago": "error", "razon": repr(e)[:150]})
    pendientes = [t for t, v in hilos.items() if _hechos.get(t) != v and _errores.get(t, 0) < 3]
    try:
        sinped = _guias_sin_pedido_hoy() if SIN_PEDIDO_MODO == "imprimir" or Config.ETAPA3 != "off" else []
    except Exception as e:
        sinped = []
        _registrar({"etapa": 3, "sin_pedido": "error", "razon": repr(e)[:150]})
    if Config.ETAPA3 == "live" and (pendientes or (sinped and SIN_PEDIDO_MODO == "imprimir")) and not puede_procesar():
        return
    if pendientes and time.time() < _espera["hasta"]:
        return  # la página iba lenta: se espera antes de reintentar (y no se saltan pedidos)
    _escaneo_effi_log()  # solo lectura: anota qué guías de Effi no son de ningún pedido (no imprime nada)
    # Orden de Effi, de abajo hacia arriba: primero la guía más antigua (id menor) que aún está pendiente.
    # Los hilos cuya guía no se encuentra van al final, y entre ellos se respeta el orden de la carpeta (abajo -> arriba).
    base = list(reversed(list(hilos.items())))
    base.sort(key=lambda kv: _clave_effi(gmail, kv[0]))
    dudosos = [t for t, _v in base if 0 < _fallos_clave.get(t, 0) < MAX_FALLOS_CLAVE]
    if dudosos:
        # no se pudo ubicar la guía de algún pedido (error pasajero): no se saca NADA hasta saberlo, para no saltar guías
        _registrar({"etapa": 3, "orden": "esperando_para_no_saltar_guias", "hilos": dudosos[:6],
                    "intento": max(_fallos_clave.get(t, 0) for t in dudosos)})
        return
    # una sola fila en el orden de Effi: pedidos (hilos) y guías sin pedido mezclados por el id de la guía
    items = [(_clave_effi(gmail, tid), 0, tid, version) for tid, version in base]
    reclamadas = {c for c, _t, _a, _b in items if c < 10 ** 12}   # guías que pertenecen a un hilo de REVISA SANDRA
    items += [(int(x["guia_id"]), 1, x, None) for x in sinped if int(x["guia_id"]) not in reclamadas]
    items.sort(key=lambda it: (it[0], it[1]))
    _orden = [(it[2]["guia"] if it[1] == 1 else it[2], it[0]) for it in items][:12]
    if _orden != _ultimo_orden["v"]:
        _ultimo_orden["v"] = _orden
        _registrar({"etapa": 3, "orden_del_ciclo": [{"hilo_o_guia": a, "clave": b} for a, b in _orden]})
    piso = _piso_id()
    if piso is None:
        return  # sin leer Effi no se sabe qué ya salió: no se imprime nada (se reintenta en el próximo ciclo)
    for _clave, tipo, tid, version in items:
        if tipo == 1:  # guía de Effi que no es de un pedido: solo el sticker
            try:
                if _atender_guia_sin_pedido(tid, gmail):
                    time.sleep(max(0, int(os.environ.get("ETAPA3_PAUSA", "75") or 75)))
            except Exception as e:
                _registrar({"etapa": 3, "sin_pedido": tid.get("guia"), "accion": "error", "razon": repr(e)[:150]})
                return  # no se sigue: se respeta el orden de Effi y se reintenta en el próximo ciclo
            continue
        if _hechos.get(tid) == version or _errores.get(tid, 0) >= 3:
            continue
        if 0 < _clave < 10 ** 12 and _clave <= piso:
            # su guía es del punto de partida o anterior: ya salió (a mano o antes). No se toca, queda como está.
            _hechos[tid] = version
            _registrar({"etapa": 3, "hilo": tid, "accion": "anterior_al_punto_de_partida", "guia_id": _clave})
            continue
        try:
            hilo_ids = gmail.api.users().threads().get(userId="me", id=tid, format="minimal").execute()
            if not any(id_rs in m.get("labelIds", []) or (tid in de_pago and id_pago in m.get("labelIds", []))
                       for m in hilo_ids.get("messages", [])):
                _hechos[tid] = version
                continue
            _despacho["hecho"] = False
            _despacho["sticker"] = False
            _espera["transitorio"] = False
            procesar(gmail, tid)
            if _espera["transitorio"]:  # no se imprimió nada: la página no respondió
                _intentos_red[tid] = _intentos_red.get(tid, 0) + 1
                # NUNCA se da por vencido ni se pasa al siguiente: el pedido se saca completo (3 hojas + cierre) o no se saca nada
                _espera["hasta"] = time.time() + ESPERA_RED
                _registrar({"etapa": 3, "hilo": tid, "accion": "reintento_programado", "intento": _intentos_red[tid],
                            "razon": "la página de la tienda no respondió; se reintenta en 1 minuto (nada impreso, no se sigue con otros pedidos)"})
                return  # no se sigue con otros pedidos: se respeta el orden de Effi
            if 0 < _clave < 10 ** 12 and not _despacho["sticker"]:
                # el pedido quedó retenido (algo no coincide, falló un documento...): igual sale el sticker de SU guía,
                # en su lugar de la fila, para que la secuencia de Effi no tenga huecos. Lo demás lo completa la bodega.
                try:
                    x = next((y for y in (_cache_hoy["r"] or {}).get("todas", []) if int(y["guia_id"]) == _clave), None)
                    if x is not None and _atender_guia_sin_pedido(x, gmail):
                        _registrar({"etapa": 3, "hilo": tid, "accion": "sticker_de_pedido_retenido", "guia": x.get("guia")})
                        time.sleep(max(0, int(os.environ.get("ETAPA3_PAUSA", "75") or 75)))
                except Exception as e:
                    _registrar({"etapa": 3, "hilo": tid, "accion": "sticker_de_pedido_retenido_error", "razon": repr(e)[:150]})
                    return  # se respeta el orden de Effi: se reintenta en el próximo ciclo
            _hechos[tid] = version
            if _despacho["hecho"]:  # pausa entre pedidos para no saturar la TSC ni la EPSON y que todo salga en orden
                try:
                    time.sleep(max(0, int(os.environ.get("ETAPA3_PAUSA", "75"))))
                except ValueError:
                    time.sleep(75)
        except Exception as e:
            if "rateLimitExceeded" in repr(e) or "HttpError 429" in repr(e):
                time.sleep(60)
                return
            _errores[tid] = _errores.get(tid, 0) + 1
            _registrar({"etapa": 3, "hilo": tid, "accion": "error", "razon": repr(e)})
        time.sleep(0.3)
