# arturia-pedidos — Etapa 1 (modo sombra)

Revisa cada 5 minutos los correos de pedido (Número de pedido / Nuevo pedido) que llegan de
gerencia@importacionesarturia.com a cotizaciones@, y decide qué haría:
ignorar (Medellín y área metropolitana, pedido cancelado), confirmar, pedir datos del pago o dejar a revisión humana.

**MODO=shadow (por defecto):** no envía correos ni mueve ENVIOS/PAGO. Escribe `decisiones.jsonl`
y pone una etiqueta `SOMBRA/<acción>` en el hilo para que compares con lo que hace la gente.
**MODO=live:** envía los correos al cliente y deja el hilo en ENVIOS. No lo pases a live sin aprobarlo.

## Variables de entorno (en Render, nunca en el código ni en el chat)
| Variable | Qué es |
|---|---|
| ANTHROPIC_API_KEY | Llave de la API de Claude |
| GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REFRESH_TOKEN | Acceso a Gmail de cotizaciones@ (ver abajo) |
| WOO_URL | https://importacionesarturia.com |
| WOO_KEY / WOO_SECRET | Llave de WooCommerce de SOLO LECTURA |
| MODO | shadow (por defecto) o live |

## Gmail (una sola vez)
1. console.cloud.google.com → proyecto nuevo → habilitar "Gmail API".
2. Pantalla de consentimiento → tipo Interno (si es Google Workspace) → alcance `gmail.modify`.
3. Credenciales → ID de cliente OAuth → tipo "Aplicación web", redirigir a https://developers.google.com/oauthplayground
4. En developers.google.com/oauthplayground → engranaje → "Use your own OAuth credentials" → pega ID y secreto →
   autoriza el alcance `https://www.googleapis.com/auth/gmail.modify` con la cuenta cotizaciones@ → "Exchange authorization code" → copia el *Refresh token*.

## Render
New → Background Worker → conecta el repo de GitHub → Build: `pip install -r requirements.txt` →
Start: `python -m app.main` → agrega las variables → Deploy.

## Pruebas
`pip install pytest && python -m pytest -q tests`
