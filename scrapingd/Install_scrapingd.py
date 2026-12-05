#!/usr/bin/env python3
from enum import IntEnum
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

# --- Configuración y constantes ---
SERVICE_NAME = "scrapingd"
HOME_DIR = Path.home()
INSTALL_DIR = HOME_DIR / SERVICE_NAME
VENV_DIR = INSTALL_DIR / "venv"
SYSTEMD_USER_DIR = HOME_DIR / ".config" / "systemd" / "user"

SOURCE_SCRIPT = Path(f"./{SERVICE_NAME}.py")
SOURCE_CONFIG = Path("./config.ini")
SERVICE_FILE = SYSTEMD_USER_DIR / f"{SERVICE_NAME}.service"

TAG_ERROR = "[ERROR] "
TAG_WARNING = "[WARNING] "

DEFAULT_CONFIG = """[scraper]
url = http://127.0.0.1:8000/dummy_web.html
intervalo_segundos = 3
timeout_segundos = 5

[notificaciones]
habilitadas = true
"""


# --- Enum de ErrorCodes ---
class ExitCode(IntEnum):
    OK = 0
    SIN_PERMISOS = os.EX_NOPERM  # 77
    ARCHIVO_FALTANTE = os.EX_NOINPUT  # 66
    ERROR_CONFIG = os.EX_CONFIG  # 78


def main() -> None:
    # 1. Comprobamos que NO corra como root (uid=0) para mantener el bus D-Bus de usuario
    if os.geteuid() == 0:
        print(
            TAG_ERROR
            + "No ejecutes este script con sudo. Debe lanzarse con tu usuario normal.",
            file=sys.stderr,
        )
        sys.exit(ExitCode.SIN_PERMISOS)

    if "XDG_RUNTIME_DIR" not in os.environ:
        print(
            TAG_ERROR
            + "Variable XDG_RUNTIME_DIR no definida (sin sesión de usuario activa).",
            file=sys.stderr,
        )
        sys.exit(ExitCode.ERROR_CONFIG)

    if not SOURCE_SCRIPT.is_file():
        print(
            TAG_ERROR + f"No se encontró el archivo {SOURCE_SCRIPT}",
            file=sys.stderr,
        )
        sys.exit(ExitCode.ARCHIVO_FALTANTE)

    # 2. Creamos el directorio de usuario y copiamos el código fuente
    print(f"[1/6] Preparando {INSTALL_DIR} y copiando {SOURCE_SCRIPT}...")
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    dest_script = INSTALL_DIR / f"{SERVICE_NAME}.py"
    if SOURCE_SCRIPT.resolve() != dest_script.resolve():
        shutil.copy2(SOURCE_SCRIPT, dest_script)

    # 3. Desplegamos config.ini sin sobrescribir configuraciones previas
    print("[2/6] Verificando archivo de configuración config.ini...")
    dest_config = INSTALL_DIR / "config.ini"
    if dest_config.exists():
        print(
            TAG_WARNING
            + f"{dest_config} ya existe. Conservando configuración actual..."
        )
    elif SOURCE_CONFIG.is_file():
        shutil.copy2(SOURCE_CONFIG, dest_config)
    else:
        dest_config.write_text(DEFAULT_CONFIG, encoding="utf-8")

    # 4. Creamos el entorno virtual usando venv
    print(f"[3/6] Creando entorno virtual en {VENV_DIR}...")
    if VENV_DIR.exists():
        print(
            TAG_WARNING
            + "Entorno virtual ya existente. Saltando al siguiente paso..."
        )
    else:
        venv.create(VENV_DIR, with_pip=True)

    # 5. Ajustamos el shebang y permisos (sin chown al ser nuestro propio UID)
    print("[4/6] Ajustando shebang y permisos de ejecución...")
    lines = dest_script.read_text(encoding="utf-8").splitlines(keepends=True)
    new_shebang = f"#!{VENV_DIR}/bin/python3\n"
    if lines and lines[0].startswith("#!"):
        lines[0] = new_shebang
    else:
        lines.insert(0, new_shebang)
    dest_script.write_text("".join(lines), encoding="utf-8")

    os.chmod(dest_script, 0o750)

    # 6. Escribir la unidad para systemd --user
    print(f"[5/6] Creando unidad de systemd en {SERVICE_FILE}...")
    SYSTEMD_USER_DIR.mkdir(parents=True, exist_ok=True)
    unit_content = f"""[Unit]
Description=Servicio {SERVICE_NAME} en Python
After=graphical-session.target network.target

[Service]
Type=forking
PIDFile=%t/{SERVICE_NAME}/{SERVICE_NAME}.pid
RuntimeDirectory={SERVICE_NAME}
ExecStart={dest_script} start
ExecStop={dest_script} stop
ExecReload={dest_script} reload
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""
    SERVICE_FILE.write_text(unit_content, encoding="utf-8")

    # 7. Recargamos systemd de usuario y arrancamos el servicio
    print("[6/6] Recargando systemd --user y arrancando el servicio...")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(
        ["systemctl", "--user", "enable", f"{SERVICE_NAME}.service"], check=True
    )
    subprocess.run(
        ["systemctl", "--user", "restart", f"{SERVICE_NAME}.service"],
        check=True,
    )
    command = subprocess.run(
        ["systemctl", "--user", "status", f"{SERVICE_NAME}.service", "--no-pager"],
        check=False,
        capture_output=True,
        text=True,
    )
    print("[STATUS] Mostrando estado del daemon:\n" + command.stdout)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as err:
        sys.exit(
            TAG_ERROR
            + f"Fallo al ejecutar un comando del sistema (código {err.returncode}: {err.cmd})"
        )