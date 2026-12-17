"""Documentos originales de WordPress (hoja "Garantía" y etiqueta de envío), SOLO LECTURA.
Entra con un usuario propio del bot y hace únicamente consultas GET a:
  - el listado de pedidos (para leer los enlaces de los iconos),
  - el PDF "Garantía" (plugin PDF Invoices) y
  - la página de la etiqueta de envío (plugin WebToffee).
Nunca hace POST salvo el inicio de sesión, ni cambia estados, guías ni ajustes."""
import html
import os
import re
import urllib.parse

import requests

from .config import Config


class WPError(Exception):
    pass


def _base():
    return Config.woo()[0]


class WP:
    def __init__(self):
        self.usuario = os.environ.get("WP_USUARIO", "")
        self.clave = os.environ.get("WP_CLAVE", "")
        if not (self.usuario and self.clave):
            raise WPError("faltan WP_USUARIO / WP_CLAVE")
        self.base = _base()
        self.s = requests.Session()
        self.s.headers["User-Agent"] = "Mozilla/5.0 (arturia-bot lectura)"
        self.accesos = []          # rutas consultadas (sin parámetros), para el log
        self._login()

    def _login(self):
        self.s.get(f"{self.base}/wp-login.php", timeout=60)
        r = self.s.post(f"{self.base}/wp-login.php", timeout=60, allow_redirects=True, data={
            "log": self.usuario, "pwd": self.clave, "wp-submit": "Log In",
            "redirect_to": f"{self.base}/wp-admin/", "testcookie": "1"})
        if not any(c.name.startswith("wordpress_logged_in") for c in self.s.cookies):
            t = r.text
            titulo = re.search(r"<title[^>]*>(.*?)</title>", t, re.S | re.I)
            err = re.search(r'id="login_error"[^>]*>(.*?)</div>', t, re.S | re.I)
            limpiar = lambda x: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x or "")))[:160].strip()
            raise WPError("no se pudo iniciar sesión: status %s, ruta %s, titulo '%s', mensaje '%s', captcha=%s" % (
                r.status_code, urllib.parse.urlparse(r.url).path, limpiar(titulo.group(1) if titulo else ""),
                limpiar(err.group(1) if err else ""), bool(re.search(r"captcha|turnstile|cf-challenge|g-recaptcha", t, re.I))))

    def get(self, url, **kw):
        u = urllib.parse.urlparse(url)
        self.accesos.append(u.path)
        return self.s.get(url, timeout=60, **kw)

    def enlaces(self, numero):
        """Lee del listado los enlaces del pedido: PDF Garantía (y si ya existe) y etiqueta de envío."""
        r = self.get(f"{self.base}/wp-admin/edit.php", params={"s": str(numero), "post_status": "all", "post_type": "shop_order"})
        if r.status_code != 200 or "wp-login" in r.url:
            raise WPError(f"listado no disponible (status {r.status_code})")
        txt = r.text
        out = {"garantia": None, "garantia_existe": False, "etiqueta": None}
        for m in re.finditer(r"<a\b[^>]*>", txt):
            tag = m.group(0)
            hm = re.search(r'href="([^"]+)"', tag)
            if not hm:
                continue
            href = html.unescape(hm.group(1))
            if f"order_ids={numero}" in href and "document_type=invoice" in href and "generate_wpo_wcpdf" in href:
                out["garantia"] = href
                out["garantia_existe"] = " exists" in tag
            elif f"post={numero}" in href and "type=print_shippinglabel" in href:
                out["etiqueta"] = href
        return out

    def pdf_garantia(self, numero):
        e = self.enlaces(numero)
        if not e["garantia"]:
            raise WPError("sin enlace de Garantía")
        r = self.get(e["garantia"])
        if r.status_code != 200 or r.content[:4] != b"%PDF":
            raise WPError(f"Garantía no es PDF (status {r.status_code})")
        return r.content

    def html_etiqueta(self, numero):
        e = self.enlaces(numero)
        if not e["etiqueta"]:
            raise WPError("sin enlace de etiqueta")
        r = self.get(e["etiqueta"])
        if r.status_code != 200:
            raise WPError(f"etiqueta no disponible (status {r.status_code})")
        return r.text


def paginas_pdf(b: bytes) -> int:
    return max(b.count(b"/Type /Page") - b.count(b"/Type /Pages"), b.count(b"/Type/Page") - b.count(b"/Type/Pages"))
