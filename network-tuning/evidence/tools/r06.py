"""Match R06 Windows application bytes with bounded, sampled interface evidence."""

from collections import Counter
import argparse
import csv
from datetime import datetime
import io
import json
import math
from pathlib import Path
import statistics
import zipfile

ALLOWED={'run.json','requests.csv','groups.csv','series.csv','routes.csv','witness.csv'}


def stamp(value):
    return datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()


def number(value):
    try:
        v=float(value)
    except (TypeError,ValueError):
        return None
    return v if math.isfinite(v) else None


def stat(values):
    data=sorted(x for x in values if x is not None)
    if not data:
        return {'n':0}
    return {'n':len(data),'min':round(data[0],5),'median':round(statistics.median(data),5),
            'max':round(data[-1],5),'p10':round(data[max(0,math.ceil(.1*len(data))-1)],5)}


def client(archive):
    with zipfile.ZipFile(archive) as z:
        items=z.infolist()
        if len(items)>len(ALLOWED) or len(items)!=len({x.filename for x in items}) or any(
            f.filename not in ALLOWED or f.file_size>3_000_000 for f in items
        ) or z.testzip():
            raise ValueError('unexpected Windows archive')
        manifest=json.loads(z.read('run.json').decode('utf-8-sig'))
        files={n:list(csv.DictReader(io.StringIO(z.read(n).decode('utf-8-sig')),strict=True)) if n in z.namelist() else []
               for n in ALLOWED if n.endswith('.csv')}
    return manifest,files


def vps(path):
    if not path or not path.exists():
        return [],[]
    data=[json.loads(x) for x in path.read_text().splitlines()]
    return sorted([v for v in data if v['type']=='sample'],key=lambda x:x['sample_utc']), data


def one_second(rows):
    rates=[]
    previous=0
    for row in rows:
        secs=number(row['seconds'])
        count=int(row['cumulative_bytes'])
        delta=int(row['delta_bytes'])
        if secs and .8<=secs<=1.4 and previous>0 and int(row['primary_running'])>0 and delta>=0:
            rates.append(delta*8/1_000_000/secs)
        previous=count
    result=stat(rates)
    result['at_least_5_mbps_n']=sum(r>=5 for r in rates)
    return result


def scope_info(samples, group):
    left,right=(stamp(group[key]) for key in ('start_utc','end_utc'))
    inside=[row for row in samples if left<=stamp(row['sample_utc'])<=right]
    out={'points':len(inside)}
    if len(inside)<2:
        return out
    first,last=inside[0],inside[-1]
    start,end=stamp(first['sample_utc']), stamp(last['sample_utc'])
    seconds=end-start
    if seconds<=0: return out
    out.update(window_covered_s=round(seconds,4),begin_offset_s=round(start-left,4),end_offset_s=round(right-end,4))
    interfaces={}
    for label,c in first.get('net',{}).items():
        v=last.get('net',{}).get(label,{}).get('data')
        u=c.get('data')
        if not (u and v):continue
        delta={key:v[key]-u[key] for key in ('rx_bytes','tx_bytes','rx_dropped','tx_dropped') if key in u and key in v and v[key]>=u[key]}
        interfaces[label]={'delta':delta}
        for key in ('rx_bytes','tx_bytes'):
            if key in delta:
                interfaces[label][key.replace('_bytes','_mbps')]=round(delta[key]*8/seconds/1_000_000,5)
    out['interfaces']=interfaces
    cpu_1=first.get('cpu',{}).get('data');cpu_2=last.get('cpu',{}).get('data')
    if cpu_1 and cpu_2:
        d=[v-u for u,v in zip(cpu_1,cpu_2)]
        if sum(d)>0 and min(d)>=0:
            out['host_cpu_busy_pct']=round(100*(sum(d)-d[3]-d[4]-d[7])/sum(d),4)
            out['host_steal_pct']=round(100*d[7]/sum(d),4)
    for scope in ('tcp_front','tcp_backend','udp_path'):
        all_rows=[row[scope]['data'] for row in inside if scope in row and 'data' in row[scope]]
        if not all_rows:continue
        snapshots=[snap.get('sockets',[]) for snap in all_rows]
        delta_sent=delta_retrans=0
        measured_links=0
        prior={}
        for each in snapshots:
            current={s['id']:s for s in each}
            for ident,row in current.items():
                if ident in prior:
                    if all(k in row and k in prior[ident] and row[k]>=prior[ident][k] for k in ('bytes_sent','bytes_retrans')):
                        delta_sent+=row['bytes_sent']-prior[ident]['bytes_sent']
                        delta_retrans+=row['bytes_retrans']-prior[ident]['bytes_retrans']
                        measured_links+=1
            prior=current
        out[scope]={'min_count':min(r['count'] for r in all_rows),'max_count':max(r['count'] for r in all_rows),
            'cc':dict(Counter(socket.get('cc','unknown') for a in snapshots for socket in a)),
            'sent_counter_delta':delta_sent,'retrans_counter_delta':delta_retrans,'matched_socket_intervals':measured_links}
    return out


def analyze(archive,evidence,resume=None,resume_evidence=None):
    manifest,data=client(archive)
    runs=[manifest]
    discarded_checks=[]
    if resume:
        resumed,more=client(resume)
        if manifest.get('stopped_at')!='B1' or not resumed.get('resumed_after_a1') or resumed.get('sequence')!='B1 B2 A2':
            raise ValueError('archives do not describe an A1 interruption and its continuation')
        if stamp(resumed['start_utc'])<stamp(manifest['finish_utc']):
            raise ValueError('continuation overlaps the original Windows run')
        settings=('profile','http','socks_port','expected_country','sustained_bytes','sustained_timeout_s',
                  'single_bytes','sample_seconds','application_budget_bytes','tun_off_confirmed')
        if any(manifest[k]!=resumed[k] for k in settings):
            raise ValueError('continuation changed the measurement settings')
        discarded_checks=[r for r in data['routes.csv'] if r['group']!='A1']
        for name,rows in data.items():
            data[name]=[r for r in rows if r['group']=='A1']+more[name]
        runs.append(resumed)
    folders=[evidence]+([resume_evidence] if resume_evidence and resume_evidence!=evidence else [])
    sources={n:vps(evidence/(n+'.jsonl')) for n in ('CS','TW')}
    for folder in folders[1:]:
        for role,(samples,records) in sources.items():
            extra,log=vps(folder/(role+'.jsonl'))
            samples.extend(extra)
            samples.sort(key=lambda row:row['sample_utc'])
            records.extend(log)
    requests=data['requests.csv'];groups=data['groups.csv'];series=data['series.csv']
    windows=[(stamp(r['start_utc']),stamp(r['finish_utc'])) for r in runs]
    def during_run(value):
        t=stamp(value)
        return any(left<=t<=right for left,right in windows)
    summarize={'manifest':manifest,'runs':runs,'prior_route_checks':discarded_checks,'routes':data['routes.csv'],
        'client_witness':data['witness.csv'],'sources':{},'protocols':{}}
    for role,(samples,log) in sources.items():
        overlaps=[s for s in samples if during_run(s['sample_utc'])]
        ts=[x['tailscale']['data'] for x in overlaps if x.get('tailscale',{}).get('data')]
        auth=[event for x in log if x['type']=='hy2_journal' for event in x.get('data',[])
              if during_run(event['utc'])]
        summarize['sources'][role]={'samples':len(samples),'overlap_points':len(overlaps),
            'tailscale_direct_points':sum(bool(x.get('direct')) for x in ts),'tailscale_readback_points':len(ts),
            'auth_events':auth,
            'unavailable':dict(Counter(k for x in overlaps for k in ('tcp_front','tcp_backend','udp_path') if 'error' in x.get(k,{})))}
    for proto in ('VLESS','HY2'):
        picked=[r for r in requests if r['protocol']==proto and r['phase']!='route_check']
        summary={}
        for label in ('image','small_idle','single','parallel4','sustained'):
            rows=[r for r in picked if r['phase']==label and r['request']!='small_loaded']
            gr=[r for r in groups if r['phase']==label and r['protocol']==proto]
            g_by_group=[]
            for g in gr:
                sec=number(g['wall_s'])
                r=dict(group=g['group'],start_utc=g['start_utc'],end_utc=g['end_utc'],
                    complete=f"{g['complete_streams']}/{g['expected_streams']}",bytes=int(g['received_valid_bytes']),
                    mbps=round(int(g['received_valid_bytes'])*8/1_000_000/sec,5) if sec and sec>0 else None,
                    wall_s=sec)
                if label=='sustained':
                    r['series_mbps']=one_second([s for s in series if s['group']==g['group'] and s['phase']==label])
                    r['vps_wall_scope']={role:scope_info(s[0],g) for role,s in sources.items()}
                g_by_group.append(r)
            summary[label]=dict(request_outcomes=dict(Counter(r['status'] for r in rows)),
                ttfb_s=stat(number(r['ttfb_s']) for r in rows if r['status'] in ('ok','time_limited_partial')),
                valid_colo=sorted({r['cf_colo'] for r in rows if r['status'] in ('ok','time_limited_partial') and r['cf_colo']}),
                image_hash=sorted({r['image_sha256'] for r in rows if r.get('image_sha256')}),
                groups=g_by_group)
        loaded=[r for r in picked if r['request']=='small_loaded']
        valid=[r for r in loaded if int(r['load_progress_overlap_bytes'])>0]
        summary['load_small']={'attempted':len(loaded),'confirmed_overlap':len(valid),
            'statuses':dict(Counter(r['status'] for r in valid)),
            'ttfb_s':stat(number(r['ttfb_s']) for r in valid if r['status']=='ok'),
            'samples':[dict(group=r['group'],phase=r['phase'],status=r['status'],ttfb=number(r['ttfb_s']),
                            overlap_bytes=int(r['load_progress_overlap_bytes'])) for r in loaded]}
        summarize['protocols'][proto]=summary
    return summarize


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('zip',type=Path);parser.add_argument('vps_dir',type=Path)
    parser.add_argument('--resume',type=Path)
    parser.add_argument('--resume-vps-dir',type=Path)
    args=parser.parse_args()
    if args.resume_vps_dir and not args.resume:
        parser.error('--resume-vps-dir requires --resume')
    print(json.dumps(analyze(args.zip,args.vps_dir,args.resume,args.resume_vps_dir),indent=2))
