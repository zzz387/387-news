"""4.4 synthetic browser check: actual uncapped output at four viewport widths."""
import argparse,json,tempfile
from unittest.mock import patch
from scripts import mosaic44
from pathlib import Path
from scripts import browser41,publication43,editorial43
from scripts.test_policy44 import issue,root,synthetic_art

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
    with tempfile.TemporaryDirectory() as temp,tempfile.TemporaryDirectory() as shots:
        target=root(temp);s=issue(20,12);s['brief_policy_revision']=2;s['light43']['records'][0]['light_kind']='source_report'
        for row in s['candidates']:
            row['article']['teaser']=row['article'].get('teaser') or 'Краткая аннотация: '+row['article']['title']
            row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        for row,language in zip(s['candidates'],['ru','en','de','fr',None,'es','it','zh-Hans']):
            row['source']['language']=language
            row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        row=s['candidates'][0]
        row['source']['title']+=' '+'НепереносимоеНазваниеИсточника'*8
        row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        # Keep full-body/long-word stress in the current reader, not just a legacy suite.
        row=s['candidates'][-1]
        row['article']['title']='НепереносимыйДлинныйЗаголовок'*7
        row['article']['blocks'].append({'kind':'paragraph','text':'Подробное учебное объяснение. '*500+'НепереносимоеУчебноеСлово'*20})
        row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        with patch.dict(mosaic44.CONFIG,magazine_front_from=s['date']):
            synthetic_art(s);publication43.build(s,target)
        report=browser41.check(target,s['date'],shots,expected_count=20,viewports=(320,390,768,1024,1440),check_overview=True)
        report.update(policy_version='4.4',main_articles=20,light_notes=12,synthetic=True)
    Path(args.output).write_text(json.dumps(report,indent=2)+'\n');print('[browser44-synthetic] '+json.dumps(report))
if __name__=='__main__':main()
