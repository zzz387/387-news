"""Build the permanent catalog from public editorial JSON, independently of issues."""
from datetime import datetime
from html import escape
import json
from pathlib import Path
import re
from scripts import news

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTION = 'Подборка московских фотостудий с выразительными интерьерами для семейных, детских, портретных и тематических фотосессий. При отборе учитывались эстетика пространства, разнообразие залов и удобство маршрута общественным транспортом от станции метро „Владыкино“.'
UNKNOWN = 'Уточнить на сайте студии'


def link(url, label):
    if not url:
        return escape(UNKNOWN)
    if not url.startswith('https://'):
        raise ValueError('External catalog links must use HTTPS')
    return f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(label)}</a>'


def approved_images(studio):
    candidates = studio['images'] + [i for h in studio['halls'] for i in h.get('images', [])]
    return [i for i in candidates if i.get('permissionStatus') == 'approved' and
            i.get('usageBasis') and i.get('rightsHolder') and i.get('sourceUrl')]


def validate(data):
    ids, slugs = set(), set()
    for s in data['studios']:
        if s['id'] in ids or s['slug'] in slugs or not re.fullmatch('[a-z0-9-]+', s['slug']):
            raise ValueError('Duplicate ID or invalid slug')
        ids.add(s['id']); slugs.add(s['slug'])
        if s.get('priceFrom') is not None and s['priceFrom'] <= 0:
            raise ValueError('Unknown price must be null')
        lat, lon = s['latitude'], s['longitude']
        if (lat is None) != (lon is None):
            raise ValueError('Coordinates must be a pair')
        if lat is not None and not (55 < lat < 57 and 36 < lon < 39 and s.get('coordinateVerification')):
            raise ValueError('Coordinates need Moscow address evidence')
        for image in approved_images(s):
            if not image['url'].startswith('https://') and not image['url'].startswith('/assets/studio/'):
                raise ValueError('Unsafe image URL')
    return data


def gallery(s):
    images = approved_images(s)
    if not images:
        return '<div class="studio-photo-link"><span class="overline">Интерьеры · '+escape(' / '.join(h['name'] for h in s['halls']))+'</span>'+link(s['halls'][0]['url'], 'Смотреть фотографии интерьера на сайте студии')+'<small>Оригинальная галерея · открывается в новой вкладке</small></div>'
    return '<div class="studio-gallery">'+''.join(
        f'<figure><button type="button" class="photo-open" data-studio="{s["slug"]}" data-image="{n}" aria-label="Увеличить: {escape(i["alt"], quote=True)}"><img src="{escape(i["url"], quote=True)}" alt="{escape(i["alt"], quote=True)}" loading="lazy" decoding="async" width="900" height="600"></button><figcaption>{escape(i["hallName"])} · {link(i["sourceUrl"], "Источник")} · {escape(i["rightsHolder"])}</figcaption></figure>'
        for n,i in enumerate(images))+'</div>'


def card(s):
    esc = escape
    halls = ''.join('<li>'+link(h['url'], h['name'])+
        (f' · {h["areaSquareMeters"]} м²' if h.get('areaSquareMeters') else '')+
        (' · от '+str(h['priceFrom'])+' ₽/ч' if h.get('priceFrom') is not None else '')+
        (' · потолки '+str(h['ceilingHeightMeters'])+' м' if h.get('ceilingHeightMeters') else '')+
        (' · '+esc(h['address']) if h.get('address') != s['address'] else '')+
        (' · '+link(h['bookingUrl'], 'Бронь зала') if h.get('bookingUrl') else '')+'</li>' for h in s['halls'])
    sources = ' · '.join(link(x['url'], x['label']) for x in s['sources'])
    natural = 'Есть по исходному исследованию' if s['naturalLight'] is True else 'Уточнить для выбранного зала'
    return f'''<article class="studio-card" id="{s['slug']}" data-id="{s['id']}">
<div class="studio-card-heading"><span class="studio-number">{s['id']:02d}</span><div><h2><a href="#{s['slug']}">{esc(s['name'])}</a></h2><p class="studio-styles">{esc(' · '.join(s['interiorStyles']))}</p></div></div>
{gallery(s)}<div class="studio-card-body"><p class="studio-description">{esc(s['description'])}</p>
<div class="studio-verified">{''.join('<p>'+esc(v)+'</p>' for v in s.get('verificationNotes',[]))}</div><dl><dt>Адрес</dt><dd>{esc(s['address'])}</dd><dt>Метро</dt><dd>{esc(' / '.join(s['metro']))}</dd>
<dt>Рекомендованные залы</dt><dd><ul class="hall-list">{halls}</ul></dd>
<dt>Дорога от Владыкино</dt><dd><strong>{esc(s['travelTimeRange'])}</strong> · {str(s['transfers'])+' пересадок' if s['transfers'] is not None else 'Пересадки зависят от варианта маршрута'}{'; пешком до '+str(s['walkingTimeMinutes'])+' мин' if s['walkingTimeMinutes'] is not None else ''}<br>{esc(s['routeFromVladykino'])}<br><small>{esc(' · '.join(s.get('routeLines',[])))}</small><br>{link(s['routeUrl'], 'Построить маршрут')}</dd>
<dt>Аренда</dt><dd>{esc(s['priceDetails'])}<br><small>{('Тариф проверен '+s['priceVerifiedAt']) if s['priceVerifiedAt'] else ('Тариф из исследования от '+s['researchDate']+'; актуальную стоимость уточнить на сайте студии')}.</small></dd>
<dt>Для семьи</dt><dd>{esc(s['familyDetails'])}<br>Перед бронью уточните условия для 6 членов семьи и фотографа (7 участников).</dd>
<dt>Естественный свет</dt><dd>{natural}</dd><dt>Сезонный декор</dt><dd>{esc(s['seasonalDecorDetails'])}{'; заявлен до '+s['seasonalDecorValidUntil'] if s['seasonalDecorValidUntil'] else '; наличие на дату съёмки уточнить'}</dd>
<dt>Условия</dt><dd>Минимальная аренда: {str(s['minimumBookingDuration'])+' ч по исследованию' if s['minimumBookingDuration'] else UNKNOWN}. Парковка: {esc(s['parking'] or UNKNOWN)}.</dd>
</dl><p class="studio-actions">{link(s['officialUrl'], 'Официальный сайт') if s['officialUrl'] else 'Официальный сайт не подтверждён'} · {link(s['bookingUrl'], 'Бронирование') if s['bookingUrl'] else link(s['halls'][0]['url'], 'Уточнить бронирование')}</p>
<details><summary>Источники и проверка сведений</summary><p>{sources}</p><p>Исходная подборка: {s['researchDate']}. {('Сайт проверен '+s['lastVerifiedAt']) if s['lastVerifiedAt'] else 'Повторная проверка официальных сведений не завершена.'} Контакты: {esc(', '.join(s['contacts']) or UNKNOWN)}.</p></details></div></article>'''


def table_row(s):
    cells = [str(s['id']),f'<a href="#{s["slug"]}">{escape(s["name"])}</a>',
        escape(' / '.join(h['name'] for h in s['halls'])),escape(' · '.join(s['interiorStyles'])),
        escape(' / '.join(s['metro'])),escape(s['travelTimeRange']),
        str(s['transfers']) if s['transfers'] is not None else 'Уточнить',
        'от '+str(s['priceFrom'])+' ₽*' if s['priceFrom'] is not None else UNKNOWN,
        link(s['officialUrl'] or s['halls'][0]['url'], 'Сайт')]
    return '<tr data-id="'+str(s['id'])+'">'+''.join('<td>'+x+'</td>' for x in cells)+'</tr>'


def build(root=ROOT):
    root=Path(root);data=validate(json.loads((root/'studio/studios.json').read_text()))
    studios=[s for s in data['studios'] if s['status']=='active']
    styles=sorted({v for s in studios for v in s['interiorStyles']})
    # Reuse the site's public masthead, typography, icons, navigation and footer.
    page=news.page_header('Фотостудии Москвы',DESCRIPTION,'/studio',datetime(2026,12,13),0,root=root)
    page=re.sub(r'<span>13\.12\.2026.*?</span>', '<span>Постоянный раздел · Москва</span>',page,count=1)
    page=page.replace('</head>','<meta property="og:type" content="website"><meta property="og:title" content="Фотостудии Москвы — 387 News"><meta property="og:description" content="'+escape(DESCRIPTION,quote=True)+'"><meta property="og:url" content="https://387.su/studio"><link rel="stylesheet" href="/assets/studio.css"><script defer src="/assets/studio.js"></script></head>')
    page+='''<main class="wrap studio-page" id="top"><header class="studio-intro"><p class="overline">Москва / Семейная фотосессия</p><h1>Фотостудии Москвы</h1><p>'''+escape(DESCRIPTION)+'''</p><a href="#catalog">К каталогу ↓</a> · <a href="#comparison">Сравнить студии</a></header>
<section aria-labelledby="map-title" class="studio-map-section"><div class="studio-section-title"><h2 id="map-title">На карте города</h2><div><button type="button" id="map-reset" disabled>Все студии</button> <button type="button" id="map-fullscreen">Развернуть карту</button></div></div><p id="map-status" role="status">Карта загружается отдельно. Адреса и маршруты доступны в карточках ниже.</p><div id="studio-map" role="region" aria-label="Карта фотостудий Москвы"></div></section>
<form id="studio-filters" class="studio-filters" aria-label="Фильтры каталога"><label>Название<input name="name" type="search" placeholder="Найти студию" autocomplete="off"></label>
<label>До, ₽/час<input name="price" type="number" min="1" placeholder="Любая цена"></label><label>В пути до, мин<input name="time" type="number" min="1" placeholder="Любое время"></label>
<label>Пересадки<select name="transfers"><option value="">Любое количество</option><option value="0">Без пересадок</option><option value="1">Не более одной</option><option value="2">Не более двух</option></select></label>
<label>Интерьер<select name="style"><option value="">Все стили</option>'''+''.join('<option>'+escape(v)+'</option>' for v in styles)+'''</select></label>
<label>Естественный свет<select name="light"><option value="">Любой / уточнить</option><option value="yes">Есть по исследованию</option></select></label>
<label>Сезонный декор<select name="decor"><option value="">Любой / уточнить</option><option value="yes">Заявлен в подборке</option></select></label>
<label>Для семьи<select name="family"><option value="">Все студии</option><option value="conditional">С согласованием условий</option><option value="limited">Есть ограничения по месту</option></select></label>
<label>Сортировка<select name="sort"><option value="original">Порядок подборки</option><option value="time">Время в пути</option><option value="price">Стоимость</option><option value="transfers">Пересадки</option><option value="name">Название</option></select></label>
<button type="reset">Сбросить фильтры</button></form><div class="studio-results"><p id="studio-count" role="status" aria-live="polite">Найдено студий: '''+str(len(studios))+'''</p><p>Время: фильтр учитывает верхнюю границу диапазона</p></div>
<noscript><p>JavaScript отключён: все студии, таблица и ссылки доступны. Для фильтров и карты включите JavaScript.</p></noscript><p id="studio-empty" hidden>По этим условиям студий не найдено. Попробуйте сбросить фильтры.</p>
<section id="catalog" class="studio-grid" aria-label="Каталог фотостудий">'''+''.join(card(s) for s in studios)+'''</section>
<section id="comparison"><h2>Сравнить студии</h2><p>* Базовая цена из подборки и проверенных страниц студий; дата проверки — в карточке. Условия залов, группы и праздников могут отличаться.</p><div class="studio-table-scroll" tabindex="0" role="region" aria-label="Сравнение студий, прокручивается по горизонтали"><table><caption class="visually-hidden">Сравнительная таблица фотостудий Москвы</caption><thead><tr>'''+''.join('<th scope="col">'+x+'</th>' for x in ['№','Фотостудия','Залы','Интерьер','Метро','В пути','Пересадки','Аренда / ч','Сайт'])+'''</tr></thead><tbody>'''+''.join(table_row(s) for s in studios)+'''</tbody></table></div></section>
<aside class="studio-freshness"><h2>Перед съёмкой</h2><p>Подборка составлена 13 декабря 2026 года. Время в пути включает ожидание и пеший участок; проверяйте актуальный маршрут по ссылке. Тарифы, сезонное оформление, доступ с коляской и условия для семи участников уточняйте перед оплатой.</p><p>Фотографии размещаются только при подтверждённом основании использования. Пока такого подтверждения нет, в карточках даны заметные ссылки на оригинальные галереи. Фотографии другого зала не подменяют рекомендованный интерьер.</p><p>Проверка ссылок выполняется отдельно от выпуска газеты; изменения адресов, цен и статуса требуют редакционной сверки.</p></aside></main>
<dialog id="studio-lightbox" aria-label="Фотографии интерьера"><button type="button" data-close>Закрыть ×</button><button type="button" data-prev aria-label="Предыдущее фото">←</button><figure><img alt=""><figcaption></figcaption></figure><button type="button" data-next aria-label="Следующее фото">→</button></dialog>'''
    safe=json.dumps(dict(studios=studios,origin=data['origin']),ensure_ascii=False).replace('<','\\u003c')
    page+='<script type="application/json" id="studio-data">'+safe+'</script>'
    schema={'@context':'https://schema.org','@type':'ItemList','name':'Фотостудии Москвы','itemListElement':[{'@type':'ListItem','position':n+1,'name':s['name'],'url':'https://387.su/studio#'+s['slug']} for n,s in enumerate(studios)]}
    page+='<script type="application/ld+json">'+json.dumps(schema,ensure_ascii=False).replace('<','\\u003c')+'</script>'+news.page_footer()
    (root/'studio/index.html').write_text(page+'\n')
    return {'studios':len(studios),'halls':sum(len(s['halls']) for s in studios),'publishedImages':sum(len(approved_images(s)) for s in studios)}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
