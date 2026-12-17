"""WooCommerce (API REST). Para esta etapa basta una llave de SOLO LECTURA."""
import time
from datetime import datetime, timedelta, timezone

import requests

from .config import Config

_cache = {"t": 0, "datos": []}


def _get(ruta: str, **kw):
    """GET a la tienda con reintentos: la web a veces tarda más de 30 s en responder."""
    url, key, secret = Config.woo()
    ultimo = None
    for intento in range(3):
        try:
            return requests.get(f"{url}/wp-json/wc/v3/{ruta}", auth=(key, secret), timeout=60, **kw)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            ultimo = e
            time.sleep(5 * (intento + 1))
    raise ultimo


def obtener_pedido(numero: str) -> dict | None:
    r = _get(f"orders/{numero}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return _resumen(r.json())


def _resumen(o: dict) -> dict:
    return {
        "id": o.get("id"),
        "status": o.get("status"),
        "total": float(o.get("total") or 0),
        "fecha": (o.get("date_created") or "")[:10],
        "shipping": o.get("shipping") or {},
        "billing": o.get("billing") or {},
        "payment_method": o.get("payment_method"),
        "payment_method_title": o.get("payment_method_title"),
        "line_items": o.get("line_items") or [],
        "shipping_lines": o.get("shipping_lines") or [],
        "fee_lines": o.get("fee_lines") or [],
        "discount_total": o.get("discount_total"),
        "fecha_completa": o.get("date_created") or "",
        # guía que el equipo escribe en WordPress (campo "Arturia Envíos")
        "guia_wp": next((str(m.get("value")).strip() for m in (o.get("meta_data") or []) if m.get("key") == "_ae_tracking_number"), ""),
        "transportadora_wp": next((str(m.get("value")).strip() for m in (o.get("meta_data") or []) if m.get("key") == "_ae_provider"), ""),
    }


def pedidos_recientes(dias: int = 7) -> list:
    """Pedidos de los últimos días (una consulta cada 2 minutos para todo el sistema)."""
    if time.time() - _cache["t"] < 120 and _cache["datos"]:
        return _cache["datos"]
    desde = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%S")
    salida, pagina = [], 1
    while pagina <= 10:
        r = _get("orders", params={"after": desde, "per_page": 100, "page": pagina, "orderby": "id", "order": "asc"})
        r.raise_for_status()
        lote = r.json()
        salida += [_resumen(o) for o in lote]
        if len(lote) < 100:
            break
        pagina += 1
    _cache["t"], _cache["datos"] = time.time(), salida
    return salida
