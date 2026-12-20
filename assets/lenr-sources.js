'use strict';
(() => {
  const panel = document.querySelector('#source-panel');
  if (!panel) return;
  const toggle = document.querySelector('#source-toggle');
  const element = (tag, text) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    return node;
  };
  let loaded;
  async function load() {
    const message = panel.querySelector('[role=status]');
    try {
      const manifestResponse = await fetch('/lenr/data/manifest.json', {cache:'no-cache'});
      if (!manifestResponse.ok) throw Error();
      const manifest = await manifestResponse.json();
      const snapshot = /^[a-f0-9]{64}$/.test(manifest.snapshot || '') ? 'snapshots/'+manifest.snapshot+'/' : '';
      const response = await fetch('/lenr/data/'+snapshot+'sources.json');
      if (!response.ok) throw Error();
      const {sources, reserve} = await response.json();
      const controls = panel.querySelector('form');
      const list = panel.querySelector('.source-list');
      const extra = panel.querySelector('.source-reserve');
      const search = controls.elements.namedItem('query');
      const category = controls.elements.namedItem('category');
      const country = controls.elements.namedItem('country');
      function options(target, values) {
        for (const value of [...new Set(values)].sort((a,b) => a.localeCompare(b,'ru'))) {
          target.add(new Option(value,value));
        }
      }
      options(category, sources.map(row => row.group));
      options(country, sources.map(row => row.country));
      function card(row) {
        const card = element('div');
        card.className = 'source-entry';
        const title = element(row.url ? 'a' : 'span', row.name);
        if (row.url) {
          title.href = row.url;
          title.target = '_blank';
          title.rel = 'noopener noreferrer';
        }
        card.append(title, element('p', row.description),
          element('p', [row.country,row.status,'2025 · '+row.year2025,'2026 · '+row.year2026].join(' · ')));
        for (const [index, route] of (row.routes || []).entries()) {
          if (!route.url || !/^https?:\/\//i.test(route.url)) continue;
          const link = element('a', (index ? 'Резервный маршрут' : 'Основной маршрут') + ' · ' +
            (route.method === 'BIBLIOGRAPHIC' ? 'библиографический' : 'прямой'));
          link.href = route.url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          card.append(link);
        }
        if (row.route_checked) {
          card.append(element('p', 'Проверен ' + row.route_checked +
            (row.route_success ? ' · успешно прочитан ' + row.route_success : '')));
        }
        if (row.total) {
          const link = element('a', 'Публикации · '+row.total);
          link.href = '/lenr/?' + new URLSearchParams({source_id:row.id});
          card.append(link);
        }
        return card;
      }
      function paint() {
        const q = search.value.trim().toLocaleLowerCase();
        const status = controls.elements.namedItem('status').value;
        const matches = row => [row.name,row.description,row.url,row.country,...(row.aliases || [])].some(v =>
          v && String(v).toLocaleLowerCase().includes(q));
        const filtered = sources.filter(row => matches(row) && (!category.value || row.group===category.value)
          && (!country.value || row.country===country.value) && (!status || row.status===status));
        const groups = Map.groupBy ? Map.groupBy(filtered,row => row.group) : new Map();
        if (!Map.groupBy) for (const row of filtered) groups.set(row.group,[...(groups.get(row.group) || []),row]);
        list.replaceChildren();
        for (const [label, rows] of groups) {
          const section = element('details');
          section.open = groups.size===1 || Boolean(q);
          section.append(element('summary',label+' · '+rows.length),...rows.map(card));
          list.append(section);
        }
        message.textContent = 'Источники · '+filtered.length+' из '+sources.length;
        const reserved = !category.value && !country.value && !status ? reserve.filter(matches) : [];
        extra.hidden = !reserved.length;
        extra.querySelector('summary').textContent = 'Резервные источники · '+reserved.length;
        extra.querySelector('div').replaceChildren(...reserved.map(card));
      }
      controls.addEventListener('input',paint);
      controls.addEventListener('submit',event => event.preventDefault());
      paint();
    } catch {
      message.textContent = 'Каталог временно недоступен. Повторите открытие панели.';
      loaded = undefined;
    }
  }
  if (toggle) {
    toggle.onclick = () => {
      panel.hidden = !panel.hidden;
      toggle.setAttribute('aria-expanded',String(!panel.hidden));
      toggle.textContent = 'Источники ('+toggle.dataset.count+') '+(panel.hidden ? '▾' : '▴');
      if (!panel.hidden) loaded ||= load();
    };
  } else {
    loaded = load();
  }
})();

(() => {
  const panel = document.querySelector('#lenr-source-audit');
  if (!panel) return;
  const rows = document.querySelectorAll('#lenr-source-audit-table tbody tr');
  const fields = [...panel.querySelectorAll('input')];
  panel.addEventListener('input', () => {
    const terms = fields.map(field => field.value.trim().toLocaleLowerCase());
    for (const row of rows) {
      row.hidden = !terms.every((term,index) => row.cells[index].textContent.toLocaleLowerCase().includes(term));
    }
  });
})();
