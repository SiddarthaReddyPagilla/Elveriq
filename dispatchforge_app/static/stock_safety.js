/* Stock safety visibility: read-only; no stock postings are performed here. */
(() => {
  'use strict';
  const root = document.getElementById('stock-safety');
  if (!root) return;
  const get = id => document.getElementById(id);
  async function api(path) {
    const result = await fetch('/api' + path, {credentials: 'same-origin'});
    const data = await result.json().catch(() => ({}));
    if (!result.ok) throw Error(data.error || data.detail || 'Request failed');
    return data;
  }
  function table(labels, rows) {
    const element = document.createElement('table');
    const head = document.createElement('tr');
    labels.forEach(label => {
      const th = document.createElement('th'); th.textContent = label; head.appendChild(th);
    });
    element.appendChild(head);
    rows.forEach(values => {
      const tr = document.createElement('tr');
      values.forEach(value => {
        const td = document.createElement('td'); td.textContent = String(value ?? ''); tr.appendChild(td);
      });
      element.appendChild(tr);
    });
    return element;
  }
  async function refresh() {
    try {
      const [stock, holds] = await Promise.all([
        api('/inventory/availability'), api('/quality/holds?status=active&limit=200')]);
      const restricted = stock.filter(row => row.blocked > 0 || row.observed_restricted_lot_units > 0);
      get('stock-safety-results').replaceChildren(table(
        ['Warehouse', 'SKU', 'On hand', 'Reserved', 'Quality held', 'Lot restricted',
         'Available to promise', 'Observed restricted lot units (advisory)'],
        stock.map(row => [row.warehouse, row.sku, row.on_hand, row.reserved, row.quality_held,
          row.lot_restricted, row.available_to_promise, row.observed_restricted_lot_units])));
      if (!stock.length) get('stock-safety-results').textContent = 'No inventory records yet.';
      get('quality-hold-results').replaceChildren(table(
        ['Hold', 'Bin', 'SKU', 'Units', 'Reason', 'Placed'],
        holds.map(hold => [hold.id, hold.bin_code, hold.sku, hold.quantity, hold.reason,
          hold.created_at.slice(0, 10)])));
      if (!holds.length) get('quality-hold-results').textContent = 'No active quality holds.';
      get('stock-safety-feedback').textContent =
        `${restricted.length} warehouse/SKU rows have restricted stock · ${holds.length} active holds`;
    } catch (error) {
      get('stock-safety-feedback').textContent = error.message;
    }
  }
  get('stock-safety-refresh').addEventListener('click', refresh);
  refresh();
})();
