"""WooCommerce (API REST). Para esta etapa basta una llave de SOLO LECTURA."""
import requests

from .config import Config


def obtener_pedido(numero: str) -> dict | None:
    url, key, secret = Config.woo()
    r = requests.get(f"{url}/wp-json/wc/v3/orders/{numero}", auth=(key, secret), timeout=20)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    o = r.json()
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
