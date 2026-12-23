"""Gmail API propia (la del conector de Claude no sirve desde Render)."""
import base64
from email.message import EmailMessage
from email.utils import parseaddr

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from .config import Config

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


class Gmail:
    def __init__(self):
        cid, secret, refresh = Config.google()
        cred = Credentials(None, refresh_token=refresh, client_id=cid, client_secret=secret,
                           token_uri="https://oauth2.googleapis.com/token", scopes=SCOPES)
        self.api = build("gmail", "v1", credentials=cred, cache_discovery=False)
        self._etiquetas = None

    # ---- etiquetas
    def etiquetas(self) -> dict:
        if self._etiquetas is None:
            r = self.api.users().labels().list(userId="me").execute()
            self._etiquetas = {l["name"]: l["id"] for l in r.get("labels", [])}
        return self._etiquetas

    def id_etiqueta(self, nombre: str, crear=False):
        e = self.etiquetas()
        if nombre in e:
            return e[nombre]
        if not crear:
            return None
        r = self.api.users().labels().create(userId="me", body={"name": nombre}).execute()
        self._etiquetas[nombre] = r["id"]
        return r["id"]

    def poner_etiqueta(self, thread_id, nombre, crear=False):
        i = self.id_etiqueta(nombre, crear)
        if i:
            self.api.users().threads().modify(userId="me", id=thread_id,
                                              body={"addLabelIds": [i]}).execute()

    def pasar_a(self, thread_id, destino, desde):
        """Agrega la etiqueta destino (que ya existe; no se crea nada). NUNCA quita etiquetas de carpetas:
        lo único que se retira, y solo si `desde` es INBOX, es la bandeja de entrada."""
        a = self.id_etiqueta(destino)
        body = {"addLabelIds": [a] if a else [], "removeLabelIds": ["INBOX"] if desde == "INBOX" else []}
        if body["addLabelIds"] or body["removeLabelIds"]:
            self.api.users().threads().modify(userId="me", id=thread_id, body=body).execute()

    def cerrar_revision(self, thread_id, destino, quitar_pago=False):
        """Despacho listo: agrega la etiqueta destino y retira SOLO la etiqueta exacta REVISA SANDRA
        (nunca sus subcarpetas ni ninguna otra etiqueta). Con quitar_pago=True retira además SOLO la etiqueta exacta PAGO."""
        a = self.id_etiqueta(destino)
        q = self.etiquetas().get("REVISA SANDRA")
        quitar = [q] if q else []
        if quitar_pago and self.etiquetas().get("PAGO"):
            quitar.append(self.etiquetas()["PAGO"])
        body = {"addLabelIds": [a] if a else [], "removeLabelIds": quitar}
        if body["addLabelIds"] or body["removeLabelIds"]:
            self.api.users().threads().modify(userId="me", id=thread_id, body=body).execute()

    # ---- lectura
    def buscar(self, consulta, max_resultados=50):
        r = self.api.users().threads().list(userId="me", q=consulta, maxResults=max_resultados).execute()
        return [t["id"] for t in r.get("threads", [])]

    def buscar_versiones(self, consulta, max_resultados=100) -> dict:
        """{id_del_hilo: historyId}. El historyId cambia cuando el hilo recibe algo nuevo."""
        r = self.api.users().threads().list(userId="me", q=consulta, maxResults=max_resultados).execute()
        return {t["id"]: t.get("historyId") for t in r.get("threads", [])}

    def buscar_versiones_exacta(self, id_etiqueta, consulta="", max_resultados=100) -> dict:
        """Como buscar_versiones, pero SOLO hilos con esa etiqueta exacta (no sus subcarpetas)."""
        r = self.api.users().threads().list(userId="me", labelIds=[id_etiqueta], q=consulta, maxResults=max_resultados).execute()
        return {t["id"]: t.get("historyId") for t in r.get("threads", [])}

    def hilo(self, thread_id) -> dict:
        t = self.api.users().threads().get(userId="me", id=thread_id, format="full").execute()
        return {"id": t["id"], "mensajes": [self._mensaje(m) for m in t.get("messages", [])]}

    def _mensaje(self, m) -> dict:
        h = {x["name"].lower(): x["value"] for x in m["payload"].get("headers", [])}
        textos, adjuntos = [], []
        self._recorrer(m["id"], m["payload"], textos, adjuntos)
        return {"id": m["id"], "etiquetas": m.get("labelIds", []), "asunto": h.get("subject", ""),
                "message_id": h.get("message-id", ""), "references": h.get("references", ""),
                "bot": h.get("x-arturia-bot", ""),
                "de": parseaddr(h.get("from", ""))[1].lower(), "para": h.get("to", ""),
                "fecha_ms": int(m.get("internalDate", 0)), "texto": "\n".join(textos),
                "adjuntos": adjuntos}

    def _recorrer(self, msg_id, parte, textos, adjuntos):
        mime = parte.get("mimeType", "")
        cuerpo = parte.get("body", {})
        if parte.get("filename") and (cuerpo.get("attachmentId") or cuerpo.get("data")):
            if mime in ("application/octet-stream", "binary/octet-stream", ""):  # el tipo real se deduce de la extensión
                ext = parte["filename"].lower().rsplit(".", 1)[-1]
                mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
                        "gif": "image/gif", "pdf": "application/pdf"}.get(ext, mime)
            if mime.startswith("image/") or mime == "application/pdf":
                adjuntos.append({"mensaje": msg_id, "nombre": parte["filename"], "mime": mime,
                                 "attachment_id": cuerpo.get("attachmentId"), "data": cuerpo.get("data")})
        elif mime in ("text/plain", "text/html") and cuerpo.get("data"):
            txt = base64.urlsafe_b64decode(cuerpo["data"]).decode("utf-8", "ignore")
            if mime == "text/html":
                import re
                txt = re.sub(r"<[^>]+>", " ", txt)
            textos.append(txt)
        for sub in parte.get("parts", []) or []:
            self._recorrer(msg_id, sub, textos, adjuntos)

    def bajar_adjunto(self, adj) -> bytes:
        if adj.get("data"):
            return base64.urlsafe_b64decode(adj["data"])
        r = self.api.users().messages().attachments().get(
            userId="me", messageId=adj["mensaje"], id=adj["attachment_id"]).execute()
        return base64.urlsafe_b64decode(r["data"])

    # ---- escritura (solo en modo live)
    def enviar(self, para, asunto, cuerpo, cc=None, thread_id=None, responde_a=None, marca=None):
        """Responde DENTRO del hilo del pedido (threadId + asunto 'Re:' + In-Reply-To/References),
        dirigido al cliente (To). `marca` identifica los correos del sistema (cabecera X-Arturia-Bot)."""
        m = EmailMessage()
        m["To"], m["Subject"] = para, asunto
        if cc:
            m["Cc"] = cc
        if marca:
            m["X-Arturia-Bot"] = marca
        if responde_a and responde_a.get("message_id"):
            m["In-Reply-To"] = responde_a["message_id"]
            refs = (responde_a.get("references") or "").strip()
            m["References"] = (refs + " " + responde_a["message_id"]).strip()
        m.set_content(cuerpo)
        body = {"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()}
        if thread_id:
            body["threadId"] = thread_id
        return self.api.users().messages().send(userId="me", body=body).execute()
