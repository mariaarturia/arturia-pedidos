"""Effi (API de solo lectura): guías de transporte. Base https://effi.com.co/api, Bearer, 120 peticiones/min."""
import re
import time
from datetime import date, timedelta

import requests

from .config import Config
from .reglas import norm

BASE = "https://effi.com.co/api"
RE_CORREO = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _get(ruta, **params):
    for _ in range(3):
        r = requests.get(f"{BASE}/{ruta}", params=params, timeout=30,
                         headers={"Authorization": f"Bearer {Config.EFFI_KEY}"})
        time.sleep(0.6)  # tope de 120 peticiones por minuto
        if r.status_code == 429:
            time.sleep(int(r.headers.get("Retry-After", "5")))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Effi limitó las peticiones")


def _lista(datos):
    """La respuesta trae la lista dentro de alguna clave; se busca sin suponer el nombre."""
    if isinstance(datos, list):
        return datos
    if isinstance(datos, dict):
        for v in datos.values():
            if isinstance(v, list) and (not v or isinstance(v[0], dict)):
                return v
        for v in datos.values():
            if isinstance(v, dict):
                r = _lista(v)
                if r:
                    return r
    return []


def guias_recientes(dias=10):
    desde = (date.today() - timedelta(days=dias)).isoformat()
    pagina, salida = 1, []
    while pagina <= 20:
        datos = _get("guia_transporte", desde=desde, pagina=pagina, por_pagina=100)
        salida += _lista(datos)
        total = ((datos or {}).get("paginacion") or {}).get("total_paginas") if isinstance(datos, dict) else None
        if not total or pagina >= int(total):
            break
        pagina += 1
    return salida


def _planos(obj, ruta=""):
    """Recorre un JSON anidado y devuelve (ruta_de_la_clave, valor_simple)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _planos(v, f"{ruta}.{k}".lower())
    elif isinstance(obj, list):
        for v in obj:
            yield from _planos(v, ruta)
    elif obj is not None:
        yield ruta, str(obj)


def _primero(guia, *pistas, excluir=()):
    for ruta, valor in _planos(guia):
        if all(p in ruta for p in pistas) and not any(x in ruta for x in excluir) and valor.strip():
            return valor.strip()
    return None


def transportadora_corta(txt):
    t = norm(txt)
    if "servientrega" in t:
        return "Servientrega"
    if "inter" in t and "rapid" in t:
        return "Interrapidísimo"
    return (txt or "").strip() or None


def solo_digitos(txt, ultimos=10):
    d = re.sub(r"\D", "", str(txt or ""))
    return d[-ultimos:] if len(d) >= ultimos else d


def resumen_guia(g) -> dict:
    """Datos de la guía. Effi la entrega plana (guia, nombre_destinatario, telefonos_destinatario...);
    si algún día cambia el formato, se busca por el nombre de la clave."""
    if isinstance(g, dict) and ("guia" in g or "nombre_destinatario" in g):
        def v(k):
            x = g.get(k)
            return str(x).strip() if x not in (None, "") else None
        return {
            "numero_guia": v("guia"),
            "destinatario": v("nombre_destinatario"),
            "correos": [],
            "transportadora": transportadora_corta(v("nombre_transportadora") or v("nombre_transportadora_efficommerce")),
            "direccion": v("direccion_destinatario"),
            "ciudad": v("nombre_ciudad_destinatario"),
            "telefono": v("telefonos_destinatario"),
            "contenido": v("contenido"),
            "dni": v("dni_destinatario"),
            "estado": v("estado"),
            "vigente": v("vigente"),
            "valor_declarado": v("valor_declarado"),
            "guia_id": v("id"),
            "url_sticker": v("url_sticker_transportadora"),
        }
    numero = (_primero(g, "guia", "num") or _primero(g, "num", "guia") or _primero(g, "guia", "nro")
              or _primero(g, "numero_guia"))
    return {
        "numero_guia": numero,
        "destinatario": _primero(g, "destinatario", "nombre") or _primero(g, "destinatario") or _primero(g, "cliente", "nombre"),
        "correos": [c.lower() for _, v in _planos(g) for c in RE_CORREO.findall(v)],
        "transportadora": transportadora_corta(_primero(g, "transportadora", "nombre") or _primero(g, "transportadora")),
        "direccion": _primero(g, "direccion"),
        "ciudad": _primero(g, "ciudad") or _primero(g, "municipio"),
        "telefono": _primero(g, "telefono") or _primero(g, "celular"),
    }


def buscar_guia(guias, numero_pedido, nombre_cliente):
    """Guías que mencionan el número de pedido; si no hay, las que traen el nombre del destinatario."""
    num = re.compile(rf"(?<!\d){re.escape(str(numero_pedido))}(?!\d)")
    por_numero = [g for g in guias if any(num.search(v) for _, v in _planos(g))]
    if por_numero:
        return por_numero
    toks = [t for t in norm(nombre_cliente).split() if len(t) > 2]
    if len(toks) < 2:
        return []
    # al menos 2 palabras del nombre del pedido (no solo las 2 primeras: la guía puede omitir un nombre, p. ej. «María»)
    resultado = []
    for g in guias:
        texto = norm(" ".join(v for _, v in _planos(g)))
        if sum(1 for t in toks if t in texto) >= 2:
            resultado.append(g)
    return resultado
