"""Metadata adapter for the public OpenAIRE publications API."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

HOST = 'api.openaire.eu'


def objects(value):
    rows = value if isinstance(value,list) else [value]
    return [row for row in rows if isinstance(row,dict)]


def mapping(row, key):
    value = row.get(key)
    return value if isinstance(value,dict) else {}


def field(row, key):
    return next((entry['$'] for entry in objects(row.get(key))
                 if isinstance(entry.get('$'),str)),None)


def window(endpoint, start, end):
    p = urlsplit(endpoint)
    params = dict(parse_qsl(p.query))
    params.update(fromDateAccepted=str(start),toDateAccepted=str(end),size='10',format='json')
    return urlunsplit(p._replace(query=urlencode(params)))


def envelope(payload):
    response = mapping(payload,'response')
    header = mapping(response,'header')
    results = mapping(response,'results')
    total = next(iter(objects(header.get('total'))),{}).get('$')
    return results.get('result'),str(total) if isinstance(total,(int,str)) else None


def records(payload, record):
    results,_ = envelope(payload)
    rows = []
    for result in objects(results):
        entity = mapping(mapping(result,'metadata'),'oaf:entity')
        publication = mapping(entity,'oaf:result')
        issued = next((entry.get('$') for entry in objects(publication.get('relevantdate'))
                       if entry.get('@classid')=='issued'),None)
        doi = next((entry['$'] for entry in objects(publication.get('pid'))
                    if entry.get('@classid')=='doi' and isinstance(entry.get('$'),str)
                    and re.fullmatch(r'10\.\d{4,9}/\S+',entry['$'])),None)
        urls = [field(instance,'url') for instance in objects(mapping(publication,'children').get('instance'))]
        url = 'https://doi.org/'+doi if doi else next((url for url in urls if url and url.startswith('https://')),None)
        awards = []
        projects = []
        for relation in objects(mapping(publication,'rels').get('rel')):
            target = mapping(relation,'to')
            code = field(relation,'code')
            if target.get('@type')=='project' and code and re.fullmatch(r'\d{5,12}',code):
                awards.append(code)
            graph_id = target.get('$')
            if (target.get('@type')=='project' and target.get('@class')=='isProducedBy' and
                    relation.get('@inferred') is False and isinstance(graph_id,str) and
                    re.fullmatch(r'[a-z0-9_]+::[a-f0-9]{32}',graph_id)):
                projects.append(graph_id)
        if url:
            rows.append(record(field(publication,'title'),url,issued or field(publication,'dateofacceptance'),
                               field(publication,'description'),doi=doi,awards=awards,projects=projects))
    return rows
