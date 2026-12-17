"""Reglas de negocio de la etapa 1. Sin llamadas externas: se prueban solas."""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Bogota")

# Medellín y su área metropolitana NO se procesan. Girardota y Barbosa sí (salen por envío).
ZONA_LOCAL = {"medellin", "envigado", "itagui", "sabaneta", "bello",
              "la estrella", "caldas", "copacabana"}
# Ojo: "Caldas" también es un departamento (Manizales). Por eso se compara la CIUDAD,
# y si se conoce el departamento, debe ser Antioquia.
DEPARTAMENTOS_ANTIOQUIA = {"antioquia", "ant", "co-ant"}

ESTADOS_NO_PROCESAR = {"cancelled", "refunded", "trash", "failed"}

# Datos que identifican a Arturia como destino del dinero (comparados sin espacios ni guiones).
DESTINO_ARTURIA = ("0092655898", "verartur", "55700010172", "arturia")

# Medios cuyo comprobante muestra el origen del dinero y por eso se exige verlo.
# Davivienda no lo muestra en su app, por eso no se exige.
REQUIERE_ORIGEN = {"bancolombia", "bbva", "nequi", "daviplata", "nu", "otro"}


def norm(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t.lower()).strip()


def compacto(texto) -> str:
    return re.sub(r"[^a-z0-9]", "", norm(texto))


def es_zona_local(ciudad, departamento="") -> bool:
    if norm(ciudad) not in ZONA_LOCAL:
        return False
    dep = norm(departamento)
    return dep == "" or dep in DEPARTAMENTOS_ANTIOQUIA


def pedido_no_procesable(estado_woo) -> bool:
    return norm(estado_woo) in ESTADOS_NO_PROCESAR


def saludo(ahora=None) -> str:
    h = (ahora or datetime.now(TZ)).astimezone(TZ).hour
    if h < 12:
        return "Buenos días"
    return "Buenas tardes" if h < 18 else "Buenas noches"


def primer_nombre(nombre_completo) -> str:
    partes = str(nombre_completo or "").split()
    return partes[0].capitalize() if partes else ""


@dataclass
class ResultadoComprobante:
    estado: str                      # completo | incompleto | no_coincide | dudoso
    faltantes: list = field(default_factory=list)
    motivos: list = field(default_factory=list)


def evaluar_comprobante(c, total, fecha_pedido: date) -> ResultadoComprobante:
    """c = datos leídos del comprobante (ver comprobante.py). Compara con el pedido."""
    if not c or not c.get("legible"):
        return ResultadoComprobante("dudoso", motivos=["no se pudo leer el comprobante"])

    faltantes, motivos = [], []
    medio = norm(c.get("medio")) or "otro"

    valor = c.get("valor")
    if valor is None:
        faltantes.append("valor")
    elif abs(float(valor) - float(total)) > 1:
        motivos.append(f"el valor del comprobante ({valor}) no coincide con el pedido ({total})")

    fecha = c.get("fecha")
    if not fecha:
        faltantes.append("fecha")
    else:
        try:
            f = date.fromisoformat(str(fecha)[:10])
            if abs((f - fecha_pedido).days) > 1:
                motivos.append(f"la fecha del comprobante ({f}) no es la del pedido ({fecha_pedido})")
        except ValueError:
            faltantes.append("fecha")

    destino = c.get("destino")
    if not destino:
        faltantes.append("destino")
    elif not any(tok in compacto(destino) for tok in DESTINO_ARTURIA):
        motivos.append("el destino del dinero no parece ser Arturia")

    if medio in REQUIERE_ORIGEN and not c.get("origen"):
        faltantes.append("origen")

    if motivos:
        return ResultadoComprobante("no_coincide", faltantes, motivos)
    if faltantes:
        return ResultadoComprobante("incompleto", faltantes)
    return ResultadoComprobante("completo")


TEXTO_FALTANTE = {
    "origen": "de qué cuenta o celular salió el dinero (por ejemplo, los últimos 4 dígitos de la cuenta con la que realizó el pago)",
    "destino": "a qué cuenta o llave llegó el dinero",
    "valor": "el valor pagado",
    "fecha": "la fecha del pago",
}


def texto_faltante(faltantes) -> str:
    items = [TEXTO_FALTANTE[f] for f in faltantes if f in TEXTO_FALTANTE]
    if not items:
        return "los datos completos del pago"
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " y " + items[-1]


@dataclass
class Decision:
    accion: str          # ignorar | confirmar | revision_humana | pedir_datos | pedir_comprobante | pedir_ciudad | pedir_legible | pedir_aclaracion
    razon: str
    faltantes: list = field(default_factory=list)


def decidir(pedido: dict, woo: dict | None, comprobante: dict | None,
            tiene_adjuntos: bool, fecha_pedido: date) -> Decision:
    """Decide qué hacer con un pedido nuevo. pedido = datos leídos del correo."""
    if woo and pedido_no_procesable(woo.get("status")):
        return Decision("ignorar", f"pedido {woo.get('status')} en WooCommerce")

    envio = (woo or {}).get("shipping") or {}
    ciudad = envio.get("city") or pedido.get("ciudad")
    depto = envio.get("state") or pedido.get("departamento") or ""
    if not ciudad:
        return Decision("pedir_ciudad", "no se pudo determinar la ciudad de envío")
    if es_zona_local(ciudad, depto):
        return Decision("ignorar", f"destino en zona local ({ciudad})")

    tipo = norm(pedido.get("tipo_pago"))
    # WooCommerce manda sobre lo que se interprete del correo: Addi se reconoce por estado o método de pago
    wc = woo or {}
    medio_woo = norm(f"{wc.get('payment_method') or ''} {wc.get('payment_method_title') or ''}")
    if "addi" in norm(wc.get("status")) or "addi" in medio_woo:
        tipo = "addi"
    if tipo in ("tarjeta", "addi"):
        return Decision("confirmar", f"pago con {tipo}")
    if tipo != "transferencia":
        return Decision("pedir_comprobante", f"medio de pago no reconocido ({tipo or 'sin dato'})")

    if not tiene_adjuntos:
        return Decision("pedir_comprobante", "transferencia sin comprobante adjunto en el correo")
    total = (woo or {}).get("total") or pedido.get("total")
    if total is None:
        return Decision("revision_humana", "no se pudo determinar el total del pedido")

    r = evaluar_comprobante(comprobante, total, fecha_pedido)
    if r.estado == "completo":
        return Decision("confirmar", "comprobante completo y coincide con el pedido")
    if r.estado == "incompleto":
        return Decision("pedir_datos", "comprobante incompleto", r.faltantes)
    if r.estado == "dudoso":
        return Decision("pedir_legible", "; ".join(r.motivos))
    return Decision("pedir_aclaracion", "; ".join(r.motivos))


# Acciones que escriben al cliente (el resto no le escribe)
ACCIONES_CLIENTE = {"confirmar", "pedir_datos", "pedir_comprobante", "pedir_ciudad", "pedir_legible", "pedir_aclaracion"}


def huella(wc: dict) -> tuple:
    """Lo que hace 'la misma compra': cliente, dirección de envío, productos y forma de pago."""
    e = wc.get("shipping") or {}
    f = wc.get("billing") or {}
    nombre = norm(f"{e.get('first_name', '')} {e.get('last_name', '')}") or norm(f"{f.get('first_name', '')} {f.get('last_name', '')}")
    direccion = norm(f"{e.get('address_1', '')} {e.get('address_2', '')} {e.get('city', '')}")
    productos = tuple(sorted((it.get("product_id"), it.get("variation_id"), it.get("quantity")) for it in wc.get("line_items") or []))
    return (nombre, direccion, productos, norm(wc.get("payment_method")), round(float(wc.get("total") or 0)))


def pedido_duplicado_de(wc: dict, otros: list):
    """Número del pedido más antiguo que es la misma compra (mismo cliente, dirección, productos y pago), o None."""
    if not wc or not huella(wc)[0] or not huella(wc)[1]:
        return None
    mia = huella(wc)
    for o in otros:
        if o["id"] < wc["id"] and norm(o.get("status")) not in ESTADOS_NO_PROCESAR and huella(o) == mia:
            return o["id"]
    return None
