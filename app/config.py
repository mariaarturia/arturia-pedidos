import os


def _req(nombre: str) -> str:
    v = os.environ.get(nombre)
    if not v:
        raise RuntimeError(f"Falta la variable de entorno {nombre}")
    return v


class Config:
    # shadow = solo registra lo que haría. live = escribe a clientes y mueve etiquetas.
    MODO = os.environ.get("MODO", "shadow").lower()
    # En modo sombra, pone etiquetas "SOMBRA/..." para ver qué decidió. No toca ENVIOS ni PAGO.
    ETIQUETAS_SOMBRA = os.environ.get("ETIQUETAS_SOMBRA", "false").lower() == "true"
    CADA_SEGUNDOS = int(os.environ.get("CADA_SEGUNDOS", "60"))
    DIAS_ATRAS = int(os.environ.get("DIAS_ATRAS", "2"))

    MI_CORREO = os.environ.get("MI_CORREO", "cotizaciones@importacionesarturia.com").lower()
    CORREO_PEDIDOS = os.environ.get("CORREO_PEDIDOS", "gerencia@importacionesarturia.com").lower()
    DOMINIO_INTERNO = os.environ.get("DOMINIO_INTERNO", "importacionesarturia.com").lower()

    MODELO = os.environ.get("MODELO_CLAUDE", "claude-sonnet-5-5")

    # ---- etapa 3 (desde REVISA SANDRA hasta el despacho)
    # off = no corre | shadow = valida y registra, sin imprimir ni escribir | live = ejecuta
    ETAPA3 = os.environ.get("ETAPA3", "shadow").lower()
    # pasos que el sistema ejecuta en live: "imprimir" y "cierre". El inventario en Clearapp lo hacen
    # las personas hasta que se pruebe la salida automática (INVENTARIO=manual).
    ETAPA3_PASOS = {x.strip() for x in os.environ.get("ETAPA3_PASOS", "imprimir,cierre").split(",") if x.strip()}
    CORREO_DESPACHOS = os.environ.get("CORREO_DESPACHOS", "despachosarturia@gmail.com")
    REMITENTE = os.environ.get("REMITENTE", "Importaciones Arturia")
    EFFI_KEY = os.environ.get("EFFI_KEY", "")
    PRINTNODE_KEY = os.environ.get("PRINTNODE_KEY", "")
    PRINTER_ETIQUETA = os.environ.get("PRINTNODE_PRINTER_ETIQUETA", "")
    PRINTER_PEDIDO = os.environ.get("PRINTNODE_PRINTER_PEDIDO", "")

    @staticmethod
    def google():
        return (_req("GOOGLE_CLIENT_ID"), _req("GOOGLE_CLIENT_SECRET"), _req("GOOGLE_REFRESH_TOKEN"))

    @staticmethod
    def woo():
        return (_req("WOO_URL").rstrip("/"), _req("WOO_KEY"), _req("WOO_SECRET"))
