"""DECP × BODACC matching; Python standard library only, Python 3.11+."""
import argparse, csv, gzip, hashlib, json, re
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

START, END = '2025-01-01', '2027-01-19'
LABELS = {
    "Jugement d'ouverture de liquidation judiciaire",
    "Jugement de conversion en liquidation judiciaire",
    "Jugement de conversion en liquidation judiciaire de la procédure de sauvegarde",
    "Jugement prononçant la résolution du plan de redressement et la liquidation judiciaire",
    "Jugement prononçant la résolution du plan de sauvegarde et la liquidation judiciaire",
    "Jugement prononçant la résolution du plan de traitement de sortie de crise et la liquidation judiciaire",
    "Jugement prononçant la résolution du plan de cession et la liquidation judiciaire",
    "Jugement prononçant la résolution du plan de sauvegarde accélérée et la liquidation judiciaire",
    "Jugement mettant fin à la procédure de traitement de sortie de crise et ouvrant une procédure de liquidation judiciaire",
}

def sha(path):
    with open(path,'rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def reader(f, delim, required):
    r=csv.DictReader(f,delimiter=delim)
    missing=set(required)-set(r.fieldnames or [])
    if missing: raise ValueError(f'Missing columns: {missing}')
    return r

def siren(value, kind):
    v=''.join(value.split()); kind=kind.strip().upper()
    if kind=='SIRET' and re.fullmatch(r'[0-9]{14}',v): return v[:9]
    if kind=='SIREN' and re.fullmatch(r'[0-9]{9}',v): return v
    return None

def write(path, cols, rows):
    with open(path,'w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f); w.writerow(cols); w.writerows(rows)

def main():
    p=argparse.ArgumentParser(); p.add_argument('decp'); p.add_argument('bodacc'); p.add_argument('out'); a=p.parse_args()
    out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
    csv.field_size_limit(20_000_000)
    cohort=Counter(); stats=Counter(); labels=Counter(); matches=Counter(); other_liquidations=Counter()
    fields=['uid','dateNotification','montant','modification_id','titulaire_id','titulaire_typeIdentifiant','titulaire_nom']
    opener=gzip.open if a.decp.endswith('.gz') else open
    with opener(a.decp,'rt',encoding='utf-8-sig',newline='') as f, open(out/'qualifying_awards.csv','w',encoding='utf-8-sig',newline='') as o:
        w=csv.writer(o); w.writerow(['SIREN']+fields)
        for r in reader(f,',',fields):
            stats['decp_rows']+=1
            if not ('2024-01-01'<=r['dateNotification'][:10]<='2024-12-31' and r['modification_id']=='0'): continue
            try:
                amount=Decimal(r['montant'])
                if not amount.is_finite() or amount<1000000: continue
            except InvalidOperation: continue
            s=siren(r['titulaire_id'],r['titulaire_typeIdentifiant'])
            if s is None: stats['excluded_supplier_id_rows']+=1; continue
            cohort[s]+=1; w.writerow([s]+[r[k] for k in fields])
    if not cohort: raise ValueError('Empty procurement cohort')
    write(out/'supplier_cohort.csv',['SIREN','qualifying_award_rows'],sorted(cohort.items()))
    fields=['id','dateparution','registre','commercant','jugement','typeavis_lib']
    with open(a.bodacc,encoding='utf-8-sig',newline='') as f, open(out/'matched_notices.csv','w',encoding='utf-8-sig',newline='') as o, open(out/'liquidation_notices.csv','w',encoding='utf-8-sig',newline='') as l:
        w=csv.writer(o); w.writerow(['SIREN','judgment_nature']+fields)
        lw=csv.writer(l); lw.writerow(['id','dateparution','registre','judgment_nature','typeavis_lib'])
        for r in reader(f,';',fields):
            stats['bodacc_rows']+=1
            if not START<=r['dateparution'][:10]<=END: continue
            if not r['jugement']: continue
            try: n=json.loads(r['jugement']).get('nature','') or ''
            except (ValueError,AttributeError): stats['unparseable_judgments']+=1; continue
            if n not in LABELS:
                if 'liquidation' in n.lower(): other_liquidations[n]+=1
                continue
            labels[n]+=1
            lw.writerow([r['id'],r['dateparution'],r['registre'],n,r['typeavis_lib']])
            ids=set()
            for x in r['registre'].split(','):
                v=''.join(x.split())
                if re.fullmatch(r'[0-9]{9}',v): ids.add(v)
                elif re.fullmatch(r'[0-9]{14}',v): ids.add(v[:9])
            for s in sorted(ids & cohort.keys()):
                matches[s]+=1; w.writerow([s,n]+[r[k] for k in fields])
    if not stats['bodacc_rows'] or not labels: raise ValueError('No liquidation notices in input; check export')
    if stats['unparseable_judgments']: raise ValueError('Unparseable judgments: inspect source before resolution')
    write(out/'matched_suppliers.csv',['SIREN','qualifying_award_rows','matching_notice_rows'],[(s,cohort[s],matches[s]) for s in sorted(matches)])
    (out/'resolution_count.txt').write_text(str(len(matches))+'\n')
    audit={'processed_utc':datetime.now(timezone.utc).isoformat(),'publication_window':[START,END],'counts':dict(stats),'cohort_size':len(cohort),'qualifying_award_rows':sum(cohort.values()),'matched_suppliers':len(matches),'judgment_labels':sorted(LABELS),'qualifying_notice_counts_by_label':dict(labels),'other_liquidation_labels':dict(other_liquidations),'source_sha256':{'decp':sha(a.decp),'bodacc':sha(a.bodacc)},'identifier_policy':'Format only; no checksum or registry validation; all-zero identifiers are not specially excluded.'}
    (out/'audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(audit,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
