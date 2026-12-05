"""Render a small vocabulary of mechanics objects and relations as static HTML/CSS."""

from html import escape
import json
import math


SCENE_PROMPT = (
    '根据题面提交教学图的对象和关系，只输出一个 xiaoyu-artifact 围栏内的 JSON。不要解题。'
    '结构示例：{"title":"示意图","objects":{"r":["incline","斜面",30],"p":["ball","P"]},'
    '"relations":[["on","p","r",0.25],["motion","p"]]}。'
    'objects 的每个 ID 直接对应一个对象数组。仅 incline 和 spring 有第三项（角度°、劲度 N/m）。'
    '类型：incline 下降斜面、guide 短过渡、track 水平面、ball 小球/位置、plate 挡板、spring 弹簧、wall 固定墙。'
    '关系：[ "join",斜面,导轨或水平面 ]、[ "join",导轨,水平面 ]、'
    '[ "on",小球,斜面或水平面,距左端的示意比例0到1 ]、[ "height",高处球,低处球,球心高度差米 ]、'
    '[ "motion",小球 ] 表示沿所在表面向右下或向右、[ "touch",小球,挡板 ]、'
    '[ "attach",弹簧,挡板,固定墙 ]、[ "compress",弹簧,刚接触小球,最大压缩小球 ]。'
    '弹簧在水平面右端，刚接触的位置比例取 0.4。最大压缩只用 compress 指定，局部图位置由绘图组件计算。'
    '在 objects 中声明每个 ID，保留题面的点名和表面属性（光滑或粗糙）；无标签填空串。'
    '支持单一下降斜面及右侧可选的短导轨和水平面，或单一水平面。'
    '如果无法准确表示语义（例如弹簧在左端、多个斜面、运动方向向左或有其他必要构件），返回 null。'
)


def is_mechanics_brief(message):
    return '小球' in message and ('斜面' in message or ('水平' in message and '弹簧' in message))


_CSS = """
.mechanism{margin:0;padding:14px clamp(12px,3vw,24px);font:14px/1.4 system-ui,sans-serif;color:#162c34}
.mechanism h2{margin:0 0 12px;font-size:clamp(18px,3.5vw,22px);font-weight:650}
.mechanism h3{margin:8px 0 2px;font-size:14px;font-weight:650}
.mechanism .view{position:relative;container-type:inline-size;aspect-ratio:100/var(--height,46)}
.mechanism .detail{aspect-ratio:100/22}
.mechanism .line{position:absolute;height:max(1px,.32cqw);background:#29434c;
 transform-origin:0 50%;transform:translateY(-50%) rotate(var(--angle))}
.mechanism .ground{background:#263d45}
.mechanism .spring{background:#a25a28}
.mechanism .measure{background:#52727e}
.mechanism .guide{background:repeating-linear-gradient(90deg,#81999f 0 3px,transparent 3px 6px)}
.mechanism .motion{background:#17646c}
.mechanism .center{position:absolute;width:5px;height:5px;background:#52727e;border:1px solid white;
 border-radius:50%;transform:translate(-50%,-50%)}
.mechanism .ball{position:absolute;border-radius:50%;transform:translate(-50%,-50%);
 background:#17646c;border:1px solid #104f55}
.mechanism .label{position:absolute;transform:translate(-50%,-50%);white-space:nowrap;
 font-size:clamp(10px,2.4cqw,14px);line-height:1.1}
.mechanism .dimension{background:white;padding-inline:2px}
.mechanism .panel{border-top:1px solid #d8e1e2}
"""


def _line(x1, y1, x2, y2, color=''):
    angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
    length = math.hypot(x2 - x1, y2 - y1)
    return (f'<span class="line {color}" style="left:{x1:.5f}cqw;top:{y1:.5f}cqw;'
            f'width:{length:.5f}cqw;--angle:{angle:.5f}deg"></span>')


def _label(text, x, y, style=''):
    return f'<span class="label {style}" style="left:{x:.4f}cqw;top:{y:.4f}cqw">{escape(text)}</span>'


def _ball(x, y, radius, name):
    diameter = 2 * radius
    return (f'<span class="ball" data-diagram-part="{escape(name)}" style="left:{x:.5f}cqw;top:{y:.5f}cqw;'
            f'width:{diameter}cqw;height:{diameter}cqw"></span>')


def _center(x, y):
    return f'<span class="center" style="left:{x:.5f}cqw;top:{y:.5f}cqw"></span>'


def _arrow(x, y, angle):
    end_x = x + 6 * math.cos(angle)
    end_y = y + 6 * math.sin(angle)
    return _line(x, y, end_x, end_y, 'motion') + ''.join(
        _line(end_x, end_y, end_x - 2 * math.cos(angle + tip), end_y - 2 * math.sin(angle + tip), 'motion')
        for tip in (-.52, .52)
    )


def _coil(plate, axis, floor, radius, wall):
    span = wall - plate
    points = [(plate, axis), (plate + span * .11, axis)]
    points.extend((plate + span * (.14 + .054 * i), axis + (1.8 if i % 2 else -1.8))
                  for i in range(13))
    points.extend([(plate + span * .84, axis), (wall, axis)])
    return (
        _line(plate, floor, plate, axis - radius)
        + ''.join(_line(*start, *end, 'spring') for start, end in zip(points, points[1:]))
        + _line(wall, floor, wall, axis - radius - 2)
        + ''.join(_line(wall, floor - dy, wall + 2, floor - dy - 1.2) for dy in (1, 3, 5, 7))
    )


def render_mechanics_scene(source):
    scene = json.loads(source)
    if scene is None:
        raise ValueError('Unsupported apparatus')
    title, objects, relations = scene['title'], scene['objects'], scene['relations']
    if not (isinstance(title, str) and 0 < len(title) <= 36 and 0 < len(objects) <= 12 and len(relations) <= 18):
        raise ValueError('Invalid scene size')
    objects = {
        key: obj[0] if len(obj) == 1 and isinstance(obj[0], list) else obj
        for key, obj in objects.items()
    }
    kinds = ('incline', 'guide', 'track', 'ball', 'plate', 'spring', 'wall')
    typed = {kind: [key for key, obj in objects.items() if obj[0] == kind] for kind in kinds}
    incline, guide, track, balls, plate, spring, wall = (typed[kind] for kind in kinds)
    if (len(incline) + len(track) == 0 or not 1 <= len(balls) <= 4
            or any(len(typed[kind]) > 1 for kind in kinds if kind != 'ball')):
        raise ValueError('Unsupported object count')
    for kind, label, *number in objects.values():
        if kind not in kinds or not isinstance(label, str) or len(label) > 16:
            raise ValueError('Invalid object')
        if kind in ('incline', 'spring'):
            low, high = (15, 65) if kind == 'incline' else (1, 100000)
            if len(number) != 1 or type(number[0]) not in (int, float) or not low <= number[0] <= high:
                raise ValueError('Invalid object number')
        elif number and number not in ([None], [0]):
            raise ValueError('Unexpected object number')

    counts = {'join': 2, 'on': 3, 'height': 3, 'motion': 1, 'touch': 2, 'attach': 3, 'compress': 3}
    links = {name: [] for name in counts}
    for name, *args in relations:
        if len(args) != counts[name]:
            raise ValueError('Invalid relation')
        links[name].append(args)
    expected_joins = list(zip(incline + guide, guide + track)) if incline and track else []
    if (guide and not (incline and track)) or {tuple(link) for link in links['join']} != set(expected_joins):
        raise ValueError('Unsupported track connection')
    placements = {}
    for ball, surface, position in links['on']:
        if (ball not in balls or ball in placements or surface not in incline + track
                or type(position) not in (int, float) or not 0 <= position <= 1):
            raise ValueError('Invalid ball placement')
        placements[ball] = (surface, position)
    if any(len(links[name]) > 1 for name in ('height', 'touch', 'attach', 'compress')):
        raise ValueError('Unsupported repeated relation')
    compressed_ids = {after for _, _, after in links['compress']}
    visible_balls = set(balls) - compressed_ids
    if not visible_balls <= placements.keys() or any(ball not in visible_balls for ball, in links['motion']):
        raise ValueError('Missing ball or motion reference')

    floor, radius = 34 if incline else 16, 3 if incline else 4
    main = []
    surfaces = {}
    if incline:
        ramp = incline[0]
        angle = objects[ramp][2]
        slope = math.radians(angle)
        end_x = 51 if track else 86
        turn = 7 if guide else 0
        arc = [(end_x - turn * math.sin(slope * i / 12), floor - turn + turn * math.cos(slope * i / 12))
               for i in range(12, -1, -1)]
        toe_x, toe_y = arc[0]
        run = min(46 if not track else 35, 27 / math.tan(slope))
        start_x, start_y = toe_x - run, toe_y - run * math.tan(slope)
        surfaces[ramp] = (start_x, start_y, toe_x, toe_y, slope)
        vertex = toe_x + (floor - toe_y) / math.tan(slope)
        angle_arc = [(vertex - 7 * math.cos(slope * i / 6), floor - 7 * math.sin(slope * i / 6))
                     for i in range(7)]
        main += [_line(start_x, start_y, toe_x, toe_y), _line(toe_x, toe_y, vertex, floor, 'guide'),
                 _line(vertex - 12, floor, vertex, floor, 'guide'),
                 _label(f'{angle:g}°', vertex - 14, floor + .3),
                 _label(objects[ramp][1], (start_x + toe_x) / 2 - 4, (start_y + toe_y) / 2 + 7)]
        main.extend(_line(*a, *b, 'measure') for a, b in zip(angle_arc, angle_arc[1:]))
        if guide:
            main.extend(_line(*a, *b) for a, b in zip(arc, arc[1:]))
            main.append(_label(objects[guide[0]][1], end_x + 4, floor - 12))
    if track:
        start = 51 if incline else 12
        surfaces[track[0]] = (start, floor, 93, floor, 0)
        main += [_line(start, floor, 93, floor, 'ground'),
                 _label(objects[track[0]][1], (start + 93) / 2, floor + 8)]

    centers = {}
    for ball, (surface, position) in placements.items():
        x1, y1, x2, y2, slope = surfaces[surface]
        centers[ball] = (x1 + (x2 - x1) * position + radius * math.sin(slope),
                         y1 + (y2 - y1) * position - radius * math.cos(slope))

    contact = compressed = None
    detail = ''
    if spring or plate or wall or any(links[name] for name in ('touch', 'attach', 'compress')):
        if not spring or not plate or not wall or not track or links['attach'] != [spring + plate + wall]:
            raise ValueError('Incomplete spring anchors')
        [(contact, stop)] = links['touch']
        if stop != plate[0] or placements[contact][0] != track[0] or centers[contact][0] > 81:
            raise ValueError('Invalid spring contact')
        stiffness = objects[spring[0]][2]
        main += [_coil(centers[contact][0] + radius, floor - radius, floor, radius, 93),
                 _label(f'k = {stiffness:g} N/m', 83, floor - 11)]
        if links['compress']:
            [(compressed_spring, initial, compressed)] = links['compress']
            if (compressed_spring != spring[0] or initial != contact or compressed not in balls or compressed == contact
                    or compressed in placements and (placements[compressed][0] != track[0]
                                                     or centers[compressed][0] <= centers[contact][0])):
                raise ValueError('Invalid compression direction')
            detail = _compression_views(objects[contact][1], objects[compressed][1])
    if links['height']:
        [(upper, lower, rise)] = links['height']
        if upper not in visible_balls or lower not in visible_balls:
            raise ValueError('Invalid height reference')
        x1, y1 = centers[upper]
        x2, y2 = centers[lower]
        if y1 >= y2 or type(rise) not in (int, float) or not 0 < rise <= 100:
            raise ValueError('Invalid height difference')
        line_x = min(x1, x2) - 9
        main += [_line(line_x, y1, line_x, y2, 'measure'), _line(line_x, y1, x1, y1, 'guide'),
                 _line(line_x, y2, x2, y2, 'guide'), _label(f'{rise:g} m', line_x, (y1 + y2) / 2, 'dimension')]
    else:
        upper = lower = None

    for ball, (x, y) in centers.items():
        if ball == compressed:
            continue
        label = objects[ball][1]
        main.append(_ball(x, y, radius, label or '小球'))
        if ball in (upper, lower):
            main.append(_center(x, y))
        if label:
            on_ramp = placements[ball][0] in incline
            main.append(_label(label, x, y - radius - 2 if on_ramp else floor + 3))
        if [ball] in links['motion']:
            if ball == contact:
                main.append(_arrow(x - 3, y - radius - 3, 0))
            else:
                main.append(_arrow(x + radius + 1, y, surfaces[placements[ball][0]][4]))

    height = 46 if incline else 28
    return (f'<style>{_CSS}</style><section class="mechanism"><h2>{escape(title)}</h2>'
            f'<div class="view" style="--height:{height}">{"".join(main)}</div>{detail}</section>')


def _compression_views(initial, compressed):
    def row(x, text):
        return (_label(text, 15, 11) + _line(28, 16, 94, 16, 'ground') + _ball(x, 12, 4, text)
                + _coil(x + 4, 12, 16, 4, 90))

    before = row(45, f'{initial} 刚接触'.strip())
    after = (row(57, f'{compressed} 最大压缩'.strip())
             + _line(49, 16.8, 49, 21, 'measure') + _line(61, 16.8, 61, 21, 'measure')
             + _line(49, 20, 61, 20, 'guide') + _label('x', 55, 18.2))
    return (f'<div class="panel"><h3>弹簧局部</h3>'
            f'<div class="view detail">{before}</div><div class="view detail">{after}</div></div>')
