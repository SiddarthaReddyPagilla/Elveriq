/* Quality controls use authenticated commands. Reads never post stock. */
(() => {
  'use strict';
  const root = document.getElementById('stock-safety');
  if (!root) return;
  const get = id => document.getElementById(id);
  async function api(path, options = {}) {
    const result = await fetch('/api' + path, {credentials: 'same-origin', ...options});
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
  const create = get('quality-create'), release = get('quality-release');
  function populate(select, label, options) {
    const previous = select.value;
    select.replaceChildren(new Option(label, ''), ...options);
    if (options.some(option => option.value === previous)) select.value = previous;
  }
  function command(form, placing) {
    if (!form) return;
    let attempt;
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const data = new FormData(form);
      const reason = data.get('reason').trim();
      const message = get('quality-message');
      if (reason.length < 8) {
        message.textContent = 'Enter at least eight characters explaining this decision.';
        return;
      }
      const path = placing ? '/quality/holds' : '/quality/holds/' + data.get('hold') + '/release';
      const payload = placing ? {...JSON.parse(data.get('location')),
        quantity: Number(data.get('quantity')), reason} : {reason};
      const body = JSON.stringify(payload);
      if (!placing && !window.confirm('Release ' + form.elements.hold.selectedOptions[0].text +
          '? Review findings: ' + reason)) return;
      const button = form.querySelector('button');
      button.disabled = true;
      try {
        if (!attempt || attempt.request !== path + body)
          attempt = {request: path + body, key: crypto.randomUUID()};
        const result = await api(path, {method: 'POST', body, headers: {
          'Content-Type': 'application/json', 'Idempotency-Key': attempt.key,
          'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content}});
        attempt = null;
        form.reset();
        message.textContent = 'Hold #' + result.id + ' is ' + result.status + '.';
        await refresh();
      } catch (error) {
        message.textContent = error.message;
      } finally { button.disabled = false; }
    });
  }
  command(create, true);
  command(release, false);
  async function activeHolds(query) {
    const holds = [];
    let page;
    do {
      const cursor = holds.length ? '&before=' + holds[holds.length - 1].id : '';
      page = await api('/quality/holds?status=active&limit=200' + query + cursor);
      holds.push(...page);
    } while (page.length === 200);
    return holds;
  }
  async function refresh() {
    try {
      const [stock, holds, bins] = await Promise.all([
        api('/inventory/availability'), activeHolds(''), create ? api('/locations/stock') : []]);
      if (create) {
        populate(create.elements.location, 'Select physical stock', bins.filter(b => b.on_hand > 0)
          .map(b => new Option('#' + b.warehouse_id + ' · ' + b.bin_code + ' · ' + b.sku +
            ' (' + b.on_hand + ' on hand)', JSON.stringify({warehouse_id: b.warehouse_id,
              bin_id: b.bin_id, sku: b.sku}))));
        populate(release.elements.hold, 'Select a hold', holds.map(r =>
          new Option('#' + r.id + ' · ' + r.sku + ' × ' + r.quantity + ' · ' + r.bin_code +
            ' · ' + r.reason, String(r.id))));
      }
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
