"""Render the architecture and matched-authority result figures."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch


ROOT = Path(__file__).resolve().parent
FIGURES = ROOT / 'figures'
INK = '#192739'
NAVY = '#16456A'
TEAL = '#137C77'


def architecture():
    fig, ax = plt.subplots(figsize=(10.2, 3.7))
    ax.set(xlim=(0, 10), ylim=(0, 3.7))
    ax.axis('off')

    def box(x, y, w, h, title, sub, tone=NAVY, fill='#F2F7FA'):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0.04,rounding_size=0.08',
                                    ec=tone, fc=fill, lw=1.2))
        ax.text(x + w / 2, y + h * .68, title, ha='center', va='center', color=tone, weight='bold', size=10)
        ax.text(x + w / 2, y + h * .29, sub, ha='center', va='center', color=INK, size=8)

    def arrow(start, end, color=NAVY):
        ax.annotate('', xy=end, xytext=start, arrowprops={'arrowstyle': '-|>', 'lw': 1.15, 'color': color})

    box(.18, 1.18, 1.68, .80, 'LLM planner', 'Proposes one action', '#8D4F17', '#FFF6E9')
    box(2.34, 1.18, 1.77, .80, 'Trusted host', 'MCP client + review', TEAL, '#EFF9F7')
    box(4.62, 1.18, 1.68, .80, 'MCP gateway', 'Exact grant check')
    box(6.78, 1.18, 1.49, .80, 'AppContainer', 'Restricted worker')
    box(8.70, 1.18, 1.15, .80, 'File', 'Windows ACL')
    box(2.34, 2.63, 2.40, .78, 'User + grant controller', 'Select, approve, replace, revoke', TEAL, '#EFF9F7')
    box(4.62, .05, 1.68, .62, 'SQLite records', 'Status and memory')
    box(6.78, 2.63, 1.96, .78, 'Trusted launcher', 'Independent file ACL', TEAL, '#EFF9F7')
    for left, right in ((1.86, 2.34), (4.11, 4.62), (6.30, 6.78), (8.27, 8.70)):
        arrow((left, 1.58), (right, 1.58))
    arrow((3.22, 2.63), (3.22, 2.00), TEAL)
    arrow((7.53, 2.63), (7.53, 2.00), TEAL)
    arrow((5.46, 1.18), (5.46, .69))
    ax.text(.2, 2.17, 'Untrusted proposal', size=8, color='#8D4F17')
    ax.text(4.37, 1.82, 'stdio', size=7, ha='center', color=NAVY)
    ax.text(3.31, 2.33, 'Reviewed scope', size=7.8, color=TEAL)
    ax.text(7.59, 2.33, 'OS permissions', size=7.8, color=TEAL)
    ax.text(6.55, .34, 'Grant replacement/revocation evaluated separately', size=7.8, color=INK)
    fig.savefig(FIGURES / 'architecture.png', dpi=230, bbox_inches='tight', facecolor='white')
    plt.close(fig)


def burden():
    data = json.loads((ROOT / 'lifecycle_results.json').read_text(encoding='utf-8'))['scope_replacement']
    fig, ax = plt.subplots(figsize=(7.6, 2.8))
    rows = [('Accumulating scope', 'accumulate', '#B36530'),
            ('Refreshed static / dynamic', 'dynamic', TEAL), ('Per-call', 'per_call', NAVY)]
    for label, key, tone in rows:
        row = data[key]
        x, y = row['reviews'] + row['extra_prompts'], row['retired_scope_effects']
        ax.scatter(x, y, color=tone, s=72, zorder=3)
        ax.annotate(label, (x, y), xytext=(8, 8 if y == 0 else 0), textcoords='offset points',
                    va='center', color=INK, fontsize=9)
    ax.set(xlabel='Approval decisions (initial + replacement + per-call)',
           ylabel='Retired-scope reads\nthat succeeded', xlim=(1.75, 4.85), ylim=(-.25, 1.26), xticks=[2, 3, 4], yticks=[0, 1])
    ax.grid(axis='y', color='#DCE5EB')
    ax.spines[['top', 'right']].set_visible(False)
    fig.tight_layout()
    fig.savefig(FIGURES / 'scope_tradeoff.png', dpi=230, bbox_inches='tight', facecolor='white')
    plt.close(fig)


if __name__ == '__main__':
    FIGURES.mkdir(exist_ok=True)
    architecture()
    burden()
