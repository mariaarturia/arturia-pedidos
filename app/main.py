import logging
import os
import time

from .config import Config
from .etapa1 import ciclo
from .etapa3 import ciclo3
from .gmail_client import Gmail

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")


def main():
    logging.info("Arrancando en modo %s", Config.MODO)
    gmail = Gmail()
    while True:
        try:
            ciclo3(gmail)
        except Exception:
            logging.exception("fallo en la etapa 3")
        if os.environ.get("ETAPA1", "off").lower() != "off":  # la etapa 1 (recibir y pasar a ENVIOS) está apagada
            try:
                ciclo(gmail)
            except Exception:
                logging.exception("fallo en el ciclo")
        time.sleep(Config.CADA_SEGUNDOS)


if __name__ == "__main__":
    main()
