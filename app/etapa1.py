"""Etapa 1: pedidos nuevos en ENVIOS -> confirmar / pedir datos / dejar para revisión humana.

Modo sombra (MODO=shadow): NO envía correos ni mueve etiquetas de flujo. Solo registra qué haría
en decisiones.jsonl y (opcional) marca el hilo con una etiqueta SOMBRA/... para que lo veas en Gmail.
"""
import json
import logging
import re
import time
from datetime import datetime, timezone

from . import lectura, mensajes, reglas, woo
from .config import Config
from .reglas import TZ

log = logging.getLogger("etapa1")
RUTA_LOG = "decisiones.jsonl"
MARCA = "BOT PROCESADO"
RE_NUMERO = re.compile(r"(?:n[uú]mero de pedido|nuevo pedido)\s*:?\s*#?\s*(\d{4,8})", re.I)


def numero_de_pedido(asunto: str):
    m = RE_NUMERO.search(asunto or "")
    return m.group(1) if m else None


def _registrar(reg: dict):
    reg["cuando"] = datetime.now(TZ).isoformat(timespec="seconds")
    with open(RUTA_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(reg, ensure_ascii=False, default=str) + "\n")
    log.info("%s", reg)


def ya_procesado(gmail, hilo) -> bool:
    """Un hilo ya tuvo respuesta nuestra al cliente, o ya fue movido por humanos."""
    e = gmail.etiquetas()
    if e.get(MARCA) and any(e[MARCA] in m["etiquetas"] for m in hilo["mensajes"]):
        return True  # ya lo atendió este programa (evita reenviar en cada ciclo)
    ids_humanos = {e.get("PAGO"), e.get("REVISA SANDRA"), e.get("PRODUCTOS DESPACHADOS")}
    for m in hilo["mensajes"]:
        if "SENT" in m["etiquetas"] and Config.DOMINIO_INTERNO not in m["para"].lower():
            return True
        if ids_humanos & set(m["etiquetas"]):
            return True
    return False


def procesar_hilo(gmail, thread_id: str):
    hilo = gmail.hilo(thread_id)
    primero = hilo["mensajes"][0]
    if primero["de"] != Config.CORREO_PEDIDOS:
        return
    numero = numero_de_pedido(primero["asunto"])
    if not numero:
        return
    if ya_procesado(gmail, hilo):
        return

    texto = primero["texto"]
    pedido = lectura.extraer_pedido(texto)
    pedido["numero"] = numero
    wc = woo.obtener_pedido(numero)
    fecha = datetime.fromtimestamp(primero["fecha_ms"] / 1000, tz=timezone.utc).astimezone(TZ).date()

    comprobante = None
    adj = primero["adjuntos"]
    if reglas.norm(pedido.get("tipo_pago")) == "transferencia" and adj:
        # el comprobante suele ser la imagen más grande; se prueban hasta 3
        for a in adj[:3]:
            comprobante = lectura.leer_comprobante(gmail.bajar_adjunto(a), a["mime"])
            if comprobante.get("legible") and comprobante.get("valor"):
                break

    d = reglas.decidir(pedido, wc, comprobante, bool(adj), fecha)
    reg = {"hilo": thread_id, "pedido": numero, "cliente": pedido.get("nombre_cliente"),
           "ciudad": pedido.get("ciudad"), "estado_woo": (wc or {}).get("status"),
           "accion": d.accion, "razon": d.razon, "faltantes": d.faltantes, "modo": Config.MODO}

    if Config.MODO != "live":
        _registrar(reg)
        if Config.ETIQUETAS_SOMBRA:
            gmail.poner_etiqueta(thread_id, f"SOMBRA/{d.accion}", crear=True)
        return

    email = pedido.get("email_cliente")
    if d.accion in ("confirmar", "pedir_datos") and not email:
        reg["accion"], reg["razon"] = "revision_humana", "no se encontró el correo del cliente"
        d = reglas.Decision("revision_humana", reg["razon"])

    ultimo = hilo["mensajes"][-1]
    asunto_hilo = primero["asunto"] if primero["asunto"].lower().startswith("re:") else "Re: " + primero["asunto"]

    if d.accion in ("confirmar", "pedir_datos"):
        # primero se marca el hilo: si algo falla después, NUNCA se reenvía en bucle
        gmail.poner_etiqueta(thread_id, MARCA, crear=True)
        if d.accion == "confirmar":
            _, cuerpo = mensajes.confirmar_pedido(pedido.get("nombre_cliente"), numero)
        else:
            _, cuerpo = mensajes.pedir_datos(pedido.get("nombre_cliente"), numero, d.faltantes)
        try:
            gmail.enviar(email, asunto_hilo, cuerpo, cc=Config.CORREO_PEDIDOS,
                         thread_id=thread_id, responde_a=ultimo)
            gmail.poner_etiqueta(thread_id, "ENVIOS")
        except Exception as ex:
            reg["accion"], reg["razon"] = "revision_humana", f"falló el envío: {ex!r}"
            gmail.poner_etiqueta(thread_id, "REVISION HUMANA PEDIDOS", crear=True)
    elif d.accion == "revision_humana":
        gmail.poner_etiqueta(thread_id, MARCA, crear=True)
        gmail.poner_etiqueta(thread_id, "ENVIOS")
        gmail.poner_etiqueta(thread_id, "REVISION HUMANA PEDIDOS", crear=True)
    else:  # ignorar: solo se marca para no volver a leerlo en cada ciclo
        gmail.poner_etiqueta(thread_id, MARCA, crear=True)
    _registrar(reg)


def ciclo(gmail):
    q = f"from:{Config.CORREO_PEDIDOS} newer_than:{Config.DIAS_ATRAS}d (subject:\"Número de pedido\" OR subject:\"Nuevo pedido\")"
    for tid in gmail.buscar(q, 100):
        try:
            procesar_hilo(gmail, tid)
        except Exception as e:  # un pedido con error no debe frenar a los demás
            _registrar({"hilo": tid, "accion": "error", "razon": repr(e)})
            time.sleep(1)
