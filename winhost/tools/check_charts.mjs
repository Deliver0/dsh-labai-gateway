/**
 * 离线校验 admin.html 里的 renderCharts()：抽 <script>，在 stub DOM 里跑一遍，
 * 检查生成的 SVG 结构、坐标是否为 NaN、饼图角度是否闭合。
 *
 * 用法：node tools/check_charts.mjs [usage.json]
 *   usage.json 是 /gw/api/admin/usage 的返回；不传则用内置样例。
 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const HTML = path.join(HERE, '..', 'admin.html');

// ---------- 取 <script> 内容 ----------
const html = fs.readFileSync(HTML, 'utf8');
const m = html.match(/<script>([\s\S]*?)<\/script>/);
if (!m) {
  console.error('admin.html 里找不到 <script>');
  process.exit(1);
}
let code = m[1];

// 去掉末尾的自动初始化（会去请求接口），只保留函数定义
code = code.replace(/^initToken\(\);[\s\S]*$/m, '');
code += '\nglobalThis.__renderCharts = renderCharts;\nglobalThis.__renderUsage = renderUsage;'
  + '\nglobalThis.__renderSpend = renderSpend;\nglobalThis.__renderMembers = renderMembers;';

// ---------- stub DOM ----------
const made = new Map();
function fakeEl(id) {
  if (!made.has(id)) {
    made.set(id, {
      id, innerHTML: '', textContent: '', className: '', value: '',
      classList: { toggle() {}, add() {}, remove() {}, contains: () => false },
      appendChild() {}, remove() {}, style: {},
    });
  }
  return made.get(id);
}

const sandbox = {
  console,
  setTimeout,
  clearTimeout,
  setInterval: () => 0,
  document: {
    getElementById: fakeEl,
    createElement: () => ({ className: '', textContent: '', appendChild() {}, remove() {} }),
    addEventListener() {},
    querySelectorAll: () => [],
    hidden: false,
    body: fakeEl('body'),
  },
  window: { addEventListener() {} },
  location: { search: '', pathname: '/admin' },
  history: { replaceState() {} },
  sessionStorage: { getItem: () => null, setItem() {} },
  URLSearchParams,
  fetch: () => Promise.reject(new Error('no network in check')),
};
sandbox.globalThis = sandbox;

vm.createContext(sandbox);
vm.runInContext(code, sandbox, { filename: 'admin.html<script>' });

// ---------- 数据 ----------
const file = process.argv[2];
const data = file
  ? JSON.parse(fs.readFileSync(file, 'utf8'))
  : {
      members: [
        { id: 'm1', name: '张三', email: 'a@x', status: 'active', month: { total_tokens: 120000, cost: 1.2 }, today: { calls: 3, total_tokens: 900, cost: 0.9 }, total: { total_tokens: 120000 }, last_used_at: '2026-11-05T10:00:00' },
        { id: 'm2', name: '李四', email: 'b@x', status: 'active', month: { total_tokens: 80000, cost: 0.8 }, today: { calls: 1, total_tokens: 300, cost: 0.3 }, total: { total_tokens: 80000 }, last_used_at: '2026-11-04T10:00:00' },
      ],
      summary: { month_cost: 2.0, month_tokens: 200000, monthly_tokens: 1000000, today_tokens: 1200, today_cost: 1.2 },
      daily: [
        { date: '2026-11-04', tokens: 50000, cost: 0.5, members: [{ id: 'm1', name: '张三', tokens: 50000, cost: 0.5 }] },
        { date: '2026-11-05', tokens: 150000, cost: 1.5, members: [{ id: 'm1', name: '张三', tokens: 70000, cost: 0.7 }, { id: 'm2', name: '李四', tokens: 80000, cost: 0.8 }] },
      ],
    };

sandbox.__renderCharts(data.daily || [], data.members || [], data.summary || {});

// ---------- 断言 ----------
const out = made.get('usageCharts').innerHTML;
let fail = 0;
function check(name, ok, extra) {
  console.log((ok ? '  OK   ' : '  FAIL ') + name + (extra ? '  ' + extra : ''));
  if (!ok) fail += 1;
}

console.log('\n[renderCharts 输出校验]');
check('输出非空', out.length > 200, out.length + ' 字节');
check('含两张图的标题', out.includes('最近 14 天每日用量') && out.includes('本月成员费用占比'));
check('无 NaN / undefined', !/NaN|undefined/.test(out), /NaN|undefined/.test(out) ? '发现 ' + (out.match(/NaN|undefined/g) || []).length + ' 处' : '干净');

const svgs = out.match(/<svg[\s\S]*?<\/svg>/g) || [];
check('SVG 数量 = 2', svgs.length === 2, '实际 ' + svgs.length);
check('标签闭合平衡', svgs.every(s => (s.match(/<rect/g) || []).length === (s.match(/<\/rect>|<\/rect>/g) || []).length));

// 柱状图：每个有数据的日期至少一根柱
const barSvg = svgs[0] || '';
const rects = barSvg.match(/<rect[^>]*>/g) || [];
const expectBars = (data.daily || []).reduce((a, d) => a + d.members.filter(x => x.tokens > 0).length, 0);
check('堆叠柱数量正确', rects.length === expectBars, rects.length + ' / 期望 ' + expectBars);
check('柱高与 y 均为有限数', rects.every(r => {
  const y = r.match(/y="([-\d.]+)"/); const h = r.match(/height="([-\d.]+)"/);
  return y && h && Number.isFinite(+y[1]) && Number.isFinite(+h[1]) && +h[1] >= 1;
}), '最小柱高 ' + Math.min(...rects.map(r => +(r.match(/height="([-\d.]+)"/) || [0, 0])[1])).toFixed(1) + 'px');
check('每根柱都有 title 提示', (barSvg.match(/<title>/g) || []).length >= rects.length);

// 饼图：路径首尾点应重合（弧闭合到圆心）
const pieSvg = svgs[1] || '';
const paths = pieSvg.match(/<path d="([^"]+)"/g) || [];
const monthRows = (data.members || []).filter(m => (m.month?.cost || 0) > 0 || (m.month?.total_tokens || 0) > 0);
check('饼图扇区数量 = 本月有量的人', paths.length === monthRows.length, paths.length + ' / 期望 ' + monthRows.length);
check('扇区路径以 Z 闭合', paths.every(p => p.trim().endsWith('Z"')));
// 占比图必须按人民币分：圆心和提示里都不该再出现 tokens 作为主数值
check('饼图圆心显示人民币', /本月费用<\/text>[\s\S]{0,200}?>¥[\d,.]+<\/text>/.test(pieSvg),
  (pieSvg.match(/本月费用<\/text>[\s\S]{0,220}?>([^<]+)<\/text>/) || [, '?'])[1]);
check('扇区提示是人民币', !/<title>[^<]*?：[\d,]+ tokens（/.test(pieSvg));

// 占比图例在 <svg> 之外，从整段输出里取；允许「<1%」
const pctBox = out.slice(out.lastIndexOf('本月成员费用占比'));
const pcts = [...pctBox.matchAll(/<\/b>\s*(&lt;1%|[\d.]+%)/g)]
  .map(s => (s[1] === '&lt;1%' ? 0.5 : parseFloat(s[1])));
const sumPct = pcts.reduce((a, b) => a + b, 0);
check('饼图百分比合计 ≈ 100', pcts.length === monthRows.length && Math.abs(sumPct - 100) <= 1.5,
  pcts.length + ' 项 / ' + sumPct.toFixed(1) + '%');

// ---------- 每人花费条（今日 / 本月各一根） ----------
console.log('\n[renderSpend 输出校验]');
const scopeRows = (scope) => (data.members || [])
  .map(m => ({ name: m.name, cost: Number((m[scope] && m[scope].cost) || 0), tokens: Number((m[scope] && m[scope].total_tokens) || 0) }))
  .filter(x => x.cost > 0 || x.tokens > 0);

function segsOf(out) {
  return [...out.matchAll(/<i style="flex:([\d.]+) 1 0;background:(#[0-9a-f]{6})"/g)]
    .map(s => ({ flex: parseFloat(s[1]), color: s[2] }));
}

sandbox.__renderSpend(data.members || [], data.daily || []);
const todayOut = made.get('todayBox').innerHTML;
const monthOut = made.get('monthBox').innerHTML;

// 今日
const tRows = scopeRows('today');
const tSegs = segsOf(todayOut);
check('今日：输出非空', todayOut.length > 100, todayOut.length + ' 字节');
check('今日：标题正确', todayOut.includes('今日每人花费'));
check('今日：只有一根条', (todayOut.match(/class="tbar"/g) || []).length === 1);
check('今日：色段数 = 今天有量的人数', tSegs.length === tRows.length, tSegs.length + ' / 期望 ' + tRows.length);
check('今日：每段上方都有名字', (todayOut.match(/<span class="tlabel">/g) || []).length === tSegs.length);
check('今日：无 NaN / undefined', !/NaN|undefined/.test(todayOut));

// 本月
const mRows = scopeRows('month');
const mSegs = segsOf(monthOut);
check('本月：输出非空', monthOut.length > 100, monthOut.length + ' 字节');
check('本月：标题正确', monthOut.includes('本月每人花费'));
check('本月：只有一根条', (monthOut.match(/class="tbar"/g) || []).length === 1);
check('本月：色段数 = 本月有量的人数', mSegs.length === mRows.length, mSegs.length + ' / 期望 ' + mRows.length);
check('本月：每段上方都有名字', (monthOut.match(/<span class="tlabel">/g) || []).length === mSegs.length);
check('本月：无 NaN / undefined', !/NaN|undefined/.test(monthOut));

// 两条共用同一套配色：同一个人在两个框里颜色必须一样
const colorByName = (out) => Object.fromEntries(
  [...out.matchAll(/<span class="tlabel"><i style="background:(#[0-9a-f]{6})"><\/i>([^<]+) <b>/g)]
    .map(s => [s[2].trim(), s[1]]));
const cToday = colorByName(todayOut);
const cMonth = colorByName(monthOut);
const shared = Object.keys(cToday).filter(k => k in cMonth);
check('今日/本月同一个人颜色一致', shared.length > 0 && shared.every(k => cToday[k] === cMonth[k]),
  shared.map(k => k + ' ' + cToday[k] + (cToday[k] === cMonth[k] ? '' : '≠' + cMonth[k])).join(' '));

// 金额与占比
const tTotal = tRows.reduce((a, x) => a + x.cost, 0);
const flexSum = tSegs.reduce((a, s) => a + s.flex, 0);
check('今日：段宽按金额等比', Math.abs(flexSum - tTotal) < 0.01,
  'flex 合计 ' + flexSum.toFixed(3) + ' / 金额 ' + tTotal.toFixed(2));
check('今日：合计金额对得上', todayOut.includes('¥' + tTotal.toFixed(2)), '期望 ¥' + tTotal.toFixed(2));
check('本月：合计金额对得上', monthOut.includes('¥' + mRows.reduce((a, x) => a + x.cost, 0).toFixed(2)));
check('每段都有悬停明细', (todayOut.match(/title="[^"]*次调用"/g) || []).length === tSegs.length);

// 没人有量时要有空状态，不能是空白
const zero = (data.members || []).map(m => ({
  ...m,
  today: { calls: 0, total_tokens: 0, cost: 0 },
  month: { calls: 0, total_tokens: 0, cost: 0 },
}));
sandbox.__renderSpend(zero, [{ date: '2026-11-06', members: [] }]);
check('今日空状态有文案',
  made.get('todayBox').innerHTML.includes('今天还没有人调用') && !made.get('todayBox').innerHTML.includes('class="tbar"'));
check('本月空状态有文案',
  made.get('monthBox').innerHTML.includes('本月还没有调用') && !made.get('monthBox').innerHTML.includes('class="tbar"'));

// 超过 10 人要走混白档，颜色不能撞
const many = Array.from({ length: 12 }, (_, i) => ({
  id: 'x' + i, name: '成员' + i, status: 'active',
  today: { calls: 1, total_tokens: 1000 - i * 50, cost: 1 - i * 0.05 },
  month: { calls: 4, total_tokens: 4000 - i * 50, cost: 4 - i * 0.05 },
}));
sandbox.__renderSpend(many, []);
const manyColors = [...made.get('todayBox').innerHTML.matchAll(/background:(#[0-9a-f]{6})/g)].map(s => s[1]);
check('12 人时颜色不重复', new Set(manyColors).size === 12, new Set(manyColors).size + ' 种');

// ---------- 成员表里的每月额度列（单位是元，不是条数） ----------
console.log('\n[renderMembers 每月额度列]');
const limitPeople = [
  { id: 'a', name: '默认人', email: 'a@x', status: 'active', monthly_cost: null, monthly_tokens: null,
    monthly_cap: 60, token_cap: 0, today: { calls: 3, cost: 0.42 }, month: { cost: 8.4 }, total: { total_tokens: 0 } },
  { id: 'b', name: '调高人', email: 'b@x', status: 'active', monthly_cost: 200, monthly_tokens: 5000000,
    monthly_cap: 200, token_cap: 5000000, today: { calls: 5, cost: 12.5 }, month: { cost: 40.2 }, total: { total_tokens: 0 } },
  { id: 'c', name: '不限人', email: 'c@x', status: 'active', monthly_cost: 0, monthly_tokens: null,
    monthly_cap: 0, token_cap: 0, today: { calls: 999, cost: 88.8 }, month: { cost: 210.6 }, total: { total_tokens: 0 } },
  { id: 'd', name: '用满人', email: 'd@x', status: 'active', monthly_cost: null, monthly_tokens: null,
    monthly_cap: 60, token_cap: 0, today: { calls: 40, cost: 3.05 }, month: { cost: 61.3 }, total: { total_tokens: 0 } },
];
sandbox.__renderMembers(limitPeople);
const memOut = made.get('memberTable').innerHTML;
const rowOf = (name) => (memOut.split('<tr>').find(r => r.includes(name)) || '');

// 按钮现在走 data-em + this.dataset.em（邮箱不拼进 onclick，避免存储型 XSS）
const limitBtns = (memOut.match(/onclick="openLimit\(this\.dataset\.em\)"/g) || []).length;
check('每人都有一个「改」按钮', limitBtns === limitPeople.length,
  limitBtns + ' / 期望 ' + limitPeople.length);
check('「改」按钮的邮箱放在 data-em 里，不在 onclick 里拼',
  limitBtns > 0 && !/openLimit\('|openLimit\(&/.test(memOut));
check('额度单位是元，不是条数', !/条<\/span>|\d+ 条/.test(memOut));
check('没单独设的标「默认」并显示默认金额',
  rowOf('默认人').includes('默认') && rowOf('默认人').includes('¥60.00'));
check('单独设的标「单独设」并显示自己的金额',
  rowOf('调高人').includes('单独设') && rowOf('调高人').includes('¥200.00'));
check('设成 0 显示「不限」', rowOf('不限人').includes('不限') && !rowOf('不限人').includes('已用满'));
check('超支的人标「已用满」', rowOf('用满人').includes('已用满') && !rowOf('默认人').includes('已用满'));
check('每行都显示本月已花多少',
  rowOf('默认人').includes('本月已花 ¥8.40') && rowOf('用满人').includes('本月已花 ¥61.30'));
check('表格里不再有「创建时间」列', !memOut.includes('创建时间'));

// ---------- 页面结构 ----------
console.log('\n[页面结构]');
const tabOrder = [...html.matchAll(/data-tab="(\w+)"/g)].map(x => x[1]);
check('用量监控排在第一个 tab', tabOrder[0] === 'usage', tabOrder.join(' > '));
check('默认打开用量监控', /const S = \{[^}]*tab: 'usage'/.test(html));
check('用量面板默认可见（没有 hidden）',
  /<section class="panel" id="tab-usage">/.test(html));
check('三张 KPI 卡片已删除', !html.includes('id="cards"') && !/class="card"/.test(html));
check('今日条在页签之前', html.indexOf('id="todayBox"') < html.indexOf('<nav class="tabs">'));
check('本月条紧跟在今日条下面、也在页签之前',
  html.indexOf('id="todayBox"') < html.indexOf('id="monthBox"')
  && html.indexOf('id="monthBox"') < html.indexOf('<nav class="tabs">'));
check('两个框用的是同一套样式类', (html.match(/<section class="today" id="/g) || []).length === 2);

// ---------- 防回归：别把数据拼进 onclick 的 JS 字符串 ----------
// esc() 只做 HTML 实体转义。&#39; 在 HTML 解析后会还原成 '，于是能闭合
// onclick="fn('...')" 里的 JS 字符串 —— 邮箱、姓名都是用户自己填的，
// 拼进去就是一个存储型 XSS，中招的是点按钮的管理员。
console.log('\n[注入防护]');
const badOnclick = (html.match(/onclick="[A-Za-z]+\(\\'/g) || []).length;
check('源码里没有把变量拼进 onclick 的 JS 字符串', badOnclick === 0, badOnclick + ' 处');
check('onclick 里没有出现 esc( 的结果（应改用 data-* 属性）',
  !/onclick="[^"]*esc\(/.test(html));

console.log(fail ? '\n结果：' + fail + ' 项失败\n' : '\n结果：全部通过\n');
if (fail) process.exitCode = 1;