#!/usr/bin/env node
/**
 * 实验室 AI 网关 · Linux / macOS 一键安装
 *
 * 和 install-labai.ps1 干的是同一件事：找到网关、拿到 Key、把 Lab436 那段
 * 写进 DSH 的 cordis.patch.yml。区别只是这台机器上没有 PowerShell。
 *
 * 为什么用 Node 而不是 bash：
 *   - 同学装 DSH 就必然有 Node（DSH 本身就是 Node 写的），不需要额外装东西
 *   - 并发扫网段、JSON、YAML 文本处理在 bash 里都要靠 sed/awk 硬拼，macOS 的
 *     bash 还是 3.2，很容易踩坑
 *   - 零依赖，只用 node: 内置模块，老一点的 Node 也能跑
 *
 * 用法：
 *   node install-labai.mjs                    正常安装（会问你姓名邮箱）
 *   node install-labai.mjs --repair           断线重连 / 升级，全程不用打字
 *   node install-labai.mjs --uninstall        只删掉自己写的那段
 *   node install-labai.mjs --gateway 10.16.35.100 --key sk-lab-xxx
 */

import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import net from 'node:net';
import http from 'node:http';
import readline from 'node:readline';

// ---------------------------------------------------------------------------
// 常量
// ---------------------------------------------------------------------------

const SCRIPT_VERSION = '1.4.6';

// 只给自动化测试用（--no-key-check）：关掉「拿 Key 去打网关」和「回环换网卡」。
let NO_KEY_CHECK = false;
const MARK_BEGIN = '# === labai-gateway BEGIN ===';
const MARK_END = '# === labai-gateway END ===';
const LAB_ID = 'lab-ai-gateway-v1';
const PORT = 8800;

const HOME = os.homedir();
const STATE_DIR = path.join(HOME, '.labai');
const STATE_FILE = path.join(STATE_DIR, 'dsh.json');

// 颜色：不是终端（管道 / 重定向）就不上色，免得日志里全是转义字符
const TTY = process.stdout.isTTY;
const paint = (code) => (s) => (TTY ? `\x1b[${code}m${s}\x1b[0m` : String(s));
const green = paint(32);
const yellow = paint(33);
const red = paint(31);
const cyan = paint(36);
const gray = paint(90);
const white = paint(97);

const say = (m = '', col = gray) => console.log(col(m));
const ok = (m) => say(`  [OK] ${m}`, green);
const warn = (m) => say(`  [!]  ${m}`, yellow);
const bad = (m) => say(`  [X]  ${m}`, red);

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

function parseArgs(argv) {
  const o = { yes: false, repair: false, uninstall: false, help: false, noKeyCheck: false };
  const take = (i) => argv[i];

  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const eq = a.indexOf('=');
    const name = eq > 0 ? a.slice(0, eq) : a;
    const inline = eq > 0 ? a.slice(eq + 1) : null;
    const val = () => (inline !== null ? inline : take(++i));

    switch (name) {
      case '-k': case '--key': o.key = val(); break;
      case '-g': case '--gateway': o.gateway = val(); break;
      case '-n': case '--name': o.name = val(); break;
      case '-e': case '--email': o.email = val(); break;
      case '-p': case '--profile': o.profile = val(); break;
      case '--dsh-home': o.dshHome = val(); break;
      case '--repair': o.repair = true; break;
      case '--uninstall': o.uninstall = true; break;
      case '-y': case '--yes': o.yes = true; break;
      // 只给自动化测试用：不拿 Key 去打网关、也不把回环地址换成真实网卡
      case '--no-key-check': o.noKeyCheck = true; break;
      case '-h': case '--help': o.help = true; break;
      default: break;
    }
  }
  return o;
}

function usage() {
  say('');
  say('  实验室 AI 网关 · Linux / macOS 安装', cyan);
  say('');
  say('  node install-labai.mjs [选项]');
  say('');
  say('    --gateway <ip>    直接指定网关地址（不自动扫描）');
  say('    --key <key>       直接用这个 Key（跳过自助申请）');
  say('    --name <姓名>     自助申请时用，省得手输');
  say('    --email <邮箱>    同上');
  say('    --repair          断线重连 / 升级：沿用已存的 Key 和地址，不用打字');
  say('    --uninstall       只删掉脚本写的那段配置');
  say('    --profile <名>    指定 DSH profile，默认自动找');
  say('    --dsh-home <目录> 指定 DSH 数据目录，默认 ~/.dsh');
  say('    -y, --yes         不确认，直接干（给脚本调用）');
  say('');
}

function ask(question) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  return new Promise((resolve) => {
    rl.question(question, (ans) => {
      rl.close();
      resolve(ans.trim());
    });
  });
}

// ---------------------------------------------------------------------------
// 小工具
// ---------------------------------------------------------------------------

/** 读文件，保留原来的换行风格与 BOM，写回时字节级还原。 */
function readText(file) {
  if (!fs.existsSync(file)) return { text: '', bom: false, eol: '\n' };
  const buf = fs.readFileSync(file);
  const bom = buf.length >= 3 && buf[0] === 0xef && buf[1] === 0xbb && buf[2] === 0xbf;
  let text = buf.toString('utf8');
  if (bom) text = text.slice(1);
  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  return { text, bom, eol };
}

function writeText(file, text, bom) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const body = bom ? Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from(text, 'utf8')]) : Buffer.from(text, 'utf8');
  fs.writeFileSync(file, body);
}

function readState() {
  try {
    return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'));
  } catch {
    return null;
  }
}

function saveState(obj) {
  fs.mkdirSync(STATE_DIR, { recursive: true });
  fs.writeFileSync(STATE_FILE, JSON.stringify(obj, null, 2) + '\n', 'utf8');
}

/** 极简 HTTP 客户端：只用 node:http，不依赖 fetch（Node 18 以下没有）。 */
function httpJson(url, { method = 'GET', headers = {}, body = null, timeout = 8000 } = {}) {
  return new Promise((resolve, reject) => {
    let u;
    try {
      u = new URL(url);
    } catch (e) {
      reject(new Error(`地址不对：${url}`));
      return;
    }
    const payload = body == null ? null : Buffer.from(body, 'utf8');
    const h = { ...headers };
    if (payload) {
      h['content-type'] = h['content-type'] || 'application/json';
      h['content-length'] = String(payload.length);
    }

    const req = http.request(
      { hostname: u.hostname, port: u.port || 80, path: u.pathname + u.search, method, headers: h, timeout },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          let data = null;
          try {
            data = JSON.parse(text);
          } catch {
            data = text;
          }
          if (res.statusCode >= 200 && res.statusCode < 300) resolve(data);
          else reject(new Error(`HTTP ${res.statusCode}${text ? '：' + text.slice(0, 140) : ''}`));
        });
      }
    );
    req.on('timeout', () => req.destroy(new Error('请求超时')));
    req.on('error', reject);
    if (payload) req.write(payload);
    req.end();
  });
}

/** 单点 TCP 连通性，不关心 HTTP。 */
function tcpOpen(ip, port, ms = 600) {
  return new Promise((resolve) => {
    const sock = new net.Socket();
    let settled = false;
    const finish = (v) => {
      if (settled) return;
      settled = true;
      sock.destroy();
      resolve(v);
    };
    sock.setTimeout(ms);
    sock.once('connect', () => finish(true));
    sock.once('timeout', () => finish(false));
    sock.once('error', () => finish(false));
    try {
      sock.connect(port, ip);
    } catch {
      finish(false);
    }
  });
}

async function testGateway(ip, port = PORT) {
  if (!(await tcpOpen(ip, port))) return false;
  try {
    const r = await httpJson(`http://${ip}:${port}/healthz`, { timeout: 3000 });
    return Boolean(r && r.ok === true && r.lab === LAB_ID);
  } catch {
    return false;
  }
}

/** 本机所有非回环 IPv4 的 /24 前缀。 */
function localPrefixes() {
  const out = new Set();
  for (const a of localAddresses()) out.add(a.split('.').slice(0, 3).join('.'));
  return [...out];
}

/** 本机所有真实网卡地址（排掉回环、APIPA、WSL/Docker 这些虚拟网卡）。 */
function localAddresses() {
  const out = [];
  const ifaces = os.networkInterfaces();
  for (const [name, list] of Object.entries(ifaces)) {
    if (/vEthernet|WSL|Docker|VMware|VirtualBox|Hyper-V|Loopback|Teredo|Bluetooth|Npcap/i.test(name)) continue;
    for (const a of list || []) {
      const fam = typeof a.family === 'string' ? a.family : a.family === 4 ? 'IPv4' : '';
      if (fam !== 'IPv4') continue;
      if (!a.address || a.internal) continue;
      if (a.address.startsWith('127.') || a.address.startsWith('169.254.')) continue;
      if (!out.includes(a.address)) out.push(a.address);
    }
  }
  return out;
}

/**
 * 网关地址是回环时换成能过 Key 白名单的本机地址。
 * 网关就装在这台机器上时，探测必然先命中 127.0.0.1 —— 连接没问题，
 * 但 Key 的 allowed_ips 一般是 10.x 段，一请求就 403。
 */
async function resolveGatewayAddress(ip) {
  if (NO_KEY_CHECK) return ip;
  if (!(ip === 'localhost' || ip.startsWith('127.'))) return ip;
  for (const a of localAddresses()) {
    if (await testGateway(a)) {
      say(`  ${ip} 是本机回环，改用 ${a}（Key 白名单只认真实网卡地址）`);
      return a;
    }
  }
  return ip;
}

/**
 * 用 /v1/models 验一把 Key。
 *   ok       200，Key 有效且这个地址在白名单里
 *   badkey   401，Key 本身无效
 *   ipdenied 403，Key 有效但 allowed_ips 不含这个地址
 *   unknown  连不上 / 其它状态码，不做判断
 */
async function testKey(ip, key) {
  if (NO_KEY_CHECK) return 'unknown';
  if (!ip || !key) return 'unknown';
  try {
    await httpJson(`http://${ip}:${PORT}/v1/models`, {
      headers: { authorization: `Bearer ${key}` },
      timeout: 6000,
    });
    return 'ok';
  } catch (e) {
    const m = /HTTP (\d{3})/.exec(String(e && e.message));
    if (m && m[1] === '401') return 'badkey';
    if (m && m[1] === '403') return 'ipdenied';
    return 'unknown';
  }
}

// ---------------------------------------------------------------------------
// 找网关
// ---------------------------------------------------------------------------

async function findGateway(hint) {
  // 1) 显式指定
  if (hint) {
    say(`  检查指定的网关 ${hint} ...`);
    if (await testGateway(hint)) return resolveGatewayAddress(hint);
    warn(`${hint} 上没有网关应答`);
  }

  // 2) 上次成功过的地址
  const st = readState();
  if (st && st.gateway) {
    say(`  试上次的地址 ${st.gateway} ...`);
    if (await testGateway(st.gateway)) return resolveGatewayAddress(st.gateway);
    warn('上次的地址已经不通了，重新找');
  }

  // 3) 本机网段 + 校园网常见网段
  const prefixes = new Set(localPrefixes());
  for (const p of ['10.16.35', '10.16.34', '10.16.36']) prefixes.add(p);

  const ips = [];
  for (const p of prefixes) {
    for (let i = 1; i <= 254; i++) ips.push(`${p}.${i}`);
  }
  const uniq = [...new Set(ips)];
  say(`  扫描 ${uniq.length} 个地址，大概十几秒 ...`);

  // 分批并发：一次 256 个连接，太大会被系统的 fd 上限卡住
  const BATCH = 256;
  let scanned = 0;
  for (let start = 0; start < uniq.length; start += BATCH) {
    const batch = uniq.slice(start, start + BATCH);
    const hits = await Promise.all(batch.map((ip) => tcpOpen(ip, PORT, 700)));
    for (let i = 0; i < batch.length; i++) {
      if (!hits[i]) continue;
      if (await testGateway(batch[i])) {
        process.stdout.write('\r' + ' '.repeat(30) + '\r');
        return batch[i];
      }
    }
    scanned += batch.length;
    const pct = Math.min(99, Math.round((scanned / uniq.length) * 100));
    if (TTY) process.stdout.write(`\r  扫描中 ${pct}%   `);
  }
  if (TTY) process.stdout.write('\r' + ' '.repeat(30) + '\r');
  return null;
}

// ---------------------------------------------------------------------------
// 生成配置块
// ---------------------------------------------------------------------------

function buildBlock(baseUrl, apiKey) {
  return [
    MARK_BEGIN,
    `# 版本: ${SCRIPT_VERSION}`,
    '# 这一段由一键安装脚本生成，别手改；要改就重新跑一次安装脚本。',
    '# 走 DSH 内置的 llm-pi-ai：一个实例能挂多个 provider，各自有 displayName，',
    '# 不注册新路由，所以不会和别的 provider 撞车。',
    '# Key 直接放在 headers 里，省得再往凭证库写一遍（少一个出错的地方）。',
    '- id: llm-pi-ai',
    '  config:',
    '    providers:',
    '      lab436:',
    '        displayName: Lab436',
    '        api: openai-completions',
    `        baseURL: ${baseUrl}`,
    '        headers:',
    `          Authorization: "Bearer ${apiKey}"`,
    '        # baseURL 是本机代理，不含 deepseek.com，pi-ai 的 isDeepSeek 判定为假，',
    '        # thinkingFormat 会落到 openai 分支 -- 那个分支发不出 thinking:{type:disabled}，',
    '        # 结果就是「思考永远关不掉」。显式声明成 deepseek 才走 DeepSeek 专有分支。',
    '        compat:',
    '          thinkingFormat: deepseek',
    '        models:',
    '          - id: deepseek-flash',
    '            name: DeepSeek Flash',
    '            contextWindow: 1000000',
    '            maxTokens: 384000',
    '            # 只有 flash 支持看图。不写 input 的话 DSH 按纯文本处理，粘贴图片会被拦掉。',
    '            input: [text, image]',
    '            # off 必须映射成 null：pi-ai 靠 map.off !== null 判断能不能彻底关思考，',
    '            # 写成别的值它就永远发 enabled。off: null 会从 map 里省略，pi-ai 读到',
    '            # 「缺失」即视为支持，从而发出 thinking:{type:disabled}。',
    '            reasoningEfforts:',
    '              off: null',
    '              low: low',
    '              high: high',
    '              max: max',
    '          - id: deepseek-v4-pro',
    '            name: DeepSeek V4 Pro',
    '            contextWindow: 1000000',
    '            maxTokens: 384000',
    '            # v4-pro 不支持看图，别加 input: image（加了前端放行、上游才 400）。',
    '            reasoningEfforts:',
    '              off: null',
    '              low: low',
    '              high: high',
    '              max: max',
    MARK_END,
  ].join('\n');
}

// ---------------------------------------------------------------------------
// 读已装状态
// ---------------------------------------------------------------------------

/**
 * 判断这台机器装过没有。两条依据，任一条命中就算装过：
 *   1. 有本脚本写的 BEGIN 标记块（正常安装 / 升级路径）
 *   2. 有 lab436 这个 provider（并入用户自己 llm-pi-ai 段的路径，没有标记块）
 */
function getInstalledInfo(file) {
  const none = { installed: false, version: null };
  if (!fs.existsSync(file)) return none;
  const { text } = readText(file);
  if (!text) return none;

  const hasBlock = text.includes(MARK_BEGIN);
  const hasLab = /^[ ]+lab436:\s*$/m.test(text);
  if (!hasBlock && !hasLab) return none;

  const m = /#\s*版本:\s*(\d+\.\d+\.\d+)/.exec(text);
  return { installed: true, version: m ? m[1] : null };
}

/**
 * 从现有 cordis.patch.yml 里把上次写进去的 Key 和网关地址抠出来。
 * 老版本脚本不写状态文件，只留了配置块；这时 --repair 会以为「本机没记录」
 * 直接退出，可 Key 明明就在配置里躺着。
 */
function getConfigFacts(file) {
  const r = { key: null, gateway: null };
  if (!fs.existsSync(file)) return r;
  const { text } = readText(file);
  if (!text) return r;

  // 只认 lab436 这一段，别把用户自己配的中转站 Key 抓出来
  const idx = text.indexOf('lab436:');
  if (idx < 0) return r;
  const seg = text.slice(idx, idx + 4000);

  const mk = /Bearer\s+(sk-lab-[A-Za-z0-9_-]+)/.exec(seg);
  if (mk) r.key = mk[1];

  const mg = /baseURL:\s*https?:\/\/([0-9]{1,3}(?:\.[0-9]{1,3}){3})/.exec(seg);
  if (mg) r.gateway = mg[1];

  return r;
}

/**
 * Key 还有第三个去处：DSH 的凭据库。
 * 早期走 bin/setup.mjs 那套「插件」安装的机器，Key 写进 .credentials.yaml 的
 * LABAI_API_KEY，cordis.patch.yml 里只有 baseURL、没有 Bearer。
 * 这种机器上 --repair 同样会以为「本机没记录」，所以这里也翻一遍。
 */
function getCredentialKey(dshHome) {
  const cands = [path.join(dshHome, '.credentials.yaml')];
  for (const h of ['.dsh', '.dsh-desktop']) {
    cands.push(path.join(os.homedir(), h, '.credentials.yaml'));
  }
  for (const f of cands) {
    if (!fs.existsSync(f)) continue;
    const { text } = readText(f);
    if (!text) continue;
    const m = /LABAI_API_KEY:\s*"?\s*(sk-lab-[A-Za-z0-9_-]+)/.exec(text);
    if (m) return m[1];
  }
  return null;
}

function sameVersion(a, b) {
  if (!a || !b) return false;
  const pa = String(a).split('.').map(Number);
  const pb = String(b).split('.').map(Number);
  return pa.length === 3 && pb.length === 3 && pa.every((n, i) => n === pb[i]);
}

// ---------------------------------------------------------------------------
// 写 cordis.patch.yml
// ---------------------------------------------------------------------------

const indentOf = (s) => s.length - s.trimStart(' ').length;

/**
 * 把配置块写进 cordis.patch.yml。
 * 返回 { changed, merged }：changed 表示文件内容有变，merged 表示走的是并入路径。
 */
function updateCordis(file, block, { remove = false } = {}) {
  const { text, bom, eol } = readText(file);
  const lines = text.length ? text.split(/\r?\n/) : [];

  // 1) 先摘掉上次写的整段标记块。用 while：老版本脚本曾经重复追加过，
  //    磁盘上可能同时存在好几个标记块，一次全清掉才算幂等。
  // 标记块里夹着的「别人的」条目要先抠出来。最典型的是 DSH 自己写进去的
  // agent-default-model（用户选的默认模型）：它有时会落在我们这段标记块
  // 里面，整块替换时就被一起删掉了 —— 表现就是「重跑一次 update.bat，
  // 默认模型又变回去了」。这里按顶层 "- id: X" 抠出来，写完新块再贴回末尾。
  const keep = [];
  let had = false;
  for (;;) {
    let b = -1;
    let e = -1;
    for (let k = 0; k < lines.length; k++) {
      if (b < 0 && lines[k].trim() === MARK_BEGIN) {
        b = k;
        continue;
      }
      if (b >= 0 && lines[k].trim() === MARK_END) {
        e = k;
        break;
      }
    }
    if (b < 0 || e <= b) break;
    for (let k = b + 1; k < e; k++) {
      const m = /^- id:\s*(\S+)\s*$/.exec(lines[k]);
      if (!m) continue;
      const fid = m[1];
      if (fid === 'llm-pi-ai') continue;
      let stop = e;
      for (let j = k + 1; j < e; j++) {
        if (/^- /.test(lines[j])) {
          stop = j;
          break;
        }
      }
      if (!keep.some((kb) => kb[0] === lines[k])) {
        keep.push(lines.slice(k, stop));
      }
      k = stop - 1;
    }
    had = true;
    lines.splice(b, e - b + 1);
    // 收掉留下的连续空行
    for (let k = lines.length - 1; k >= 1; k--) {
      if (lines[k].trim() === '' && lines[k - 1].trim() === '') lines.splice(k, 1);
    }
  }

  // 把抠出来的条目贴回文件末尾。文件里已经有同 id 的就不贴，免得重复。
  const appendKept = () => {
    for (const blk of keep) {
      const m = /^- id:\s*(\S+)\s*$/.exec(blk[0]);
      if (!m) continue;
      const fid = m[1];
      const esc = fid.replace(/[.*+?^$\{\}()|[\]\\]/g, '\\$&');
      const re = new RegExp('^- id:\\s*' + esc + '\\s*$');
      if (lines.some((ln) => re.test(ln))) continue;
      while (lines.length && lines[lines.length - 1].trim() === '') lines.pop();
      if (lines.length) lines.push('');
      for (const l of blk) lines.push(l);
      say('  已保留你原来的条目：' + fid, gray);
    }
  };

  if (remove) {
    appendKept();
    writeText(file, lines.join(eol), bom);
    return { changed: had, merged: false };
  }

  // 2) 用户自己已经有 llm-pi-ai 段：不能另起一个同 id 的补丁条目
  //    （DSH 会当成两个同名插件），要把 lab436 并进它的 providers 下面。
  let pi = -1;
  for (let k = 0; k < lines.length; k++) {
    if (/^- id:\s*llm-pi-ai\s*$/.test(lines[k])) {
      pi = k;
      break;
    }
  }

  if (pi >= 0) {
    // 用户段的作用范围：到下一个顶层 "- " 为止
    const endOf = () => {
      for (let k = pi + 1; k < lines.length; k++) {
        if (/^- /.test(lines[k])) return k;
      }
      return lines.length;
    };
    let end = endOf();

    // 2a) 我们上次埋进去的 lab436 先整段删掉
    let labIdx = -1;
    let labIndent = 0;
    for (let k = pi; k < end; k++) {
      const m = /^( +)lab436:\s*$/.exec(lines[k]);
      if (m) {
        labIdx = k;
        labIndent = m[1].length;
        break;
      }
    }
    if (labIdx >= 0) {
      let stop = end;
      for (let k = labIdx + 1; k < end; k++) {
        if (lines[k].trim() === '') continue;
        if (indentOf(lines[k]) <= labIndent) {
          stop = k;
          break;
        }
      }
      lines.splice(labIdx, stop - labIdx);
      end = endOf();
      say('  发现上次装的 lab436，已移除旧版', gray);
    }

    // 2b) 找 providers: 那一行
    let provIdx = -1;
    let provIndent = 0;
    for (let k = pi; k < end; k++) {
      const m = /^( +)providers:\s*$/.exec(lines[k]);
      if (m) {
        provIdx = k;
        provIndent = m[1].length;
        break;
      }
    }
    if (provIdx < 0) {
      const err = new Error(
        '你的 cordis.patch.yml 里已经有 llm-pi-ai 段，但它下面没有 providers，脚本不敢自动改。\n' +
          '请手动把下面这段加进去：\n\n' +
          block
      );
      err.handEdit = true;
      throw err;
    }

    // 2c) 从 block 里抠出 lab436 的子块，按目标缩进整体平移
    const blockLines = block.split('\n');
    let srcStart = -1;
    for (let k = 0; k < blockLines.length; k++) {
      if (/^ +lab436:\s*$/.test(blockLines[k])) {
        srcStart = k;
        break;
      }
    }
    if (srcStart < 0) throw new Error('内部错误：新配置里没有 lab436');

    const raw = [];
    for (let k = srcStart; k < blockLines.length; k++) {
      if (blockLines[k].trim() === MARK_END) break;
      raw.push(blockLines[k].replace(/\s+$/, ''));
    }
    while (raw.length && raw[raw.length - 1] === '') raw.pop();

    const srcIndent = indentOf(raw[0]);
    const delta = provIndent + 2 - srcIndent;
    const insert = raw.map((sl) => {
      if (sl.trim() === '') return '';
      if (delta >= 0) return ' '.repeat(delta) + sl;
      const strip = Math.min(-delta, indentOf(sl));
      return sl.slice(strip);
    });

    // 版本号埋进 lab436 块里（缩进比 lab436 深）。2a 的删除按缩进判断范围，
    // 会连它一起清掉，不会像文件级注释那样越积越多。
    if (insert.length) {
      insert.splice(1, 0, ' '.repeat(provIndent + 4) + `# 版本: ${SCRIPT_VERSION}`);
    }

    lines.splice(provIdx + 1, 0, ...insert);
    appendKept();
    writeText(file, lines.join(eol).replace(/\s+$/, '') + eol, bom);
    return { changed: true, merged: true };
  }

  // 3) 干净配置：追加一条带标记的独立补丁条目
  while (lines.length && lines[lines.length - 1].trim() === '') lines.pop();
  if (lines.length) lines.push('');
  const body = block.replace(/\r?\n/g, eol);
  lines.push(...body.split(/\r?\n/));
  appendKept();
  writeText(file, lines.join(eol) + eol, bom);
  return { changed: true, merged: false };
}

// ---------------------------------------------------------------------------
// 找 DSH 目录与 profile
// ---------------------------------------------------------------------------

function findDshHome(explicit) {
  if (explicit) return explicit;
  const cands = [path.join(HOME, '.dsh'), path.join(HOME, '.dsh-desktop')];
  for (const c of cands) {
    if (fs.existsSync(path.join(c, 'profiles'))) return c;
  }
  return cands[0];
}

/** 优先 desktop（桌面版），再 web，再 headless；也可以显式指定。 */
function findProfile(dshHome, want) {
  const dir = path.join(dshHome, 'profiles');
  if (!fs.existsSync(dir)) return null;
  const all = fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((d) => d.isDirectory())
    .map((d) => d.name);
  if (!all.length) return null;
  if (want) return all.includes(want) ? want : null;

  for (const p of ['desktop', 'web', 'headless']) {
    if (all.includes(p)) return p;
  }
  // 兜底：挑第一个已经有 cordis.patch.yml 的
  for (const p of all) {
    if (fs.existsSync(path.join(dir, p, 'cordis.patch.yml'))) return p;
  }
  return all[0];
}

function dshRunning() {
  try {
    const out = require('node:child_process').execSync(
      process.platform === 'darwin'
        ? 'pgrep -fl "DeepSeek Harness|dsh" 2>/dev/null || true'
        : 'pgrep -fa "deepseek-harness|DeepSeek Harness|@deepseek-ai/dsh" 2>/dev/null || true',
      { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }
    );
    return out.trim().length > 0;
  } catch {
    return false;
  }
}

// ---------------------------------------------------------------------------
// 报到（让管理面板看得到这台机器）
// ---------------------------------------------------------------------------

async function reportClaim(ip, apiKey, port = PORT) {
  try {
    const device = `${os.hostname()} / ${os.type()} ${os.release()} ${os.arch()}`;
    const r = await httpJson(`http://${ip}:${port}/gw/api/claim`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${apiKey}`, 'x-labai-device': device },
      body: '{}',
      timeout: 8000,
    });
    if (r && r.status === 'pending') {
      warn('申请已提交，等管理员点「通过」之后重启 DSH 就能用');
    } else {
      ok((r && r.message) || '已通过审批，可以直接用');
    }
  } catch (e) {
    warn(`报到没成功（${e.message}）`);
    say('        不影响使用，只是管理员那边看不到你的申请。连上网后重跑一次即可。');
  }
}

// ---------------------------------------------------------------------------
// 主流程
// ---------------------------------------------------------------------------

async function main() {
  const opt = parseArgs(process.argv.slice(2));
  NO_KEY_CHECK = Boolean(opt.noKeyCheck);
  if (opt.help) {
    usage();
    return 0;
  }

  say('');
  say('==================================================', cyan);
  say('  实验室 AI 网关 · DSH 接入', cyan);
  say('  Linux / macOS', cyan);
  say('==================================================', cyan);
  say('');

  // ---- 定位配置 ----
  const dshHome = findDshHome(opt.dshHome);
  const profile = findProfile(dshHome, opt.profile);
  if (!profile) {
    bad(`找不到 DSH profile：${path.join(dshHome, 'profiles')}`);
    say('');
    say('  DSH 装了没？装完要先启动一次，让它把 profile 建出来，再回来跑这个。');
    say('  如果 DSH 装在别处，用 --dsh-home 指过去：');
    say('    node install-labai.mjs --dsh-home ~/.dsh-desktop');
    say('');
    return 1;
  }
  const profileDir = path.join(dshHome, 'profiles', profile);
  const cordis = path.join(profileDir, 'cordis.patch.yml');
  if (!fs.existsSync(cordis)) {
    bad(`找不到 ${cordis}`);
    say('  先启动一次 DSH，让它生成配置文件，再回来运行这个脚本。');
    return 1;
  }
  say(`  DSH 目录  ${dshHome}`, gray);
  say(`  profile   ${profile}`, gray);
  say('');

  // ---- 卸载 ----
  if (opt.uninstall) {
    const r = updateCordis(cordis, '', { remove: true });
    if (r.changed) ok('已删掉 Lab436 那段配置，重启 DSH 生效');
    else warn('配置里没有本脚本写的内容，什么都没改');
    return 0;
  }

  // ---- 装过没有 ----
  const prev = getInstalledInfo(cordis);
  if (prev.installed && !prev.version) {
    const st = readState();
    if (st && st.version) prev.version = st.version;
  }
  if (prev.installed) {
    const wasVer = prev.version ? `v${prev.version}` : '更早的版本';
    if (sameVersion(prev.version, SCRIPT_VERSION)) {
      say(`  检测到已经装过 ${wasVer}，这次只刷新配置（不重复写能力说明）`);
    } else {
      say(`  检测到已经装过 ${wasVer}，这次会更新到 v${SCRIPT_VERSION}`);
    }
    say('');
  }

  // ---- DSH 在跑就提醒 ----
  if (!opt.yes && dshRunning()) {
    warn('DSH 正在运行。配置改完必须重启它才会生效。');
    say('        建议现在先完全退出 DSH，再继续。');
    say('');
    const ans = await ask('  已经退出了吗？直接回车继续，输入 n 取消 > ');
    if (ans.toLowerCase() === 'n') return 0;
  }

  // ---- 网关 ----
  // 只收集 Key 候选，真正的取舍放到 [2/3] —— 必须先拿到网关地址，
  // 才能用 /v1/models 验一下这把 Key 到底还能不能用。
  const state = readState();
  const facts = getConfigFacts(cordis);
  const credKey = getCredentialKey(dshHome);
  let key = opt.key || '';
  let gateway = opt.gateway || '';
  const keyCands = [];
  const keySrcs = [];
  if (opt.repair && !key) {
    for (const [k, src] of [
      [state && state.key, '状态文件'],
      [facts.key, '现有配置'],
      [credKey, 'DSH 凭据库'],
    ]) {
      if (k && !keyCands.includes(k)) {
        keyCands.push(k);
        keySrcs.push(src);
      }
    }
  }
  if (opt.repair) {
    if (!gateway && state && state.gateway) gateway = state.gateway;
    if (!gateway && facts.gateway) gateway = facts.gateway;
  }

  say('[1/3] 找网关');
  // 配置里记着的地址先验一遍：通了就不用扫一千多个地址
  let gw = await findGateway(gateway || facts.gateway || '');
  if (!gw) {
    bad('没找到网关。');
    say('');
    say('  可能的原因：');
    say('    · 没连校园网（手机热点 / 家里宽带都不行）');
    say('    · 网关那台机器没开机，或者服务没起');
    say('');
    say('  知道地址的话直接指定：');
    say('    node install-labai.mjs --gateway 10.16.35.100');
    return 1;
  }
  ok(`网关在 ${gw}`);

  // ---- Key ----
  say('');
  say('[2/3] 准备 Key');

  // --repair：候选逐条打到 /v1/models 上验。
  // 状态文件或配置里可能躺着一把早就失效的 Key（换过 Key、被别的脚本写坏），
  // 照用不误只会在 DSH 里报「API 密钥无效」，报错点离真正原因隔了一整轮。
  let ipDenied = false;
  let keyDead = false;
  if (!key && keyCands.length > 0) {
    if (NO_KEY_CHECK) {
      // 测试模式：不验，直接用第一个候选
      key = keyCands[0];
      say(`  从${keySrcs[0]}里找到了上次的 Key`);
    }
    for (let i = 0; !NO_KEY_CHECK && i < keyCands.length; i++) {
      const cand = keyCands[i];
      const src = keySrcs[i];
      const masked = cand.slice(0, Math.min(12, cand.length)) + '…';
      const st = await testKey(gw, cand);
      if (st === 'ok') {
        key = cand;
        say(`  从${src}里找到了上次的 Key`);
        break;
      }
      if (st === 'ipdenied') {
        ipDenied = true;
        warn(`${src}里的 Key（${masked}）本身有效，但不允许从 ${gw} 使用`);
      } else if (st === 'badkey') {
        keyDead = true;
        warn(`${src}里的 Key（${masked}）已经失效，跳过`);
      }
    }
    if (!key && ipDenied) {
      say('');
      say(`  Key 是对的，只是绑定的 IP 不含 ${gw}。`);
      say('  两个办法：让管理员在管理页把这台机器的 IP 加进去，或者换一把 Key。');
      say('  临时换地址试：node install-labai.mjs --repair --gateway <本机 IP>');
      return 1;
    }
  }

  if (!key && !keyDead) {
    const lastKey = (state && state.key) || facts.key || credKey || '';
    if (lastKey) {
      const masked = lastKey.slice(0, Math.min(12, lastKey.length)) + '…';
      say(`  上次用的 Key：${masked}`);
      const ans = await ask('  直接回车沿用，或粘贴新的 Key > ');
      key = ans || lastKey;
    }
  }

  // 手填 / 参数传入的 Key 也验一遍。这里只警告不中止：
  // 显式给的 Key 是刚拿到手的，写不进去反而更麻烦；而状态文件/配置里
  // 翻出来的旧 Key（--repair 那条路）是硬失败，因为还有下一个来源可以试。
  if (key) {
    const st = await testKey(gw, key);
    if (st === 'badkey') {
      warn('网关说这把 Key 无效（401）。检查有没有粘全，或者找管理员重新要一把。');
    } else if (st === 'ipdenied') {
      warn(`这把 Key 有效，但不允许从 ${gw} 使用。`);
      say('        让管理员在管理页把这台机器的 IP 加进去，或者换一把 Key。');
    }
  }

  if (!key) {
    if (opt.repair) {
      if (keyCands.length > 0) {
        // 找到了，但网关说全都不能用（换过 Key / 被吊销 / 配置被写坏）
        bad('本机记着的 Key 都失效了，没法直接修。');
        say('  让管理员在管理页重新发一把 Key，然后重新跑一次安装：');
        say('    node install-labai.mjs --key sk-lab-新Key');
        say('  或者在 DSH 里重新走一次自助申请（不带 --repair 跑本脚本）。');
      } else {
        bad('修复模式要用上次的 Key，但状态文件、现有配置和 DSH 凭据库里都没有。');
        say('  这台机器还没装过，或者装的时候没留下 Key。');
        say('  先不带 --repair 跑一次完整安装（会走自助申请），之后就只需要探测 IP 了。');
      }
      return 1;
    }

    // 自助申请
    say('  还没有 Key，走自助申请（不用先去要 Key）');
    say('');
    let name = opt.name || '';
    let email = opt.email || '';
    if (!name) name = await ask('  你的姓名 > ');
    else say(`  姓名：${name}`);
    if (!email) email = await ask('  你的邮箱（或学号@学校）> ');
    else say(`  邮箱：${email}`);
    if (!name || !email.includes('@')) {
      bad('姓名和邮箱都要填，邮箱里要有 @');
      return 1;
    }

    let resp;
    try {
      resp = await httpJson(`http://${gw}:${PORT}/gw/api/apply`, {
        method: 'POST',
        headers: { 'content-type': 'application/json; charset=utf-8' },
        body: JSON.stringify({ name, email, device: os.hostname() }),
        timeout: 10000,
      });
    } catch (e) {
      bad(`提交申请失败：${e.message}`);
      return 1;
    }

    const code = resp && resp.code;
    if (!code) {
      bad('申请没拿到申请码，联系管理员看看网关日志');
      return 1;
    }

    say('');
    say('  --------------------------------------------------', yellow);
    say(`   申请码：${code}`, yellow);
    say('   把这几个字发给管理员，让他点「通过」：', yellow);
    say(`     ${code}`, white);
    say('  --------------------------------------------------', yellow);
    say('');
    say('  提交完就不用管了，这里会自动等（最多 5 分钟）…');
    say('');

    for (let i = 0; i < 100; i++) {
      await new Promise((r) => setTimeout(r, 3000));
      let st;
      try {
        st = await httpJson(`http://${gw}:${PORT}/gw/api/apply/${encodeURIComponent(code)}`, { timeout: 8000 });
      } catch {
        continue;
      }
      if (st && st.status === 'approved' && st.api_key) {
        key = st.api_key;
        break;
      }
      if (st && st.status === 'rejected') {
        bad(`管理员拒绝了这条申请：${st.message || ''}`);
        return 1;
      }
      if (TTY && i % 5 === 4) process.stdout.write(`\r  还在等管理员处理…（${(i + 1) * 3} 秒）`);
    }
    if (TTY) process.stdout.write('\r' + ' '.repeat(40) + '\r');
    if (!key) {
      bad('等了 5 分钟还没批。');
      say(`  你的申请码是 ${code}，跟管理员说一声；批完再跑一次这个脚本就行（不用重新填）。`);
      return 1;
    }
    ok('已通过，拿到 Key');
  }

  if (!key.startsWith('sk-lab-')) warn('这个 Key 不是 sk-lab- 开头，确认一下没粘错');
  ok(`Key ${key.slice(0, Math.min(12, key.length))}…`);

  // ---- 写配置 ----
  say('');
  say('[3/3] 写 DSH 配置');
  const baseUrl = `http://${gw}:${PORT}/v1`;
  const block = buildBlock(baseUrl, key);

  const backupDir = path.join(STATE_DIR, 'backups');
  fs.mkdirSync(backupDir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 15);
  const backup = path.join(backupDir, `cordis.patch.yml.${stamp}`);
  fs.copyFileSync(cordis, backup);
  ok(`已备份到 ${backup}`);

  let merged = false;
  try {
    const r = updateCordis(cordis, block);
    merged = r.merged;
  } catch (e) {
    bad(e.message);
    return 1;
  }
  ok(`已写入 ${cordis}`);
  if (merged) say('  已并入你原有的 llm-pi-ai 段', green);

  saveState({
    gateway: gw,
    key,
    baseUrl,
    version: SCRIPT_VERSION,
    platform: `${process.platform}-${process.arch}`,
    updated: new Date().toISOString(),
  });

  // ---- 收尾 ----
  const sameVer = sameVersion(prev.version, SCRIPT_VERSION);
  say('');
  say('--------------------------------------------------', green);
  if (!prev.installed) {
    say('  装好了', green);
  } else if (sameVer) {
    say('  配置已刷新', green);
  } else {
    const from = prev.version ? `v${prev.version}` : '旧版';
    say(`  更新完成 ${from} → v${SCRIPT_VERSION}`, green);
  }
  say('--------------------------------------------------', green);
  say('');
  say(`  网关      ${gw}（端口 ${PORT}）`);
  say('  模型分组  Lab436 → DeepSeek Flash / DeepSeek V4 Pro');
  say(`  备份      ${backup}`);
  say('');

  if (!(prev.installed && sameVer)) {
    say('  这次一并装上的能力：', white);
    say('    · 思考档位  模型菜单里能看到 关 / 低 / 高 / 最高，选「关」就不算思考 token');
    say('    · 看图      切到 DeepSeek Flash 后可以直接粘贴或拖入图片（V4 Pro 不支持）');
    say('');
  }

  say('  下一步：打开 DSH，模型选择里挑「Lab436」，随便发一句话试试。', white);
  say('  已经开着 DSH 的话，关掉重开一次才会读到新配置。', white);
  say('');

  await reportClaim(gw, key);
  return 0;
}

main()
  .then((code) => process.exit(code || 0))
  .catch((e) => {
    bad(e && e.message ? e.message : String(e));
    process.exit(1);
  });
