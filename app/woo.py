"""WooCommerce (API REST). Para esta etapa basta una llave de SOLO LECTURA."""
import time
from datetime import datetime, timedelta, timezone

import requests

from .config import Config

_cache = {"t": 0, "datos": []}


def obtener_pedido(numero: str) -> dict | None:
    url, key, secret = Config.woo()
    r = requests.get(f"{url}/wp-json/wc/v3/orders/{numero}", auth=(key, secret), timeout=20)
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
    }


def pedidos_recientes(dias: int = 7) -> list:
    """Pedidos de los últimos días (una consulta cada 2 minutos para todo el sistema)."""
    if time.time() - _cache["t"] < 120 and _cache["datos"]:
        return _cache["datos"]
    url, key, secret = Config.woo()
    desde = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%S")
    salida, pagina = [], 1
    while pagina <= 10:
        r = requests.get(f"{url}/wp-json/wc/v3/orders", auth=(key, secret), timeout=30,
                         params={"after": desde, "per_page": 100, "page": pagina, "orderby": "id", "order": "asc"})
        r.raise_for_status()
        lote = r.json()
        salida += [_resumen(o) for o in lote]
        if len(lote) < 100:
            break
        pagina += 1
    _cache["t"], _cache["datos"] = time.time(), salida
    return salida
