"""离线解析/排序基准，可传入旧版 ranking.py 做同机对比。"""
import importlib.util
import json
import statistics
import sys
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from booking.availability import parse_slots
from booking.ranking import build_candidates
from config.settings import default_court_order, default_court_tiers

rows = [{'WID': f'{a}{n}', 'CGBM': 'v', 'CGBM_DISPLAY': '粤海', 'CDMC': f'{a}{n}', 'text': '可预约'}
        for a in 'ABCD' for n in range(1,9)]
data = {'code': '0', 'datas': {'getOpeningRoom': {'rows': rows}}}
order, tiers = default_court_order(), default_court_tiers()
times = ('19:00-20:00', '20:00-21:00')


def measure(rank):
    elapsed = []
    for i in range(205):
        start = perf_counter()
        plans = rank({t: parse_slots(data, t) for t in times}, times, order, court_tiers=tiers)
        if i >= 5: elapsed.append((perf_counter()-start)*1000)
    return {'runs': len(elapsed), 'candidates': len(plans), 'mean_ms': round(statistics.mean(elapsed),3),
            'p95_ms': round(sorted(elapsed)[189],3), 'max_ms': round(max(elapsed),3)}


if __name__ == '__main__':
    output = {}
    if len(sys.argv) > 1:
        spec = importlib.util.spec_from_file_location('baseline_ranking', sys.argv[1])
        baseline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(baseline)
        output['v1.11.1'] = measure(baseline.build_candidates)
    output['v1.15.0'] = measure(build_candidates)
    print(json.dumps(output))
