# `scrapingd` — Daemon POSIX de Monitorización de Precios con Notificaciones D-Bus

> **Proyecto Universitario — Programación de Sistemas y Sistemas Operativos**  
> Implementación desde cero de un demonio (*daemon*) en Linux utilizando exclusivamente la biblioteca estándar de Python. Vigila de forma periódica el precio de un producto servido por un servidor HTTP local reproducible, detecta cambios respecto al último valor registrado y envía notificaciones gráficas de escritorio a través de **D-Bus**, integrándose con **`systemd --user`** para su gestión y autorrecuperación.

---

## Descripción y Objetivos Técnicos

El objetivo de esta práctica es diseñar y desplegar un servicio en segundo plano real en Linux aplicando los mecanismos fundamentales de programación de sistemas POSIX:

* **Demonización POSIX completa:** Secuencia de doble `fork()`, creación de una nueva sesión mediante `setsid()` para desvincular la terminal controladora (`TTY = ?`), aislamiento del directorio de trabajo (`chdir("/")`) y máscara (`umask(0)`), y redirección de `stdin`, `stdout` y `stderr` hacia `/dev/null` mediante `dup2()`.
* **Exclusión mutua atómica en el kernel (`fcntl.flock`):** Protección del archivo `.pid` mediante un bloqueo exclusivo no bloqueante (`LOCK_EX | LOCK_NB`) sobre el descriptor abierto. Evita condiciones de carrera (*TOCTOU*) al arrancar y bloqueos huérfanos si el proceso recibe un `SIGKILL`.
* **Manejo de señales y espera interrumpible:** Captura de `SIGTERM` (apagado controlado) y `SIGHUP` (recarga de configuración en caliente) combinada con `threading.Event`. Esto permite despertar al daemon en microsegundos ante una señal sin sufrir el reinicio de `clock_nanosleep` propio de `time.sleep()` (PEP 475).
* **Notificaciones de escritorio vía D-Bus y `systemd --user`:** Despliegue sin privilegios de `root` en `~/.config/systemd/user/` para compartir el UID de la sesión gráfica y autenticarse ante el bus de sesión (`/run/user/<UID>/bus`) al invocar `notify-send`.
* **Web scraping ligero orientado a eventos:** Extracción en flujo del nodo `<span id="precio">` mediante `html.parser.HTMLParser` (autómata de estados) sin dependencias externas ni construcción de árboles DOM en memoria.

---

## Estructura del Repositorio

El proyecto separa el entorno web reproducible (`dummy_web/`) del código del servicio y su instalador (`scrapingd/`):

```text
dummy_web/
    ├── config.ini                      # Plantilla de configuración (URL, intervalo, timeout)
    ├── dummy_web.html                  # Página HTML editable en vivo para simular cambios de precio
    └── dummy_web_http_local_server.py  # Servidor HTTP local aislado vinculado a 127.0.0.1:8000
scrapingd/
    ├── scrapingd.py                    # Código fuente del daemon (start, stop, restart, reload, status)
    └── Install_scrapingd.py            # Script de despliegue automatizado en espacio de usuario
```

### Archivos generados tras la instalación
Al ejecutar `Install_scrapingd.py`, se crea un entorno de ejecución desacoplado del repositorio:
* **`~/scrapingd/`**: Contiene la copia ejecutable de `scrapingd.py`, su entorno virtual aislado (`venv/`), la configuración activa (`config.ini`) y el registro de actividad (`scrapingd.log`).
* **`~/.config/systemd/user/scrapingd.service`**: Unidad de usuario de `systemd` configurada con `Type=forking`, `RuntimeDirectory=scrapingd` y `PIDFile=%t/scrapingd/scrapingd.pid`.

---

## Requisitos Previos

* **Sistema operativo:** Linux con `systemd` y sesión gráfica activa (`XDG_RUNTIME_DIR` definido).
* **Intérprete:** Python 3.8 o superior (incluye `from __future__ import annotations` para compatibilidad retroactiva en anotaciones de tipo).
* **Cliente de notificaciones:** Utilidad `notify-send` instalada en el sistema:
  ```bash
  # Debian / Ubuntu
  sudo apt install libnotify-bin
  ```

---

## Instalación y Puesta en Marcha

### 1. Clonar el repositorio
```bash
git clone [https://github.com/](https://github.com/)<tu-usuario>/<tu-repo>.git
cd <tu-repo>/daemon
```

### 2. Iniciar el servidor web local (`dummy_web`)
Para realizar pruebas deterministas sin depender de páginas externas, `dummy_web_http_local_server.py` sirve exclusivamente `dummy_web.html` en `127.0.0.1:8000` y lo lee desde disco en cada petición `GET`.

1. Verifica que `dummy_web/config.ini` apunta a la ruta del servidor local:
   ```ini
   [scraper]
   url = [http://127.0.0.1:8000/dummy_web.html](http://127.0.0.1:8000/dummy_web.html)
   intervalo_segundos = 3
   timeout_segundos = 5

   [notificaciones]
   habilitadas = true
   ```
2. En una primera terminal, arranca el servidor HTTP:
   ```bash
   cd dummy_web
   python3 dummy_web_http_local_server.py
   ```

### 3. Desplegar el daemon (`Install_scrapingd.py`)
En una segunda terminal, con tu usuario normal (**sin `sudo`**, para mantener el acceso al bus D-Bus de tu escritorio), ejecuta el instalador:

```bash
cd scrapingd
python3 Install_scrapingd.py
```

El script valida que no se ejecute como `root`, prepara `~/scrapingd/`, crea el entorno virtual, ajusta el *shebang* (`#!`) y permisos (`0750`), registra la unidad `scrapingd.service` en `systemd --user` y arranca el servicio.

---

## Comprobación Funcional

1. **Verificar el estado del servicio:**
   ```bash
   systemctl --user status scrapingd.service --no-pager
   ```
   Debe mostrarse como `active (running)` junto con el `Main PID` del proceso nieto.

2. **Monitorizar el log en tiempo real:**
   ```bash
   tail -f ~/scrapingd/scrapingd.log
   ```
   En el arranque registra el precio base (`499.90 EUR`) y dispara la notificación inicial en el escritorio.

3. **Simular una variación de precio:**
   Modifica el precio dentro de `dummy_web/dummy_web.html` desde otra terminal:
   ```bash
   sed -i 's/499.90/399.00/' dummy_web/dummy_web.html
   ```
   En un máximo de 3 segundos, el daemon detectará la diferencia (`499.90 EUR -> 399.00 EUR (-100.90 EUR)`), la escribirá en `scrapingd.log` y mostrará una notificación emergente en pantalla.

---

## Auditoría de Propiedades del Sistema (Evaluación)

Comandos para comprobar a nivel de kernel el funcionamiento interno del daemon:

| Propiedad | Comando de comprobación | Resultado esperado |
| :--- | :--- | :--- |
| **Desvinculación POSIX** | `ps -eo pid,ppid,pgid,sid,tty,args \| grep scrapingd.py` | Columna `TTY` en **`?`**, `PPID = 1` (o gestor `--user`) y `PID != SID`. |
| **Descriptores aislados** | `ls -l /proc/$(pgrep -f "scrapingd.py start")/fd` | `0`, `1` y `2` apuntando a `/dev/null`; `3` al `.pid` y `4` al `.log`. |
| **Bloqueo en kernel (`flock`)** | `lslocks \| grep scrapingd.pid` | Muestra el bloqueo `FLOCK WRITE` activo sobre el archivo PID. |
| **Control de instancia única** | `~/scrapingd/scrapingd.py start` | Aborta con código `1` indicando que otra instancia mantiene el bloqueo. |
| **Recarga en caliente (`SIGHUP`)** | `systemctl --user reload scrapingd.service` | Aplica cambios editados en `~/scrapingd/config.ini` sin alterar el `PID`. |
| **Apagado limpio (`SIGTERM`)** | `systemctl --user stop scrapingd.service` | Libera el lock, borra el `.pid` y registra el cierre ordenado en el log. |
| **Autorrecuperación (`systemd`)** | `kill -9 $(pgrep -f "scrapingd.py start") && sleep 6` | El kernel libera el `flock` huérfano y `systemd` relanza el servicio a los 5s. |
