"""Serial loopback ASR probe; JSONL contains metadata only."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import http.client
import json
import math
from pathlib import Path
import re
import time
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--token-file', type=Path, required=True)
    parser.add_argument('--audio', type=Path, required=True)
    parser.add_argument('--content-type', required=True)
    parser.add_argument('--count', type=int, required=True)
    parser.add_argument('--interval', type=float, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or args.count < 1 or not math.isfinite(args.interval) or args.interval < 0:
        parser.error('invalid port, count or interval')
    token = args.token_file.read_text(encoding='utf-8').strip()
    if not re.fullmatch(r'[a-f0-9]{64}', token):
        parser.error('invalid token file')
    payload = args.audio.read_bytes()
    headers = {'X-A1-ASR-Token': token, 'Content-Type': args.content_type,
               'X-A1-Audio-SHA256': hashlib.sha256(payload).hexdigest()}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    failures = Counter()
    totals = []
    succeeded = 0
    with args.out.open('w', encoding='utf-8') as output:
        for i in range(1, args.count + 1):
            probes = [('POST', '/v1/transcribe')]
            if i % 50 == 0:
                probes.append(('GET', '/healthz'))
            for method, path in probes:
                started = time.perf_counter()
                row = {'i': i, 'time': datetime.now(timezone.utc).isoformat(), 'method': method,
                       'status': None, 'code': None, 'text_length': 0, 'metrics': {}}
                request = urllib.request.Request(f'http://127.0.0.1:{args.port}{path}',
                                                 data=payload if method == 'POST' else None,
                                                 headers=headers, method=method)
                try:
                    try:
                        response = opener.open(request, timeout=65)
                    except urllib.error.HTTPError as error:
                        response = error
                    with response:
                        row['status'] = response.code
                        if 300 <= response.code < 400:
                            row['code'] = 'REDIRECT_REFUSED'
                        else:
                            data = json.loads(response.read())
                            row['code'] = data.get('code')
                            row['text_length'] = len(data.get('text', ''))
                            row['metrics'] = data.get('metrics', {})
                except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
                    row['code'] = 'ASR_CONNECTION_OR_RESPONSE_FAILED'
                row['elapsed_seconds'] = round(time.perf_counter() - started, 6)
                output.write(json.dumps(row, ensure_ascii=False) + '\n')
                output.flush()
                if method == 'POST':
                    if row['status'] == 200 and row['text_length'] > 0:
                        succeeded += 1
                    else:
                        failures[row['code'] or f"HTTP_{row['status']}"] += 1
                    total = row['metrics'].get('total_seconds')
                    if type(total) in (int, float) and math.isfinite(total):
                        totals.append(total)
            if i < args.count:
                time.sleep(args.interval)
    totals.sort()
    def percentile(fraction):
        return totals[max(0, math.ceil(len(totals) * fraction) - 1)] if totals else None
    print(json.dumps({'success': succeeded, 'failures_by_code': dict(failures),
                      'p50_total_seconds': percentile(.5), 'p95_total_seconds': percentile(.95)}, sort_keys=True))


if __name__ == '__main__':
    main()
