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
  async function journal(cursor) {
    const older = get('journal-next');
    older.hidden = true;
    get('journal-results').replaceChildren();
    try {
      const data = await api('/inventory/postings' + (cursor ? '?before=' + cursor : ''));
      get('journal-summary').textContent = data.discrepancies + ' balance discrepancies';
      get('journal-results').appendChild(table(
        ['Time', 'Operation', 'Source ID', 'Operator ID', 'Warehouse', 'SKU', 'Bin', 'Physical Δ', 'Reserved / allocated Δ', 'Held Δ'],
        data.items.map(r => [new Date(r.recorded_at).toLocaleString(), r.operation, r.source_id,
          r.actor_id, r.warehouse_id, r.sku, r.bin_id ?? 'Warehouse total', r.physical, r.committed, r.held_delta])));
      older.hidden = !data.before;
      older.onclick = () => journal(data.before);
    } catch (error) {
      get('journal-summary').textContent = error.message;
    }
  }
  get('journal-read').onclick = () => journal(null);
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
  const warehouse = get('quality-warehouse'), age = get('quality-age');
  let generation = 0;
  async function refresh() {
    const request = ++generation;
    const filter = warehouse.value ? 'warehouse_id=' + warehouse.value : '';
    const queue = filter + '&min_hours=' + age.value;
    get('quality-refreshed').textContent = 'Refreshing…';
    if (create) {
      get('quality-export').href = '/api/quality/exceptions.csv?' + queue;
      create.elements.location.replaceChildren();
      release.elements.hold.replaceChildren();
    }
    try {
      const [stock, holds, bins, sites] = await Promise.all([
        api('/inventory/availability?' + filter), activeHolds('&' + queue),
        create ? api('/locations/stock?' + filter) : [], api('/warehouses')]);
      if (request !== generation) return;
      populate(warehouse, 'All warehouses', sites.map(site => new Option(site.name, String(site.id))));
      get('quality-refreshed').textContent = 'Updated ' + new Date().toLocaleTimeString();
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
        ['Warehouse', 'SKU', 'On hand', 'Reserved', 'Active holds (units)', 'Safe to pick', 'Lot restricted',
         'Available to promise', 'Observed restricted lot units (advisory)'],
        stock.map(row => [row.warehouse, row.sku, row.on_hand, row.reserved, row.active_hold_units, row.safe_to_pick,
          row.lot_restricted, row.available_to_promise, row.observed_restricted_lot_units])));
      if (!stock.length) get('stock-safety-results').textContent = 'No inventory records yet.';
      get('quality-hold-results').replaceChildren(table(
        ['Hold', 'Bin', 'SKU', 'Units', 'Reason', 'Age (hours)', 'Placed'],
        holds.map(hold => [hold.id, hold.bin_code, hold.sku, hold.quantity, hold.reason, hold.age_hours,
          hold.created_at.slice(0, 10)])));
      if (!holds.length) get('quality-hold-results').textContent = 'No active quality holds.';
      get('stock-safety-feedback').textContent =
        `${restricted.length} warehouse/SKU rows have restricted stock · ${holds.length} active holds`;
    } catch (error) {
      if (request !== generation) return;
      get('quality-refreshed').textContent = 'Refresh failed';
      get('stock-safety-results').replaceChildren();
      get('quality-hold-results').replaceChildren();
      get('stock-safety-feedback').textContent = error.message;
    }
  }
  warehouse.addEventListener('change', refresh);
  age.addEventListener('change', refresh);
  get('stock-safety-refresh').addEventListener('click', refresh);
  refresh();
})();
