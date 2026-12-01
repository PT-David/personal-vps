"""Read Windows CSV and private VPS results, with matched experiment summaries."""

import argparse
from collections import Counter
import csv
import io
import json
import math
from pathlib import Path
import statistics
import zipfile

HOSTS=('CS','YT')
FILES={'tcp.csv','udp.csv','run.json'}


def read_archive(path):
    with zipfile.ZipFile(path) as archive:
        items=archive.infolist()
        if len(items)>3 or len(items)!=len({i.filename for i in items}) or any(
            i.filename not in FILES or i.file_size>4_000_000 for i in items
        ):
            raise ValueError('unexpected R05 archive contents')
        if archive.testzip() or 'run.json' not in archive.namelist():
            raise ValueError('corrupt or incomplete R05 archive')
        manifest=json.loads(archive.read('run.json').decode('utf-8-sig'))
        data={}
        for name in ('tcp.csv','udp.csv'):
            if name in archive.namelist():
                data[name]=list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig')),strict=True))
            else:
                data[name]=[]
        return manifest, data['tcp.csv'], data['udp.csv']


def finite(value):
    try:
        num=float(value)
    except (ValueError,TypeError):
        return None
    return num if math.isfinite(num) else None


def stats(values):
    xs=[value for value in values if value is not None]
    return dict(n=len(xs),min=round(min(xs),5),median=round(statistics.median(xs),5),max=round(max(xs),5)) if xs else dict(n=0)


def delta(sample, key):
    left,right=sample.get('tcp_start',{}).get(key),sample.get('tcp_end',{}).get(key)
    return right-left if left is not None and right is not None and right >= left else None


def ratio(a,b):
    return 100*a/b if a is not None and b and b>0 else None


def row_stats(rows, server):
    selected=[(r,server.get(r['trial'])) for r in rows]
    matched=[(r,s) for r,s in selected if s is not None]
    def payload(row, sample):
        received=int(row['received_bytes'])
        return min(received,sample['queued_bytes']) if sample and 'queued_bytes' in sample else received

    def partial_rate(row, sample):
        elapsed=finite(row['payload_seconds'])
        return 8*payload(row,sample)/(elapsed*1_000_000) if elapsed else None

    return {
        'n':len(rows),'outcomes':dict(Counter(r['status'] for r in rows)),
        'complete_mbps':stats(finite(r['observed_mbps']) for r in rows if r['status']=='ok'),
        'partial_mbps':stats(partial_rate(r,s) for r,s in selected if r['status']!='ok' and payload(r,s)>0),
        'received_bytes':[payload(r,s) for r,s in selected],
        'potential_control_tail_bytes':[int(r['received_bytes'])-payload(r,s) for r,s in selected],
        'server_matched':len(matched),
        'mss':sorted({r['sender_tcp_info_mss'] for r in rows if int(r['sender_tcp_info_mss'])>0}),
        'notsent_lowat':sorted({int(r['notsent_lowat']) for r in rows if r['cc']=='bbr'}),
        'post_idle_first_byte_ms':stats(finite(r['post_warm_short_first_byte_ms']) for r in rows
                                        if r['status']=='ok' and r['profile'] in ('idle','lowat')),
        'tcp_end_sndbuf':stats(s.get('tcp_end',{}).get('sndbuf') for r,s in matched),
        'tcp_end_rcvbuf':stats(s.get('tcp_end',{}).get('rcvbuf') for r,s in matched),
        'tcp_end_send_window':stats(s.get('tcp_end',{}).get('snd_wnd_bytes') for r,s in matched),
        'end_rtt_ms':stats(s['tcp_end']['rtt_us']/1000 if 'rtt_us' in s['tcp_end'] else None for r,s in matched),
        'retrans_pct':stats(ratio(delta(s,'bytes_retrans'),delta(s,'bytes_sent')) for r,s in matched),
        'sndbuf_limited_ms':stats(delta(s,'sndbuf_limited_us')/1000 if delta(s,'sndbuf_limited_us') is not None else None for r,s in matched),
        'rwnd_limited_pct':stats(ratio(delta(s,'rwnd_limited_us'),delta(s,'busy_us')) for r,s in matched),
        'observed_sysctl':[
            dict(rmem=s['sysctl']['net.ipv4.tcp_rmem'][-1],wmem=s['sysctl']['net.ipv4.tcp_wmem'][-1],
                 core_rmem=s['sysctl']['net.core.rmem_max'][-1],core_wmem=s['sysctl']['net.core.wmem_max'][-1])
            for r,s in matched
        ],
    }


def describe_matrix(rows, server, size):
    entries=[]
    for start in range(0,len(rows),size):
        block=rows[start:start+size]
        if not block:
            continue
        a=block[0]['profile']
        b=next((r['profile'] for r in block if r['profile']!=a),None)
        group={'base':a,'candidate':b,'full_schedule':len(block)==size,
               'base_stats':row_stats([r for r in block if r['profile']==a],server),
               'candidate_stats':row_stats([r for r in block if r['profile']==b],server)}
        deltas=[]
        for j in range(0,len(block)-1,2):
            left,right=block[j:j+2]
            if left['profile']==right['profile'] or left['status']!='ok' or right['status']!='ok':
                continue
            base,cand=(left,right) if left['profile']==a else (right,left)
            ba,ca=finite(base['observed_mbps']),finite(cand['observed_mbps'])
            if ba and ca is not None:
                deltas.append(round(100*(ca/ba-1),5))
        group['paired_pct']=deltas
        entries.append(group)
    return entries


def report(path, root):
    manifest,tcp,udp=read_archive(path)
    choices={}
    for host in HOSTS:
        file=root/f'.{host}-events.jsonl'
        log=[json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
        samples={row['trial']:row for row in log if row['event']=='tcp'}
        windows=[row for row in tcp if row['endpoint']==host]
        groups={test:describe_matrix([r for r in windows if r['test']==test],samples,n)
                for test,n in [('buffer-screen',4),('mss-screen',4),('candidate-recheck',6),('post-idle-lowat',4),('queue-screen',4)]}
        choices[host]=dict(tcp_rows=len(windows), groups=groups,
                           nearby_tcp=[{k:r[k] for k in ('test','status','observed_mbps','received_bytes')}
                                       for r in windows if r['test'].endswith('nearby')],
                           udp_rows=[{k:r[k] for k in (
                               'phase','direction','target_mbps','datagram_bytes','status','actual_sent_packets',
                               'unique_received_packets','effective_send_mbps','effective_receive_mbps','loss_pct','jitter_ms',
                               'duplicate_packets','out_of_order_packets','receiver_os_error_counter_delta')
                           } for r in udp if r['endpoint']==host],
                           rollbacks={kind:sum(x['event']==kind for x in log) for kind in ('applied','restored','restore_unverified')},
                           server_finish=next((row for row in reversed(log) if row['event']=='finish'),None))
    return dict(manifest=manifest,hosts=choices)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--evidence-root',type=Path,default=Path(__file__).resolve().parent)
    args=parser.parse_args()
    print(json.dumps(report(args.archive,args.evidence_root),indent=2))
