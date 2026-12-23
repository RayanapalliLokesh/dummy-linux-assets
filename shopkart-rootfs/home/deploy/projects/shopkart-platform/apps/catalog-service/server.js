// ShopKart catalog-service (Node.js/Express). JSON logs, /metrics, chaos knobs for practice.
const express = require('express');
const app = express();
const PORT = process.env.PORT || 3000;
const ERROR_RATE = Number(process.env.CHAOS_ERROR_RATE || 0);
let requests = 0, errors = 0;
const products = [
  { id: 1, name: 'USB-C Hub', price: 29.99 }, { id: 2, name: 'Air Fryer', price: 89.0 },
  { id: 3, name: 'Yoga Mat', price: 19.5 }, { id: 4, name: '4K Monitor', price: 329.0 },
];
const log = (level, msg, extra = {}) => console.log(JSON.stringify({ level, time: Date.now(), service: 'catalog-service', msg, ...extra }));

app.use((req, res, next) => {
  const start = process.hrtime.bigint();
  res.on('finish', () => {
    requests++; if (res.statusCode >= 500) errors++;
    log(res.statusCode >= 500 ? 'error' : 'info', 'request completed',
      { method: req.method, url: req.url, status: res.statusCode, responseTimeMs: Number(process.hrtime.bigint() - start) / 1e6 });
  });
  next();
});
app.get('/health', (_req, res) => res.json({ status: 'UP' }));
app.get('/api/v1/products', (_req, res) => {
  if (Math.random() < ERROR_RATE) return res.status(503).json({ error: 'database unavailable' });
  res.json(products);
});
app.get('/api/v1/products/:id', (req, res) => {
  const p = products.find(x => x.id === Number(req.params.id));
  return p ? res.json(p) : res.status(404).json({ error: 'not found' });
});
app.get('/metrics', (_req, res) => res.type('text/plain').send(
  `# TYPE catalog_requests_total counter\ncatalog_requests_total ${requests}\n# TYPE catalog_errors_total counter\ncatalog_errors_total ${errors}\n`));
process.on('SIGTERM', () => { log('info', 'SIGTERM received, shutting down'); process.exit(0); });
app.listen(PORT, () => log('info', `listening on ${PORT}`));
