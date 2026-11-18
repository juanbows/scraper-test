# Logos

Todos tienen fondo transparente y van directamente sobre el encabezado, sin recuadro.

| Archivo | Se usa en | Cómo se hizo |
|---|---|---|
| `logo-henkel.png` | Modo claro y oscuro | Logo oficial (PNG 596×335), recortado al borde del óvalo. El blanco se volvió transparente, también el interior del óvalo. |
| `logo-eficacia.png` | Modo claro | Logo oficial para fondo claro (JPEG 738×249), recortado al borde. Al símbolo solo se le quitó el blanco de afuera: sus anillos y el brillo de la esfera se conservan. Del texto se quitó todo el blanco, incluido el hueco de las letras. |
| `logo-eficacia-oscuro.png` | Modo oscuro | El mismo, con la palabra "eficacia" en blanco para que se lea sobre fondo oscuro. El símbolo azul no cambia. |

**Configuración**
- Las rutas están en `web/config.js`: `logos.henkel`, `logos.eficacia` y `logos.eficaciaOscuro`. La web elige sola la versión según el modo claro u oscuro del equipo.
- Las alturas están en `styles.css`: Henkel 36 px (`.logo-henkel`) y Eficacia 26 px (`.logo-eficacia`). Son distintas para que los dos logos pesen lo mismo a la vista.

**Para cambiar un logo**
1. Usar un archivo con fondo transparente, o quitarle el fondo.
2. Recortarlo justo al borde, porque con margen se ve más pequeño que el otro.
3. Si tiene partes negras, preparar también una versión para modo oscuro.
4. Actualizar las rutas en `web/config.js`.

**Originales**: los archivos tal como se entregaron están en `originales/` (`logo-henkel-original.png` y `logo-eficacia-claro-original.jpeg`). Las versiones de arriba se generaron a partir de ellos.
