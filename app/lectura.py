"""Lectura con Claude: datos del pedido (correo) y datos del comprobante (imagen o PDF)."""
import base64
import json
import re

from .config import Config

PROMPT_PEDIDO = """Eres un asistente que lee correos de pedidos de una tienda colombiana.
Devuelve SOLO un JSON con estas claves (null si no aparece):
numero (string), nombre_cliente, email_cliente, telefono, ciudad, departamento, direccion,
total (número en pesos, sin puntos ni símbolo),
productos (lista de {"nombre","cantidad"}),
tipo_pago: "transferencia" | "tarjeta" | "addi" | "efectivo" | "otro",
medio_pago_texto (tal como aparece).
Reglas: tarjeta de crédito, débito o Wompi => "tarjeta". Pago a cuotas con Addi => "addi".
Transferencia bancaria, Bre-B, Nequi, DaviPlata, consignación => "transferencia".
No inventes datos. Si hay dirección de envío y de facturación, usa la de envío.
Si al final aparece una RESPUESTA DEL CLIENTE, sus datos nuevos (ciudad, departamento, dirección, medio de pago) tienen prioridad."""

PROMPT_COMPROBANTE = """Lees un comprobante de pago colombiano (captura de app bancaria, PDF o correo).
Devuelve SOLO un JSON con estas claves (null si no se ve):
legible (true/false: se puede leer el comprobante),
medio: "bancolombia" | "davivienda" | "bbva" | "nequi" | "daviplata" | "nu" | "addi" | "otro",
valor (número en pesos, sin puntos ni símbolo),
fecha (YYYY-MM-DD),
destino (texto tal como se ve: llave, cuenta o comercio que recibe el dinero),
origen (texto tal como se ve: cuenta, últimos 4 dígitos o celular de quien paga),
referencia (número de comprobante, operación o aprobación).
Solo marca como visible lo que realmente se lee; si un dato aparece enmascarado
(por ejemplo "Ver*****" o "Ban*****") NO lo cuentes como visible. No inventes nada."""


def _json(texto: str):
    m = re.search(r"\{.*\}", texto, re.S)
    if not m:
        raise ValueError("Claude no devolvió JSON")
    return json.loads(m.group(0))


def _texto(r) -> str:
    """Texto de la respuesta: toma los bloques de tipo texto (puede venir antes un bloque de razonamiento)."""
    return "".join(getattr(b, "text", "") or "" for b in r.content if getattr(b, "type", "") == "text")


def _cliente():
    import anthropic  # import perezoso: las pruebas no lo necesitan
    return anthropic.Anthropic()


def extraer_pedido(texto_correo: str) -> dict:
    r = _cliente().messages.create(
        model=Config.MODELO, max_tokens=4000,
        messages=[{"role": "user", "content": f"{PROMPT_PEDIDO}\n\nCORREO:\n{texto_correo[:12000]}"}])
    return _json(_texto(r))


def leer_comprobante(contenido: bytes, mime: str) -> dict:
    b64 = base64.standard_b64encode(contenido).decode()
    tipo = "document" if mime == "application/pdf" else "image"
    bloque = {"type": tipo, "source": {"type": "base64", "media_type": mime, "data": b64}}
    r = _cliente().messages.create(
        model=Config.MODELO, max_tokens=4000,
        messages=[{"role": "user", "content": [bloque, {"type": "text", "text": PROMPT_COMPROBANTE}]}])
    return _json(_texto(r))


def aporta_dato(respuesta_cliente: str, faltantes_texto: str) -> bool:
    """¿El cliente respondió con el dato que se le pidió?"""
    r = _cliente().messages.create(
        model=Config.MODELO, max_tokens=1000,
        messages=[{"role": "user", "content":
                   f"Se le pidió a un cliente: {faltantes_texto}.\nSu respuesta fue:\n{respuesta_cliente[:3000]}\n\n"
                   'Responde SOLO un JSON: {"aporta": true|false}. true únicamente si da ese dato concreto.'}])
    return bool(_json(_texto(r)).get("aporta"))
