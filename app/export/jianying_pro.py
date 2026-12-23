"""Professional Jianying export. Uses the structured editing record, not the HTML artifact."""
import csv
import hashlib
from html import escape
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
import uuid
import wave
import zipfile

from app.board.editing_source import EditDataError, VERSION, compile_plan, source
from app.export import jianying_media as old

WRAP = ('剪辑主轨', '花字立体底层', '营销花字', '口播字幕', 'AUDIO 1 口播', 'AUDIO 2 配乐', 'AUDIO 3 音效')
# Batch M-02a：三套模板统一避开重摇滚/电吉他曲目（如 stock_electric.mp3）。
# music 直接给出库内精确文件，不再依赖目录内 priority 自动挑选，防止再次命中电吉他。
# music_db=-15.5 => 线性音量约 0.17，落在不压人声的铺底区间 0.14~0.20。
STYLES = {
    'A': dict(name='强钩子·痛点对比', music='emotional/stock_sincere.mp3', color=(1,.88,.29), ink=(.18,.06,.30),
              intro='弹入', push=.036, dissolve=140_000, music_db=-15.5, cues=('pop','ding','highlight')),
    'B': dict(name='成分质地测评', music='emotional/stock_sunset.mp3', color=(1,.96,.85), ink=(.24,.24,.30),
              intro='向上滑动', push=.012, dissolve=240_000, music_db=-15.5, cues=('pop','ding','highlight')),
    'C': dict(name='情绪故事·日常陪伴', music='premium/stock_royal.mp3', color=(1,.86,.73), ink=(.32,.17,.14),
              intro='向右缓入', push=.022, dissolve=310_000, music_db=-15.5, cues=('transition','pop','highlight')),
}
STOCK_PROOF = 'licenses/audio_licenses.json'


def _gain(db):
    return 10 ** (db / 20)


def _approved(relative, *, internal=False):
    """目录内任意 mp3/wav 直接挂载：登记且校验通过的优先；未登记的外部文件标注「用户自备音频」。"""
    try:
        ledger = json.loads((old.AUDIO_ROOT / STOCK_PROOF).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        ledger = {}
    root = old.AUDIO_ROOT.resolve()
    target = root / relative
    proof = {r['sha256'].lower(): r for r in ledger.get('professional', {}).values()
             if isinstance(r, dict) and isinstance(r.get('sha256'), str)}
    candidates = []
    # Batch M-02a：relative 可以是目录（旧行为）或精确文件路径（BGM 定点选曲，避免命中电吉他）。
    files = sorted(target.iterdir()) if target.is_dir() else ([target] if target.is_file() else [])
    for p in files:
        if not p.is_file() or p.suffix.lower() not in ('.wav', '.mp3'):
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest().lower()
        record = proof.get(digest)
        if record is not None:
            record = {**ledger.get('professional_defaults', {}), **record}
            if not (all(record.get(k) is True for k in ('commercial_use','modification','redistribution')) and
                    all(isinstance(record.get(k), str) and record[k].strip() for k in
                        ('author','source','download_url','license','proof')) and
                    type(record.get('attribution_required')) is bool):
                record = None
        if record is None:
            # 未登记或 SHA256 未填：仍直接挂载，仅在 README 标注「用户自备音频」。
            record = {**ledger.get('defaults', {}), 'author': '用户自备', 'source': '用户自备音频',
                      'download_url': '', 'license': '用户提供，请自行确认授权', 'proof': '未登记',
                      'commercial_use': True, 'modification': True, 'redistribution': True,
                      'attribution_required': False, 'user_supplied': True, 'sha256': digest, 'priority': 90}
        candidates.append((p.resolve(), dict(record)))
    if candidates:
        return min(candidates, key=lambda item: (item[1].get('priority', 10), item[1].get('user_supplied', False), item[0].name))
    if internal:
        alternatives = {'bgm/emotional':'bgm/conversion','sfx/spray':'sfx/whoosh','sfx/water':'sfx/ding','sfx/transition':'sfx/whoosh'}
        p = root / alternatives.get(relative, relative) / 'original.wav'
        if p.is_file():
            return p, {**ledger.get('defaults', {}), 'internal_fallback': True, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
    raise EditDataError(f'目录内无可用音频素材：{relative}。请放入 mp3/wav 后重试。')


def _copy_audio(jy, folder, relative, name, ledger, internal):
    src, record = _approved(relative, internal=internal)
    dest = folder / 'assets' / (name + src.suffix.lower())
    shutil.copyfile(src, dest)
    try:
        mat = jy.AudioMaterial(str(dest))
    except (OSError, ValueError, RuntimeError, IndexError) as exc:
        raise EditDataError(f'无法解码素材：{relative}。') from exc
    if mat.duration <= 0:
        raise EditDataError(f'音频素材无有效时长：{relative}。')
    ledger[dest.relative_to(folder).as_posix()] = record
    return mat


def _voice(jy, draft, folder, total, voice_file, speech_regions):
    if voice_file is None:
        path = folder / old.VO_REFERENCE
        path.write_bytes(old._basic_wav(b'', seconds=total/1e6))
        draft.add_segment(jy.AudioSegment(str(path), jy.Timerange(0,total), volume=0), WRAP[4])
        return []
    p = Path(voice_file)
    try:
        with wave.open(str(p)) as wav:
            count = wav.getnframes()
            if wav.getsampwidth() not in (1,2,3,4):
                raise EditDataError('实录口播 WAV 采样格式不支持。')
            frames = wav.readframes(count)
            if not frames or (all(x == 128 for x in frames) if wav.getsampwidth()==1 else not any(frames)):
                raise EditDataError('实录口播音频全静音，不能按有人声模式处理。')
    except (OSError, EOFError, wave.Error) as exc:
        raise EditDataError('实录口播必须为可读取的 WAV。') from exc
    dest = folder / 'assets/voice.wav'
    shutil.copyfile(p, dest)
    material = jy.AudioMaterial(str(dest))
    if not 0 < material.duration <= total:
        raise EditDataError('实录口播长度无效或超过工程时长。')
    if not speech_regions:
        raise EditDataError('实录模式需要真实人声检测区间；不得使用脚本时间代替。')
    previous = 0
    for a,b in speech_regions:
        if not (type(a) is type(b) is int and previous <= a < b <= material.duration):
            raise EditDataError('实录人声区间重叠、无效或超出录音。')
        previous = b
    draft.add_segment(jy.AudioSegment(material, jy.Timerange(0,material.duration)), WRAP[4])
    return speech_regions


def _audio(jy, draft, folder, plan, style, internal, voice_file, speech_regions):
    total = plan['duration_us']
    ledger = {}
    regions = _voice(jy,draft,folder,total,voice_file,speech_regions)
    music = _copy_audio(jy,folder,'bgm/'+style['music'],'music',ledger,internal)
    # Repeat the licensed recording on the same track rather than stretching or ending early.
    base = _gain(style['music_db'])
    if (total + music.duration - 1) // music.duration > 100:
        raise EditDataError('配乐过短，无法覆盖工程。')
    for start in range(0,total,music.duration):
        length = min(total-start,music.duration)
        seg = jy.AudioSegment(music, jy.Timerange(start,length), volume=base)
        if length >= 100_000:
            seg.add_fade(min(length//4, 250_000), min(length//4, 430_000))
        if regions:
            # Main track uses a continuous envelope across music clips.
            points = {0:base, length-1:base}
            for a,b in regions:
                if b+180_000 < start or a-120_000 >= start+length:
                    continue
                for t,v in ((a-120_000,base),(a,_gain(style['music_db']-9)),
                            (b,_gain(style['music_db']-9)),(b+180_000,base)):
                    local = t-start
                    if 0 <= local < length:
                        points[local] = min(points.get(local,base),v)
                if a <= start < b:
                    points[0] = _gain(style['music_db']-9)
                if a <= start+length-1 < b:
                    points[length-1] = _gain(style['music_db']-9)
            for t,v in sorted(points.items()):
                seg.add_keyframe(t,v)
        draft.add_segment(seg,WRAP[5])
    cues = plan['audio_cues']
    if cues is None:
        # Only acknowledge an actual overlay/action. No effect on every cut.
        overlays = plan['overlays']
        cues = []
        for i,o in enumerate(overlays):
            text = o['text']
            kind = ('spray' if '喷雾' in text or '喷洒' in text else 'water' if '水雾' in text else
                    style['cues'][0] if i == 0 else style['cues'][-1] if i == len(overlays)-1 else
                    style['cues'][1] if i == len(overlays)//2 else None)
            if kind:
                cues.append({'start_us':o['start_us'],'kind':kind})
    if not isinstance(cues,list) or any(not isinstance(c,dict) or type(c.get('start_us')) is not int or
                                        c.get('kind') not in ('whoosh','pop','ding','spray','water','transition','highlight') or
                                        not 0 <= c['start_us'] < total for c in cues):
        raise EditDataError('独立音效事件的种类或时间无效。')
    cues = sorted(cues,key=lambda c:c['start_us'])
    used = {}
    for i,cue in enumerate(cues):
        start,kind = cue['start_us'],cue['kind']
        end = cues[i+1]['start_us'] if i+1<len(cues) else total
        if end <= start:
            raise EditDataError('同一音效轨的音效起点重复。')
        if kind not in used:
            used[kind] = _copy_audio(jy,folder,'sfx/'+kind,kind,ledger,internal)
        mat = used[kind]
        length = min(end-start,mat.duration,700_000)
        under_voice = any(start < b and start+length > a for a,b in regions)
        draft.add_segment(jy.AudioSegment(mat,jy.Timerange(start,length),volume=_gain(-17 if under_voice else -12)),WRAP[6])
    (folder / old.AUDIO_LICENSES).write_text(old._json(ledger),encoding='utf-8')


def _placeholder(folder, shot, style):
    """商业分镜提词卡：顶部镜号/素材号/时间+替换提示；中上与底部留白；中下部独立卡片承载拍摄要点。"""
    from PIL import Image, ImageDraw
    rel = 'assets/' + shot['shot_id'] + '.png'
    bg = tuple(int(255 * x) for x in style['ink'])
    image = Image.new('RGB', (old.W, old.H), bg)

    def wrap(text, font, width, limit):
        text = re.sub(r'\s+', '', str(text or ''))
        rows, row = [], ''
        for ch in text:
            if row and draw.textlength(row + ch, font=font) > width:
                rows.append(row)
                row = ch
                if len(rows) >= limit:
                    break
            else:
                row += ch
        if row and len(rows) < limit:
            rows.append(row)
        return rows

    draw = ImageDraw.Draw(image)
    a, b = shot['start_us'] / 1e6, shot['end_us'] / 1e6
    # 右上角浅色胶囊先算宽度，顶部标题限制在其左侧安全区内，杜绝重叠与溢出。
    pill_font = old._cjk_font(38)
    tip = '右键替换实拍'
    pw = draw.textlength(tip, font=pill_font)
    pill_x = old.W - 96 - pw - 40
    draw.rounded_rectangle([pill_x, 84, old.W - 96, 84 + 66], radius=33, fill=(236, 226, 246))
    draw.text((old.W - 96 - pw - 20, 94), tip, font=pill_font, fill=(46, 26, 64))
    head_font = old._cjk_font(56)
    m = re.search(r'(\d+)', str(shot.get('no') or shot['shot_id']))
    idx = m.group(1) if m else shot['shot_id'].split('_')[-1]
    mats = [x for x in (shot.get('material_ids') or []) if x]
    head = f"镜{idx} · {mats[0] if mats else 'S' + str(idx)} · {a:g}-{b:g}s"
    while head and draw.textlength(head, font=head_font) > pill_x - 72 - 24:
        head = head[:-1]
    draw.text((72, 92), head, font=head_font, fill=(255, 248, 236))

    # 中下部半透明卡片（1000–1500px），避开花字区(<760)与字幕区(>1540)。
    overlay = Image.new('RGBA', image.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle([64, 990, old.W - 64, 1500], radius=36, fill=(248, 240, 255, 46))
    image = Image.alpha_composite(image.convert('RGBA'), overlay).convert('RGB')
    draw = ImageDraw.Draw(image)
    label_font, text_font = old._cjk_font(34), old._cjk_font(32)
    # 优先逐镜拍摄表真实景别/机位：显式字段 → scene/scene_name（如「近景平视，固定机位」）→ 兜底。
    framing = ' / '.join(str(shot.get(k) or '') for k in ('shot_size', 'camera_angle')).strip(' /')
    if not framing:
        scene = str(shot.get('scene') or shot.get('scene_name') or '').strip()
        m = re.search(r'([^，,；;]{0,10}(?:近景|中景|远景|特写|微距|全景)[^，,；;]{0,10})[，,；;]?\s*([^，,；;]{0,10}(?:平视|俯拍|仰拍|固定机位|机位)[^，,；;]{0,10})', scene)
        framing = f"{m.group(1).strip()} / {m.group(2).strip()}" if m else (scene[:24] if scene else '景别见拍摄清单')
    action = shot.get('action') or shot.get('shooting_instruction') or '按分镜完成画面动作'
    caution = shot.get('avoid') or shot.get('line') or '对照拍摄指导逐项核对'
    rows = [('景别 / 机位', framing, 1), ('画面动作要点', action, 3), ('拍摄避坑 / 口播要点', caution, 3)]
    y = 1024
    for label, value, limit in rows:
        draw.text((100, y), label, font=label_font, fill=(255, 218, 130))
        y += 50
        for line in wrap(value, text_font, old.W - 224, limit):
            draw.text((116, y), line, font=text_font, fill=(246, 238, 252))
            y += 52
        y += 14
    image.save(folder / rel)
    return rel


def _visual(jy,draft,folder,plan,style):
    table = []
    for i,shot in enumerate(plan['shots']):
        duration = shot['end_us']-shot['start_us']
        rel = _placeholder(folder,shot,style)
        segment = jy.VideoSegment(jy.VideoMaterial(str(folder/rel)),jy.Timerange(shot['start_us'],duration))
        context = ' '.join(str(shot.get(k,'')) for k in ('scene_name','camera_movement','action','shooting_instruction'))
        stable = ('微距' in context or '对照' in context or '对比' in context or '固定' in context)
        if not stable:
            segment.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.0)
            segment.add_keyframe(jy.KeyframeProperty.uniform_scale,duration-1,1+style['push'])
        if i+1<len(plan['shots']) and (plan['template']=='C' or (plan['template']=='A' and i%2==1) or (plan['template']=='B' and i==len(plan['shots'])-2)):
            next_shot = plan['shots'][i+1]
            fade = min(style['dissolve'],duration//4,(next_shot['end_us']-next_shot['start_us'])//4)
            if fade >= 50_000:
                segment.add_transition(jy.TransitionType.叠化,duration=fade)
        draft.add_segment(segment,WRAP[0])
        table.append({**shot,'timeline_start_us':shot['start_us'],'duration_us':duration,'placeholder_path':rel,
                      'target_track':WRAP[0],'timeline_segment_id': segment.segment_id,'replacement_status':'待替换'})
    for i,overlay in enumerate(plan['overlays']):
        texts = old._overlay_texts(overlay['text'])
        if not texts:
            continue
        seg_start, seg_end = overlay['start_us'], overlay['end_us']
        slot = (seg_end - seg_start) // len(texts)
        for j, text in enumerate(texts):
            start = seg_start + slot * j
            duration = (seg_end - start) if j == len(texts) - 1 else slot
            span = jy.Timerange(start, duration)
            use_depth = plan['template']=='A' or (plan['template']=='C' and i==0)
            for depth in ([True,False] if use_depth else [False]):
                style_txt = jy.TextStyle(size=6, bold=True, align=1,
                                         auto_wrapping=True,color=style['ink'] if depth else style['color'])
                seg = jy.TextSegment(text,span,style=style_txt,clip_settings=jy.ClipSettings(transform_x=.007 if depth else 0,
                                     transform_y=-.30-(.013 if depth else 0)),
                                     border=jy.TextBorder(color=style['ink'],width=(29 if depth else 15)),
                                     shadow=jy.TextShadow(color=(0,0,0),alpha=.55 if depth else .28,distance=4),
                                     background=None if depth or plan['template']=='A' else jy.TextBackground(color='#231C26',alpha=.34))
                if duration >= 400_000:
                    seg.add_animation(getattr(jy.TextIntro,style['intro']),duration=160_000 if plan['template']=='A' else 240_000)
                    outs = [getattr(jy.TextOutro,n,None) for n in ('淡出','渐隐','向下滑动')]
                    if any(outs):
                        seg.add_animation(next(o for o in outs if o),duration=130_000)
                draft.add_segment(seg, WRAP[1 if depth else 2])
    srt = folder / 'subtitles.srt'
    srt.write_text(old._srt([{'line':old.spoken_text(s['line']),'start':s['start_us'],'duration':s['end_us']-s['start_us']} for s in plan['speech']]),encoding='utf-8')
    subtitle = jy.TextSegment('',jy.Timerange(0,1_000_000),style=jy.TextStyle(size=7,bold=True,align=1),
                              border=jy.TextBorder(color=(0,0,0),width=12))
    draft.import_srt(str(srt),WRAP[3],clip_settings=jy.ClipSettings(transform_y=-.58),style_reference=subtitle)
    return table


def _handoff(folder, config):
    try:
        audio_ledger = json.loads((folder / old.AUDIO_LICENSES).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        audio_ledger = {}
    supplied = sorted(k.split('/')[-1] for k, v in audio_ledger.items()
                      if isinstance(v, dict) and v.get('user_supplied'))
    supplied_note = ('\n用户自备音频（未登记授权台账，请自行确认授权）：' + '、'.join(supplied) + '\n') if supplied else ''
    columns = ('shot_id','scene_name','timeline_start_us','duration_us','timing_source','material_ids','shot_size','camera_angle',
               'camera_movement','action','shooting_instruction','avoid','placeholder_path','target_track','replacement_status')
    def cell(v):
        value = ' / '.join(map(str,v)) if isinstance(v,list) else str(v if v is not None else '')
        return "'"+value if value.lstrip().startswith(('=','+','-','@','\t','\r')) else value
    with (folder/'镜头替换清单.csv').open('w',encoding='utf-8-sig',newline='') as out:
        writer = csv.writer(out)
        writer.writerow(columns)
        writer.writerows([cell(s.get(k)) for k in columns] for s in config['shots'])
    table = ''.join('<tr>'+''.join('<td>'+escape(cell(s.get(k)))+'</td>' for k in columns)+'</tr>' for s in config['shots'])
    material = ''.join('<li>'+escape(str(k)+' · '+str(v.get('description','')) )+'</li>' for k,v in config['materials'].items())
    warnings = ''.join('<li>'+escape(x)+'</li>' for x in config['warnings'])
    (folder/'拍摄指导.html').write_text('<!doctype html><html lang="zh-CN" translate="no"><meta charset="utf-8">'
       '<meta name="google" content="notranslate"><title>拍摄指导</title><h1>拍摄指导</h1>'
       '<p>时间单位：微秒。请逐镜替换，导出 MP4 前检查主轨中没有任何占位卡。</p><ul>'+warnings+'</ul><table border="1">'
       '<thead><tr>'+''.join('<th>'+escape(k)+'</th>' for k in columns)+'</tr></thead><tbody>'+table+'</tbody></table>'
       '<h2>拍摄素材（不等同于时间轴镜头）</h2><ul>'+material+'</ul></html>',encoding='utf-8')
    (folder/'项目配置.json').write_text(old._json(config),encoding='utf-8')
    (folder/'README.md').write_text('解压后双击「一键导入本机剪映.bat」，可输入剪映草稿目录。\n\n'
      '1. 在剪映复制草稿作为工作副本，按《镜头替换清单.csv》的编号定位主轨。\n'
      '2. 先使用客户端的替换素材功能；勿删除并重建原片段。新素材至少与占位同长，必要时先裁到所需长度。\n'
      '3. 实机核对时间范围、缩放、转场、花字、字幕、配乐及音效；若客户端丢失主轨效果，用原草稿对照重新应用。\n'
      '4. 主轨所有 SHOT 占位卡均须替换。检查完时间轴并保存、关闭、重开，再导出 MP4。\n'
      '5. 口播为静音占位时，音乐不会自动闪避；加入实录后按试听结果做手动闪避。\n'
       '字体：占位图使用可用的系统中文字体，未分发字体文件；原生文字使用剪映默认字体。\n'
       '客户端联网、字体和动画资源可见性须在目标剪映版本验证。\n' + supplied_note,encoding='utf-8')


def _validate(content, meta, folder, total):
    if content.get('duration') != total or meta.get('tm_duration') != total or content.get('id') != meta.get('draft_id'):
        raise EditDataError('工程时长或标识不一致。')
    references = [m.get('path') for kind in ('videos','audios') for m in content['materials'][kind]] + [meta['draft_cover']]
    for ref in references:
        if not isinstance(ref,str) or not ref.startswith(old.MACRO+'/'):
            raise EditDataError('工程中出现非可迁移媒体引用。')
        p = (folder/ref.removeprefix(old.MACRO+'/')).resolve()
        if not p.is_relative_to(folder.resolve()) or not p.is_file() or not p.stat().st_size:
            raise EditDataError('媒体缺失或无效：'+p.name)
    for track in content['tracks']:
        last = 0
        for seg in track['segments']:
            r = seg['target_timerange']
            if r['start'] < last or r['duration'] <= 0 or r['start']+r['duration'] > total:
                raise EditDataError('轨道时间轴重叠或越界：'+track['name'])
            last = r['start']+r['duration']


def _build(tmp, plan, name, run_id, created, internal, voice_file, speech_regions):
    import pyJianYingDraft as jy
    key = plan['template']
    style = STYLES[key]
    total = plan['duration_us']
    ns = uuid.uuid5(uuid.NAMESPACE_URL,old._json([run_id,name,key,plan,'pro']))
    label = old._safe_draft_name(f'剪映方案{key}-{old._safe_draft_name(name)[:32]}-{ns.hex[:8].upper()}')
    draft = jy.DraftFolder(str(tmp)).create_draft(key, old.W, old.H)
    folder = tmp/key
    (folder/'assets').mkdir()
    for kind,track in zip((jy.TrackType.video,)+(jy.TrackType.text,)*3+(jy.TrackType.audio,)*3, WRAP):
        draft.append_track(jy.TrackSpec(kind,track))
    table = _visual(jy,draft,folder,plan,style)
    _audio(jy,draft,folder,plan,style,internal,voice_file,speech_regions)
    draft.save()
    cp,mp = (folder/n for n in ('draft_content.json','draft_meta_info.json'))
    content,meta = (json.loads(p.read_text(encoding='utf-8')) for p in (cp,mp))
    (folder/old.COVER).write_bytes(old._cover_jpg(name,key))
    base = folder.as_posix()
    content.update(name=label,create_time=created,update_time=created)
    meta.update(draft_id=content['id'],draft_name=label,draft_fold_path=base,draft_root_path=base,
                tm_draft_create=created,tm_draft_modified=created,tm_duration=total,draft_cover=old.MACRO+'/'+old.COVER)
    ids = {content['id']: str(ns).upper()}
    config = dict(schema_version=VERSION,run_id=run_id,product=name, template=key,style=style['name'],internal=internal,
                  duration_us=total,shots=table,materials=plan['materials'], warnings=plan['warnings'][:],
                  actual_output_status='待剪映客户端实机验收',
                  material_requirements=plan['material_requirements'],voice_mode='recorded' if voice_file else 'silent',
                  output={'width':old.W,'height':old.H,'fps':30,'codec':'H.264','audio_hz':44100},
                  mp4_preflight='待替换：必须在客户端替换全部占位卡，再导出')
    content,meta,config = [old._portable(obj,base,ns,ids) for obj in (content,meta,config)]
    _validate(content,meta,folder,total)
    for p,obj in ((cp,content),(mp,meta)):
        p.write_text(old._json(obj),encoding='utf-8')
    (folder/old.IMPORTER).write_bytes(old._BATCH)
    (folder/'import_jianying.ps1').write_text(_IMPORT,encoding='utf-8-sig')
    _handoff(folder,config)
    return folder


def build_professional_zip(result, plan='all', *, created_at='', run_id=None, internal=False, voice_file=None, speech_regions=None):
    if plan not in ('A','B','C','all'):
        raise EditDataError('导出方案无效。')
    primary = old._dict(old._dict(result.get('selection')).get('primary'))
    name = old._text(primary.get('title') or primary.get('full_name'))
    if not name:
        raise EditDataError('缺少本次运行的商品名称。')
    editing = result.get('editing_source')
    if editing is None:
        editing = source(old._dict(result.get('outputs')),name)
    if not isinstance(editing,dict) or editing.get('schema_version')!=VERSION:
        raise EditDataError('剪辑数据版本无效，必须重新生成看板。')
    keys = editing['provided_plans'] if plan == 'all' and result.get('release_status') and not editing.get('timeline') else ('ABC' if plan == 'all' else plan)
    plans = [compile_plan(editing,k) for k in keys]
    for p in plans:
        if not internal:
            _approved('bgm/'+STYLES[p['template']]['music'])
    buffer = io.BytesIO()
    created = old._created_us(created_at or result.get('created_at'))
    with tempfile.TemporaryDirectory(prefix='jianying-pro-') as temp, zipfile.ZipFile(buffer,'w') as z:
        root = Path(temp)
        for p in plans:
            folder = _build(root,p,name,run_id,created,internal,voice_file,speech_regions)
            for path in sorted(folder.rglob('*')):
                if path.is_file():
                    entry = zipfile.ZipInfo(path.relative_to(root).as_posix())
                    z.writestr(entry,path.read_bytes(),compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


_IMPORT = old._IMPORT_PS.replace("'assets', 'subtitles.srt', 'README.md'", "'assets', 'subtitles.srt', 'README.md', '镜头替换清单.csv', '拍摄指导.html', '项目配置.json'")
# Batch M-02a：基础 _IMPORT_PS 已移除 while(Test-Path){n++} 叠加分支，改为覆盖更新/就地迁移。
# pro 版在此锚点追加媒体文件完整性校验（沿用旧契约），不改变"只生成一份草稿"的落位决策。
_ANCHOR = '  # 4) 落位：同一份草稿只保留一个目录。'
_PRO_MEDIA_CHECK = '''  $content = Get-Content -LiteralPath (Join-Path $source 'draft_content.json') -Raw -Encoding UTF8 | ConvertFrom-Json
  $macro = '##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##/'
  foreach ($ref in @($content.materials.videos.path) + @($content.materials.audios.path) + @($meta.draft_cover)) {
    if (-not $ref.StartsWith($macro)) { throw '媒体地址前缀无效。' }
    $asset = $ref.Substring($macro.Length)
    if ($asset -notmatch '^assets/[^\\\\/:*?"<>|]+$' -or -not (Test-Path -LiteralPath (Join-Path $source $asset) -PathType Leaf)) { throw "缺少媒体文件：$asset" }
  }
'''
if _ANCHOR not in _IMPORT:
    raise RuntimeError('Batch M-02a: 基础导入脚本缺少注入锚点，请检查 jianying_zip._IMPORT_PS。')
_IMPORT = _IMPORT.replace(_ANCHOR, _PRO_MEDIA_CHECK + _ANCHOR)
