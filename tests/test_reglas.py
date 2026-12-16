from datetime import date, datetime

from app import mensajes, reglas
from app.etapa1 import numero_de_pedido
from app.reglas import TZ

HOY = date(2026, 12, 16)


def comp(**kw):
    base = {"legible": True, "medio": "bancolombia", "valor": 500000, "fecha": "2026-12-16",
            "destino": "Llave 0092655898 Verartur", "origen": "*4786"}
    base.update(kw)
    return base


def pedido(tipo="transferencia", ciudad="Bogotá"):
    return {"tipo_pago": tipo, "ciudad": ciudad, "total": 500000}


def woo(status="processing", city="Bogotá", total=500000):
    return {"status": status, "total": total, "shipping": {"city": city, "state": ""}}


def test_zona_local():
    for c in ["Medellín", "ENVIGADO", "Itagüí", "Sabaneta", "Bello", "La Estrella", "Caldas", "Copacabana"]:
        assert reglas.es_zona_local(c, "Antioquia"), c
    assert not reglas.es_zona_local("Girardota", "Antioquia")
    assert not reglas.es_zona_local("Barbosa", "Antioquia")
    assert not reglas.es_zona_local("Caldas", "Caldas")  # departamento de Caldas, no el municipio
    assert not reglas.es_zona_local("Bogotá")


def test_cancelado_no_se_procesa():
    d = reglas.decidir(pedido("tarjeta"), woo("cancelled"), None, False, HOY)
    assert d.accion == "ignorar"


def test_medellin_se_ignora():
    d = reglas.decidir(pedido("tarjeta"), woo(city="Medellín"), None, False, HOY)
    assert d.accion == "ignorar"


def test_girardota_se_procesa():
    d = reglas.decidir(pedido("tarjeta"), woo(city="Girardota"), None, False, HOY)
    assert d.accion == "confirmar"


def test_comprobante_completo():
    d = reglas.decidir(pedido(), woo(), comp(), True, HOY)
    assert d.accion == "confirmar"


def test_bancolombia_sin_origen_pide_datos():
    d = reglas.decidir(pedido(), woo(), comp(origen=None), True, HOY)
    assert d.accion == "pedir_datos" and d.faltantes == ["origen"]


def test_davivienda_sin_origen_se_acepta():
    d = reglas.decidir(pedido(), woo(), comp(medio="davivienda", origen=None), True, HOY)
    assert d.accion == "confirmar"


def test_valor_distinto_va_a_humano():
    d = reglas.decidir(pedido(), woo(), comp(valor=400000), True, HOY)
    assert d.accion == "revision_humana"


def test_fecha_distinta_va_a_humano():
    d = reglas.decidir(pedido(), woo(), comp(fecha="2026-09-16"), True, HOY)
    assert d.accion == "revision_humana"


def test_destino_ajeno_va_a_humano():
    d = reglas.decidir(pedido(), woo(), comp(destino="Pedro Pérez 3001234567"), True, HOY)
    assert d.accion == "revision_humana"


def test_destino_enmascarado_no_cuenta():
    d = reglas.decidir(pedido(), woo(), comp(destino=None), True, HOY)
    assert d.accion == "pedir_datos" and "destino" in d.faltantes


def test_transferencia_sin_adjunto_humano():
    d = reglas.decidir(pedido(), woo(), None, False, HOY)
    assert d.accion == "revision_humana"


def test_ilegible_humano():
    d = reglas.decidir(pedido(), woo(), {"legible": False}, True, HOY)
    assert d.accion == "revision_humana"


def test_pago_desconocido_humano():
    d = reglas.decidir(pedido("efectivo"), woo(), None, False, HOY)
    assert d.accion == "revision_humana"


def test_saludo():
    assert reglas.saludo(datetime(2026, 12, 16, 9, tzinfo=TZ)) == "Buenos días"
    assert reglas.saludo(datetime(2026, 12, 16, 14, tzinfo=TZ)) == "Buenas tardes"
    assert reglas.saludo(datetime(2026, 12, 16, 19, tzinfo=TZ)) == "Buenas noches"


def test_mensajes():
    a, c = mensajes.confirmar_pedido("maría fernanda lópez", "223543", datetime(2026, 12, 16, 9, tzinfo=TZ))
    assert a == "Recibimos su pedido #223543 - Importaciones Arturia"
    assert c.startswith("Buenos días, María:")
    assert "Señor" not in c and "3:00 pm" in c and "1:00 pm" in c
    a, c = mensajes.pedir_datos("juan", "1234", ["origen"], datetime(2026, 12, 16, 15, tzinfo=TZ))
    assert a == "Necesitamos confirmar su pago - pedido #1234"
    assert "últimos 4 dígitos" in c and "respóndanos a este correo" in c


def test_numero_pedido():
    assert numero_de_pedido("Número de pedido: 223516") == "223516"
    assert numero_de_pedido("[Importaciones Arturia]: Nuevo pedido #223543") == "223543"
    assert numero_de_pedido("Hola") is None
