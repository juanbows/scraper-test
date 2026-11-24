// Monitor de precios: lee las bases de Supabase (esquema `precios` = Homecenter/Sodimac, `easy` = Easy) sin inicio de sesion.
import { createClient } from 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm';
import { CONFIG } from './config.js';

const supabase = createClient(CONFIG.supabaseUrl, CONFIG.supabaseKey, {
  auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false },
});
const db = supabase.schema(CONFIG.schema);  // Homecenter (Sodimac): informe, descargas y sus precios

// Cada tienda tiene su base aparte (su esquema) y su pestana de precios.
const SOURCES = {
  sodimac: { schema: 'precios', tienda: 'Homecenter (Sodimac)', titulo: 'Precios Sodimac', view: 'view-precios', verEn: 'Ver en Homecenter', archivo: 'sodimac' },
  easy: { schema: 'easy', tienda: 'Easy', titulo: 'Precios Easy', view: 'view-precios-easy', verEn: 'Ver en Easy', archivo: 'easy' },
};
const PRICE_COLUMNS = 'producto_id, id_externo, nombre, contenido, url, marca, proveedor, grupo, segmento, categoria, precio_normal, precio_venta, precio_cmr, descuento_efectivo_pct, en_oferta, hay_promo_cantidad, promociones, eventos, oferta_vigente_hasta, precio_unidad, unidad_medida, stock_estado, variacion_precio_normal_pct, variacion_precio_venta_pct, es_nuevo, fecha, ean';
const newPriceState = () => ({ rows: [], latest: null, loaded: false, filters: { q: '', grupo: 'Henkel', marca: '', segmento: '', soloPromo: false }, sort: { key: 'segmento', dir: 1 } });

const state = {
  corridas: [],          // v_corrida, mas reciente primero
  informes: [],          // informe, con indicadores
  latest: null,          // ultima corrida de Homecenter
  prices: { sodimac: newPriceState(), easy: newPriceState() },
  selectedInforme: 'auto',
  informeCache: new Map(),
  timer: null,
};

// ---------------------------------------------------------------- utilidades

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? '' : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

const SVG_NS = 'http://www.w3.org/2000/svg';
function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) if (value != null) el.setAttribute(key, String(value));
  for (const child of children.flat()) if (child != null) el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  return el;
}

function icon(name) {
  const paths = {
    download: ['M12 3v12', 'M7 10l5 5 5-5', 'M5 21h14'],
    close: ['M6 6l12 12', 'M18 6L6 18'],
    alert: ['M12 3l10 18H2L12 3z', 'M12 10v5', 'M12 18v.01'],
    external: ['M14 4h6v6', 'M20 4l-9 9', 'M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'],
  };
  return s('svg', { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' },
    paths[name].map((d) => s('path', { d })));
}

const COP = new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 });
const COP1 = new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 1 });
const NUM1 = new Intl.NumberFormat('es-CO', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const INT = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 0 });
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const money = (v) => (isNum(+v) && v !== null ? COP.format(+v) : '–');
const pct = (v) => (v != null && isNum(+v) ? `${NUM1.format(+v)} %` : '–');
function signed(v, suffix = ' %', decimals = 1) {
  if (v == null || !isNum(+v)) return '–';
  const n = +v;
  const text = new Intl.NumberFormat('es-CO', { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(Math.abs(n));
  return `${n > 0 ? '+' : n < 0 ? '−' : ''}${text}${suffix}`;
}
const UNITS = { MILILITRO: 'ml', GRAMO: 'g', UNIDAD: 'und', KILOGRAMO: 'kg', LITRO: 'l', METRO: 'm' };
function unitPrice(value, unit) {
  if (value == null) return '–';
  const n = +value;
  return `${n < 100 ? COP1.format(n) : COP.format(n)}/${UNITS[unit] || (unit || '').toLowerCase()}`;
}
function parseDay(text) {
  const [y, m, d] = String(text).slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d);
}
const fmtShort = (text) => (text ? new Intl.DateTimeFormat('es-CO', { day: 'numeric', month: 'short' }).format(parseDay(text)).replace('.', '') : '–');
const fmtMedium = (text) => (text ? new Intl.DateTimeFormat('es-CO', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }).format(parseDay(text)).replaceAll('.', '') : '–');
const fmtLong = (text) => (text ? new Intl.DateTimeFormat('es-CO', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }).format(parseDay(text)) : '–');
// Las marcas de tiempo llegan en UTC: siempre se muestran en hora de Colombia.
const TZ = 'America/Bogota';
const fmtTime = (date) => new Intl.DateTimeFormat('es-CO', { hour: 'numeric', minute: '2-digit', timeZone: TZ }).format(date);
const fmtTsShort = (ts) => (ts ? new Intl.DateTimeFormat('es-CO', { day: 'numeric', month: 'short', timeZone: TZ }).format(new Date(ts)).replace('.', '') : '–');
const tsLocal = (ts) => (ts ? new Intl.DateTimeFormat('sv-SE', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(new Date(ts)) : null);
const TS_KEYS = new Set(['oferta_vigente_hasta', 'vigente_desde', 'vigente_hasta']);
// Solo se enlazan las tiendas monitoreadas.
const SAFE_HOSTS = ['https://www.homecenter.com.co/', 'https://www.easy.com.co/'];
const safeUrl = (url) => (typeof url === 'string' && SAFE_HOSTS.some((host) => url.startsWith(host)) ? url : null);

function toast(message) {
  const root = document.getElementById('toast-root');
  root.replaceChildren(h('div', { class: 'toast' }, message));
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => root.replaceChildren(), 6000);
}

async function fetchAll(makeQuery) {
  const size = 1000;
  const rows = [];
  for (let from = 0; ; from += size) {
    const { data, error } = await makeQuery().range(from, from + size - 1);
    if (error) throw error;
    rows.push(...data);
    if (data.length < size) return rows;
  }
}

async function query(builder) {
  const { data, error } = await builder;
  if (error) throw error;
  return data;
}

// ---------------------------------------------------------------- logos

// Logos sin fondo, directamente sobre el encabezado. Cada uno tiene su altura para que pesen lo mismo a la vista
// (el ovalo de Henkel es compacto; la palabra "eficacia" es alargada). En modo oscuro, Eficacia usa su version con texto blanco.
function renderLogos() {
  const entries = [
    ['Henkel', CONFIG.logos.henkel, CONFIG.logos.henkelOscuro, 'logo-henkel'],
    ['Eficacia', CONFIG.logos.eficacia, CONFIG.logos.eficaciaOscuro, 'logo-eficacia'],
  ];
  document.querySelectorAll('[data-logos]').forEach((slot) => {
    const bar = h('span', { class: 'brand-bar' });
    entries.forEach(([name, src, darkSrc, cls], index) => {
      if (index) bar.append(h('span', { class: 'brand-sep', 'aria-hidden': 'true' }));
      const img = h('img', { src, alt: name, class: cls });
      const picture = h('picture', {}, darkSrc ? h('source', { srcset: darkSrc, media: '(prefers-color-scheme: dark)' }) : null, img);
      img.addEventListener('error', () => picture.replaceWith(h('span', { class: 'logo-fallback' }, name)), { once: true });
      bar.append(picture);
    });
    slot.replaceChildren(bar);
  });
}

// ---------------------------------------------------------------- grafico de lineas

function lineChart(container, { dates, series, format, axisFormat = format, zeroBased = false, height = 260, label }) {
  const legend = series.length > 1
    ? h('div', { class: 'legend' }, series.map((item) => h('span', {}, h('i', { class: 'line-key', style: `background:${item.color}` }), item.name)))
    : null;
  const holder = h('div', { class: 'chart' });
  container.replaceChildren(...[legend, holder].filter(Boolean));
  let activeIndex = dates.length - 1;

  const draw = () => {
    const width = Math.max(holder.clientWidth, 280);
    const margin = { top: 12, right: 76, bottom: 30, left: 76 };
    const plotW = width - margin.left - margin.right;
    const plotH = height - margin.top - margin.bottom;
    const times = dates.map((d) => parseDay(d).getTime());
    const t0 = Math.min(...times);
    const t1 = Math.max(...times);
    const x = (i) => margin.left + (t1 === t0 ? plotW / 2 : ((times[i] - t0) / (t1 - t0)) * plotW);
    const values = series.flatMap((item) => item.values).filter((v) => v != null).map(Number);
    let lo = zeroBased ? 0 : Math.min(...values);
    let hi = Math.max(...values);
    if (!values.length) { lo = 0; hi = 1; }
    if (hi === lo) { hi += Math.abs(hi) * 0.1 || 1; lo = zeroBased ? 0 : lo - Math.abs(lo) * 0.1; }
    const rawStep = (hi - lo) / 4;
    const mag = 10 ** Math.floor(Math.log10(rawStep));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((m) => m >= rawStep) || rawStep;
    const yMin = zeroBased ? 0 : Math.floor(lo / step) * step;
    const yMax = Math.ceil(hi / step) * step + (zeroBased ? 0 : 0);
    const y = (v) => margin.top + plotH - ((v - yMin) / (yMax - yMin || 1)) * plotH;

    const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img', 'aria-label': label, tabindex: 0 });
    for (let v = yMin; v <= yMax + step / 2; v += step) {
      const yy = y(v);
      svg.append(s('line', { x1: margin.left, x2: width - margin.right, y1: yy, y2: yy, stroke: 'var(--grid)', 'stroke-width': 1 }));
      svg.append(s('text', { x: margin.left - 8, y: yy + 4, 'text-anchor': 'end', 'font-size': 11, fill: 'var(--ink-3)', style: 'font-variant-numeric: tabular-nums' }, axisFormat(v)));
    }
    svg.append(s('line', { x1: margin.left, x2: width - margin.right, y1: margin.top + plotH, y2: margin.top + plotH, stroke: 'var(--axis)', 'stroke-width': 1 }));
    const every = Math.ceil(dates.length / Math.max(1, Math.floor(plotW / 70)));
    dates.forEach((d, i) => {
      if (i % every && i !== dates.length - 1) return;
      svg.append(s('text', { x: x(i), y: height - 8, 'text-anchor': 'middle', 'font-size': 11, fill: 'var(--ink-3)' }, fmtShort(d)));
    });

    const ends = [];
    series.forEach((item) => {
      let d = '';
      item.values.forEach((v, i) => {
        if (v == null) return;
        const prev = i > 0 ? item.values[i - 1] : null;
        d += `${d && prev != null ? 'L' : 'M'}${x(i).toFixed(1)},${y(+v).toFixed(1)}`;
      });
      svg.append(s('path', { d, fill: 'none', stroke: item.color, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
      item.values.forEach((v, i) => {
        if (v != null) svg.append(s('circle', { cx: x(i), cy: y(+v), r: 4, fill: item.color, stroke: 'var(--surface)', 'stroke-width': 2 }));
      });
      const last = item.values.map((v, i) => [v, i]).filter(([v]) => v != null).pop();
      if (last) ends.push({ item, yy: y(+last[0]), xx: x(last[1]) });
    });
    // Etiqueta al final de cada linea solo si no choca con otra.
    ends.forEach((end, idx) => {
      const clash = ends.some((other, j) => j !== idx && Math.abs(other.yy - end.yy) < 14);
      if (series.length > 1 && clash) return;
      svg.append(s('text', { x: end.xx + 10, y: end.yy + 4, 'font-size': 12, fill: 'var(--ink)' }, series.length > 1 ? (end.item.short || end.item.name) : format(end.item.values.filter((v) => v != null).at(-1))));
    });

    const cross = s('line', { y1: margin.top, y2: margin.top + plotH, stroke: 'var(--axis)', 'stroke-width': 1, visibility: 'hidden' });
    svg.append(cross);
    const overlay = s('rect', { x: margin.left - 20, y: margin.top, width: plotW + 40, height: plotH, fill: 'transparent' });
    svg.append(overlay);
    const tip = h('div', { class: 'tooltip', hidden: true });

    const show = (index) => {
      activeIndex = index;
      const xx = x(index);
      cross.setAttribute('x1', xx);
      cross.setAttribute('x2', xx);
      cross.setAttribute('visibility', 'visible');
      tip.replaceChildren(
        h('div', { class: 't-date' }, fmtMedium(dates[index])),
        ...series.map((item) => h('div', { class: 't-row' },
          h('i', { class: 'line-key', style: `background:${item.color}` }),
          h('strong', {}, format(item.values[index])),
          h('span', {}, item.name))),
      );
      tip.hidden = false;
      const left = Math.min(Math.max(xx + 12, 0), width - 170);
      tip.style.left = `${left}px`;
      tip.style.top = `${margin.top}px`;
    };
    const hide = () => { cross.setAttribute('visibility', 'hidden'); tip.hidden = true; };
    const nearest = (clientX) => {
      const box = svg.getBoundingClientRect();
      const px = ((clientX - box.left) / box.width) * width;
      let best = 0;
      dates.forEach((_, i) => { if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i; });
      return best;
    };
    overlay.addEventListener('pointermove', (event) => show(nearest(event.clientX)));
    overlay.addEventListener('pointerleave', hide);
    svg.addEventListener('focus', () => show(activeIndex));
    svg.addEventListener('blur', hide);
    svg.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowLeft') { event.preventDefault(); show(Math.max(0, activeIndex - 1)); }
      if (event.key === 'ArrowRight') { event.preventDefault(); show(Math.min(dates.length - 1, activeIndex + 1)); }
    });
    holder.replaceChildren(svg, tip);
  };

  draw();
  // Solo se redibuja si cambia el ancho (el alto cambia al dibujar y no debe disparar otra vuelta).
  let frame;
  let lastWidth = holder.clientWidth;
  const observer = new ResizeObserver(() => {
    if (holder.clientWidth === lastWidth) return;
    lastWidth = holder.clientWidth;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(draw);
  });
  observer.observe(holder);
}

// ---------------------------------------------------------------- datos

async function loadAll() {
  const [corridas, informes] = await Promise.all([
    query(db.from('v_corrida').select('id, run_id, fecha, inicio, fin, estado, productos_henkel, productos_competencia, corrida_anterior_id, fecha_anterior, es_ultima').order('inicio', { ascending: false })),
    query(db.from('informe').select('id, corrida_id, corrida_anterior_id, asunto, subtitulo, indicadores, generado_en')),
    loadPrices('sodimac'),
  ]);
  const byCorrida = new Map(corridas.map((c) => [c.id, c]));
  state.corridas = corridas;
  state.latest = corridas.find((c) => c.es_ultima) || corridas[0] || null;
  state.informes = informes
    .filter((i) => byCorrida.has(i.corrida_id))
    .map((i) => ({ ...i, corrida: byCorrida.get(i.corrida_id), anterior: byCorrida.get(i.corrida_anterior_id) || null }))
    .sort((a, b) => (a.corrida.inicio < b.corrida.inicio ? 1 : -1));
}

// Precios actuales de una tienda (y su ultima captura).
async function loadPrices(key) {
  const source = SOURCES[key];
  const base = supabase.schema(source.schema);
  const [rows, latest] = await Promise.all([
    fetchAll(() => base.from('v_precio_actual').select(PRICE_COLUMNS).order('producto_id')),
    query(base.from('v_corrida').select('id, fecha, inicio').eq('es_ultima', true).limit(1)),
  ]);
  Object.assign(state.prices[key], { rows, latest: latest[0] || null, loaded: true });
}

async function informeDetail(informe) {
  if (state.informeCache.has(informe.id)) return state.informeCache.get(informe.id);
  const [hallazgos, novedades, segmentos] = await Promise.all([
    query(db.from('informe_hallazgo').select('orden, tema, texto').eq('informe_id', informe.id).order('orden')),
    query(db.from('novedad').select('id, grupo, tipo, antes, ahora, variacion_pct, detalle, producto(id, nombre, url, contenido, marca(nombre))').eq('informe_id', informe.id).order('id')),
    query(db.from('v_competencia_segmento').select('*').eq('corrida_id', informe.corrida_id).order('productos_competencia', { ascending: false })),
  ]);
  const detail = { hallazgos, novedades, segmentos };
  state.informeCache.set(informe.id, detail);
  return detail;
}

// Revisa si hay una captura nueva; si la hay, recarga todo y avisa.
async function checkForUpdates() {
  try {
    const rows = await query(db.from('v_corrida').select('id, fecha').eq('es_ultima', true).limit(1));
    const latestId = rows[0]?.id ?? null;
    if (latestId !== (state.latest?.id ?? null)) {
      await loadAll();
      renderAll();
      if (state.latest) toast(`Nueva captura disponible: ${fmtLong(state.latest.fecha)}`);
    }
    const easy = state.prices.easy;
    if (easy.loaded) {
      const last = await query(supabase.schema(SOURCES.easy.schema).from('v_corrida').select('id, fecha').eq('es_ultima', true).limit(1));
      if ((last[0]?.id ?? null) !== (easy.latest?.id ?? null)) {
        await loadPrices('easy');
        if (currentTab() === 'precios-easy') renderPrecios('easy');
        toast(`Nueva captura de Easy: ${fmtLong(last[0].fecha)}`);
      }
    }
  } catch (error) {
    console.error(error);
  }
}

// ---------------------------------------------------------------- informe (formato correo: una columna para leer por encima)

const TOPICS = ['Resumen', 'Ofertas', 'Precios', 'Competencia', 'Promociones por cantidad', 'Portafolio y stock'];

// Resalta cifras dentro del texto (precios, porcentajes, "3 de 4"). Todo se inserta como texto, nunca como HTML.
const FIGURES = /(\$\s?\d[\d.]*(?:,\d+)?(?:\/[a-záéíóú]+)?|[+\-−]?\d+(?:,\d+)?\s?%|\b\d+ de \d+\b)/g;
function richText(text) {
  return String(text).split(FIGURES).map((part, i) => (i % 2 ? h('strong', {}, part) : part));
}

// Los avisos de "descuento casi permanente" se agrupan en un solo punto.
const RECURRING = /^(.+?) tuvo descuento en (\d+) de (\d+) capturas de las últimas \d+ semanas: el descuento podría estar funcionando como precio habitual\.$/;
function topicLines(texts) {
  const recurring = texts.map((t) => t.match(RECURRING)).filter(Boolean);
  const lines = texts.filter((t) => !RECURRING.test(t)).map((t) => richText(t));
  if (recurring.length) {
    lines.push([
      h('strong', {}, `${recurring.length} ${recurring.length === 1 ? 'producto' : 'productos'}`),
      ` con descuento casi permanente (podría ser su precio habitual): ${recurring.map((m) => `${m[1]} (${m[2]} de ${m[3]})`).join(', ')}.`,
    ]);
  }
  return lines;
}

function currentInforme() {
  if (state.selectedInforme === 'auto') return state.informes[0] || null;
  return state.informes.find((i) => String(i.id) === String(state.selectedInforme)) || state.informes[0] || null;
}

function indicator(informe, name) {
  return informe?.indicadores?.filas?.find((row) => row.indicador === name) || {};
}

function mailSection(title, ...content) {
  return h('section', { class: 'mail-section' }, h('h3', {}, title), ...content);
}

async function renderInforme() {
  const view = document.getElementById('view-informe');
  const informe = currentInforme();
  if (!informe) {
    view.replaceChildren(h('div', { class: 'card loading-block' }, 'Todavía no hay informes publicados.'));
    return;
  }
  view.classList.add('is-refreshing');
  let detail;
  try {
    detail = await informeDetail(informe);
  } catch (error) {
    view.classList.remove('is-refreshing');
    view.replaceChildren(errorCard(error, renderInforme));
    return;
  }
  view.classList.remove('is-refreshing');

  const select = h('select', { class: 'select', id: 'informe-select', 'aria-label': 'Informe a mostrar' },
    h('option', { value: 'auto' }, 'Más reciente'),
    state.informes.map((i) => h('option', { value: i.id }, `Informe del ${fmtMedium(i.corrida.fecha)}`)));
  select.value = String(state.selectedInforme);
  select.addEventListener('change', () => { state.selectedInforme = select.value; renderInforme(); });

  const head = h('header', { class: 'mail-head' },
    h('div', {},
      h('h2', {}, `Informe semanal · ${fmtLong(informe.corrida.fecha)}`),
      h('p', {}, informe.anterior ? `Comparado con la captura del ${fmtLong(informe.anterior.fecha)}.` : 'Primera captura: todavía no hay una anterior para comparar.')),
    select);

  const alerts = detail.hallazgos.filter((x) => x.tema === 'Alerta')
    .map((x) => h('div', { class: 'alert mail-alert', role: 'note' }, icon('alert'), h('div', {}, h('strong', {}, 'Revisar: '), x.texto)));

  // Solo el texto, como el cuerpo del correo de antes: lo mas importante por tema.
  const groups = TOPICS.map((t) => [t, detail.hallazgos.filter((x) => x.tema === t).map((x) => x.texto)]).filter(([, texts]) => texts.length);
  const body = groups.length
    ? groups.map(([topic, texts]) => mailSection(topic, h('ul', { class: 'mail-list' }, topicLines(texts).map((line) => h('li', {}, line)))))
    : h('p', { class: 'muted mail-section' }, 'Sin hallazgos para esta captura.');

  const foot = h('footer', { class: 'mail-foot' },
    h('span', {}, 'Para el detalle de cualquier producto y su historial, usa Precios Sodimac o Precios Easy.'),
    h('button', { class: 'btn btn-primary', type: 'button', onclick: () => { location.hash = 'precios'; } }, 'Consultar precios'));

  view.replaceChildren(h('article', { class: 'mail' }, head, alerts, body, foot));
}

// ---------------------------------------------------------------- precios

const SORTERS = {
  nombre: (r) => (r.nombre || '').toLowerCase(),
  segmento: (r) => `${(r.segmento || '~').toLowerCase()}|${(r.nombre || '').toLowerCase()}`,
  precio_normal: (r) => r.precio_normal,
  precio_venta: (r) => r.precio_venta,
  descuento: (r) => r.descuento_efectivo_pct,
  variacion: (r) => r.variacion_precio_venta_pct,
  precio_unidad: (r) => r.precio_unidad,
};

function filteredPrices(key) {
  const ps = state.prices[key];
  const f = ps.filters;
  const q = f.q.trim().toLowerCase();
  const rows = ps.rows.filter((r) =>
    (f.grupo === 'Todos' || r.grupo === f.grupo)
    && (!f.marca || r.marca === f.marca)
    && (!f.segmento || r.segmento === f.segmento)
    && (!f.soloPromo || r.en_oferta || r.hay_promo_cantidad)
    && (!q || `${r.nombre} ${r.marca} ${r.contenido} ${r.ean || ''}`.toLowerCase().includes(q)));
  const sorter = SORTERS[ps.sort.key];
  return rows.sort((a, b) => {
    const va = sorter(a); const vb = sorter(b);
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    return (va < vb ? -1 : va > vb ? 1 : 0) * ps.sort.dir;
  });
}

async function renderPrecios(key = 'sodimac') {
  const source = SOURCES[key];
  const ps = state.prices[key];
  const view = document.getElementById(source.view);
  if (!ps.loaded) {
    view.replaceChildren(h('div', { class: 'card loading-block' }, `Cargando precios de ${source.tienda}…`));
    try {
      await loadPrices(key);
    } catch (error) {
      view.replaceChildren(errorCard(error, () => renderPrecios(key)));
      return;
    }
  }
  const f = ps.filters;
  const inGroup = ps.rows.filter((r) => f.grupo === 'Todos' || r.grupo === f.grupo);
  const marcas = [...new Set(inGroup.map((r) => r.marca).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'es'));
  const segmentos = [...new Set(ps.rows.map((r) => r.segmento).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'es'));
  const promoId = `solo-promo-${key}`;
  if (f.marca && !marcas.includes(f.marca)) f.marca = '';

  const search = h('input', { class: 'search', type: 'search', placeholder: 'Buscar producto o marca', 'aria-label': 'Buscar producto o marca', value: f.q });
  search.addEventListener('input', () => { f.q = search.value; drawTable(); });
  const grupo = h('div', { class: 'segmented', role: 'group', 'aria-label': 'Grupo' },
    ['Henkel', 'Competencia', 'Todos'].map((g) => h('button', { type: 'button', 'aria-pressed': String(f.grupo === g), onclick: () => { f.grupo = g; renderPrecios(key); } }, g)));
  const marca = h('select', { class: 'select', 'aria-label': 'Marca' }, h('option', { value: '' }, 'Todas las marcas'), marcas.map((m) => h('option', { value: m }, m)));
  marca.value = f.marca;
  marca.addEventListener('change', () => { f.marca = marca.value; drawTable(); });
  const segmento = h('select', { class: 'select', 'aria-label': 'Segmento' }, h('option', { value: '' }, 'Todos los segmentos'), segmentos.map((x) => h('option', { value: x }, x)));
  segmento.value = f.segmento;
  segmento.addEventListener('change', () => { f.segmento = segmento.value; drawTable(); });
  const promo = h('input', { type: 'checkbox', id: promoId });
  promo.checked = f.soloPromo;
  promo.addEventListener('change', () => { f.soloPromo = promo.checked; drawTable(); });

  const exportBtn = h('button', { class: 'btn', type: 'button' }, icon('download'), 'Descargar esta vista');
  exportBtn.addEventListener('click', () => withBusy(exportBtn, () => exportView(key)));

  const tableCard = h('div', { class: 'card' });
  view.replaceChildren(
    h('div', { class: 'page-head' },
      h('div', {}, h('h2', {}, source.titulo), h('p', {}, ps.latest ? `${source.tienda} · captura del ${fmtLong(ps.latest.fecha)}. Toca un producto para ver su historial.` : `Todavía no hay capturas de ${source.tienda}.`)),
      h('div', { class: 'actions' }, exportBtn)),
    h('div', { class: 'filters' }, search, grupo, marca, segmento, h('label', { class: 'check', for: promoId }, promo, 'Solo con promoción')),
    tableCard);

  function header(label, sortKey, numeric = false) {
    const sorted = ps.sort.key === sortKey ? (ps.sort.dir === 1 ? 'ascending' : 'descending') : null;
    return h('th', { class: numeric ? 'num' : null, 'aria-sort': sorted || 'none' },
      h('button', { class: 'sort', type: 'button', onclick: () => {
        ps.sort = { key: sortKey, dir: ps.sort.key === sortKey ? -ps.sort.dir : (numeric ? -1 : 1) };
        drawTable();
      } }, label));
  }

  function drawTable() {
    const rows = filteredPrices(key);
    const body = rows.map((r) => {
      const open = () => openHistory(r, key);
      const promoBits = [];
      if (r.en_oferta) promoBits.push(h('span', { class: 'badge badge-henkel' }, `−${NUM1.format(r.descuento_efectivo_pct)} %`));
      if (r.hay_promo_cantidad) promoBits.push(h('span', { class: 'badge' }, 'Por cantidad'));
      const until = r.oferta_vigente_hasta ? h('div', { class: 'prod-meta' }, `hasta el ${fmtTsShort(r.oferta_vigente_hasta)}`) : null;
      return h('tr', { class: 'clickable', onclick: open },
        h('td', {},
          h('button', { type: 'button', class: 'prod-name', style: 'all:unset;cursor:pointer;font-weight:600', onclick: (e) => { e.stopPropagation(); open(); } }, r.nombre),
          h('div', { class: 'prod-meta' }, [r.marca, r.contenido].filter(Boolean).join(' · '))),
        h('td', {}, r.segmento || '–', f.grupo === 'Todos' ? h('div', { class: 'prod-meta' }, r.grupo) : null),
        h('td', { class: 'num' }, money(r.precio_normal)),
        h('td', { class: 'num' }, h('strong', {}, money(r.precio_venta))),
        h('td', {}, promoBits.length ? h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' }, promoBits) : h('span', { class: 'muted' }, '–'), until),
        h('td', { class: 'num' }, r.es_nuevo ? h('span', { class: 'badge' }, 'Nuevo') : signed(r.variacion_precio_venta_pct)),
        h('td', { class: 'num' }, unitPrice(r.precio_unidad, r.unidad_medida)),
        h('td', {}, r.stock_estado === 'disponible' ? 'Disponible' : r.stock_estado === 'agotado' ? h('strong', { class: 'up' }, 'Agotado') : h('span', { class: 'muted' }, 'Sin dato')));
    });
    tableCard.replaceChildren(...[
      h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {},
          header('Producto', 'nombre'), header('Segmento', 'segmento'), header('Precio normal', 'precio_normal', true),
          header('Precio venta', 'precio_venta', true), header('Promoción', 'descuento'), header('Var. vs anterior', 'variacion', true),
          header('Precio por unidad', 'precio_unidad', true), h('th', {}, 'Stock'))),
        h('tbody', {}, body))),
      rows.length ? null : h('div', { class: 'table-empty' }, 'Ningún producto coincide con los filtros.'),
      h('div', { class: 'table-foot' }, `Mostrando ${INT.format(rows.length)} de ${INT.format(ps.rows.length)} productos`),
    ].filter(Boolean));
  }
  drawTable();
}

// ---------------------------------------------------------------- historial de un producto

async function openHistory(row, key = 'sodimac') {
  const source = SOURCES[key];
  const root = document.getElementById('drawer-root');
  const opener = document.activeElement;
  const close = () => { root.replaceChildren(); document.removeEventListener('keydown', onKey); opener?.focus?.(); };
  const onKey = (event) => { if (event.key === 'Escape') close(); };
  document.addEventListener('keydown', onKey);

  const closeBtn = h('button', { class: 'btn btn-small close', type: 'button', 'aria-label': 'Cerrar historial', onclick: close }, icon('close'));
  const body = h('div', { class: 'drawer-body' }, h('div', { class: 'loading-block' }, 'Cargando historial…'));
  const url = safeUrl(row.url);
  root.replaceChildren(
    h('div', { class: 'drawer-backdrop', onclick: close }),
    h('aside', { class: 'drawer', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'drawer-title' },
      h('div', { class: 'drawer-head' },
        h('div', {},
          h('h3', { id: 'drawer-title' }, row.nombre),
          h('div', { class: 'prod-meta' }, [row.marca, row.contenido, row.segmento, row.ean ? `EAN ${row.ean}` : null].filter(Boolean).join(' · ')),
          h('div', { style: 'display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap' },
            h('span', { class: row.grupo === 'Henkel' ? 'badge badge-henkel' : 'badge' }, row.grupo),
            url ? h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', style: 'display:inline-flex;gap:4px;align-items:center;font-size:13px' }, source.verEn, h('span', { style: 'width:14px;height:14px;display:inline-flex' }, icon('external'))) : null)),
        closeBtn),
      body));
  closeBtn.focus();

  let history;
  try {
    history = await query(supabase.schema(source.schema).from('v_observacion')
      .select('fecha, precio_normal, precio_venta, precio_cmr, descuento_efectivo_pct, en_oferta, promociones, stock_estado')
      .eq('producto_id', row.producto_id).order('fecha'));
  } catch (error) {
    body.replaceChildren(errorCard(error, () => openHistory(row, key)));
    return;
  }
  const chart = h('div', {});
  body.replaceChildren(
    h('div', { class: 'facts' },
      h('div', { class: 'fact' }, h('span', {}, 'Precio de venta hoy'), h('strong', {}, money(row.precio_venta))),
      h('div', { class: 'fact' }, h('span', {}, 'Precio normal'), h('strong', {}, money(row.precio_normal))),
      h('div', { class: 'fact' }, h('span', {}, 'Precio por unidad'), h('strong', {}, unitPrice(row.precio_unidad, row.unidad_medida)))),
    row.promociones ? h('p', { style: 'margin:0' }, h('strong', {}, 'Promoción vigente: '), row.promociones) : '',
    h('div', {}, h('h4', { style: 'margin:0 0 8px' }, 'Precio por captura'), chart),
    h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Captura'), h('th', { class: 'num' }, 'Normal'), h('th', { class: 'num' }, 'Venta'), h('th', { class: 'num' }, 'Desc.'), h('th', {}, 'Promociones'), h('th', {}, 'Stock'))),
      h('tbody', {}, [...history].reverse().map((x) => h('tr', {},
        h('td', {}, fmtMedium(x.fecha)),
        h('td', { class: 'num' }, money(x.precio_normal)),
        h('td', { class: 'num' }, money(x.precio_venta)),
        h('td', { class: 'num' }, x.en_oferta ? pct(x.descuento_efectivo_pct) : '–'),
        h('td', { class: 'muted' }, x.promociones || '–'),
        h('td', {}, x.stock_estado === 'disponible' ? 'Disponible' : x.stock_estado === 'agotado' ? 'Agotado' : 'Sin dato')))))));
  lineChart(chart, {
    dates: history.map((x) => x.fecha),
    series: [
      { name: 'Precio de venta', short: 'Venta', color: 'var(--series-1)', values: history.map((x) => x.precio_venta) },
      { name: 'Precio normal', short: 'Normal', color: 'var(--series-ref)', values: history.map((x) => x.precio_normal) },
    ],
    format: money,
    axisFormat: (v) => COP.format(v),
    label: `Precio de venta y precio normal de ${row.nombre} en ${history.length} capturas`,
  });
}

// ---------------------------------------------------------------- descargas

let XLSX;
async function xlsx() {
  XLSX ??= await import('https://cdn.sheetjs.com/xlsx-0.20.3/package/xlsx.mjs');
  return XLSX;
}

const OBS_COLUMNS = [
  ['fecha', 'Fecha'], ['grupo', 'Grupo'], ['marca', 'Marca'], ['proveedor', 'Proveedor'], ['segmento', 'Segmento'], ['categoria', 'Categoría'],
  ['nombre', 'Producto'], ['contenido', 'Contenido'], ['id_externo', 'ID en la tienda'], ['ean', 'EAN'], ['precio_normal', 'Precio normal'],
  ['precio_venta', 'Precio venta'], ['precio_cmr', 'Precio CMR'], ['descuento_efectivo_pct', 'Descuento %'], ['promociones', 'Promociones'],
  ['eventos', 'Eventos'], ['oferta_vigente_hasta', 'Oferta vigente hasta'], ['precio_unidad', 'Precio por unidad'], ['unidad_medida', 'Unidad'],
  ['precio_normal_anterior', 'Precio normal anterior'], ['precio_venta_anterior', 'Precio venta anterior'],
  ['variacion_precio_normal_pct', 'Var. precio normal %'], ['variacion_precio_venta_pct', 'Var. precio venta %'],
  ['stock_estado', 'Stock'], ['calificacion', 'Calificación'], ['num_resenas', 'Reseñas'], ['url', 'URL'],
];

function sheet(lib, rows, columns) {
  const data = rows.map((r) => Object.fromEntries(columns.map(([key, label]) => [label, TS_KEYS.has(key) ? tsLocal(r[key]) : (r[key] ?? null)])));
  const ws = lib.utils.json_to_sheet(data, { header: columns.map(([, label]) => label) });
  ws['!cols'] = columns.map(([key, label]) => ({ wch: key === 'nombre' || key === 'promociones' ? 50 : key === 'url' ? 40 : Math.max(10, label.length + 2) }));
  ws['!autofilter'] = { ref: ws['!ref'] };
  return ws;
}

async function downloadRun(corrida) {
  const lib = await xlsx();
  const columns = OBS_COLUMNS.map(([k]) => k).join(', ');
  const [obs, promos] = await Promise.all([
    fetchAll(() => db.from('v_observacion').select(`producto_id, ${columns}`).eq('corrida_id', corrida.id).order('producto_id')),
    fetchAll(() => db.from('promocion').select('producto_id, tipo, subtipo, descripcion, precio_promocional, descuento_pct, cantidad_minima, precio_unitario, vigente_desde, vigente_hasta, badge').eq('corrida_id', corrida.id).order('id')),
  ]);
  obs.sort((a, b) => (a.grupo === b.grupo ? `${a.segmento}${a.nombre}`.localeCompare(`${b.segmento}${b.nombre}`, 'es') : a.grupo === 'Henkel' ? -1 : 1));
  const product = new Map(obs.map((o) => [o.producto_id, o]));
  const promoRows = promos.map((p) => ({ ...p, producto: product.get(p.producto_id)?.nombre, marca: product.get(p.producto_id)?.marca, grupo: product.get(p.producto_id)?.grupo }));

  const wb = lib.utils.book_new();
  lib.utils.book_append_sheet(wb, sheet(lib, obs, OBS_COLUMNS), 'precios');
  lib.utils.book_append_sheet(wb, sheet(lib, promoRows, [
    ['grupo', 'Grupo'], ['marca', 'Marca'], ['producto', 'Producto'], ['tipo', 'Tipo'], ['subtipo', 'Subtipo'], ['descripcion', 'Descripción'],
    ['precio_promocional', 'Precio promocional'], ['descuento_pct', 'Descuento %'], ['cantidad_minima', 'Cantidad mínima'],
    ['precio_unitario', 'Precio unitario'], ['vigente_desde', 'Vigente desde'], ['vigente_hasta', 'Vigente hasta'], ['badge', 'Badge'],
  ]), 'promociones');

  const informe = state.informes.find((i) => i.corrida_id === corrida.id);
  if (informe) {
    const detail = await informeDetail(informe);
    lib.utils.book_append_sheet(wb, sheet(lib, (informe.indicadores?.filas || []), [
      ['indicador', 'Indicador'], ['hoy', 'Hoy'], ['anterior', informe.indicadores?.etiqueta_anterior || 'Anterior'], ['cambio', 'Cambio'],
      ['hace_4_semanas', 'Hace 4 semanas'], ['cambio_4_semanas', 'Cambio 4 semanas'],
    ]), 'indicadores');
    lib.utils.book_append_sheet(wb, sheet(lib, detail.hallazgos, [['tema', 'Tema'], ['texto', 'Hallazgo']]), 'hallazgos');
    lib.utils.book_append_sheet(wb, sheet(lib, detail.novedades.map((n) => ({ ...n, producto: n.producto?.nombre, marca: n.producto?.marca?.nombre })), [
      ['grupo', 'Grupo'], ['tipo', 'Novedad'], ['marca', 'Marca'], ['producto', 'Producto'], ['antes', 'Antes'], ['ahora', 'Ahora'], ['variacion_pct', 'Variación %'], ['detalle', 'Detalle'],
    ]), 'novedades');
    lib.utils.book_append_sheet(wb, sheet(lib, detail.segmentos, [
      ['segmento', 'Segmento'], ['productos_henkel', 'Productos Henkel'], ['productos_competencia', 'Productos competencia'], ['unidad_medida', 'Unidad'],
      ['mediana_unidad_henkel', 'Mediana Henkel'], ['mediana_unidad_competencia', 'Mediana competencia'], ['brecha_precio_unidad_pct', 'Brecha %'],
      ['pct_con_descuento_henkel', '% con descuento Henkel'], ['pct_con_descuento_competencia', '% con descuento competencia'],
    ]), 'competencia');
  }
  lib.writeFile(wb, `homecenter_henkel_${corrida.fecha}_${corrida.run_id}.xlsx`);
}

async function downloadAll() {
  const lib = await xlsx();
  const columns = OBS_COLUMNS.map(([k]) => k).join(', ');
  const rows = await fetchAll(() => db.from('v_observacion').select(columns).order('fecha').order('producto_id'));
  const wb = lib.utils.book_new();
  lib.utils.book_append_sheet(wb, sheet(lib, rows, OBS_COLUMNS), 'historial');
  lib.writeFile(wb, `homecenter_henkel_historial_${state.latest?.fecha || 'completo'}.xlsx`);
}

async function exportView(key) {
  const lib = await xlsx();
  const wb = lib.utils.book_new();
  lib.utils.book_append_sheet(wb, sheet(lib, filteredPrices(key), OBS_COLUMNS.filter(([k]) => !k.endsWith('_anterior') && k !== 'calificacion' && k !== 'num_resenas' && k !== 'proveedor')), 'precios');
  lib.writeFile(wb, `precios_${SOURCES[key].archivo}_${state.prices[key].latest?.fecha || ''}_vista.xlsx`);
}

async function withBusy(button, task) {
  const original = [...button.childNodes];
  button.disabled = true;
  button.replaceChildren('Preparando…');
  try {
    await task();
  } catch (error) {
    console.error(error);
    toast(`No se pudo descargar: ${error.message || error}`);
  } finally {
    button.disabled = false;
    button.replaceChildren(...original);
  }
}

const ESTADOS = { completa: 'Completa', con_errores: 'Completa con avisos' };

function renderDescargas() {
  const view = document.getElementById('view-descargas');
  const allBtn = h('button', { class: 'btn', type: 'button' }, icon('download'), 'Historial completo');
  allBtn.addEventListener('click', () => withBusy(allBtn, downloadAll));
  view.replaceChildren(
    h('div', { class: 'page-head' },
      h('div', {}, h('h2', {}, 'Descargas'),
        h('p', {}, 'Cada captura en un Excel: precios de todos los productos, promociones y, si la captura tiene informe, sus indicadores, hallazgos, novedades y la comparación por segmento.')),
      h('div', { class: 'actions' }, allBtn)),
    h('div', { class: 'card' }, h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Captura'), h('th', {}, 'Estado'), h('th', { class: 'num' }, 'Henkel'), h('th', { class: 'num' }, 'Competencia'), h('th', {}, 'Comparada con'), h('th', {}, h('span', { class: 'sr-only' }, 'Acción')))),
      h('tbody', {}, state.corridas.map((c) => {
        const btn = h('button', { class: 'btn btn-small', type: 'button', 'aria-label': `Descargar Excel de la captura del ${fmtLong(c.fecha)}` }, icon('download'), 'Excel');
        btn.addEventListener('click', () => withBusy(btn, () => downloadRun(c)));
        return h('tr', {},
          h('td', {}, h('div', { class: 'prod-name' }, fmtLong(c.fecha)), h('div', { class: 'prod-meta' }, `${fmtTime(new Date(c.inicio))} · ${c.run_id}`)),
          h('td', {}, h('span', { class: 'badge' }, ESTADOS[c.estado] || c.estado), c.es_ultima ? h('span', { class: 'badge badge-henkel', style: 'margin-left:6px' }, 'Más reciente') : null),
          h('td', { class: 'num' }, INT.format(c.productos_henkel ?? 0)),
          h('td', { class: 'num' }, INT.format(c.productos_competencia ?? 0)),
          h('td', {}, c.fecha_anterior ? fmtMedium(c.fecha_anterior) : h('span', { class: 'muted' }, 'Primera captura')),
          h('td', { class: 'num' }, btn));
      }))))));
}

// ---------------------------------------------------------------- navegacion y arranque

const VIEWS = { informe: renderInforme, precios: () => renderPrecios('sodimac'), 'precios-easy': () => renderPrecios('easy'), descargas: renderDescargas };

function currentTab() {
  const tab = location.hash.replace('#', '');
  return VIEWS[tab] ? tab : 'informe';
}

function showTab() {
  const active = currentTab();
  document.querySelectorAll('.tab').forEach((tab) => {
    const selected = tab.dataset.tab === active;
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
    document.getElementById(`view-${tab.dataset.tab}`).hidden = !selected;
  });
  VIEWS[active]();
}

function renderAll() {
  state.informeCache.clear();
  showTab();
}

function errorCard(error, retry) {
  return h('div', { class: 'card loading-block' },
    h('p', {}, `No se pudieron cargar los datos: ${error.message || error}`),
    h('button', { class: 'btn', type: 'button', onclick: retry }, 'Reintentar'));
}

// Oculta la pantalla de carga. Siempre se muestra 4 s: la escena completa (escaner, grafico, oferta y barras)
// hasta justo antes de que empiece a desvanecerse. Si los datos tardan mas, se espera a que lleguen.
const SPLASH_MS = 4000;

async function hideSplash() {
  const splash = document.getElementById('splash');
  if (!splash) return;
  await new Promise((resolve) => setTimeout(resolve, Math.max(0, SPLASH_MS - performance.now())));
  splash.classList.add('is-done');
  setTimeout(() => splash.remove(), 400);
}

async function startApp() {
  try {
    await loadAll();
  } catch (error) {
    document.getElementById('view-informe').replaceChildren(errorCard(error, startApp));
    hideSplash();
    return;
  }
  showTab();
  hideSplash();
  clearInterval(state.timer);
  state.timer = setInterval(checkForUpdates, CONFIG.refreshMinutes * 60 * 1000);
}

function setupUi() {
  // Por si el navegador guardo en cache una version anterior de index.html (con pantalla de ingreso).
  document.getElementById('app').hidden = false;
  document.getElementById('login')?.remove();
  renderLogos();
  document.querySelectorAll('.tab').forEach((tab, index, tabs) => {
    tab.addEventListener('click', () => { location.hash = tab.dataset.tab; });
    tab.addEventListener('keydown', (event) => {
      const move = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
      if (!move) return;
      const next = tabs[(index + move + tabs.length) % tabs.length];
      next.focus();
      location.hash = next.dataset.tab;
    });
  });
  window.addEventListener('hashchange', showTab);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) checkForUpdates(); });
}

setupUi();
startApp();
