# OpenHub

Un centro de descubrimiento y gestor de paquetes con interfaz de usuario de terminal (TUI) y enfoque en el teclado para herramientas, habilidades y agentes de codificación con IA.

Construido con Python, Textual y SQLite — sin necesidad de configuración inicial.

---

## Requisitos y Soporte de Plataforma

* **Python**: 3.10+
* **Sistemas Operativos**: Linux, macOS, Windows (PowerShell / Windows Terminal)

---

## Ecosistema y Compatibilidad con Agentes de IA

OpenHub exporta herramientas utilizando el **Universal Open Agent Skills Standard** (`SKILL.md`), lo que hace que las herramientas exportadas sean utilizables instantáneamente en los asistentes de codificación e IDEs de IA modernos:

| Herramienta de IA / IDE de Agente | Soportado | Ruta de Integración de Exportación |
| :--- | :---: | :--- |
| **OpenCode** | Sí | `./.opencode/skills/` & `~/.config/opencode/` |
| **Claude Code / Desktop** | Sí | `./.agents/skills/` & `~/.agents/skills/` |
| **Cursor Editor** | Sí | `./.agents/skills/` |
| **Windsurf / Cascade** | Sí | `./.agents/skills/` |
| **Roo Code / Cline** | Sí | `./.agents/skills/` |
| **AutoGen / CrewAI** | Sí | Formato estándar `SKILL.md` |

---

## Inicio Rápido

### Instalar vía pipx (Recomendado)
```bash
pipx install openhub-tui
openhub
```

### Instalar vía pip
```bash
pip install openhub-tui
openhub
```

### Desarrollo Local
```bash
git clone https://github.com/24KaratAu/openhub.git
cd openhub
pip install -e .
openhub
```

---

## Características y Arquitectura

1. **Catálogo Centrado en el Dashboard**: Muestra paneles de catálogo analizables con repositorios en tendencia, lanzamientos recientes, utilidades de rápido crecimiento y joyas ocultas.
2. **Búsqueda Difusa Basada en Intenciones**: Al presionar `/` o `S` se abre un menú desplegable de comandos estilo Spotlight. La coincidencia tolerante a errores se ejecuta localmente usando `rapidfuzz` a través de nombres, descripciones, temas y casos de uso.
3. **Colecciones Curadas**: Explore flujos de trabajo seleccionados como "AI Engineer Starter Pack", "Claude Desktop Servers", "Cursor Editor Skills" o "Python Toolkit".
4. **Tarjetas de Metadatos Analizables**: Los elementos del repositorio se renderizan con calificaciones de calidad visuales (`★★★★★`), etiquetas de lenguaje y niveles de dificultad.
5. **Arranque Instantáneo y Sincronización en Segundo Plano**: Arranca instantáneamente (< 100ms) desde la caché local de SQLite mientras los datos frescos de GitHub se sincronizan silenciosamente en hilos de fondo.
6. **Instalación de Habilidades**: Presione `Enter` en un repositorio para instalar cualquier habilidad que contenga, con todos sus archivos, en `~/.claude/skills/` y `~/.agents/skills/`. Si el repositorio no tiene ninguna, presione `E` para exportar su README como instrucciones `SKILL.md` a `./.agents/skills/` y `./.opencode/skills/`.
7. **Log de Historial de Actividad**: Registra todas las acciones (Instalado, Actualizado, Exportado, Fallido, Eliminado) en una base de datos local SQLite persistente.
8. **Actualización de Habilidades Instaladas**: La vista de Instalados lee el `SKILL.md` de cada habilidad (`version`, `repository`) y muestra si hay una versión más reciente en GitHub. Presione `U` en la página de detalles de una habilidad para actualizar todas sus copias instaladas; la versión anterior se respalda en `~/.cache/opencode-hub/backups/` y se restaura automáticamente si la actualización falla.
9. **Plugins de Claude Code**: Instale plugins desde cualquier repositorio de GitHub con un `.claude-plugin/marketplace.json` y luego actualícelos, actívelos, desactívelos o desinstálelos desde la vista de Instalados. La búsqueda también incluye todos los marketplaces que Claude Code conoce. OpenHub ejecuta los comandos `claude plugin` por usted, por lo que Claude Code debe estar instalado.
10. **Aviso de Actualización**: Al iniciar, OpenHub consulta PyPI y le avisa cuando hay una versión más reciente.

### Límites de GitHub

OpenHub funciona sin una cuenta de GitHub, pero las solicitudes anónimas están limitadas a 60 por hora y 10 búsquedas por minuto. Para aumentarlo a 5.000 por hora y 30 búsquedas por minuto, configure un token (basta con un token de acceso de solo lectura a repositorios públicos):

```bash
export GITHUB_TOKEN=<su-token>   # GH_TOKEN también funciona
```

---

## Documentación Técnica y Heurísticas

OpenHub se basa en algoritmos deterministas en lugar de métricas subjetivas para calificar la calidad, clasificar los niveles de dificultad y curar las secciones.

Lea la documentación técnica completa en [HOW_IT_WORKS.md](https://github.com/24KaratAu/openhub/blob/main/HOW_IT_WORKS.md).

---

## Atajos de Teclado

| Atajo | Acción |
| :--- | :--- |
| **`H`** | Navegar al Dashboard de Inicio |
| **`B`** | Explorar por Casos de Uso |
| **`C`** | Explorar Colecciones Curadas |
| **`S`** / **`/`** | Alternar paleta de Búsqueda Spotlight |
| **`I`** | Ver paquetes Instalados |
| **`E`** | Exportar Habilidad directamente (`SKILL.md` y definición de Agente) |
| **`U`** | Actualizar una habilidad instalada (en Detalles) o un plugin de Claude Code (desde Instalados) |
| **`T`** / **`X`** | Activar o desactivar / desinstalar un plugin de Claude Code (desde Instalados) |
| **`L`** | Ver logs del Historial de Operaciones |
| **`R`** | Refrescar caché y sincronizar repositorios |
| **`F`** | Ciclar filtros de tipo de implementación (en modo Explorar) |
| **`Enter`** | Mostrar detalles / Instalar una habilidad o plugin del repositorio |
| **`Esc`** | Salir de detalles / Cancelar modal / Cerrar Búsqueda |
| **`Q`** | Salir de la aplicación |

---

## Estructura del Código Base

```
openhub/
│
├── README.md               # Guía de inicio rápido, requisitos del sistema y documentación
├── HOW_IT_WORKS.md          # Documentación del motor técnico y puntuación
├── pyproject.toml          # Configuración del paquete y punto de entrada de la CLI de openhub
├── install.sh              # Script instalador de shell
├── run.py                  # Script ejecutor independiente
├── requirements.txt        # Dependencias del paquete (textual, httpx, rapidfuzz)
├── .github/
│   └── workflows/
│       ├── ci.yml          # Flujo de trabajo de pruebas automatizadas en PRs
│       └── release.yml     # Flujo de trabajo de lanzamiento automatizado de GitHub
│
└── app/
    ├── __init__.py
    ├── main.py             # Orquestador principal de la aplicación y bucle de trabajador de fondo
    ├── cache.py            # Gestor de conexión de base de datos SQLite
    ├── client.py           # Cliente de API de GitHub y almacenamiento en caché
    ├── classifier.py       # Clasificación heurística y algoritmos de Puntuación de Calidad
    ├── exporter.py         # Exportador universal de SKILL.md y Agentes
    ├── installer.py        # Subproceso ejecutor de instalación asíncrona
    │
    ├── screens/            # Vistas de pantalla de la UI
    │   ├── home.py         # Vista del Dashboard de Inicio
    │   ├── browse.py       # Vista de lista de exploración por casos de uso
    │   ├── collections.py  # Vista de Listas Curadas
    │   ├── search.py       # Vista de menú desplegable superpuesta de Spotlight
    │   ├── details.py      # Vista previa de readme en Markdown y superposiciones de confirmación de Instalación
    │   └── history.py      # Vista del log de actividad de operaciones
    │
    └── widgets.py          # Elementos personalizados de diseño de tarjeta analizable
```
