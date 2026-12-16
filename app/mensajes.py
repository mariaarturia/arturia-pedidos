"""Mensajes al cliente. Texto fijo: Claude solo llena los datos."""
from .reglas import primer_nombre, saludo, texto_faltante

FIRMA = "Cordialmente,\nImportaciones Arturia"
PIE = "Gracias por preferirnos. Recuerde nuestra página www.importacionesarturia.com"


def confirmar_pedido(nombre, numero, ahora=None):
    asunto = f"Recibimos su pedido #{numero} - Importaciones Arturia"
    cuerpo = f"""{saludo(ahora)}, {primer_nombre(nombre)}:

Recibimos su pedido #{numero}.

DESPACHO
Si su pago fue realizado antes de las 3:00 pm, el pedido se despacha hoy mismo; de lo contrario, se envía el siguiente día hábil. Los fines de semana y festivos no se hacen envíos, porque la transportadora no realiza recogidas.

NÚMERO DE GUÍA
Se enviará al día siguiente antes de la 1:00 pm, únicamente a este correo. Por ningún otro medio se dará esta información.

TIEMPO DE ENTREGA
El tiempo ofrecido por la transportadora es de 1 a 2 días hábiles para ciudades principales. Para municipios, pueblos o ciudades pequeñas puede tardar más. En caso de retraso, debe consultarlo con la transportadora usando su número de guía, en su línea telefónica, ya que son los únicos que pueden brindar esa información: Arturia no presta servicio de transporte y la responsabilidad del traslado es de la transportadora.

{PIE}

{FIRMA}
"""
    return asunto, cuerpo


def pedir_datos(nombre, numero, faltantes, ahora=None):
    asunto = f"Necesitamos confirmar su pago - pedido #{numero}"
    cuerpo = f"""{saludo(ahora)}, {primer_nombre(nombre)}:

Recibimos su pedido #{numero}, pero en el comprobante de pago que nos envió no se alcanza a ver: {texto_faltante(faltantes)}.

Por favor respóndanos a este correo con ese dato y le confirmaremos su pedido.

{PIE}

{FIRMA}
"""
    return asunto, cuerpo


def pedir_comprobante(nombre, numero, ahora=None):
    asunto = f"Necesitamos su comprobante de pago - pedido #{numero}"
    cuerpo = f"""{saludo(ahora)}, {primer_nombre(nombre)}:

Recibimos su pedido #{numero}, pero no encontramos el soporte de su pago.

Por favor respóndanos a este correo adjuntando el comprobante de pago (donde se vea el valor, la fecha, la cuenta o llave de destino y la cuenta de origen) para proceder con el envío.

{PIE}

{FIRMA}
"""
    return asunto, cuerpo


def _pedido(nombre, numero, ahora, asunto, texto):
    cuerpo = f"""{saludo(ahora)}, {primer_nombre(nombre)}:

{texto}

{PIE}

{FIRMA}
"""
    return asunto, cuerpo


def pedir_ciudad(nombre, numero, ahora=None):
    return _pedido(nombre, numero, ahora, f"Necesitamos sus datos de envío - pedido #{numero}",
                   f"Recibimos su pedido #{numero}, pero no tenemos claro el destino del envío.\n\n"
                   "Por favor respóndanos a este correo indicando la ciudad y el departamento de entrega, "
                   "con la dirección completa, para poder despachar su pedido.")


def pedir_legible(nombre, numero, ahora=None):
    return _pedido(nombre, numero, ahora, f"Necesitamos un comprobante legible - pedido #{numero}",
                   f"Recibimos su pedido #{numero}, pero el comprobante de pago que nos envió no se alcanza a leer.\n\n"
                   "Por favor respóndanos a este correo adjuntando nuevamente el comprobante, en una imagen o PDF "
                   "donde se vean claramente el valor, la fecha, la cuenta o llave de destino y la cuenta de origen.")


def pedir_aclaracion(nombre, numero, ahora=None):
    return _pedido(nombre, numero, ahora, f"Necesitamos confirmar su pago - pedido #{numero}",
                   f"Recibimos su pedido #{numero}, pero no logramos hacer coincidir el comprobante de pago que nos envió "
                   "con el pedido (valor, fecha o cuenta de destino).\n\n"
                   "Por favor revíselo y respóndanos a este correo con el comprobante correcto o con la aclaración "
                   "que corresponda, y con gusto continuamos con su envío.")
