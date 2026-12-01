"""Recalculate R07 application throughput from Windows and authenticated target evidence."""
import argparse
from collections import Counter
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import statistics
import zipfile

def csv_records(z,name):
    if name not in z.namelist():
        return []
    return list(csv.DictReader(io.StringIO(z.read(name).decode('utf-8-sig')),strict=True))

def num(value):
    try:
        return float(value)
    except (ValueError,TypeError):
        return None

def ts(value):
    return datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()

def compact_stats(values):
    values=[v for v in values if v is not None]
    if not values:
        return {'n':0}
    return {'n':len(values),'min':round(min(values),6),'median':round(statistics.median(values),6),'max':round(max(values),6)}

def series(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.is_file() else []

def vps_interval(rows,start,end):
    left,right=ts(start),ts(end)
    keep=[value for value in rows if value.get('type')=='sample' and left<=ts(value['sample_utc'])<=right]
    result={'points':len(keep)}
    if len(keep)<2:
        return result
    first,last=keep[0],keep[-1]
    span=ts(last['sample_utc'])-ts(first['sample_utc'])
    if span<=0:
        return result
    result['covered_s']=round(span,3)
    result['interfaces']={}
    for iface, initial in first.get('net',{}).items():
        a=initial.get('data',{})
        b=last.get('net',{}).get(iface,{}).get('data',{})
        common=[key for key in ('tx_bytes','rx_bytes','tx_dropped','rx_dropped') if key in a and key in b and b[key]>=a[key]]
        d={key:b[key]-a[key] for key in common}
        result['interfaces'][iface]={'delta':d,**{key.replace('_bytes','_mbps'):round(d[key]*8/span/1e6,6)
                                                     for key in common if key.endswith('_bytes')}}
    cpu_a=first.get('cpu',{}).get('data')
    cpu_b=last.get('cpu',{}).get('data')
    if cpu_a and cpu_b:
        delta=[b-a for a,b in zip(cpu_a,cpu_b)]
        total=sum(delta)
        if total>0 and min(delta)>=0:
            result['cpu_busy_pct']=round(100*(total-delta[3]-delta[4]-delta[7])/total,4)
            result['cpu_steal_pct']=round(100*delta[7]/total,4)
    result['socket_counts']={}
    for key in ('tcp_front','tcp_backend','udp_path'):
        counts=[r[key]['data']['count'] for r in keep if 'data' in r.get(key,{}) and 'count' in r[key]['data']]
        if counts:
            result['socket_counts'][key]={'min':min(counts),'max':max(counts)}
    return result

def analyze(windows,target,vps_dir):
    with zipfile.ZipFile(windows) as z:
        if z.testzip() or any(f.file_size>7_000_000 for f in z.infolist()):
            raise ValueError('bad R07 archive')
        names=z.namelist()
        if len(set(names))!=len(names) or any('/' in n or '\\' in n for n in names):
            raise ValueError('unexpected archive paths')
        manifest=json.loads(z.read('run.json').decode('utf-8-sig'))
        requests=csv_records(z,'requests.csv')
        candidate=csv_records(z,'candidate.csv')
        candidate_status=json.loads(z.read('candidate-status.json').decode('utf-8-sig')) if 'candidate-status.json' in names else None
        supplementary={name:csv_records(z,name) for name in names if name.endswith('.csv') and name not in {'requests.csv','candidate.csv'}}
    records=series(target)
    by_trial={}
    for row in records:
        if not row.get('trial'):
            continue
        if row['trial'] in by_trial:
            raise ValueError('duplicate target trial')
        by_trial[row['trial']]=row
    logs={role:series(vps_dir/(role+'.jsonl')) for role in ('CS','TW')}
    output={'manifest':manifest,'candidate':candidate,'candidate_status':candidate_status,'windows_aux':supplementary,
            'Bulk':{},'probes':[],'target_events':dict(Counter(x.get('kind') for x in records)),
            'hy2_auth_events':[],'private_endpoint_checks':{}}
    test_stamps=[ts(r[k]) for r in requests for k in ('start_utc','end_utc')]
    if test_stamps:
        low,high=min(test_stamps),max(test_stamps)
        output['hy2_auth_events']=[e for x in logs['TW'] if x.get('type')=='hy2_journal' for e in x.get('data',[])
                                   if low<=ts(e['utc'])<=high]
    for r in requests:
        trial=r['trial']
        a=by_trial.get(trial)
        direction=r['direction']
        sec=num(r['total_s'])
        result={'trial':trial,'slot':r['slot'],'protocol':r['protocol'],'request':r['request'],
                'direction':direction,'start_utc':r['start_utc'],'end_utc':r['end_utc'],
                'status':r['status'],'http':r['http'],'total_s':sec,'ttfb_s':num(r['ttfb_s']),
                'requested_bytes':num(r['requested_bytes']),'windows_sent_bytes':num(r['windows_sent_bytes']),
                'windows_received_bytes':num(r['windows_received_bytes']),'target_confirmed':a is not None,
                'parent_trial':r['parent_trial'],'overlap_download_progress_bytes':num(r['overlap_download_progress_bytes']),
                'overlap_process_ms':num(r['overlap_process_ms'])}
        if a:
            result['target']={k:a.get(k) for k in ('requested_bytes','received_bytes','transferred_bytes','elapsed_ms','status','outcome','start_utc','end_utc')}
            dst_received=a.get('received_bytes') if direction=='upload' else result['windows_received_bytes']
        else:
            dst_received=None if direction=='upload' else result['windows_received_bytes']
        result['effective_received_bytes']=dst_received
        result['mbps']=round(dst_received*8/sec/1e6,6) if sec and sec>0 and dst_received is not None else None
        if r['request'] in ('bulk_upload','bulk_download','candidate_upload'):
            result['complete']=bool(a and a.get('outcome')=='complete' and r['status']=='ok'
                and dst_received==num(r['requested_bytes'])
                and (direction!='upload' or r['receipt_trial_matches'].lower()=='true'
                     and num(r['server_received_bytes'])==dst_received))
            result['vps']={k:vps_interval(v,r['start_utc'],r['end_utc']) for k,v in logs.items()}
            output['Bulk'].setdefault(r['protocol'],{}).setdefault(direction,[]).append(result)
        else:
            output['probes'].append(result)
    output['bulk_summary']={k:{d:{'complete':sum(s['complete'] for s in rows),
                                     'attempted':len(rows),'valid_mbps':compact_stats(s['mbps'] for s in rows if s['complete'])}
                                for d,rows in directions.items()}
                            for k,directions in output['Bulk'].items()}
    output['private_endpoint_checks']={'upload_client_rows':sum(r['direction']=='upload' for r in requests),
        'upload_matching_target_trials':sum(r['direction']=='upload' and r['trial'] in by_trial for r in requests),
        'bulk_upload_matching_target_trials':sum(r['request']=='bulk_upload' and r['trial'] in by_trial for r in requests)}
    output['probe_ttfb']={name:compact_stats(r['ttfb_s'] for r in output['probes']
                                    if r['protocol']==name and r['status']=='ok' and r['direction']=='ping')
                          for name in ('HY2','VLESS')}
    return output

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('windows_zip',type=Path)
    parser.add_argument('target_log',type=Path)
    parser.add_argument('vps_dir',type=Path)
    args=parser.parse_args()
    print(json.dumps(analyze(args.windows_zip,args.target_log,args.vps_dir),indent=2,ensure_ascii=False))
