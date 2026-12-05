# `scrapingd` — Daemon POSIX de Monitorización de Precios con Notificaciones D-Bus

Servicio en segundo plano (*daemon*) desarrollado íntegramente con la biblioteca estándar de Python para sistemas Linux. Monitoriza de forma periódica el precio de un producto servido por un servidor HTTP local reproducible, detecta variaciones respecto al último valor registrado y envía notificaciones gráficas de escritorio a través del bus de sesión **D-Bus**, integrándose con **`systemd --user`** para la gestión de su ciclo de vida y autorrecuperación.

---

## 1. Arquitectura y Estructura de Directorios

El repositorio de trabajo (`daemon/`) desacopla el entorno web de pruebas (`dummy_web/`) del código del servicio y su automatización de despliegue (`scrapingd/`):

```text
daemon/
├── dummy_web/
│   ├── config.ini                      # Plantilla de configuración inicial (URL, intervalo, timeout)
│   ├── dummy_web.html                  # Página HTML editable en tiempo real para simular cambios
│   └── dummy_web_http_local_server.py  # Servidor HTTP local aislado vinculado a 127.0.0.1
└── scrapingd/
    ├── scrapingd.py                    # Código fuente del daemon (POSIX, parser SAX, señales, D-Bus)
    └── Install_scrapingd.py            # Script de instalación automatizada en espacio de usuario
```

### Separación entre directorio de desarrollo y directorio de ejecución
* **Entorno fuente (`daemon/`):** Contiene los archivos originales y la plantilla `dummy_web/config.ini`.
* **Entorno desplegado (`~/scrapingd/` y `~/.config/systemd/user/`):** Al ejecutar `Install_scrapingd.py`, se crea una instalación autónoma en `~/scrapingd/` con su propio entorno virtual (`venv`), copia de `scrapingd.py` y su archivo activo `~/scrapingd/config.ini`, registrando el servicio en el gestor de usuario de `systemd`.

### Decisión de diseño: Unidad de usuario (`systemd --user`) frente a `root`
Para que un daemon desvinculado de la terminal (`TTY = ?`) pueda mostrar notificaciones emergentes en pantalla mediante `notify-send`, necesita conectarse al *Unix Domain Socket* `/run/user/<UID>/bus` (`org.freedesktop.Notifications`). El kernel verifica las credenciales del proceso mediante `SCM_CREDENTIALS` y rechaza conexiones de otros UIDs. Por este motivo, tanto `Install_scrapingd.py` como `scrapingd.service` se ejecutan bajo el **UID del propio usuario** mediante `systemd --user`, evitando correr código de red con privilegios de superusuario y heredando de forma nativa `DBUS_SESSION_BUS_ADDRESS`.

---

## 2. Requisitos Previos

* **Sistema operativo:** Linux con `systemd` y sesión de escritorio activa (`XDG_RUNTIME_DIR` definido).
* **Intérprete:** Python 3.8 o superior (incorpora `from __future__ import annotations` para compatibilidad retroactiva de anotaciones de tipo `X | None`).
* **Cliente de notificaciones D-Bus:** Utilidad `notify-send` disponible en el sistema:
  ```bash
  # En Debian / Ubuntu:
  sudo apt install libnotify-bin
  ```

---

## 3. Guía de Despliegue y Puesta en Marcha

### Paso 1: Levantar el servidor web local reproducible (`dummy_web`)
Para realizar pruebas deterministas sin depender de páginas externas ni sufrir bloqueos, el servidor HTTP local se vincula exclusivamente a la interfaz de *loopback* (`127.0.0.1:8000`) y lee `dummy_web.html` desde disco en cada petición `GET`.

1. Comprueba el contenido de `daemon/dummy_web/dummy_web.html` (debe incluir el elemento `<span id="precio">`):
   ```html
   <!DOCTYPE html>
   <html lang="es">
   <head><meta charset="UTF-8"><title>Tienda de Prueba</title></head>
   <body>
       <h1>Servidor Rack 2U</h1>
       <p>Precio actual: <span id="precio">499.90</span> EUR</p>
   </body>
   </html>
   ```
2. Verifica que `daemon/dummy_web/config.ini` apunta a dicha ruta:
   ```ini
   [scraper]
   url = [http://127.0.0.1:8000/dummy_web.html](http://127.0.0.1:8000/dummy_web.html)
   intervalo_segundos = 3
   timeout_segundos = 5

   [notificaciones]
   habilitadas = true
   ```
3. En una primera terminal, arranca el servidor HTTP desde su carpeta:
   ```bash
   cd daemon/dummy_web
   python3 dummy_web_http_local_server.py
   ```

### Paso 2: Ejecutar el instalador automatizado (`Install_scrapingd.py`)
En una segunda terminal (con tu usuario normal, **sin `sudo`**), sitúate en `daemon/scrapingd` y lanza el instalador:

```bash
cd daemon/scrapingd
python3 Install_scrapingd.py
```

El instalador ejecuta de forma secuencial las siguientes fases:
1. Comprueba que el proceso no corre como `root` (`os.geteuid() != 0`) y valida la variable de sesión `XDG_RUNTIME_DIR`.
2. Crea el directorio de despliegue `~/scrapingd/` y copia `scrapingd.py` junto con `../dummy_web/config.ini` (si `~/scrapingd/config.ini` ya existe de un despliegue anterior, lo respeta para no perder cambios personalizados).
3. Crea un entorno virtual aislado en `~/scrapingd/venv/`, actualiza el *shebang* (`#!`) de `~/scrapingd/scrapingd.py` al intérprete del `venv` y asigna permisos `0750`.
4. Genera la unidad `~/.config/systemd/user/scrapingd.service` configurada con `Type=forking`, `RuntimeDirectory=scrapingd` y `PIDFile=%t/scrapingd/scrapingd.pid`.
5. Ejecuta `systemctl --user daemon-reload`, habilita el servicio y lo arranca.

---

## 4. Comprobación Funcional (Scraping y Alertas D-Bus)

1. **Verificar el estado del servicio en `systemd`:**
   ```bash
   systemctl --user status scrapingd.service --no-pager
   ```
   El servicio debe aparecer como `active (running)` mostrando el `Main PID` del proceso nieto demonizado.

2. **Observar el registro de actividad en tiempo real:**
   ```bash
   tail -f ~/scrapingd/scrapingd.log
   ```
   En el arranque registra el precio base (`499.90 EUR`) y dispara la notificación de inicio en tu escritorio.

3. **Provocar una mutación de precio en `dummy_web.html`:**
   Modifica el valor dentro de `daemon/dummy_web/dummy_web.html` desde otra consola:
   ```bash
   sed -i 's/499.90/399.00/' daemon/dummy_web/dummy_web.html
   ```
   En un máximo de `intervalo_segundos` (3 segundos por defecto):
   * La máquina de estados (`HTMLParser`) extrae el nuevo precio en flujo sin construir un árbol DOM en memoria.
   * Se escribe en `~/scrapingd/scrapingd.log` la variación exacta (`499.90 EUR -> 399.00 EUR (-100.90 EUR)`).
   * Se muestra en pantalla una notificación emergente con urgencia `critical` al tratarse de una bajada de precio (urgencia `normal` si sube).

---

## 5. Verificación de Propiedades de Sistemas Operativos

Los siguientes comandos permiten auditar a nivel de kernel los mecanismos implementados en `scrapingd.py`:

### 5.1. Anatomía POSIX del Daemon (`fork`, `setsid`, `chdir`, `umask`)
El arranque ejecuta la secuencia POSIX de **doble `fork()`** con **`os.setsid()`** intermedia:
* El **primer `fork()`** devuelve el control a `systemd` y garantiza que el proceso hijo no sea líder de su grupo (`PID != PGID`).
* **`os.setsid()`** crea una nueva sesión y desvincula la terminal controladora (`TTY = ?`).
* El **segundo `fork()`** asegura que el proceso nieto definitivo no sea líder de sesión (`PID != SID`), impidiendo que el kernel pueda reasignarle una terminal si abre un dispositivo `/dev/tty*` en el futuro.
* **`os.chdir("/")`** y **`os.umask(0)`** evitan bloquear el desmontaje del sistema de archivos del usuario y fijan una máscara limpia.

**Comprobación:**
```bash
ps -eo pid,ppid,pgid,sid,tty,args | grep scrapingd.py
```
*Resultado esperado:* Columna `TTY` marcada como **`?`**, `PPID` igual a `1` (o al gestor `systemd --user`) y `PID != SID`.

### 5.2. Aislamiento de Descriptores de Archivo (`dup2` a `/dev/null`)
Se vacían los *buffers* de usuario y se redirigen los descriptores estándar `0` (`stdin`), `1` (`stdout`) y `2` (`stderr`) hacia `/dev/null` mediante `os.dup2()`. Esto evita que el kernel reutilice los descriptores `0-2` al abrir sockets TCP en `urllib.request.urlopen()`.

**Comprobación:**
```bash
ls -l /proc/$(pgrep -f "scrapingd.py start")/fd
```
*Resultado esperado:*
```text
0 -> /dev/null
1 -> /dev/null
2 -> /dev/null
3 -> /run/user/1000/scrapingd/scrapingd.pid
4 -> /home/upm/scrapingd/scrapingd.log
```

### 5.3. Exclusión Mutua Atómica con `fcntl.flock(2)`
Para evitar condiciones de carrera (*TOCTOU*) al comprobar el archivo `.pid` o bloqueos permanentes tras un cierre abrupto (`SIGKILL`), el daemon mantiene abierto el descriptor del archivo PID (`fd 3`) y aplica un bloqueo exclusivo no bloqueante (`LOCK_EX | LOCK_NB`) directamente en la tabla de archivos del kernel.

**Comprobación del bloqueo activo en el kernel:**
```bash
lslocks | grep scrapingd.pid
```
**Prueba de rechazo ante intento de segunda instancia:**
```bash
~/scrapingd/scrapingd.py start
# Salida esperada en stderr (código de salida 1):
# Error: otra instancia ya mantiene el bloqueo sobre /run/user/1000/scrapingd/scrapingd.pid
```

### 5.4. Manejo de Señales (`SIGHUP`, `SIGTERM`) y Espera Interrumpible
Para evitar la latencia de `time.sleep()` (que desde Python 3.5 reinicia la *syscall* `clock_nanosleep` tras una señal según PEP 475), el bucle principal espera sobre `threading.Event().wait(timeout=self.intervalo)`. Los manejadores de señal activan el evento, despertando el hilo en microsegundos:

* **Recarga de configuración en caliente (`SIGHUP`) sin perder el PID:**
  1. Modifica `intervalo_segundos = 1` en el archivo activo **`~/scrapingd/config.ini`**.
  2. Envía `SIGHUP` a través de `systemd`:
     ```bash
     systemctl --user reload scrapingd.service
     ```
  3. Verifica en `~/scrapingd/scrapingd.log` que el nuevo intervalo entra en vigor conservando exactamente el mismo `PID`.

* **Apagado controlado (`SIGTERM`):**
  ```bash
  systemctl --user stop scrapingd.service
  ```
  El proceso finaliza su iteración actual, libera el bloqueo `flock` y elimina el `.pid` mediante `atexit`, registrando `"Apagado limpio completado tras recibir SIGTERM."`.

### 5.5. Tolerancia a Fallos y Autorrecuperación (`systemd`)
La unidad especifica `Restart=on-failure` y `RestartSec=5`. Si se fuerza la caída inmediata del proceso con una señal no capturable (`SIGKILL`):

```bash
kill -9 $(pgrep -f "scrapingd.py start")
sleep 6
systemctl --user status scrapingd.service --no-pager
```
El kernel cierra automáticamente el descriptor `fd 3` liberando el lock huérfano, y `systemd --user` levanta una instancia nueva a los 5 segundos.
