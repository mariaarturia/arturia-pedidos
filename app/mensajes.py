"""Mensajes al cliente. Texto fijo: Claude solo llena los datos."""
from .reglas import primer_nombre, saludo, texto_faltante

FIRMA = "Cordialmente,\nImportaciones Arturia"
PIE = "Gracias por preferirnos. Recuerde nuestra página www.importacionesarturia.com"


def confirmar_pedido(nombre, numero, ahora=None):
    asunto = f"Recibimos su pedido #{numero} - Importaciones Arturia"
    cuerpo = f"""{saludo(ahora)}.

Recibimos su pedido.

El tiempo de entrega ofrecido por la transportadora es de 1 a 2 días hábiles para ciudades principales. Debe considerar que, para municipios, pueblos o ciudades pequeñas, puede demorar más. En caso de algún retraso, se debe validar con el número de guía directamente con la transportadora, en su línea telefónica, ya que ellos son los únicos que pueden brindar información, puesto que Arturia no brinda servicio de transporte y, por ende, la responsabilidad es solo de la transportadora.

Si realizó el pago antes de las 3:00 p. m., se despacha hoy mismo; en caso contrario, se envía al día siguiente. El número de guía será enviado al día siguiente, antes de la 1:00 p. m., a su correo. Los fines de semana y festivos no se hacen envíos, ya que la transportadora no realiza recogidas. El número de guía será enviado únicamente al correo; por ningún otro medio se dará información.

Gracias por preferirnos. Recuerde nuestra página www.importacionesarturia.com

Cordialmente,
Importaciones Arturia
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
