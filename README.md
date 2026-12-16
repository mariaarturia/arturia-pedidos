# arturia-pedidos - Etapa 1 (en vivo)

Revisa cada 5 minutos los correos de pedido (Numero de pedido / Nuevo pedido) que llegan de gerencia@importacionesarturia.com a cotizaciones@, y decide: ignorar (Medellin y area metropolitana, pedido cancelado), confirmar, pedir datos del pago o dejar a revision humana.

MODO=live: envia los correos al cliente y deja el hilo en ENVIOS. Para pausar, poner MODO=shadow en Render (solo registra, no envia).

## Variables de entorno (en Render, nunca en el codigo ni en el chat)

ANTHROPIC_API_KEY: llave de la API de Claude.

GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN: acceso a Gmail de cotizaciones@.

WOO_URL: https://importacionesarturia.com

WOO_KEY, WOO_SECRET: llave de WooCommerce de SOLO LECTURA.

MODO: live (envia) o shadow (solo registra).

DIAS_ATRAS: 1 al arrancar.

## Render

New, Background Worker, conectar el repo de GitHub. Build: pip install -r requirements.txt. Start: python -m app.main. Agregar las variables y Deploy.

## Pruebas

pip install pytest && python -m pytest -q tests
