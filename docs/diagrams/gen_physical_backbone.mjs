//   node docs/diagrams/gen_physical_backbone.mjs        → 生成 SVG
//   node docs/diagrams/gen_physical_backbone.mjs --png  → 同时渲染 2 倍 PNG
import fs from 'fs';
import os from 'os';
import path from 'path';
import { execFileSync } from 'child_process';
import { fileURLToPath, pathToFileURL } from 'url';

const DIR = path.dirname(fileURLToPath(import.meta.url));
const W = 1380;
const H = 956;
const FONT = "'Microsoft YaHei','PingFang SC','Noto Sans CJK SC',sans-serif";
const MONO = "Consolas,'DejaVu Sans Mono',monospace";
const INK = '#18212d';
const LINE = '#3a4250';
const ACCENT = '#1d4f91';

const tables = [
  ['program', '培养方案', 32, 91, [
    ['PK', 'program_id'], ['FK', 'major_code'], ['', 'entry_year'], ['', 'required_credits'],
  ]],
  ['major', '专业', 306, 91, [
    ['PK', 'major_code'], ['FK', 'department_code'], ['', 'major_name'],
  ]],
  ['department', '学院', 580, 91, [
    ['PK', 'department_code'], ['', 'department_name'],
  ]],
  ['teacher', '教师', 854, 91, [
    ['PK', 'teacher_no'], ['FK', 'department_code'], ['', 'teacher_name'],
  ]],
  ['classroom', '教室', 1128, 91, [
    ['PK', 'room_code'], ['FK', 'campus_code'], ['', 'room_type, seat_count'], ['', 'has_multimedia'],
  ]],
  ['student', '学生', 32, 235, [
    ['PK', 'student_no'], ['FK', 'class_no'], ['FK', 'batch_id'], ['', 'academic_state'],
  ]],
  ['admin_class', '行政班', 306, 235, [
    ['PK', 'class_no'], ['FK', 'major_code'], ['', 'entry_year'],
  ]],
  ['course', '课程', 580, 235, [
    ['PK', 'course_code'], ['FK', 'department_code'], ['', 'course_name, credits'],
  ]],
  ['term', '学年学期', 854, 235, [
    ['PK', 'term_code'], ['', 'starts_on, week_count'],
  ]],
  ['section', '排课', 570, 430, [
    ['PK', 'section_id'], ['FK', 'course_code, term_code'], ['FK', 'campus_code'],
    ['', 'requires_multimedia'], ['', 'capacity, enrolled_count'],
  ]],
  ['schedule', '上课安排', 1128, 430, [
    ['PK', 'schedule_id'], ['FK', 'section_id, room_code'], ['', 'day_of_week'],
    ['', 'first_period'], ['', 'last_period'],
  ]],
  ['enrollment', '选课记录', 32, 625, [
    ['PK', 'enrollment_id'], ['FK', 'student_no'], ['FK', 'round_id, section_id'], ['', 'state'],
  ]],
  ['exam', '考试', 326, 625, [
    ['PK', 'exam_id'], ['FK', 'section_id'], ['FK', 'scheduled_term_code'], ['', 'exam_period, state'],
  ]],
  ['grade_sheet', '成绩登记单', 610, 625, [
    ['PK', 'sheet_id'], ['FK', 'section_id, exam_id'], ['FK', 'window_id, scale_id'], ['', 'state'],
  ]],
  ['grade', '成绩', 894, 625, [
    ['PK', 'grade_id'], ['FK', 'sheet_id, enrollment_id'], ['FK', 'rule_id'], ['', 'total_score'],
  ]],
  ['eval_batch', '评教批次', 854, 824, [
    ['PK', 'batch_id'], ['FK', 'term_code, scheme_id'], ['', 'state'],
  ]],
  ['eval_target', '评教对象', 580, 824, [
    ['PK', 'target_id'], ['FK', 'batch_id'], ['FK', 'section_id, teacher_no'],
  ]],
  ['eval_assignment', '待评任务', 306, 824, [
    ['PK', 'assignment_id'], ['FK', 'target_id'], ['FK', 'enrollment_id'],
  ]],
  ['evaluation', '评价', 32, 824, [
    ['PK/FK', 'assignment_id'], ['', 'total_score'], ['', 'submitted_at'],
  ]],
];

// 折线端点落在表框边缘。实线从被引用表指向外键所在表，虚线标出省略的中间表。
const relations = [
  { from: 'major', to: 'program', points: [[306, 147], [252, 147]] },
  { from: 'department', to: 'major', points: [[580, 147], [526, 147]] },
  { from: 'department', to: 'teacher', points: [[800, 147], [854, 147]] },
  { from: 'department', to: 'course', points: [[690, 203], [690, 235]] },
  { from: 'major', to: 'admin_class', points: [[416, 203], [416, 235]] },
  { from: 'admin_class', to: 'student', points: [[306, 291], [252, 291]] },
  { from: 'course', to: 'section', points: [[690, 347], [690, 430]] },
  { from: 'term', to: 'section', points: [[964, 347], [964, 417], [800, 417], [800, 430]] },
  {
    from: 'teacher', to: 'section', points: [[930, 203], [930, 219], [827, 219], [827, 404], [760, 404], [760, 430]],
    via: ['section_teacher'], label: [775, 396],
  },
  { from: 'classroom', to: 'schedule', points: [[1238, 203], [1238, 430]] },
  { from: 'section', to: 'schedule', points: [[810, 485], [1128, 485]] },
  { from: 'student', to: 'enrollment', points: [[218, 347], [218, 625]] },
  {
    from: 'section', to: 'enrollment', points: [[600, 558], [600, 579], [236, 579], [236, 625]],
    via: ['round_section'], label: [398, 571],
  },
  { from: 'section', to: 'exam', points: [[630, 558], [630, 607], [436, 607], [436, 625]] },
  { from: 'section', to: 'grade_sheet', points: [[722, 558], [722, 625]] },
  {
    from: 'enrollment', to: 'exam', points: [[252, 681], [326, 681]],
    via: ['exam_seat', 'exam_room'], label: [289, 671],
  },
  { from: 'exam', to: 'grade_sheet', points: [[546, 681], [610, 681]] },
  { from: 'grade_sheet', to: 'grade', points: [[830, 681], [894, 681]] },
  { from: 'enrollment', to: 'grade', points: [[188, 737], [188, 772], [1018, 772], [1018, 737]] },
  { from: 'enrollment', to: 'eval_assignment', points: [[142, 737], [142, 800], [416, 800], [416, 824]] },
  { from: 'eval_batch', to: 'eval_target', points: [[854, 880], [800, 880]] },
  { from: 'eval_target', to: 'eval_assignment', points: [[580, 880], [526, 880]] },
  { from: 'eval_assignment', to: 'evaluation', points: [[306, 880], [252, 880]] },
];

const esc = (value) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;');

function renderTable([name, chinese, x, y, fields]) {
  const core = name === 'section';
  const width = core ? 240 : 220;
  const height = fields.length === 5 ? 128 : 112;
  const stroke = core ? ACCENT : LINE;
  const rows = fields.map(([key, field], index) => {
    const baseline = 51 + index * 17;
    return '<g font-family="' + MONO + '">'
      + '<text x="10" y="' + baseline + '" font-size="10" font-weight="700" fill="' + ACCENT + '">' + key + '</text>'
      + '<text x="46" y="' + baseline + '" font-size="12">' + esc(field) + '</text></g>';
  }).join('\n');
  return [
    '<g class="table" id="' + name + '" transform="translate(' + x + ' ' + y + ')">',
    '<rect width="' + width + '" height="' + height + '" fill="' + (core ? '#f4f7fc' : '#fff') + '"/>',
    '<rect width="' + width + '" height="32" fill="' + (core ? '#e0eafa' : '#eef2f7') + '"/>',
    '<rect width="' + width + '" height="' + height + '" fill="none" stroke="' + stroke + '" stroke-width="' + (core ? 2.4 : 1.2) + '"/>',
    '<line x1="0" y1="32" x2="' + width + '" y2="32" stroke="' + stroke + '" stroke-opacity=".35"/>',
    '<text x="10" y="21" font-family="' + MONO + '" font-size="14" font-weight="700" fill="' + stroke + '">' + name + '</text>',
    '<text x="' + (width - 10) + '" y="21" text-anchor="end" font-size="13" fill="' + stroke + '">' + chinese + '</text>',
    rows,
    '</g>',
  ].join('\n');
}

function renderRelation({ from, to, points, via, label }) {
  const vertices = points.map((point) => point.join(',')).join(' ');
  const line = '<polyline data-from="' + from + '" data-to="' + to + '" points="' + vertices
    + '" fill="none" stroke="' + (via ? ACCENT : LINE) + '" stroke-width="1.5"'
    + (via ? ' stroke-dasharray="5 4"' : '') + ' marker-end="url(#' + (via ? 'indirect' : 'direct') + ')"/>';
  if (!via) return line;

  const [x, y] = label;
  const labels = via.map((name, index) => '<text x="' + x + '" y="' + (y + index * 28)
    + '" text-anchor="middle" font-family="' + MONO + '" font-size="11" fill="' + ACCENT + '">' + name + '</text>');
  return [line, ...labels].join('\n');
}

function render() {
  const layers = [
    ['基础数据', 55, 304],
    ['排课与上课安排', 368, 196],
    ['选课、考试、成绩与评教', 572, 372],
  ].map(([name, y, height]) => '<g>'
    + '<rect x="16" y="' + y + '" width="1348" height="' + height + '" rx="5" fill="#f7f9fc"/>'
    + '<text x="32" y="' + (y + 23) + '" font-size="15" font-weight="700" fill="' + ACCENT + '">' + name + '</text></g>');

  return [
    '<svg xmlns="http://www.w3.org/2000/svg" width="' + W + '" height="' + H
      + '" viewBox="0 0 ' + W + ' ' + H + '" font-family="' + FONT + '" fill="' + INK
      + '" role="img" aria-labelledby="title description">',
    '<title id="title">核心主干表物理关系图</title>',
    '<desc id="description">以排课为中心的 19 张物理表。实线表示直接外键，虚线标明中间表。</desc>',
    '<defs>',
    '<marker id="direct" markerWidth="7" markerHeight="7" refX="7" refY="3.5" orient="auto"><path d="M0 0 L7 3.5 L0 7 Z" fill="' + LINE + '"/></marker>',
    '<marker id="indirect" markerWidth="7" markerHeight="7" refX="7" refY="3.5" orient="auto"><path d="M0 0 L7 3.5 L0 7 Z" fill="' + ACCENT + '"/></marker>',
    '</defs>',
    '<rect width="' + W + '" height="' + H + '" fill="#fff"/>',
    '<text x="32" y="34" font-size="22" font-weight="700">核心主干表物理关系图</text>',
    '<g font-size="13" fill="' + LINE + '">',
    '<text x="858" y="33">PK 主键　FK 外键</text>',
    '<line x1="999" y1="28" x2="1039" y2="28" stroke="' + LINE + '" marker-end="url(#direct)"/>',
    '<text x="1050" y="33">父表指向子表</text>',
    '<line x1="1160" y1="28" x2="1200" y2="28" stroke="' + ACCENT + '" stroke-dasharray="5 4" marker-end="url(#indirect)"/>',
    '<text x="1211" y="33">经中间表关联</text>',
    '</g>',
    ...layers,
    ...relations.map(renderRelation),
    ...tables.map(renderTable),
    '<g transform="translate(1138 625)" font-size="12">',
    '<rect width="210" height="178" fill="#fff" stroke="#aebccd" stroke-width="1.2"/>',
    '<text x="12" y="24" font-size="14" font-weight="700" fill="' + ACCENT + '">外围表</text>',
    '<text x="12" y="49" font-weight="700">范式拆分与关联</text>',
    '<text x="12" y="67">方案课程、授课和选课范围</text>',
    '<text x="12" y="92" font-weight="700">统一申请审批</text>',
    '<text x="12" y="110">request 明细关联排课、选课等记录</text>',
    '<text x="12" y="135" font-weight="700">权限与审计</text>',
    '<text x="12" y="153">账户关联学生或教师，日志记录操作</text>',
    '</g>',
    '</svg>\n',
  ].join('\n');
}

function renderPng(svgPath, pngPath, svg) {
  const chrome = process.env.CHROME
    || (process.platform === 'win32' ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : 'google-chrome');
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'physical-backbone-'));
  try {
    const html = path.join(profile, 'diagram.html');
    fs.writeFileSync(html, '<!doctype html><meta charset="utf-8"><style>html,body{margin:0}</style>' + svg);
    execFileSync(chrome, ['--headless=new', '--disable-gpu', '--hide-scrollbars', '--user-data-dir=' + profile,
      '--force-device-scale-factor=2', '--window-size=' + W + ',' + H, '--screenshot=' + pngPath,
      pathToFileURL(html).href], { stdio: 'ignore' });
    return 'Chrome';
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    execFileSync('rsvg-convert', ['-z', '2', '-o', pngPath, svgPath], { stdio: 'inherit' });
    return 'rsvg-convert';
  } finally {
    fs.rmSync(profile, { recursive: true, force: true });
  }
}

const svg = render();
const svgPath = path.join(DIR, 'physical-backbone.svg');
fs.writeFileSync(svgPath, svg, 'utf8');
console.log('svg physical-backbone', W + 'x' + H);
if (process.argv.includes('--png')) {
  const pngPath = path.join(DIR, 'physical-backbone.png');
  const renderer = renderPng(svgPath, pngPath, svg);
  console.log('png physical-backbone', W * 2 + 'x' + H * 2, renderer);
}
