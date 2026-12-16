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
    CADA_SEGUNDOS = int(os.environ.get("CADA_SEGUNDOS", "300"))
    DIAS_ATRAS = int(os.environ.get("DIAS_ATRAS", "2"))

    MI_CORREO = os.environ.get("MI_CORREO", "cotizaciones@importacionesarturia.com").lower()
    CORREO_PEDIDOS = os.environ.get("CORREO_PEDIDOS", "gerencia@importacionesarturia.com").lower()
    DOMINIO_INTERNO = os.environ.get("DOMINIO_INTERNO", "importacionesarturia.com").lower()

    MODELO = os.environ.get("MODELO_CLAUDE", "claude-sonnet-5-5")

    @staticmethod
    def google():
        return (_req("GOOGLE_CLIENT_ID"), _req("GOOGLE_CLIENT_SECRET"), _req("GOOGLE_REFRESH_TOKEN"))

    @staticmethod
    def woo():
        return (_req("WOO_URL").rstrip("/"), _req("WOO_KEY"), _req("WOO_SECRET"))
