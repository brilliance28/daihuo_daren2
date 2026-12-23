"""Shared structured editing source; never reads generated HTML or production storage."""
from copy import deepcopy
from decimal import Decimal
import re

from app.board import parse as P

VERSION = 1
KEYS = 'ABC'
TIMECODE = re.compile(r'(\d{1,4}(?:\.\d{1,6})?)\s*(?:s|秒)?\s*[-–—~～至]\s*(\d{1,4}(?:\.\d{1,6})?)\s*(?:s|秒)')
ID = re.compile(r'[A-Za-z0-9_-]{1,40}')


class EditDataError(ValueError):
    """An actionable problem in the editing source or media bundle."""


def span(label):
    m = TIMECODE.fullmatch(str(label or '').strip())
    if not m:
        return None
    return tuple(int(Decimal(n) * 1_000_000) for n in m.groups())


def _range(a, b):
    return {'start_us': a, 'end_us': b}


def _script(text):
    # Normalize supported explicit timestamp spellings for the shared board parser.
    markers = re.compile(r'【(?:时间段|时间)】\s*(' + TIMECODE.pattern + r')|【\s*(' + TIMECODE.pattern + r')\s*】|^\s*(' + TIMECODE.pattern + r')(?=\s|$)', re.M)
    matches = list(markers.finditer(text))
    if not matches:
        return P.parse_script(text)
    rows = []
    for i, match in enumerate(matches):
        raw_label = match[1] or match[4] or match[7]
        a, b = span(raw_label)
        label = f'{Decimal(a)/1_000_000}-{Decimal(b)/1_000_000}s'
        block = text[match.end(): matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        fields = P._marker_blocks(block)
        if not fields.get('line_raw') and not fields.get('shot'):
            for k, v in P._inline_fields(block).items():
                fields.setdefault(k, v)
        tone, line = P._split_tone(fields.get('line_raw', ''))
        standard = P.parse_script(f'【{label}】' + block)
        if standard:
            rows.append({**standard[0], 'line': line})
        else:
            rows.append(dict(label=label, title='', shot=fields.get('shot',''), overlay=fields.get('overlay',''),
                             sound=fields.get('sound',''), tone=tone, line=line))
    return rows


def source(outputs, product_name=''):
    """Produce a JSON-safe record, supporting explicit structured edits and older run outputs."""
    def text(k):
        v = outputs.get(k)
        return v if isinstance(v, str) else ''
    speech = _script(text('script_final'))
    guide = P.parse_shooting(text('shooting_guide'), speech)
    raw_plans = {k: P.parse_edit_plan(text('edit_list_' + k)) for k in KEYS}
    plans = {k: P.complete_plan(deepcopy(raw_plans[k]), speech, product_name) for k in KEYS}
    explicit = outputs.get('editing_timeline')
    if explicit is not None:
        if not isinstance(explicit, dict) or explicit.get('schema_version') != VERSION:
            raise EditDataError('结构化剪辑数据版本无效。')
        explicit = deepcopy(explicit)
        if explicit.get('speech') is not None:
            for row in _ordered(explicit['speech'], '口播段落'):
                if not isinstance(row.get('line'), str):
                    raise EditDataError('结构化口播缺少台词。')
            speech = [{**s, 'label': f'{s["start_us"]/1e6:g}-{s["end_us"]/1e6:g}s'} for s in explicit['speech']]
    P.assign_material_times(guide['material_rows'],guide['shots'],speech,list(plans.values()))
    return {'schema_version': VERSION, 'speech': speech, 'shooting': guide, 'plans': plans, 'raw_plans': raw_plans,
            'timeline': explicit, 'provided_plans': [k for k in KEYS if text('edit_list_' + k).strip()]}


def _ordered(rows, title, *, coverage=None):
    if not isinstance(rows, list) or not rows or any(not isinstance(r, dict) for r in rows):
        raise EditDataError(f'{title}缺少有效条目。')
    for r in rows:
        a, b = r.get('start_us'), r.get('end_us')
        if type(a) is not int or type(b) is not int or a < 0 or a >= b or b > 360_000_000:
            raise EditDataError(f'{title}的起止时间无效（最长 360 秒）。')
    rows = sorted(rows, key=lambda s:s['start_us'])
    for left, right in zip(rows, rows[1:]):
        if left['end_us'] > right['start_us']:
            raise EditDataError(f'{title}包含重叠时间。')
    if coverage is not None and (rows[0]['start_us'] != 0 or rows[-1]['end_us'] != coverage or
                                  any(l['end_us'] != r['start_us'] for l, r in zip(rows, rows[1:]))):
        raise EditDataError(f'{title}没有无缝覆盖 0 到 {coverage/1e6:g} 秒。')
    return rows


def compile_plan(record, key):
    cfg = record['timeline'] or {}
    warnings = []
    speech = cfg.get('speech')
    if speech is None:
        speech = []
        for row in record['speech']:
            interval = span(row['label'])
            if interval is None:
                raise EditDataError('口播时间码无法识别：' + row['label'])
            speech.append({**row, **_range(*interval)})
    speech = _ordered(speech, '口播段落')
    _ordered(speech, '口播段落', coverage=speech[-1]['end_us'])
    if speech[0]['start_us'] != 0 or any(not isinstance(s.get('line'), str) for s in speech) or not any(s['line'].strip() for s in speech):
        raise EditDataError('口播需从 0 秒开始，且至少有一段可用台词。')
    total = speech[-1]['end_us']
    configs = cfg.get('plans', {})
    if not isinstance(configs, dict):
        raise EditDataError('结构化模板配置必须是对象。')
    plan = configs.get(key, {})
    if not isinstance(plan, dict):
        raise EditDataError('模板配置必须是对象。')
    if not plan and key not in record['provided_plans']:
        raise EditDataError(f'缺少方案 {key} 剪辑清单。')
    parsed = record.get('raw_plans',record['plans'])[key]
    material_rows = record['shooting'].get('material_rows', []) + parsed.get('material_rows', [])
    assets = cfg.get('materials')
    if assets is None:
        assets = {}
        for row in material_rows:
            token = str(row.get('no', '')).upper()
            if re.fullmatch(r'S\d+', token):
                assets.setdefault(token, {'description': row.get('content',''), 'source_file': None})
    if not isinstance(assets, dict) or any(not isinstance(k,str) or not ID.fullmatch(k) or not isinstance(v, dict) for k,v in assets.items()):
        raise EditDataError('素材库必须以合法素材编号为键。')
    shots = plan.get('shots')
    if shots is None:
        candidates = [(span(s.get('explicit_time')), s) for s in record['shooting'].get('explicit_shots', [])]
        candidates = [(interval, s) for interval,s in candidates if interval]
        if candidates:
            shots = []
            for i, (interval,s) in enumerate(candidates,1):
                context = '；'.join(str(s.get(k,'')) for k in ('action','scene','note','material','avoid'))
                refs = list(dict.fromkeys(x for x in re.findall(r'(?<![A-Z0-9])S\d+(?![0-9])',context.upper()) if x in assets))
                shots.append({**s, **_range(*interval),'shot_id':f'SHOT_{i:03d}', 'timing_source':'explicit_shooting',
                              'scene_name':s.get('scene') or s.get('action',''), 'material_ids':refs,
                              'shooting_instruction':context.strip('；')})
            # Guide-level ranges may describe alternatives or omit some phases. Only use a complete coverage.
            try:
                shots = _ordered(shots, f'方案 {key} 拍摄表', coverage=total)
            except EditDataError:
                shots = None
                warnings.append('拍摄表独立时间码重叠或未覆盖全片，保留在拍摄指导，不作为剪辑时间轴。')
    if shots is None:
        # Historical records without independent clip timecodes get only phase-level placeholders.
        warnings.append('仅获得口播段级时间码：按段设置占位；素材清单不虚构独立镜头或时长。')
        shots = []
        guides = {span(s.get('time')):s for s in record['shooting'].get('shots', [])}
        edits = {span(s.get('time')):s for s in parsed.get('segments', [])}
        for i, row in enumerate(speech, 1):
            interval = (row['start_us'], row['end_us'])
            guide, edit = guides.get(interval, {}), edits.get(interval, {})
            context = '；'.join(dict.fromkeys(str(x) for x in (guide.get('action'), edit.get('scene'), row.get('shot')) if x))
            refs = [x for x in assets if any(str(r.get('no','')).upper()==x and row.get('label') in r.get('segments',[])
                                              for r in material_rows)]
            refs = list(dict.fromkeys(refs + [x for x in re.findall(r'(?<![A-Z0-9])S\d+(?![0-9])', context.upper()) if x in assets]))
            shots.append({**_range(*interval), 'shot_id': f'SHOT_{i:03d}', 'scene_name': edit.get('scene') or row.get('title') or '',
                          'material_ids': refs, 'timing_source': 'speech_section', 'shooting_instruction': context,
                          'shot_size': guide.get('size',''), 'camera_angle': guide.get('camera',''),
                          'camera_movement': guide.get('movement',''), 'action': guide.get('action',''), 'avoid':guide.get('avoid','')})
    shots = _ordered(shots, f'方案 {key} 主画面', coverage=total)
    ids = set()
    for s in shots:
        token = s.get('shot_id')
        if not isinstance(token, str) or not ID.fullmatch(token) or token.upper() in ids:
            raise EditDataError('镜头 ID 缺失、非法或重复。')
        ids.add(token.upper())
        refs = s.get('material_ids', [])
        if not isinstance(refs, list) or any(not isinstance(m, str) or m not in assets for m in refs):
            raise EditDataError(f'镜头 {token} 引用了不存在的素材编号。')
    overlays = plan.get('overlays')
    if overlays is None:
        edits = {span(s.get('time')):s for s in parsed.get('segments', [])}
        overlays = []
        for row in speech:
            t = (row['start_us'], row['end_us'])
            edit = edits.get(t, {})
            text = edit.get('overlay') or row.get('overlay')
            if text:
                overlays.append({**_range(*t), 'text': text})
    if overlays:
        overlays = _ordered(overlays, f'方案 {key} 花字')
        if overlays[-1]['end_us'] > total or any(not isinstance(o.get('text'),str) for o in overlays):
            raise EditDataError('花字越界或文字无效。')
    else:
        warnings.append('该方案未提供营销花字，不自动编造。')
    return dict(template=key, speech=speech, shots=shots, materials=assets, overlays=overlays or [],
                warnings=warnings, duration_us=total, audio_cues=plan.get('audio_cues'),
                material_requirements=parsed.get('material_rows', []))
