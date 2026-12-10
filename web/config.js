// Configuracion de la web. Los datos salen de la base local (data/web.duckdb) que sirve servir.py.
export const CONFIG = {
  schema: 'precios',
  // Revisar si hay una captura nueva cada 5 minutos.
  refreshMinutes: 5,
  logos: {
    eficacia: 'assets/logo-eficacia.png',
    // Version para modo oscuro (texto en blanco). Se usa sola segun el tema del equipo.
    eficaciaOscuro: 'assets/logo-eficacia-oscuro.png',
    henkel: 'assets/logo-henkel.png',
  },
};
