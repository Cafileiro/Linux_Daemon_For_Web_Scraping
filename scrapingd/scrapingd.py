#!/usr/bin/env python3
from __future__ import annotations
import atexit
import configparser
import fcntl
from html.parser import HTMLParser
import logging
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
from urllib.error import URLError
import urllib.request


class ExtractorPrecio(HTMLParser):
    """Máquina de estados que extrae el valor numérico dentro de id='precio'."""

    def __init__(self) -> None:
        super().__init__()
        self.en_etiqueta_precio = False
        self.precio_encontrado: float | None = None

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag == "span" and ("id", "precio") in attrs:
            self.en_etiqueta_precio = True

    def handle_data(self, data: str) -> None:
        if self.en_etiqueta_precio:
            texto_limpio = data.strip()
            if texto_limpio:
                self.precio_encontrado = float(texto_limpio)

    def handle_endtag(self, tag: str) -> None:
        if tag == "span" and self.en_etiqueta_precio:
            self.en_etiqueta_precio = False


class MonitorPreciosDaemon:

    def __init__(
        self,
        config_path: Path,
        pid_path: Path,
        log_path: Path,
    ) -> None:
        self.config_path = config_path.resolve()
        self.pid_path = pid_path.resolve()
        self.log_path = log_path.resolve()

        self.pid_fd: int | None = None
        self.running = True
        self.reload_requested = False
        self.wakeup_event = threading.Event()

        # Parámetros cargados desde config.ini
        self.url = ""
        self.intervalo = 5.0
        self.timeout = 5.0
        self.notificaciones_activas = True

        self.logger: logging.Logger | None = None

    def cargar_configuracion(self) -> None:
        """Lee y valida config.ini. Puede llamarse al inicio o tras SIGHUP."""
        if not self.config_path.is_file():
            raise FileNotFoundError(
                f"No existe el archivo de configuración: {self.config_path}"
            )

        parser = configparser.ConfigParser()
        parser.read(self.config_path, encoding="utf-8")

        self.url = parser.get("scraper", "url")
        self.intervalo = parser.getfloat(
            "scraper", "intervalo_segundos", fallback=5.0
        )
        self.timeout = parser.getfloat(
            "scraper", "timeout_segundos", fallback=5.0
        )
        self.notificaciones_activas = parser.getboolean(
            "notificaciones", "habilitadas", fallback=True
        )

    def _adquirir_pidfile_exclusivo(self) -> None:
        """Crea el archivo PID y aplica un bloqueo exclusivo flock(2) en el kernel."""
        self.pid_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            self.pid_path,
            os.O_RDWR | os.O_CREAT,
            0o644,
        )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            sys.stderr.write(
                f"Error: otra instancia ya mantiene el bloqueo sobre {self.pid_path}\n"
            )
            sys.exit(1)

        # Truncar y escribir el PID actual manteniendo el descriptor abierto
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        os.fsync(fd)

        self.pid_fd = fd
        atexit.register(self._liberar_pidfile)

    def _liberar_pidfile(self) -> None:
        if self.pid_fd is not None:
            try:
                fcntl.flock(self.pid_fd, fcntl.LOCK_UN)
                os.close(self.pid_fd)
            except OSError:
                pass
            self.pid_fd = None

        if self.pid_path.exists():
            try:
                self.pid_path.unlink()
            except OSError:
                pass

    def _demonizar(self) -> None:
        """Secuencia POSIX de doble fork, setsid y redirección a /dev/null."""
        try:
            if os.fork() > 0:
                os._exit(0)
        except OSError as err:
            sys.stderr.write(f"Fallo en primer fork: {err}\n")
            sys.exit(1)

        os.setsid()
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

        try:
            if os.fork() > 0:
                os._exit(0)
        except OSError as err:
            sys.stderr.write(f"Fallo en segundo fork: {err}\n")
            sys.exit(1)

        os.chdir("/")
        os.umask(0)

        sys.stdout.flush()
        sys.stderr.flush()
        fd_null = os.open(os.devnull, os.O_RDWR)
        os.dup2(fd_null, sys.stdin.fileno())
        os.dup2(fd_null, sys.stdout.fileno())
        os.dup2(fd_null, sys.stderr.fileno())
        if fd_null > 2:
            os.close(fd_null)

    def _configurar_logging(self) -> logging.Logger:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger("MonitorPreciosDaemon")
        logger.setLevel(logging.INFO)
        handler = logging.FileHandler(self.log_path, encoding="utf-8")
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] (PID %(process)d) %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        return logger

    def _manejador_sigterm(self, signum: int, frame) -> None:
        self.running = False
        self.wakeup_event.set()

    def _manejador_sighup(self, signum: int, frame) -> None:
        self.reload_requested = True
        self.wakeup_event.set()

    def _notificar(self, titulo: str, mensaje: str, urgente: bool = False) -> None:
        if not self.notificaciones_activas or self.logger is None:
            return

        binario = shutil.which("notify-send")
        if binario is None:
            self.logger.warning("notify-send no disponible en el sistema.")
            return

        env = os.environ.copy()
        if "DBUS_SESSION_BUS_ADDRESS" not in env:
            env["DBUS_SESSION_BUS_ADDRESS"] = (
                f"unix:path=/run/user/{os.getuid()}/bus"
            )

        comando = [
            binario,
            "-a",
            "Monitor de Precios",
            "-u",
            "critical" if urgente else "normal",
            "-i",
            "dialog-information",
            titulo,
            mensaje,
        ]
        try:
            subprocess.run(
                comando,
                env=env,
                timeout=5,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as err:
            self.logger.error(f"Error al emitir notificación D-Bus: {err}")

    def _obtener_precio(self) -> float | None:
        req = urllib.request.Request(
            self.url,
            headers={"User-Agent": "MonitorPreciosDaemon/1.0"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            html = resp.read().decode("utf-8")

        parser = ExtractorPrecio()
        parser.feed(html)
        return parser.precio_encontrado

    def _leer_pid_activo(self) -> int | None:
        if not self.pid_path.is_file():
            return None
        try:
            pid = int(self.pid_path.read_text(encoding="ascii").strip())
            os.kill(pid, 0)  # Syscall kill(pid, 0): verifica existencia sin enviar señal
            return pid
        except (ValueError, ProcessLookupError):
            return None
        except PermissionError:
            return -1

    def start(self) -> None:
        if self._leer_pid_activo() is not None:
            sys.stderr.write("El daemon ya está en ejecución.\n")
            sys.exit(1)

        # Validar configuración antes de perder la terminal
        try:
            self.cargar_configuracion()
        except Exception as err:
            sys.stderr.write(f"Error en configuración: {err}\n")
            sys.exit(os.EX_CONFIG)

        self._demonizar()
        self._adquirir_pidfile_exclusivo()

        signal.signal(signal.SIGTERM, self._manejador_sigterm)
        signal.signal(signal.SIGHUP, self._manejador_sighup)

        self.logger = self._configurar_logging()
        self.run()

    def stop(self) -> None:
        pid = self._leer_pid_activo()
        if pid is None:
            print("El daemon no está en ejecución.")
            return

        os.kill(pid, signal.SIGTERM)
        for _ in range(50):
            if self._leer_pid_activo() is None:
                print(f"Daemon (PID {pid}) detenido correctamente.")
                return
            time.sleep(0.1)

        sys.stderr.write(f"Timeout esperando cierre del PID {pid}.\n")
        sys.exit(1)

    def reload(self) -> None:
        pid = self._leer_pid_activo()
        if pid is None:
            sys.stderr.write("No se puede recargar: el daemon no está activo.\n")
            sys.exit(1)

        os.kill(pid, signal.SIGHUP)
        print(f"Señal SIGHUP enviada al PID {pid}.")

    def status(self) -> None:
        pid = self._leer_pid_activo()
        if pid is None:
            print("Estado: INACTIVO")
            sys.exit(3)  # Código estándar LSB para servicio detenido
        print(f"Estado: ACTIVO (PID {pid})")

    def run(self) -> None:
        assert self.logger is not None
        precio_anterior: float | None = None

        self.logger.info(
            f"Servicio iniciado. Objetivo: {self.url} (cada {self.intervalo}s)"
        )
        self._notificar(
            "Monitor de precios activo",
            f"Vigilando {self.url}",
        )

        while self.running:
            if self.reload_requested:
                self.reload_requested = False
                try:
                    url_previa = self.url
                    self.cargar_configuracion()
                    if self.url != url_previa:
                        precio_anterior = None  # Reiniciar referencia si cambia el producto
                    self.logger.info(
                        f"Configuración recargada (SIGHUP): {self.url} cada {self.intervalo}s"
                    )
                    self._notificar(
                        "Configuración recargada",
                        f"Nuevo intervalo: {self.intervalo}s",
                    )
                except Exception as err:
                    self.logger.error(
                        f"Fallo recargando config.ini (manteniendo valores previos): {err}"
                    )

            try:
                precio_actual = self._obtener_precio()
                if precio_actual is None:
                    self.logger.warning("Etiqueta id='precio' no encontrada.")
                elif precio_anterior is None:
                    precio_anterior = precio_actual
                    self.logger.info(
                        f"Precio inicial registrado: {precio_actual:.2f} EUR"
                    )
                elif precio_actual != precio_anterior:
                    diff = precio_actual - precio_anterior
                    signo = "+" if diff > 0 else ""
                    resumen = (
                        f"{precio_anterior:.2f} EUR -> {precio_actual:.2f} EUR "
                        f"({signo}{diff:.2f} EUR)"
                    )
                    self.logger.info(f"CAMBIO DETECTADO: {resumen}")
                    self._notificar(
                        "¡Cambio de precio detectado!",
                        resumen,
                        urgente=(precio_actual < precio_anterior),
                    )
                    precio_anterior = precio_actual
            except URLError as err:
                self.logger.error(f"Error de red: {err.reason}")
            except ValueError as err:
                self.logger.error(f"Error parseando precio: {err}")

            # Espera interrumpible: despierta al instante ante SIGTERM o SIGHUP
            self.wakeup_event.wait(timeout=self.intervalo)
            self.wakeup_event.clear()

        self.logger.info("Apagado limpio completado tras recibir SIGTERM.")


if __name__ == "__main__":
    SERVICE_NAME = "scrapingd"
    base_dir = Path(__file__).resolve().parent
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / SERVICE_NAME

    daemon = MonitorPreciosDaemon(
        config_path=base_dir / "config.ini",
        pid_path=runtime_dir / f"{SERVICE_NAME}.pid",
        log_path=base_dir / f"{SERVICE_NAME}.log",
    )

    acciones = {
        "start": daemon.start,
        "stop": daemon.stop,
        "reload": daemon.reload,
        "status": daemon.status,
    }

    if len(sys.argv) != 2 or (
        sys.argv[1] not in acciones and sys.argv[1] != "restart"
    ):
        sys.stderr.write(
            f"Uso: {sys.argv[0]} {{start|stop|restart|reload|status}}\n"
        )
        sys.exit(2)

    if sys.argv[1] == "restart":
        daemon.stop()
        daemon.start()
    else:
        acciones[sys.argv[1]]()