# Pizarra en vivo

App web (PWA) con los partidos del día de las ligas de primera división, copas y supercopas de todo el mundo que publica ESPN (126 competiciones, con filtros por fecha, tipo, región y competición): marcador en vivo, probabilidades (resultado, goles, ambos marcan, hándicap, córners, tarjetas, faltas) y tiros por jugador.

## Cómo funciona

- `index.html` es toda la app. Lee `data/ligas.json` cada 2 minutos mientras está abierta.
- `scripts/actualizar_espn.py` lee los datos y escribe `data/`. Guarda en `data/historial/` los días ya jugados para no volver a pedirlos.
- `scripts/competiciones.py` es la lista de competiciones (nombre, tipo, región y orden). Para agregar una basta con su código e id de ESPN.
- `.github/workflows/actualizar-datos.yml` corre el script cada 15 minutos (de 5 a. m. a 7 p. m. hora de Bogotá, y cada hora en la noche) y guarda los cambios.
- `.github/workflows/publicar.yml` publica la app en GitHub Pages después de cada cambio.
- `manifest.webmanifest`, `sw.js` e `icons/` la hacen instalable y son lo que necesita el paso a Android.

## Puesta en marcha (una sola vez)

1. Sube estos archivos a la rama `main` de un repositorio de GitHub.
2. En el repositorio: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. En **Settings → Actions → General → Workflow permissions**, elige **Read and write permissions**.
4. En la pestaña **Actions**, abre «Actualizar datos» y pulsa **Run workflow** para la primera carga.
5. La app queda en `https://<tu-usuario>.github.io/<repositorio>/`.

GitHub puede retrasar unos minutos las ejecuciones programadas en horas de mucho tráfico. En un repositorio público los minutos de Actions son gratis. Si no hay commits en 60 días, GitHub pausa las tareas programadas y hay que reactivarlas en Actions.

## Antes de publicar en la Play Store

- **Fuente de datos:** `scripts/actualizar_apifootball.py` usa API-Football (api-sports.io), con licencia. Se activa al guardar la clave como secreto `API_FOOTBALL_KEY` en **Settings → Secrets and variables → Actions**. Sin ese secreto el flujo usa `scripts/actualizar_espn.py`, que lee la API pública de ESPN: no es oficial ni sirve para publicar.
- **Cupo:** el plan gratis de API-Football (100 consultas al día) no alcanza para actualizar cada 15 minutos. Con API-Football la app muestra solo 14 competiciones: para tener todas hay que agregar sus ids en ese script. El plan Pro (7.500 al día) sí. La primera corrida completa el historial de córners, faltas y tarjetas poco a poco (máximo 120 partidos por corrida) y lo guarda en `data/af-cache/`.
- **Cuotas:** con API-Football la app no muestra cuotas de casas de apuestas.
- **Apuestas:** la app no enlaza casas de apuestas. Preséntala como app de estadísticas para que Google no la clasifique como app de apuestas.
