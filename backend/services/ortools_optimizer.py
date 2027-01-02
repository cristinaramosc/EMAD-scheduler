"""Optimitzador CP-SAT (OR-Tools) sobre una proposta ja generada.

Les regles generals són aquí; les decisions concretes (noms de grups,
professors i assignatures) són a `data/regles_horari.json`.
"""
import os
import threading
import time
from collections import defaultdict

try:
    from ortools.sat.python import cp_model
    from backend.scheduler_engine.constraints.group_same_subject_day import (
        is_split_allowed,
        is_unconditionally_repeatable_subject,
        split_allowed_keys,
    )
    from backend.scheduler_engine.models.activity import Activity
    from backend.scheduler_engine.subject_utils import is_non_class_subject
    from backend.services.lunch import MORNING_GROUPS, AFTERNOON_GROUPS
except ModuleNotFoundError:  # pragma: no cover
    from ortools.sat.python import cp_model
    from scheduler_engine.constraints.group_same_subject_day import (
        is_split_allowed,
        is_unconditionally_repeatable_subject,
        split_allowed_keys,
    )
    from scheduler_engine.models.activity import Activity
    from scheduler_engine.subject_utils import is_non_class_subject
    from services.lunch import MORNING_GROUPS, AFTERNOON_GROUPS


class OptimizerError(RuntimeError):
    pass


def optimize(prev, CFG, R, FIX, PREF, locked, seconds, progress, stop, relax_fixes=False):
    """prev: activitats (dict) de la proposta de partida. Retorna (activitats, avisos)."""
    notes = []
    HN = CFG['hour_names']; H = {n: i for i, n in enumerate(HN)}; NS = len(HN) - 1
    DAYS = CFG['day_names']; F = Activity.__dataclass_fields__
    F = Activity.__dataclass_fields__
    low = lambda s: s.strip().lower()
    names = lambda s: [n.strip() for n in s.split(',') if n.strip()]
    def quarter(s): return '1q' if s.endswith(' 1Q') else '2q' if s.endswith(' 2Q') else None
    def is_meeting(a): return low(a['subject']).startswith('reuni') or 'conjunta' in low(a['subject']) or (low(a['subject']) == 'coordinació' and a['day'] == 'Dimecres' and a['start'] == '15:00')
    centre = defaultdict(int); items = []
    # Coordinació repartida per quadrimestre: les mateixes hores surten de la coordinació anual.
    for rule in R.get('coordinacio_per_quadrimestre', []):
        own = [a for a in prev if a['teacher'] == rule['professor']]
        if any(a['subject'] in ('Coordinació 1Q', 'Coordinació 2Q') for a in own): continue
        annual = [a for a in own if a['subject'] == 'Coordinació' and not is_meeting(a)]
        left = int(rule['hores'] * 2)
        if sum(a['duration'] for a in annual) < left:
            notes.append(f"No hi ha prou coordinació per repartir: {rule['professor']}"); continue
        changed = {}
        for a in sorted(annual, key=lambda x: -x['duration']):
            take = min(left, a['duration']); left -= take
            changed[a['id']] = a['duration'] - take
        next_id = max(a['id'] for a in prev)
        prev = [{**a, 'duration': changed.get(a['id'], a['duration'])} for a in prev]
        prev = [a for a in prev if a['duration'] > 0]
        for n, q in enumerate(('1Q', '2Q'), 1):
            prev.append({**annual[0], 'id': next_id + n, 'subject': 'Coordinació ' + q, 'duration': int(rule['hores'] * 2), 'day': '', 'start': ''})
    for a in prev:
        s = low(a['subject'])
        if s == 'dinar': continue
        if s.startswith('hores de centre'):
            centre[a['teacher']] += a['duration'] * (0.5 if quarter(a['subject']) else 1); continue
        items.append(a)
    centre = defaultdict(int, {t: int(round(v)) for t, v in centre.items()})
    blocked = CFG['blocked_slots']
    win = {low(k): v for k, v in CFG['group_time_window_constraints'].items()}
    def tut(a): return low(a['subject']) == 'tutoria'
    SPLIT = R['partida_obligatoria']
    def until(t, d):
        return min([H[b['des_de']] for b in R['bloquejos_extra'] if b['professor'] == t and DAYS.index(b['dia']) == d] or [NS])
    def allowed(a, d, s):
        dur = a['duration']; sl = range(s, s + dur)
        if s + dur > H['21:30']: return False
        for t in names(a['teacher']):
            if not is_meeting(a) and any((d, k) in blocked.get(('teacher', t), ()) for k in sl): return False
            if s + dur > until(t, d): return False
        for g in names(a['group']):
            if any((d, k) in blocked.get(('group', g), ()) for k in sl): return False
            w = win.get(low(g))
            if w and (480 + 30 * s < w['default'][0] or 480 + 30 * (s + dur) > w['default'][1]): return False
            for p in SPLIT:
                if g == p['grup'] and DAYS[d] == p['dia'] and s < H[p['des_de']] and s + dur > H[p['fins']]: return False
        return True
    m = cp_model.CpModel(); X = []
    for i, a in enumerate(items):
        v = {}
        if is_meeting(a):
            v[(DAYS.index(a['day']), H[a['start']])] = m.NewConstant(1)
        else:
            for d in range(5):
                for s in range(NS):
                    if any(a['subject'] == f['assignatura'] and DAYS[d] != f['dia'] for f in R['dia_fix']): continue
                    if a['group'] in locked and DAYS[d] + ' ' + HN[s] != a['day'] + ' ' + a['start']: continue
                    if allowed(a, d, s): v[(d, s)] = m.NewBoolVar(f'x{i}_{d}_{s}')
            if not v: raise OptimizerError(f"Sense cap franja possible: {a['subject']} · {a['group']} · {a['teacher']}")
            m.AddExactlyOne(v.values())
            here = (DAYS.index(a['day']), H[a['start']]) if a.get('day') in DAYS and a.get('start') in H else None
            for k, b in v.items(): m.AddHint(b, k == here)
        X.append(v)
    relaxed_fix_vars = []
    for su, g, t, dd, hh in FIX:
        lits = [b for i, a in enumerate(items) if a['subject'] == su and a['group'] == g and set(names(a['teacher'])) & set(names(t))
                for (d, k), b in X[i].items() if (not dd or DAYS[d] == dd) and (not hh or HN[k] == hh)]
        if lits and relax_fixes:
            missed = m.NewBoolVar('')
            m.AddBoolOr(lits + [missed])
            relaxed_fix_vars.append(missed)
        elif lits: m.AddBoolOr(lits)
        elif any(a['subject'] == su and a['group'] == g for a in items): notes.append(f'No es compleix el fix: {su} · {g} ({dd} {hh or ""})')
    def cover(i, d, k):
        dur = items[i]['duration']
        return [b for (dd, s), b in X[i].items() if dd == d and s <= k < s + dur]
    def on_day(i, d): return [b for (dd, s), b in X[i].items() if dd == d]
    def OR(lits, name=''):
        z = m.NewBoolVar(name)
        if lits:
            m.AddBoolOr(lits).OnlyEnforceIf(z)
            for l in lits: m.AddImplication(l, z)
        else: m.Add(z == 0)
        return z
    by_t = defaultdict(list); by_g = defaultdict(list); by_room = defaultdict(list)
    for i, a in enumerate(items):
        for t in names(a['teacher']): by_t[t].append(i)
        if not tut(a):
            for g in names(a['group']): by_g[g].append(i)
        if a.get('room'): by_room[a['room']].append(i)
    for t in centre: by_t[t]
    OWN = [None]
    class _P(list):
        own = []
        def append(self, x):
            list.append(self, x); self.own.append(OWN[0])
    pen = _P()
    def soft(lit, w): pen.append((w, lit))
    for missed in relaxed_fix_vars: soft(missed, 1_000_000)
    def spans(occ, d, tag):
        """inside[k]: entre la primera i l'última franja ocupada del dia."""
        st = [m.NewBoolVar('') for _ in range(len(HN))]; en = [m.NewBoolVar('') for _ in range(len(HN))]
        inside = []
        for k in range(len(HN)):
            m.AddImplication(occ[k], st[k]); m.AddImplication(occ[k], en[k])
            if k: m.AddImplication(st[k - 1], st[k]); m.AddImplication(en[k], en[k - 1])
            z = m.NewBoolVar(''); m.AddBoolOr([st[k].Not(), en[k].Not(), z]); inside.append(z)
            m.AddImplication(z, st[k]); m.AddImplication(z, en[k])
        for k in range(len(HN)):  # exactes: sense això es podien inventar forats
            m.AddBoolOr([st[k].Not(), occ[k]] + ([st[k - 1]] if k else []))
            m.AddBoolOr([en[k].Not(), occ[k]] + ([en[k + 1]] if k + 1 < len(HN) else []))
        return inside
    C = {}
    DIN = {}
    LONG = defaultdict(list)
    for t, ids in by_t.items():
        OWN[0] = ('T', t)
        total = centre.get(t, 0)
        present = []; lective = []
        for d in range(5):
            cl = []
            for k in range(len(HN)):
                z = None
                if total and k < H[R['hores_centre_fins'].get(t, '21:30')] and (d, k) not in blocked.get(('teacher', t), ()) and k < until(t, d):
                    z = {}
                    for q in ('1q', '2q'): z[q] = C[(t, d, k, q)] = m.NewBoolVar('')
                    diff = m.NewBoolVar(''); m.AddBoolOr([z['1q'].Not(), z['2q'], diff]); m.AddBoolOr([z['2q'].Not(), z['1q'], diff]); pen.append((2, diff))
                cl.append(z)
            occ = []; qocc = {'1q': [], '2q': []}
            for k in range(len(HN)):
                for q in ('1q', '2q'):
                    lits = [b for i in ids if quarter(items[i]['subject']) in (None, q) for b in cover(i, d, k)]
                    if cl[k] is not None: lits.append(cl[k][q])
                    m.AddAtMostOne(lits); qocc[q].append(lits)
                occ.append(OR(qocc['1q'][-1] + qocc['2q'][-1]))
            pres = OR([b for i in ids for b in on_day(i, d)] + [c[q] for c in cl if c is not None for q in ('1q', '2q')])
            present.append(pres)
            lective.append(OR([b for i in ids if not is_non_class_subject(items[i]['subject']) for b in on_day(i, d)]))
            # mínim de 2 h (obligatori) i 3 h (preferent)
            n = sum(occ)
            occq = {q: [OR(l) for l in qocc[q]] for q in ('1q', '2q')}
            for k in range(len(HN)):
                if cl[k] is None: continue
                for q, other in (('1q', '2q'), ('2q', '1q')):
                    if t in R['sense_hores_centre_parcials']: m.AddImplication(cl[k][q], cl[k][other])
                    else: m.AddBoolOr([cl[k][q].Not(), cl[k][other]] + [b for i in ids if quarter(items[i]['subject']) == other for b in cover(i, d, k)])
            for q in ('1q', '2q'): m.Add(sum(occq[q]) >= 4).OnlyEnforceIf(OR(occq[q]))
            three = m.NewBoolVar(''); m.Add(n >= 6).OnlyEnforceIf(three)
            short = m.NewBoolVar(''); m.AddBoolOr([pres.Not(), three, short]); soft(short, 8)
            # dinar: després del grup de matí i abans del de tarda
            M, A, L = [], [], []  # L: classe de dimecres a la tarda, demana dinar
            for i in ids:
                gs = {low(g) for g in names(items[i]['group'])}
                if not gs: continue
                for (dd, s), b in X[i].items():
                    if dd != d: continue
                    late_wed = (DAYS[d] == 'Dimecres' and (s >= H['14:00'] or s + items[i]['duration'] > H['15:00'])
                                and not is_non_class_subject(items[i]['subject']))
                    if late_wed: L.append(b)
                    if tut(items[i]): continue
                    if gs & AFTERNOON_GROUPS or (late_wed and s >= H['14:00']): A.append((s, s + items[i]['duration'], b))
                    elif gs & MORNING_GROUPS: M.append((s, s + items[i]['duration'], b))
            lunch = None
            if (M and A) or L:
                need = m.NewBoolVar('')
                hm = OR([b for _, _, b in M]); ha = OR([b for _, _, b in A])
                m.AddBoolOr([hm.Not(), ha.Not(), need])
                for b in L: m.AddImplication(b, need)
                opts = []
                for w in range(H['12:00'], H['16:00'] - 1):
                    l = m.NewBoolVar('')
                    for s, e, b in M:
                        if e > w: m.AddImplication(l, b.Not())
                    for s, e, b in A:
                        if s < w + 2: m.AddImplication(l, b.Not())
                    m.AddImplication(l, occ[w].Not()); m.AddImplication(l, occ[w + 1].Not())
                    opts.append((w, l))
                miss = m.NewBoolVar('')
                m.AddBoolOr([need.Not(), miss] + [l for _, l in opts]); soft(miss, 80000)
                m.AddAtMostOne([l for _, l in opts])
                DIN[(t, d)] = opts; lunch = opts
                for w, l in opts:  # dinar preferent de 13 a 14 o de 14 a 15
                    if w < H['13:00']: soft(l, R.get('pes_dinar_abans_13', 250))
                    elif w > H['14:00']: soft(l, R.get('pes_dinar_abans_13', 250) // 4)
            # hores de centre: en horari lectiu i mai per allargar la tarda
            slot = R.get('hores_centre_franja')
            for k in range(len(HN)):
                if cl[k] is None or not slot: continue
                mati, tarda = [[H[x] for x in slot[name]] for name in ('preferida', 'tarda')]
                cost = 0 if mati[0] <= k < mati[1] else slot['pes_tarda'] if tarda[0] <= k < tarda[1] else slot['pes_fora']
                for q in ('1q', '2q'):
                    if cost: soft(cl[k][q], cost)
                    if k >= H['14:00']:
                        after = [b for later in range(k + 1, len(HN)) for i in ids if quarter(items[i]['subject']) in (None, q) for b in cover(i, d, later)]
                        late = m.NewBoolVar(''); m.AddBoolOr([late, cl[k][q].Not()] + after); soft(late, slot['pes_al_final'])
            # ningú espera en un quadrimestre per una classe que només té a l'altre
            for q in ('1q', '2q'):
                inq = spans(occq[q], d, t)
                for k in range(len(HN)):
                    g = m.NewBoolVar(''); free = [inq[k], occq[q][k].Not()]
                    if lunch: free += [l.Not() for w, l in lunch if w <= k < w + 2]
                    m.AddBoolOr([x.Not() for x in free] + [g]); soft(g, R.get('pes_espera_quadrimestre', 900))
            inside = spans(occ, d, t)
            sp = sum(inside); m.Add(sp <= 24); ISLONG = m.NewBoolVar(''); m.Add(sp <= 18).OnlyEnforceIf(ISLONG.Not()); LONG[t].append(ISLONG)
            over = m.NewIntVar(0, 10, ''); m.Add(over >= sp - 18); pen.append((12, over)); o21 = m.NewIntVar(0, 10, ''); m.Add(o21 >= sp - 21); pen.append((1200, o21))
            for k in range(len(HN)):
                g = m.NewBoolVar(''); free = [inside[k], occ[k].Not()]
                if lunch: free += [l.Not() for w, l in lunch if w <= k < w + 2]
                m.AddBoolOr([x.Not() for x in free] + [g]); soft(g, 6)
        if total:
            for q in ('1q', '2q'): m.Add(sum(C[k] for k in C if k[0] == t and k[3] == q) == total)
        key = low(t)
        lim = CFG['teacher_max_attendance_days_constraints'].get(key)
        if lim:
            baseline_days = sum(
                any(
                    t in names(a.get('teacher', ''))
                    and a.get('day') == DAYS[d]
                    and a.get('start') in H
                    for a in prev
                )
                for d in range(5)
            )
            unscheduled_days = sum(
                not (a.get('day') in DAYS and a.get('start') in H)
                for a in prev
                if t in names(a.get('teacher', ''))
            )
            m.Add(sum(present) <= max(lim, baseline_days + unscheduled_days))
            excess = m.NewIntVar(0, len(present), '')
            m.Add(excess >= sum(present) - lim)
            soft(excess, 80000)
        lim = CFG['teacher_max_days_constraints'].get(key)
        if lim:
            baseline_days = sum(
                any(
                    items[i]['day'] == DAYS[d]
                    and items[i]['start'] in H
                    and not is_non_class_subject(items[i]['subject'])
                    for i in ids
                )
                for d in range(5)
            )
            unscheduled_days = sum(
                not (a.get('day') in DAYS and a.get('start') in H)
                for a in prev
                if t in names(a.get('teacher', ''))
                and not is_non_class_subject(a.get('subject', ''))
            )
            m.Add(sum(lective) <= max(lim, baseline_days + unscheduled_days))
            excess = m.NewIntVar(0, len(lective), '')
            m.Add(excess >= sum(lective) - lim)
            soft(excess, 80000)
    for t, l in LONG.items():
        third = m.NewIntVar(0, 5, ''); m.Add(third >= sum(l) - 2); pen.append((2000, third))
    for room, ids in by_room.items():
        for d in range(5):
            for k in range(len(HN)):
                for q in ('1q', '2q'):
                    m.AddAtMostOne([b for i in ids if quarter(items[i]['subject']) in (None, q) for b in cover(i, d, k)])
    PATI = set(R['grups_pati'])
    same_day_split = split_allowed_keys(CFG)
    BAL = {}
    for g, ids in by_g.items():
        OWN[0] = ('G', g)
        days = []
        for q in ('1q', '2q'):
            hi, lo, p1, p0 = [m.NewIntVar(0, len(HN), '') for _ in range(4)]
            BAL[(g, q)] = (hi, lo, p1, p0)
            sp_ = m.NewIntVar(0, len(HN), ''); m.Add(sp_ >= hi - lo); pen.append((200, sp_))
            pp = m.NewIntVar(0, len(HN), ''); m.Add(pp >= p1 - p0); pen.append((50, pp))
        subj = defaultdict(list)
        for i in ids: subj[(items[i]['subject'], items[i]['teacher'])].append(i)
        for d in range(5):
            for same in subj.values():
                for first_pos, first in enumerate(same):
                    for second in same[first_pos + 1:]:
                        first_activity, second_activity = items[first], items[second]
                        if is_unconditionally_repeatable_subject(first_activity['subject']):
                            continue
                        first_key = (
                            low(first_activity['subject']),
                            low(first_activity['group']),
                            low(first_activity['teacher']),
                        )
                        second_key = (
                            low(second_activity['subject']),
                            low(second_activity['group']),
                            low(second_activity['teacher']),
                        )
                        if is_split_allowed(same_day_split, first_key, second_key):
                            continue
                        m.Add(sum(on_day(first, d)) + sum(on_day(second, d)) <= 1)
            any_day = OR([b for i in ids for b in on_day(i, d)]); days.append(any_day)
            for q in ('1q', '2q'):
                occ = []
                for k in range(len(HN)):
                    lits = [b for i in ids if quarter(items[i]['subject']) in (None, q) for b in cover(i, d, k)]
                    m.AddAtMostOne(lits); occ.append(OR(lits))
                n = sum(occ)
                low_h = R.get('minim_hores_preferent', {}).get(g)
                if low_h:
                    short = m.NewBoolVar(''); m.Add(n >= int(low_h * 2)).OnlyEnforceIf(short.Not()); soft(short, 5002)
                if g in R['grups_cada_dia']: m.Add(n >= 1)
                for pref in R.get('inici_preferit', []):
                    if g not in pref['grups']: continue
                    first, used = H[pref['hora']], OR(occ)
                    for k in range(first): soft(occ[k], pref['pes'])
                    for k in range(first, len(HN) - 1):  # cada mitja hora de retard
                        late = m.NewBoolVar(''); m.AddBoolOr([late, used.Not(), OR(occ[:k + 1])]); soft(late, pref['pes'])
                hi, lo, p1, p0 = BAL[(g, q)]
                m.Add(hi >= n); m.Add(lo <= n).OnlyEnforceIf(OR(occ))
                mn = CFG['group_min_daily_hours_constraints'].get(g.upper())
                if mn:
                    red = R['minim_reduit']
                    if g == red['grup'] and q == red['quadrimestre']:
                        # el dia d'Audiovisuals (2Q), al 1Q n'hi ha prou amb 2,5 h
                        au = OR([b for i in ids if items[i]['subject'].startswith(red['quan_hi_ha']) for b in on_day(i, d)])
                        m.Add(n >= int(mn * 2)).OnlyEnforceIf([OR(occ), au.Not()]); m.Add(n >= int(red['hores'] * 2)).OnlyEnforceIf([OR(occ), au])
                    else: m.Add(n >= int(mn * 2)).OnlyEnforceIf(OR(occ))
                inside = spans(occ, d, g)
                # el grup no queda penjat en cap quadrimestre (el claustre no compta)
                gx = []
                for k in range(len(HN)):
                    if d == 2 and H['14:00'] <= k < H['16:00']: continue
                    z = m.NewBoolVar(''); m.AddBoolOr([inside[k].Not(), occ[k], z]); gx.append(z)
                ex = m.NewIntVar(0, len(HN), ''); m.Add(ex >= sum(gx) - 1); pen.append((5000, ex))
                if g in R['pati_despres_segona']:
                    # descans just després de la segona classe
                    cnt = sum(b for i in ids if quarter(items[i]['subject']) in (None, q) for b in on_day(i, d))
                    three = m.NewBoolVar(''); m.Add(cnt >= 3).OnlyEnforceIf(three); m.Add(cnt <= 2).OnlyEnforceIf(three.Not())
                    after = []
                    for k in range(H['9:00'], H['12:00'] + 1):
                        z = m.NewBoolVar(''); m.AddImplication(z, inside[k]); m.AddImplication(z, occ[k].Not())
                        m.Add(sum(b for i in ids if quarter(items[i]['subject']) in (None, q) for (dd, st), b in X[i].items() if dd == d and st + items[i]['duration'] <= k) == 2).OnlyEnforceIf(z)
                        after.append(z)
                    miss = m.NewBoolVar(''); m.AddBoolOr(after + [miss, three.Not()]); soft(miss, 4000)
                holes = m.NewIntVar(0, len(HN), ''); m.Add(holes == sum(inside) - n)
                if g in PATI:
                    big = m.NewBoolVar(''); m.Add(n >= 8).OnlyEnforceIf(big); m.Add(n <= 7).OnlyEnforceIf(big.Not())
                    nop = m.NewBoolVar(''); brs = []
                    for k in range(H['9:00'], H['12:00']):
                        br = m.NewBoolVar(''); m.AddImplication(br, inside[k]); m.AddImplication(br, occ[k].Not()); brs.append(br)
                    m.AddBoolOr(brs + [nop, big.Not()]); soft(nop, 3000)
                    if g in R['pati_cada_dia']: m.AddBoolOr(brs).OnlyEnforceIf(OR(occ))  # pati cada dia, obligatori
                    for k, br in zip(range(H['9:00'], H['12:00']), brs):
                        m.Add(p1 >= k).OnlyEnforceIf(br); m.Add(p0 <= k).OnlyEnforceIf(br)
                    extra = m.NewIntVar(0, len(HN), ''); m.Add(extra >= holes - 1); pen.append((60, extra))
                    for k in range(len(HN) - 9):
                        r = m.NewBoolVar(''); m.AddBoolOr([occ[j].Not() for j in range(k, k + 10)] + [r]); soft(r, 1000)
                else:
                    # dimecres el claustre no afecta els grups de tarda
                    pen.append((40, holes))
        lim = CFG['group_max_days_constraints'].get(g.upper())
        if lim: m.Add(sum(days) <= lim)
    for p in SPLIT:
        ids = by_g.get(p['grup'], [])
        for edge, key in ((1, 'fins'), (0, 'des_de')):
            lits = [b for i in ids for (d, s), b in X[i].items() if DAYS[d] == p['dia'] and s + edge * items[i]['duration'] == H[p[key]]]
            if lits: m.AddBoolOr(lits)
    # consecutives
    OWN[0] = None
    for p in CFG['consecutive_pairs']:
        A = [i for i, a in enumerate(items) if (a['subject'], a['group'], a['teacher']) == tuple(p['a'])]
        B = [i for i, a in enumerate(items) if (a['subject'], a['group'], a['teacher']) == tuple(p['b'])]
        # FOL: val qualsevol GPP del mateix grup
        subjects = [p['a'][0], p['b'][0]]
        for x, y, one, other in ((A, B, 0, 1), (B, A, 1, 0)):
            if x and subjects[one].startswith('FOL') and subjects[other].startswith('GPP'):
                group = items[x[0]]['group']
                y[:] = [n for n, it in enumerate(items) if it['subject'].startswith('GPP') and group in names(it['group'])]
        if not A or not B: continue
        weight = 20000 if any(x.startswith('FOL') for x in subjects) else 3000
        opts = []
        for i in A:
            for j in B:
                for (d, s), b in X[i].items():
                    for s2 in (s + items[i]['duration'], s - items[j]['duration']):
                        if (d, s2) in X[j]:
                            z = m.NewBoolVar(''); m.AddImplication(z, b); m.AddImplication(z, X[j][(d, s2)]); opts.append(z)
        OWN[0] = ('G', items[A[0]]['group'].split(', ')[0])
        broken = m.NewBoolVar(''); m.AddBoolOr(opts + [broken]); soft(broken, weight)
        if [items[A[0]]['subject'], items[A[0]]['group']] in R['consecutives_obligatories']: m.Add(broken == 0)
    # classes d'1Q i 2Q aparellades: mateix dia i hora
    PAIRS = R['parelles_quadrimestre']
    for g, one, two in PAIRS:
        def find(start, q):
            r = [i for i, a in enumerate(items) if g in names(a['group']) and a['subject'].startswith(start) and quarter(a['subject']) == q]
            if len(r) != 1: notes.append(f'Parella 1Q/2Q no trobada: {g} · {start} {q}'); return None
            return r[0]
        i, j = find(one, '1q'), find(two, '2q')
        if i is None or j is None: continue
        last = [u for u in R['ultima_hora'] if g in u['grups'] and items[i]['subject'].startswith(u['assignatura'])]
        if last:
            # comencen alhora; la llarga (1Q) acaba a les 21:30 i la del 2Q és l'última classe
            long_ = i if items[i]['duration'] >= items[j]['duration'] else j
            m.AddBoolOr([b for (d, st), b in X[long_].items() if st + items[long_]['duration'] == H['21:30']])
            # res de GI ni GP després: han de ser les últimes classes del dia
            for n, it in enumerate(items):
                if n in (i, j) or tut(it) or not set(last[0]['grups']) & set(names(it['group'])): continue
                for (d, st), ba in X[long_].items():
                    for (dd, s2), b in X[n].items():
                        if dd == d and s2 + it['duration'] > st: m.AddBoolOr([ba.Not(), b.Not()])
        for k in set(X[i]) | set(X[j]):
            m.Add(X[i].get(k, m.NewConstant(0)) == X[j].get(k, m.NewConstant(0)))
    for su, g, day in PREF:
        if [su, g] in R['dia_preferit_ignorat']: continue
        lits = [b for i, a in enumerate(items) if a['subject'] == su and a['group'] == g for b in on_day(i, DAYS.index(day))]
        miss = m.NewBoolVar(''); m.AddBoolOr(lits + [miss]); soft(miss, 200)
    WARM = {(a['teacher'], DAYS.index(a['day']), k, q) for a in prev if low(a['subject']).startswith('hores de centre') for q in ('1q', '2q') if quarter(a['subject']) in (None, q) for k in range(H[a['start']], H[a['start']] + a['duration'])}
    for key, b in C.items():
        m.AddHint(b, key in WARM)
    m.Minimize(sum(w * v for w, v in pen if w))
    import random
    random.seed(3); T0 = time.time(); LIMIT = seconds
    def run(model, sec, first_after=None):
        sv = cp_model.CpSolver(); sv.parameters.max_time_in_seconds = sec; sv.parameters.num_workers = max(4, min(8, os.cpu_count() or 4))
        if first_after is None:
            st = sv.Solve(model)
        else:  # fase 1: n'hi ha prou amb una solució vàlida
            found, done, began = threading.Event(), threading.Event(), time.time()
            class Found(cp_model.CpSolverSolutionCallback):
                def on_solution_callback(self):
                    found.set()
            def watch():
                while not done.wait(1):
                    if found.is_set() and (stop() or time.time() - began >= first_after):
                        sv.StopSearch()
            watcher = threading.Thread(target=watch, daemon=True); watcher.start()
            st = sv.Solve(model, Found())
            done.set(); watcher.join()
        if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE): return None, None, sv.StatusName(st)
        return list(sv.ResponseProto().solution), sv.ObjectiveValue(), sv.StatusName(st)
    # fase 1: la solució vàlida més propera a v7
    m1 = m.Clone()
    def here(i, a):
        return X[i].get((DAYS.index(a['day']), H[a['start']])) if a.get('day') in DAYS and a.get('start') in H else None
    keep = [b for i, a in enumerate(items) if not is_meeting(a) and (b := here(i, a)) is not None]
    m1.Minimize(
        sum(1 - b for b in keep)
        + sum(3000 * x for w, x in pen if w in (3000, 20000, 80000, 1_000_000))
    )
    progress(0.02, 'Buscant una primera solució vàlida')
    sol, _, st = run(m1, LIMIT * 0.4, 45)
    if sol is None and not stop(): sol, _, st = run(m1, LIMIT * 0.4, 45)
    if sol is None: raise OptimizerError(f'No s’ha trobat cap horari que compleixi les regles obligatòries ({st}).')
    full = sum(w * v for w, v in pen if w)
    def val(e, sol): return sum(w * sol[v.Index()] for w, v in pen if w and hasattr(v, 'Index'))
    best = val(full, sol); rounds = 0
    plateau, last_gain = float(R.get('minuts_sense_millora', 3)) * 60, time.time()
    teachers = sorted(by_t)
    Xi = [{k: b.Index() for k, b in X[i].items()} for i in range(len(items))]
    allv = [b for i in range(len(items)) if not is_meeting(items[i]) for b in X[i].values()] + list(C.values())
    while time.time() - T0 < LIMIT and time.time() - last_gain < plateau and not stop():
        progress(min(0.98, (time.time() - T0) / LIMIT), 'Millorant l’horari')
        free = set(random.sample(teachers, random.choice((3, 4, 5))))
        cells = defaultdict(set)
        for i, it in enumerate(items):
            for (d, k), ix in Xi[i].items():
                if sol[ix]:
                    for t in names(it['teacher']): cells[(t, d)].update(range(k, k + it['duration']))
        for (t, d, k, q), b in C.items():
            if sol[b.Index()]: cells[(t, d)].add(k)
        bad = [(t, d) for (t, d), v in cells.items() if max(v) - min(v) + 1 > 24]
        if bad and rounds % 3:
            t, d = random.choice(bad)
            mates = [n for i, it in enumerate(items) for n in names(it['teacher']) if t in names(it['teacher'])]
            free = {t, *random.sample(teachers, 4), *random.sample(mates, min(2, len(mates)))}
        days = set(random.sample(range(5), 2))
        mode = random.random()
        viol = [(w * sol[v.Index()], o_) for (w, v), o_ in zip(pen, pen.own) if o_ and w >= 800 and hasattr(v, 'Index') and sol[v.Index()] > 0]
        if viol and rounds % 4:
            kind, name = random.choices([o_ for _, o_ in viol], [c ** 0.5 for c, _ in viol])[0]
            ids_ = by_t[name] if kind == 'T' else by_g[name]
            mates = sorted({n for i in ids_ for n in names(items[i]['teacher'])})
            free = set(random.sample(mates, min(4, len(mates)))) | set(random.sample(teachers, 2))
            if kind == 'T': free.add(name)
            mode = 0
        m2 = m.Clone(); P = m2.Proto()
        def fix(idx, v):
            d = P.variables[idx].domain; d[0] = v; d[1] = v
        for i, a in enumerate(items):
            if is_meeting(a): continue
            cur = [k for k, ix in Xi[i].items() if sol[ix]][0]
            if mode < 0.7:
                if not free & set(names(a['teacher'])):
                    for k, ix in Xi[i].items(): fix(ix, sol[ix])
            elif cur[0] not in days:
                for k, ix in Xi[i].items(): fix(ix, sol[ix])
            else:
                for k, ix in Xi[i].items():
                    if k[0] not in days: fix(ix, 0)
        for (t, d, k, q), b in C.items():
            if (mode < 0.7 and t not in free) or (mode >= 0.7 and d not in days): fix(b.Index(), sol[b.Index()])
        m2.ClearHints()
        for b in allv: m2.AddHint(m2.GetBoolVarFromProtoIndex(b.Index()), sol[b.Index()])
        new, obj, st = run(m2, min(7, max(1, LIMIT - (time.time() - T0))))
        rounds += 1
        del m2, P; import gc; gc.collect()
        if new is not None and obj < best: last_gain = time.time()
        if new is not None and obj <= best:
            sol, best = new, obj
    class _S:
        def Value(self, v): return sol[v.Index()]
    s = _S()
    out = []; nid = max((a['id'] for a in items), default=0)
    def add(base, d, k, dur, **kw):
        nonlocal nid
        nid += 1
        out.append({**{f: base.get(f) for f in F}, **kw, 'id': nid, 'day': DAYS[d], 'start': HN[k], 'duration': dur})
    for i, a in enumerate(items):
        (d, k), = [key for key, b in X[i].items() if s.Value(b)]
        out.append({**{f: a.get(f) for f in F}, 'day': DAYS[d], 'start': HN[k]})
    tmpl = dict(items[0], group='', room='', fixed=False)
    for t in centre:
        for d in range(5):
            on = {q: {k for k in range(len(HN)) if (t, d, k, q) in C and s.Value(C[(t, d, k, q)])} for q in ('1q', '2q')}
            for label, cells in (('', on['1q'] & on['2q']), (' 1Q', on['1q'] - on['2q']), (' 2Q', on['2q'] - on['1q'])):
                k = 0
                while k < len(HN):
                    if k in cells:
                        e = k
                        while e in cells: e += 1
                        add(tmpl, d, k, e - k, teacher=t, subject='Hores de centre' + label); k = e
                    else: k += 1
    for (t, d), opts in DIN.items():
        for w, l in opts:
            if s.Value(l): add(tmpl, d, w, 2, teacher=t, subject='Dinar')
    if relax_fixes:
        for su, g, t, dd, hh in FIX:
            if any(
                activity['subject'] == su
                and activity['group'] == g
                and set(names(activity['teacher'])) & set(names(t))
                and (not dd or activity['day'] == dd)
                and (not hh or activity['start'] == hh)
                for activity in out
            ):
                continue
            if any(a['subject'] == su and a['group'] == g for a in items):
                notes.append(
                    f'Fix flexibilitzat: {su} · {g} · {t} '
                    f'({dd or "qualsevol dia"} {hh or "qualsevol hora"}).'
                )
    o_notes = notes
    return [Activity(**x) for x in out], o_notes
