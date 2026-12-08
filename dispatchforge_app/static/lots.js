
/* Lot traceability only: no stock postings are performed here. */
(() => {
  'use strict';
  const root = document.getElementById('lot-traceability');
  if (!root) return;
  const get = id => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  async function api(path,method='GET',payload) {
    const result=await fetch('/api'+path,{method,credentials:'same-origin',
      headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      ...(payload ? {body:JSON.stringify(payload)} : {})});
    const data=await result.json().catch(()=>({}));
    if(!result.ok)throw Error(data.error || data.detail || 'Request failed');
    return data;
  }
  const msg=text=>{get('lot-feedback').textContent=String(text);};
  function td(row,text) { const c=document.createElement('td');c.textContent=String(text ?? '');row.appendChild(c); }
  async function refresh() {
    try {
      const [lots,metrics,blocked,summary]=await Promise.all([
        api('/lots?limit=200'),api('/lots-expiry/metrics'),
        api('/lots-restrictions/locations?limit=100'),api('/lots-restrictions/summary')]);
      get('lot-restriction-summary').textContent=
        `${summary.restricted_bin_skus} blocked bin/SKU pairs · ${summary.restricted_observed_units} observed units (advisory)`;
      const riskTable=document.createElement('table');const riskHead=document.createElement('tr');
      ['Bin','SKU','Lot','Reason','Observed units'].forEach(label=>{
        const th=document.createElement('th');th.textContent=label;riskHead.appendChild(th);
      });riskTable.appendChild(riskHead);
      for(const record of blocked){const tr=document.createElement('tr');
        [record.bin_code,record.sku,record.lot_code,record.reason,record.observed_units]
          .forEach(value=>td(tr,value));riskTable.appendChild(tr);}
      get('lot-restriction-results').replaceChildren(riskTable);
      if(!blocked.length)get('lot-restriction-results').textContent='No restricted observed locations.';
      get('lot-metrics').textContent=`Current ${metrics.current} · Expiring soon ${metrics.expiring_soon} · Expired ${metrics.expired} · Recalled ${metrics.recalled} · Unspecified ${metrics.unknown}`;
      const table=document.createElement('table'); const head=document.createElement('tr');
      ['Lot','SKU','Status','Exposure','Expiry','Action'].forEach(label=>{const th=document.createElement('th');th.textContent=label;head.appendChild(th);});table.appendChild(head);
      for(const lot of lots) {
        const row=document.createElement('tr');[lot.code,lot.sku,lot.status,lot.exposure,lot.expires_on || 'Unknown'].forEach(v=>td(row,v));
        const action=document.createElement('td');
        const button=document.createElement('button');button.type='button';button.textContent='Inspect';
        button.addEventListener('click',async()=>{try {const [bins,events]=await Promise.all([api(`/lots/${lot.id}/observations`),api(`/lots/${lot.id}/events`)]);msg(`${lot.code}: ${bins.length} bin observations, ${events.length} events (advisory only)`);}catch(e){msg(e.message);}});
        action.appendChild(button);row.appendChild(action);table.appendChild(row);
      }
      get('lot-results').replaceChildren(table);
      if(!lots.length)get('lot-results').textContent='No registered lots yet.';
    } catch(e){msg(e.message);}
  }
  const form=get('lot-create');
  if(form)form.addEventListener('submit',async event=>{
    event.preventDefault();const data=new FormData(form);
    const expiry=data.get('expires_on');
    const payload={sku:data.get('sku'),lot_code:data.get('lot_code'),manufacturer:data.get('manufacturer'),
      ...(expiry ? {expires_on:expiry+'T00:00:00Z'} : {})};
    try{await api('/lots','POST',payload);form.reset();msg('Lot registered');await refresh();}catch(e){msg(e.message);}
  });
  get('lot-refresh').addEventListener('click',refresh);
  refresh();
})();
