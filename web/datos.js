// Cliente de la base local de la web (data/web.duckdb), servida por servir.py en /api/consulta.
// Imita la parte de supabase-js que usa app.js: schema().from().select().eq().order().limit().range(),
// y al esperarla (await) devuelve { data, error }. Reemplaza a Supabase desde 2026-12-10.

class Consulta {
  constructor(schema, tabla) {
    this.spec = { schema, tabla, select: '*', filtros: [], orden: [], limit: null, offset: null };
  }

  select(columnas = '*') {
    this.spec.select = columnas;
    return this;
  }

  eq(columna, valor) {
    this.spec.filtros.push([columna, 'eq', valor]);
    return this;
  }

  order(columna, { ascending = true } = {}) {
    this.spec.orden.push([columna, ascending]);
    return this;
  }

  limit(n) {
    this.spec.limit = n;
    return this;
  }

  range(desde, hasta) {
    this.spec.offset = desde;
    this.spec.limit = hasta - desde + 1;
    return this;
  }

  async ejecutar() {
    try {
      const respuesta = await fetch('api/consulta', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(this.spec),
      });
      const cuerpo = await respuesta.json().catch(() => ({}));
      if (!respuesta.ok) return { data: null, error: new Error(cuerpo.error || `Error ${respuesta.status} en la base local`) };
      return { data: cuerpo.data, error: null };
    } catch (error) {
      return { data: null, error: new Error('No hay conexión con el servidor local (python3 servir.py).') };
    }
  }

  then(resolver, rechazar) {
    return this.ejecutar().then(resolver, rechazar);
  }
}

export function baseLocal() {
  return {
    schema: (schema) => ({ from: (tabla) => new Consulta(schema, tabla) }),
  };
}
