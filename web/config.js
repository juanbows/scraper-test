// Configuracion publica de la web. La clave publishable esta pensada para ir en el navegador:
// la web es de acceso abierto (sin inicio de sesion): con ella se puede LEER el esquema precios, nunca escribir (RLS).
export const CONFIG = {
  supabaseUrl: 'https://wpjxfiaimpdsyarsxzzu.supabase.co',
  supabaseKey: 'sb_publishable_TutUBdZbq2RNpqjn1S_Hug_5H14Df6h',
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
