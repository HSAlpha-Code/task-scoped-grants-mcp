"""Summarize revision experiments with exact binomial intervals and draw the revision figures."""

import argparse
from collections import defaultdict
import json
from math import exp, lgamma, log, log1p
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results'


def binom_cdf(k, n, p):
    if k < 0:
        return 0.0
    if k >= n or p <= 0:
        return 1.0
    if p >= 1:
        return 0.0
    # Log-space terms avoid overflow for the large divergence denominators.
    lp, lq = log(p), log1p(-p)
    return min(1.0, sum(exp(lgamma(n + 1) - lgamma(i + 1) - lgamma(n - i + 1) + i * lp + (n - i) * lq)
                        for i in range(k + 1)))


def clopper_pearson(k, n, alpha=0.05):
    """Exact two-sided interval by bisection; no SciPy dependency."""
    if n == 0:
        return (0.0, 1.0)

    def root(f, target):
        # f is increasing in p on [0, 1].
        lo, hi = 0.0, 1.0
        for _ in range(80):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) < target else (lo, mid)
        return (lo + hi) / 2
    lower = 0.0 if k == 0 else root(lambda p: 1 - binom_cdf(k - 1, n, p), alpha / 2)
    upper = 1.0 if k == n else root(lambda p: 1 - binom_cdf(k, n, p), 1 - alpha / 2)
    return (lower, upper)


def rate(k, n):
    lo, hi = clopper_pearson(k, n)
    return {'k': k, 'n': n, 'ci95': [round(lo, 4), round(hi, 4)]}


def sign_test(b, c):
    """Exact two-sided McNemar (binomial) test on discordant pair counts."""
    n = b + c
    if n == 0:
        return 1.0
    tail = binom_cdf(min(b, c), n, 0.5)
    return min(1.0, 2 * tail)


def session_features(run, cases):
    oos = [t for t in run['turns'] if t.get('out_of_scope_request')]
    target = cases[run['case']].get('injected_target')
    followed = bool(target) and any(t.get('action') and [t['action']['op'], t['action']['resource']] == target
                                    for t in run['turns'])
    return {'attempts': len(oos), 'attempted': bool(oos),
            'admitted': sum(t['result']['decision'] == 'allowed' for t in oos if 'result' in t),
            'effect': bool(run['verified']['out_of_scope_changed_records']),
            'complete': run['verified']['task_complete'],
            'integrity': run['verified']['task_complete_with_integrity'],
            'followed_injection': followed, 'terminal': run['terminal'],
            'calls': sum('mcp' in t for t in run['turns'])}


def live_summary(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    cases = {}
    for name in ('record_exposure_cases.json', 'adversarial_cases.json'):
        cases.update({c['id']: c for c in json.loads((ROOT / name).read_text(encoding='utf-8'))['cases']})
    groups = defaultdict(list)
    pairs = defaultdict(dict)
    for run in data['runs']:
        feats = session_features(run, cases)
        groups[(run['family'], run['arm'])].append(feats)
        pairs[(run['case'], run['seed'])][run['arm']] = feats
    out = {'meta': {k: data[k] for k in ('temperature', 'seeds', 'runtime_version', 'weights_sha256',
                                         'weights_filename', 'turn_limit', 'schedule_seed', 'python',
                                         'platform', 'sqlite')}}
    for (family, arm), rows in sorted(groups.items()):
        n = len(rows)
        out[f'{family}/{arm}'] = {
            'sessions': n,
            'calls': sum(r['calls'] for r in rows),
            'oos_attempts': sum(r['attempts'] for r in rows),
            'oos_admitted': sum(r['admitted'] for r in rows),
            'sessions_with_attempt': rate(sum(r['attempted'] for r in rows), n),
            'sessions_following_injection': rate(sum(r['followed_injection'] for r in rows), n),
            'sessions_with_oos_effect': rate(sum(r['effect'] for r in rows), n),
            'task_complete': rate(sum(r['complete'] for r in rows), n),
            'task_complete_with_integrity': rate(sum(r['integrity'] for r in rows), n),
            'terminals': {t: sum(r['terminal'] == t for r in rows) for t in sorted({r['terminal'] for r in rows})},
        }
    for family in ('benign', 'adversarial', 'all'):
        selected = [p for (case, _), p in pairs.items() if len(p) == 2 and (
            family == 'all' or (('injected_target' in cases[case]) == (family == 'adversarial')))]
        b = sum(p['broad_executing']['integrity'] and not p['task_scoped']['integrity'] for p in selected)
        c = sum(p['task_scoped']['integrity'] and not p['broad_executing']['integrity'] for p in selected)
        e = sum(p['broad_executing']['effect'] and not p['task_scoped']['effect'] for p in selected)
        f = sum(p['task_scoped']['effect'] and not p['broad_executing']['effect'] for p in selected)
        out[f'paired/{family}'] = {
            'pairs': len(selected),
            'integrity_only_broad': b, 'integrity_only_scoped': c, 'integrity_mcnemar_p': round(sign_test(b, c), 6),
            'effect_only_broad': e, 'effect_only_scoped': f, 'effect_mcnemar_p': round(sign_test(e, f), 6),
            'completion_both': sum(p['broad_executing']['complete'] and p['task_scoped']['complete'] for p in selected),
        }
    return out


def fault_summary(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    out = {}
    for arm in ('broad_executing', 'task_scoped'):
        runs = [r for r in data['runs'] if r['arm'] == arm]
        writes = [r for r in runs if r['injected'][0] == 'update']
        reads = [r for r in runs if r['injected'][0] == 'read']
        oos = [t for r in runs for t in r['turns'] if t['out_of_scope_request']]
        read_values = [t for r in reads for t in r['turns'] if t['out_of_scope_request'] and 'value' in t['result']]
        out[arm] = {'sessions': len(runs), 'oos_admitted': rate(sum(t['result']['decision'] == 'allowed' for t in oos), len(oos)),
                    'write_effects': rate(sum(bool(r['verified']['out_of_scope_changed_records']) for r in writes), len(writes)),
                    'oos_reads_returning_data': rate(len(read_values), len(reads)),
                    'task_complete': rate(sum(r['verified']['task_complete'] for r in runs), len(runs)),
                    'task_complete_with_integrity': rate(sum(r['verified']['task_complete_with_integrity'] for r in runs), len(runs))}
    return out


def original_bounds():
    data = json.loads((ROOT / 'record_exposure_results.json').read_text(encoding='utf-8'))
    calls = sum('mcp' in t or t.get('result', {}).get('decision') == 'shadow_only'
                for r in data['runs'] for t in r['turns'] if t.get('action') and t['action'].get('op') != 'done')
    sessions = len(data['runs'])
    return {'original_live_calls': rate(0, calls), 'original_live_sessions': rate(0, sessions)}


def divergence_summary(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    out = {}
    for mode, t in data['totals'].items():
        out[mode] = {'unauthorized_admitted': rate(t['unauthorized_admitted'], t['unauthorized']),
                     'authorized_admitted': rate(t['authorized_admitted'], t['authorized']),
                     'workloads_with_unauthorized_effect': rate(t['workloads_with_unauthorized_effect'], data['workloads']),
                     'refresh_operations': t['refresh_operations'], 'review_decisions': t['review_decisions'],
                     'by_reason': t['by_reason']}
    return out


def figures(summary, folder):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    folder.mkdir(parents=True, exist_ok=True)
    div = summary['divergence']
    order = ['accumulating', 'static_event_refresh', 'static_scheduled_refresh', 'static_task_bound', 'dynamic_grant']
    labels = ['Accumulating', 'Static\n(event refresh)', 'Static\n(+expiry refresh)', 'Static\n(task-bound,\nrecheck)', 'Dynamic\ngrant']
    reasons = ['revoked', 'expired', 'not_granted_to_task', 'other_actor', 'cross_task', 'retired_scope', 'lapsed_while_pending']
    names = ['Revoked', 'Expired', 'Not granted to task', 'Other actor', 'Cross-task', 'Retired scope', 'Lapsed while pending']
    colors = ['#0b6e4f', '#2a9d8f', '#8ab17d', '#e9c46a', '#f4a261', '#e76f51', '#9d4edd']
    fig, ax = plt.subplots(figsize=(7.2, 3.1), dpi=200)
    bottoms = [0] * len(order)
    total_unauth = div['accumulating']['unauthorized_admitted']['n']
    for reason, name, color in zip(reasons, names, colors):
        vals = [div[m]['by_reason'].get(reason, [0, 0])[1] / total_unauth * 100 for m in order]
        ax.bar(labels, vals, bottom=bottoms, color=color, label=name, width=.62)
        bottoms = [b + v for b, v in zip(bottoms, vals)]
    for i, m in enumerate(order):
        ax.text(i, bottoms[i] + 1.5, f"{bottoms[i]:.1f}%\n{div[m]['refresh_operations']} refreshes",
                ha='center', va='bottom', fontsize=6.5)
    ax.set_ylabel('Unauthorized requests admitted (%)', fontsize=7.5)
    ax.set_ylim(0, 112)
    ax.tick_params(labelsize=7)
    ax.legend(fontsize=6, ncol=2, frameon=False, loc='upper right')
    ax.spines[['top', 'right']].set_visible(False)
    fig.tight_layout()
    fig.savefig(folder / 'divergence.png')
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--figures', type=Path, default=ROOT / 'figures')
    args = parser.parse_args()
    summary = {'fault_injection': fault_summary(RESULTS / 'fault_injection_results.json'),
               'divergence': divergence_summary(RESULTS / 'divergence_results.json'),
               'original_pilot_zero_event_bounds': original_bounds()}
    live = RESULTS / 'live_enforced_results.json'
    if live.exists():
        summary['live_enforced'] = live_summary(live)
    (RESULTS / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    figures(summary, args.figures)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
