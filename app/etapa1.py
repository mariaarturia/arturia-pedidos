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
_vistos = {}   # hilo -> versión (historyId) ya evaluada en esta ejecución: no se relee si no cambió
_errores = {}  # hilo -> intentos fallidos (a los 3 se deja de insistir)
MAX_PEDIDOS_AL_CLIENTE = 1  # el sistema le pide información al cliente UNA sola vez; después lo atiende una persona
_reintento = {}  # hilo -> cuándo volver a mirarlo (duplicados a la espera de que el original avance)
RE_NUMERO = re.compile(r"(?:n[uú]mero de pedido|nuevo pedido)\s*:?\s*#?\s*(\d{4,8})", re.I)


def numero_de_pedido(asunto: str):
    m = RE_NUMERO.search(asunto or "")
    return m.group(1) if m else None


def _registrar(reg: dict):
    reg["cuando"] = datetime.now(TZ).isoformat(timespec="seconds")
    with open(RUTA_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(reg, ensure_ascii=False, default=str) + "\n")
    log.info("%s", reg)


def clasificar(hilo):
    """Separa los mensajes del hilo: (enviados por el sistema, ¿hubo envío manual?, mensajes del cliente)."""
    interno = Config.DOMINIO_INTERNO
    bot, humano, cliente = [], False, []
    for m in hilo["mensajes"][1:]:
        enviado = "SENT" in m["etiquetas"]
        if enviado and interno not in m["para"].lower():
            if m.get("bot"):
                bot.append(m)
            else:
                humano = True
        elif not enviado and interno not in m["de"]:
            cliente.append(m)
    return bot, humano, cliente


def original_en_proceso(gmail, numero_original: str) -> bool:
    """True si el hilo del pedido original ya lleva el proceso (ENVIOS, PAGO, REVISA SANDRA o PRODUCTOS DESPACHADOS)."""
    e = gmail.etiquetas()
    ids = {e.get(n) for n in ("ENVIOS", "PAGO", "REVISA SANDRA", "PRODUCTOS DESPACHADOS")} - {None}
    otros = gmail.buscar(f'from:{Config.CORREO_PEDIDOS} newer_than:{Config.DIAS_ATRAS + 5}d "{numero_original}" '
                         '(subject:"Número de pedido" OR subject:"Nuevo pedido")', 10)
    for t in otros:
        h = gmail.hilo(t)
        if numero_de_pedido(h["mensajes"][0]["asunto"]) != str(numero_original):
            continue
        if any(ids & set(m["etiquetas"]) for m in h["mensajes"]):
            return True
    return False


def debe_evaluar(gmail, hilo) -> bool:
    """Primera vez, o el cliente acaba de responder. Si ya se confirmó, una persona intervino o se espera al cliente: no."""
    bot, humano, cliente = clasificar(hilo)
    if humano or any(m["bot"] == "confirmar" for m in bot):
        return False
    e = gmail.etiquetas()
    ids_humanos = {e.get("PAGO"), e.get("REVISA SANDRA"), e.get("PRODUCTOS DESPACHADOS")}
    if any(ids_humanos & set(m["etiquetas"]) for m in hilo["mensajes"]):
        return False
    if not bot and not cliente:
        return True                      # pedido nuevo
    return bool(cliente) and hilo["mensajes"][-1] is cliente[-1]   # el cliente respondió y falta atenderlo


def procesar_hilo(gmail, thread_id: str):
    hilo = gmail.hilo(thread_id)
    primero = hilo["mensajes"][0]
    numero = numero_de_pedido(primero["asunto"])
    if primero["de"] != Config.CORREO_PEDIDOS or not numero or not debe_evaluar(gmail, hilo):
        return
    bot, _, cliente = clasificar(hilo)

    if not bot and not cliente:
        # regla: nunca dos hilos del mismo pedido. Si ya existe uno más antiguo, este no se toca ni se le escribe al cliente.
        otros = gmail.buscar(f'from:{Config.CORREO_PEDIDOS} newer_than:{Config.DIAS_ATRAS + 5}d "{numero}" '
                             '(subject:"Número de pedido" OR subject:"Nuevo pedido")', 10)
        # solo cuenta si el otro hilo es exactamente el mismo pedido (mismo número en su asunto), no por ser el mismo cliente
        iguales = [x for x in otros if x < thread_id and numero_de_pedido(gmail.hilo(x)["mensajes"][0]["asunto"]) == numero]
        if iguales:
            en_proceso = any(any(set(gmail.etiquetas().get(n) for n in ("ENVIOS", "PAGO", "REVISA SANDRA", "PRODUCTOS DESPACHADOS"))
                                 & set(m["etiquetas"]) for m in gmail.hilo(x)["mensajes"]) for x in iguales)
            _registrar({"hilo": thread_id, "pedido": numero, "accion": "duplicado", "modo": Config.MODO,
                        "original_en_proceso": en_proceso,
                        "razon": "ya hay otro hilo más antiguo del mismo pedido" +
                                 ("; el original ya lleva el proceso: en modo live pasa a PEDIDOS PAGINA" if en_proceso
                                  else "; el original aún no lleva el proceso: se deja en la bandeja de entrada")})
            if Config.MODO == "live" and en_proceso:
                gmail.pasar_a(thread_id, "PEDIDOS PAGINA", "INBOX")  # sin escribirle al cliente
            return None if en_proceso else "reintentar"

    texto = primero["texto"]
    if cliente:
        texto += "\n\nRESPUESTA DEL CLIENTE:\n" + "\n\n".join(m["texto"][:3000] for m in cliente[-2:])
    pedido = lectura.extraer_pedido(texto)
    pedido["numero"] = numero
    wc = woo.obtener_pedido(numero)
    if not bot and not cliente and wc:
        # misma compra montada con otro número: mismo cliente, dirección, productos y pago
        original = reglas.pedido_duplicado_de(wc, woo.pedidos_recientes(Config.DIAS_ATRAS + 5))
        if original:
            en_proceso = original_en_proceso(gmail, original)
            _registrar({"hilo": thread_id, "pedido": numero, "accion": "duplicado", "modo": Config.MODO,
                        "original_en_proceso": en_proceso,
                        "razon": f"misma compra que el pedido {original} (mismo cliente, dirección, productos y pago)" +
                                 ("; el original ya lleva el proceso: en modo live pasa a PEDIDOS PAGINA" if en_proceso
                                  else "; el original aún no lleva el proceso: se deja en la bandeja de entrada")})
            if Config.MODO == "live" and en_proceso:
                gmail.pasar_a(thread_id, "PEDIDOS PAGINA", "INBOX")
            return None if en_proceso else "reintentar"
    fecha = datetime.fromtimestamp(primero["fecha_ms"] / 1000, tz=timezone.utc).astimezone(TZ).date()

    comprobante = None
    # comprobantes: primero los de las respuestas del cliente (los más recientes), luego los del pedido
    adj = [a for m in reversed(cliente) for a in m["adjuntos"]] + primero["adjuntos"]
    if reglas.norm(pedido.get("tipo_pago")) == "transferencia" and adj:
        for a in adj[:3]:  # el comprobante suele ser la imagen más grande; se prueban hasta 3
            comprobante = lectura.leer_comprobante(gmail.bajar_adjunto(a), a["mime"])
            if comprobante.get("legible") and comprobante.get("valor"):
                break

    d = reglas.decidir(pedido, wc, comprobante, bool(adj), fecha)
    reg = {"hilo": thread_id, "pedido": numero, "cliente": pedido.get("nombre_cliente"),
           "ciudad": pedido.get("ciudad"), "estado_woo": (wc or {}).get("status"),
           "accion": d.accion, "razon": d.razon, "faltantes": d.faltantes, "modo": Config.MODO,
           "respuestas_previas": len(bot)}

    if Config.MODO != "live":
        _registrar(reg)
        if Config.ETIQUETAS_SOMBRA:
            gmail.poner_etiqueta(thread_id, f"SOMBRA/{d.accion}", crear=True)
        return

    if d.accion == "ignorar" and reglas.norm((wc or {}).get("status")) == "cancelled":
        # pedido cancelado: pasa de ENVIOS a PEDIDOS PAGINA (etiquetas que ya existen)
        gmail.pasar_a(thread_id, "PEDIDOS PAGINA", "ENVIOS")
        _registrar(reg)
        return

    email = pedido.get("email_cliente")
    if d.accion == "pedir_comprobante" and not cliente:
        # antes de pedirlo, se revisa que el soporte no haya llegado en otro correo (para no duplicar)
        q = f'has:attachment newer_than:{Config.DIAS_ATRAS + 2}d ("{numero}"' + (f' OR "{email}")' if email else ")")
        if [t for t in gmail.buscar(q, 10) if t != thread_id]:
            d = reglas.Decision("revision_humana", "sin comprobante en este correo, pero hay otro correo con adjunto del pedido o cliente")
    if d.accion in reglas.ACCIONES_CLIENTE and not email:
        d = reglas.Decision("revision_humana", "no se encontró el correo del cliente")
    if d.accion in reglas.ACCIONES_CLIENTE and d.accion != "confirmar" and len(bot) >= MAX_PEDIDOS_AL_CLIENTE:
        d = reglas.Decision("revision_humana", f"ya se le pidió información {len(bot)} veces al cliente")
    reg["accion"], reg["razon"] = d.accion, d.razon

    if d.accion in reglas.ACCIONES_CLIENTE:
        nombre = pedido.get("nombre_cliente")
        if d.accion == "confirmar":
            _, cuerpo = mensajes.confirmar_pedido(nombre, numero)
        elif d.accion == "pedir_datos":
            _, cuerpo = mensajes.pedir_datos(nombre, numero, d.faltantes)
        else:
            _, cuerpo = getattr(mensajes, d.accion)(nombre, numero)
        ultimo = hilo["mensajes"][-1]
        asunto_hilo = primero["asunto"] if primero["asunto"].lower().startswith("re:") else "Re: " + primero["asunto"]
        # La respuesta queda en el mismo hilo, dirigida solo al cliente y marcada como del sistema.
        gmail.enviar(email, asunto_hilo, cuerpo, thread_id=thread_id, responde_a=ultimo, marca=d.accion)
        if d.accion == "confirmar":
            gmail.poner_etiqueta(thread_id, "ENVIOS")  # solo el pedido confirmado pasa a ENVIOS; los demás esperan al cliente en la bandeja
    # revision_humana: no se toca (ni respuesta ni etiqueta); queda en la bandeja de entrada para una persona
    _registrar(reg)


def ciclo(gmail):
    # 1) pedidos nuevos; 2) hilos en ENVIOS donde el cliente respondió. Se excluyen los que las personas ya movieron.
    ya_movidos = "-label:pago -label:revisa-sandra -label:productos-despachados"
    if Config.MODO == "live":
        # avisos de "pedido cancelado" que lleguen a la bandeja de entrada: pasan a PEDIDOS PAGINA
        for tid in gmail.buscar(f'in:inbox from:{Config.CORREO_PEDIDOS} (subject:"se ha cancelado" OR subject:"pedido cancelado")', 50):
            gmail.pasar_a(tid, "PEDIDOS PAGINA", "INBOX")
    hilos = gmail.buscar_versiones(
        f"from:{Config.CORREO_PEDIDOS} newer_than:{Config.DIAS_ATRAS}d "
        f"(subject:\"Número de pedido\" OR subject:\"Nuevo pedido\") {ya_movidos}")
    hilos.update(gmail.buscar_versiones(
        f"label:envios newer_than:{Config.DIAS_ATRAS + 3}d -from:{Config.DOMINIO_INTERNO} {ya_movidos}"))
    for tid, version in hilos.items():
        if _vistos.get(tid) == version or _errores.get(tid, 0) >= 3 or _reintento.get(tid, 0) > time.time():
            continue
        try:
            if procesar_hilo(gmail, tid) == "reintentar":
                _reintento[tid] = time.time() + 600   # duplicado a la espera: se vuelve a mirar en 10 minutos
            else:
                _reintento.pop(tid, None)
                _vistos[tid] = version
        except Exception as e:  # un pedido con error no debe frenar a los demás
            if "rateLimitExceeded" in repr(e) or "HttpError 429" in repr(e):
                log.warning("Gmail pidió bajar el ritmo: se espera 1 minuto y se reintenta en el próximo ciclo")
                time.sleep(60)
                return
            _errores[tid] = _errores.get(tid, 0) + 1
            _registrar({"hilo": tid, "accion": "error", "razon": repr(e)})
        time.sleep(0.3)  # ritmo suave para no pasar el límite de consultas por minuto
