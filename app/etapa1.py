"""Etapa 1: pedidos nuevos en ENVIOS -> confirmar / pedir datos / pedir comprobante / dejar para revisión humana.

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
_vistos = set()  # hilos ya evaluados en esta ejecución (solo para no repetir lecturas)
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
    ids_humanos = {e.get("PAGO"), e.get("REVISA SANDRA"), e.get("PRODUCTOS DESPACHADOS")}
    for m in hilo["mensajes"]:
        if "SENT" in m["etiquetas"] and Config.DOMINIO_INTERNO not in m["para"].lower():
            return True
        if ids_humanos & set(m["etiquetas"]):
            return True
    return False


def procesar_hilo(gmail, thread_id: str):
    if thread_id in _vistos:  # ya evaluado en esta ejecución: no se vuelve a leer ni a analizar con Claude
        return
    hilo = gmail.hilo(thread_id)
    primero = hilo["mensajes"][0]
    numero = numero_de_pedido(primero["asunto"])
    if primero["de"] != Config.CORREO_PEDIDOS or not numero or ya_procesado(gmail, hilo):
        _vistos.add(thread_id)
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
        _vistos.add(thread_id)
        return

    if d.accion == "ignorar" and reglas.norm((wc or {}).get("status")) == "cancelled":
        # pedido cancelado: pasa de ENVIOS a PEDIDOS PAGINA (etiquetas que ya existen)
        gmail.pasar_a(thread_id, "PEDIDOS PAGINA", "ENVIOS")
        _vistos.add(thread_id)
        _registrar(reg)
        return

    email = pedido.get("email_cliente")
    if d.accion == "pedir_comprobante":
        # antes de pedirlo, se revisa que el soporte no haya llegado en otro correo (para no duplicar)
        q = f'has:attachment newer_than:{Config.DIAS_ATRAS + 2}d ("{numero}"' + (f' OR "{email}")' if email else ")")
        if [t for t in gmail.buscar(q, 10) if t != thread_id]:
            reg["accion"], reg["razon"] = "revision_humana", "sin comprobante en este correo, pero hay otro correo con adjunto del pedido o cliente"
            d = reglas.Decision("revision_humana", reg["razon"])
    if d.accion in ("confirmar", "pedir_datos", "pedir_comprobante") and not email:
        reg["accion"], reg["razon"] = "revision_humana", "no se encontró el correo del cliente"
        d = reglas.Decision("revision_humana", reg["razon"])

    ultimo = hilo["mensajes"][-1]
    asunto_hilo = primero["asunto"] if primero["asunto"].lower().startswith("re:") else "Re: " + primero["asunto"]

    if d.accion in ("confirmar", "pedir_datos", "pedir_comprobante"):
        if d.accion == "confirmar":
            _, cuerpo = mensajes.confirmar_pedido(pedido.get("nombre_cliente"), numero)
        elif d.accion == "pedir_comprobante":
            _, cuerpo = mensajes.pedir_comprobante(pedido.get("nombre_cliente"), numero)
        else:
            _, cuerpo = mensajes.pedir_datos(pedido.get("nombre_cliente"), numero, d.faltantes)
        # Una vez enviado, la respuesta queda en el hilo (SENT a un correo externo) y ya_procesado()
        # lo salta en los ciclos siguientes: no se reenvía.
        gmail.enviar(email, asunto_hilo, cuerpo, thread_id=thread_id, responde_a=ultimo)
        gmail.poner_etiqueta(thread_id, "ENVIOS")
    elif d.accion == "revision_humana":
        # solo la etiqueta ENVIOS (ya existe): sin respuesta del sistema, una persona lo atiende
        gmail.poner_etiqueta(thread_id, "ENVIOS")
    _vistos.add(thread_id)
    _registrar(reg)


def ciclo(gmail):
    # Se excluyen de entrada los hilos que las personas ya movieron: menos lecturas a Gmail.
    q = (f"from:{Config.CORREO_PEDIDOS} newer_than:{Config.DIAS_ATRAS}d "
         "(subject:\"Número de pedido\" OR subject:\"Nuevo pedido\") "
         "-label:pago -label:revisa-sandra -label:productos-despachados")
    for tid in gmail.buscar(q, 100):
        if tid in _vistos:
            continue
        try:
            procesar_hilo(gmail, tid)
        except Exception as e:  # un pedido con error no debe frenar a los demás
            if "rateLimitExceeded" in repr(e) or "HttpError 429" in repr(e):
                log.warning("Gmail pidió bajar el ritmo: se espera 1 minuto y se reintenta en el próximo ciclo")
                time.sleep(60)
                return
            _registrar({"hilo": tid, "accion": "error", "razon": repr(e)})
        time.sleep(0.5)  # ritmo suave para no pasar el límite de consultas por minuto
