/* vLLM Ascend · @Angazenn 个人 CODEOWNERS PR 看板 */
(function () {
  'use strict';

  var HOUR = 3600000;
  var DEFAULT_SCHEDULE_TEXT = '每天 09:00、14:00、19:00（UTC+8）更新';
  var DEFAULT_STALE_HOURS = 18;
  var SLOW_AFTER_MS = 15000;
  var PER = 50;

  var MY_STATES = {
    need_review: { label: '待我 Review', desc: '命中我的 CODEOWNERS 规则且尚未批准', tok: 'c-need-review', openDefault: true },
    recheck: { label: '需再次查看', desc: '我评审后作者有新提交', tok: 'c-recheck', openDefault: true },
    waiting_author: { label: '待作者修改', desc: '已要求修改，等待作者更新', tok: 'c-waiting-author', openDefault: true },
    approved_by_me: { label: '我已 Approve', desc: '我已批准，等待其他门禁或合并', tok: 'c-approved-by-me', openDefault: true },
    coowner_approved: { label: '其他 Owner 已批', desc: '同规则其他 owner 已批准，无需我阻塞', tok: 'c-coowner-approved', openDefault: false },
    conflict: { label: '合并冲突', desc: 'PR 存在合并冲突，待作者解决', tok: 'c-conflict', openDefault: false },
    draft: { label: 'Draft', desc: '草稿 PR，尚未就绪', tok: 'c-draft', openDefault: false }
  };
  var MY_ORDER = ['need_review', 'recheck', 'waiting_author', 'approved_by_me', 'coowner_approved', 'conflict', 'draft'];

  var PR_STATES = {
    first_review: '待首审',
    reviewed: '已审未批',
    author: '待作者修改',
    ci_trigger: '待触发 CI',
    ci_running: 'CI 进行中',
    ci_failed: 'CI 未过',
    ready: '待合并'
  };
  var PR_ORDER = ['first_review', 'reviewed', 'author', 'ci_trigger', 'ci_running', 'ci_failed', 'ready'];
  var REVIEW_SIDE = { first_review: 1, reviewed: 1, author: 1 };

  var AGE_OPTIONS = [
    { id: 'lt3', label: '<3 天', test: function (d) { return d < 3; } },
    { id: '3-7', label: '3–7 天', test: function (d) { return d >= 3 && d < 7; } },
    { id: '7-14', label: '7–14 天', test: function (d) { return d >= 7 && d < 14; } },
    { id: '14-30', label: '14–30 天', test: function (d) { return d >= 14 && d < 30; } },
    { id: '30-60', label: '30–60 天', test: function (d) { return d >= 30 && d < 60; } },
    { id: '60-90', label: '60–90 天', test: function (d) { return d >= 60 && d <= 90; } },
    { id: 'gt90', label: '>90 天', test: function (d) { return d > 90; } }
  ];
  var AGE_LEGACY = {
    '0–3 天': 'lt3',
    '3–7 天': '3-7',
    '7–14 天': '7-14',
    '14–30 天': '14-30',
    '30–60 天': '30-60',
    '60–90 天': '60-90',
    '>90 天': 'gt90'
  };
  var SIZE_BUCKETS = ['<100 行', '100–500 行', '500–2000 行', '>2000 行'];
  var ASSOC_LABEL = { MEMBER: '成员', COLLABORATOR: '协作者', CONTRIBUTOR: '贡献者', NONE: '外部' };
  var ASSOC_ORDER = ['MEMBER', 'COLLABORATOR', 'CONTRIBUTOR', 'NONE'];

  var TABS = ['prs', 'overview', 'rules'];
  var TAB_TITLES = { prs: '我的 PR', overview: '概览', rules: 'CODEOWNERS 规则' };
  var DEFAULT_DIR = { wait: 'desc', size: 'asc', number: 'asc', age: 'desc' };

  var MODE = 'loading', LOAD_ERROR = '';
  var NOW = 0, PRS = [], SUM = null, NAME = {}, TARGET = 'angazenn';
  var slowTimer = null, pendingFocus = null, expanded = {}, keepBars = false, typed = {};
  var viewEls = {};

  function fetchJson(url) {
    return fetch(url, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error(url + ' 请求失败（HTTP ' + r.status + '）');
      return r.json();
    });
  }

  function load() {
    MODE = 'loading';
    LOAD_ERROR = '';
    render();
    Promise.all([fetchJson('data/summary.json'), fetchJson('data/prs.json')]).then(function (r) {
      SUM = r[0];
      PRS = r[1] || [];
      NOW = Date.parse(SUM.generatedAt);
      NAME = SUM.names || {};
      TARGET = String(SUM.targetOwner || 'angazenn').toLowerCase();
      MODE = 'ready';
      render();
    }, function (err) {
      MODE = 'error';
      LOAD_ERROR = err && err.message ? err.message : String(err);
      render();
    });
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function fmt(n) { return Number(n || 0).toLocaleString('en-US'); }
  function pct(a, b) { return b ? Math.round(a / b * 100) : 0; }
  function days(d) { return d + ' 天'; }
  function dot(g) { return '<i class="dot" data-g="' + esc(g) + '"></i>'; }
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function stamp(ms) {
    var d = new Date(ms + 8 * HOUR);
    return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) + ' ' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes());
  }
  function agoText(ms) {
    var h = Math.max(1, Math.round(ms / HOUR));
    return h < 48 ? h + ' 小时前' : Math.round(h / 24) + ' 天前';
  }
  function key(login) { return String(login || '').toLowerCase(); }
  function nameOf(login) { var k = key(login); return NAME[k] || (k ? login : ''); }
  function repoBase() { return 'https://github.com/' + ((SUM && SUM.repo) || 'vllm-project/vllm-ascend'); }
  function actionsUrl() { return 'https://github.com/' + ((SUM && SUM.dashboardRepo) || 'Angazenn/vllm-ascend-pr-dashboard') + '/actions'; }
  function prUrl(pr, suffix) { return repoBase() + '/pull/' + pr.n + (suffix || ''); }

  function ageBucketId(d) {
    for (var i = 0; i < AGE_OPTIONS.length; i++) {
      if (AGE_OPTIONS[i].test(d)) return AGE_OPTIONS[i].id;
    }
    return 'gt90';
  }
  function parseAges(raw) {
    if (!raw) return [];
    var seen = {};
    String(raw).split(',').forEach(function (part) {
      var tok = part.trim();
      if (!tok) return;
      if (tok === 'le90') {
        ['lt3', '3-7', '7-14', '14-30', '30-60', '60-90'].forEach(function (id) { seen[id] = true; });
        return;
      }
      var mapped = AGE_LEGACY[tok] || tok;
      seen[mapped] = true;
    });
    return AGE_OPTIONS.map(function (o) { return o.id; }).filter(function (id) { return seen[id]; });
  }
  function sizeBucket(pr) {
    var n = pr.add + pr.del;
    return n < 100 ? SIZE_BUCKETS[0] : n < 500 ? SIZE_BUCKETS[1] : n < 2000 ? SIZE_BUCKETS[2] : SIZE_BUCKETS[3];
  }

  // ===== 路由 =====
  function parseHash() {
    var h = location.hash.replace(/^#\/?/, ''), parts = h.split('?'), tab = TABS.indexOf(parts[0]) >= 0 ? parts[0] : 'prs', params = {};
    new URLSearchParams(parts[1] || '').forEach(function (v, k) { params[k] = v; });
    return { tab: tab, params: params };
  }
  function hrefFor(tab, params) {
    var keys = Object.keys(params).filter(function (k) { return params[k] !== '' && params[k] !== null && params[k] !== undefined; });
    var qs = keys.map(function (k) { return encodeURIComponent(k) + '=' + encodeURIComponent(params[k]); }).join('&');
    return '#/' + tab + (qs ? '?' + qs : '');
  }
  function q(tab, params) { return esc(hrefFor(tab, params)); }
  function go(tab, params, replace) {
    var h = hrefFor(tab, params);
    if (replace) { history.replaceState(null, '', h); render(); }
    else if (location.hash === h) render();
    else location.hash = h;
  }

  function metaText() {
    if (MODE !== 'ready') return '加载数据中…';
    var sched = (SUM && SUM.scheduleText) || DEFAULT_SCHEDULE_TEXT;
    return '数据生成于 ' + stamp(NOW) + '（UTC+8，' + agoText(Date.now() - NOW) + '），' + sched + (SUM.complete ? '' : '，本轮采集不完整');
  }
  function banner() {
    var out = '', age = Date.now() - NOW;
    var staleHours = (SUM && SUM.staleAfterHours) || DEFAULT_STALE_HOURS;
    var limit = staleHours * HOUR;
    if (age > limit) out += '<div class="banner" role="status">' + dot('fail') + '<span><b>数据可能已过期。</b>生成于 ' + agoText(age) + '，定时更新时间：每天 09:00、14:00、19:00（UTC+8）。</span><a href="' + actionsUrl() + '" target="_blank" rel="noopener">采集运行记录</a></div>';
    if (!SUM.complete) out += '<div class="banner" role="status">' + dot('owner') + '<span><b>本轮采集不完整。</b>' + esc((SUM.notes || []).join(' ')) + '</span><a href="' + actionsUrl() + '" target="_blank" rel="noopener">采集运行记录</a></div>';
    return out;
  }

  function render() {
    var r = parseHash(), p = r.params;
    clearTimeout(slowTimer);
    TABS.forEach(function (t) {
      viewEls[t].hidden = t !== r.tab;
      document.querySelector('[data-tab="' + t + '"]').setAttribute('aria-current', t === r.tab ? 'page' : 'false');
    });
    document.title = (TAB_TITLES[r.tab] ? TAB_TITLES[r.tab] + ' · ' : '') + 'vLLM Ascend · @Angazenn PR 看板';
    document.getElementById('meta').textContent = metaText();
    document.getElementById('banner').innerHTML = MODE === 'ready' ? banner() : '';
    var el = viewEls[r.tab].querySelector('.content');
    if (MODE === 'error') el.innerHTML = errorBox();
    else if (MODE === 'loading') { el.innerHTML = skeletonFor(r.tab); startSlow(); }
    else if (r.tab === 'prs') renderPrs(el, p, keepBars);
    else if (r.tab === 'overview') renderOverview(el, p);
    else renderRules(el);
    keepBars = false;
    if (p.at && r.tab === 'overview') {
      var sec = document.getElementById('overview-' + p.at);
      if (sec) { sec.scrollIntoView(); sec.focus({ preventScroll: true }); }
    }
    if (pendingFocus) { var t = document.querySelector(pendingFocus); pendingFocus = null; if (t) t.focus(); }
  }

  function startSlow() {
    slowTimer = setTimeout(function () {
      var n = document.getElementById('slow');
      if (n) n.textContent = '加载时间较长，请稍候。';
    }, SLOW_AFTER_MS);
  }

  // ===== 我的 PR =====
  function prsFilters(p) {
    return {
      myState: p.myState || '',
      state: p.state || '',
      rule: p.rule || '',
      ages: parseAges(p.age),
      ci: p.ci || '',
      q: (p.q || '').toLowerCase(),
      view: p.view === 'flat' ? 'flat' : 'group',
      sort: p.sort || 'wait',
      dir: p.dir || DEFAULT_DIR[p.sort || 'wait'],
      page: Math.max(1, parseInt(p.page, 10) || 1)
    };
  }

  function filterPrs(f) {
    return PRS.filter(function (pr) {
      if (f.myState === 'actionable') { if (pr.myState !== 'need_review' && pr.myState !== 'recheck') return false; }
      else if (f.myState && pr.myState !== f.myState) return false;
      if (f.state && pr.state !== f.state) return false;
      if (f.rule && pr.myRules.indexOf(f.rule) < 0) return false;
      if (f.ages.length && f.ages.indexOf(ageBucketId(pr.ageDays)) < 0) return false;
      if (f.ci === 'ok') { if (pr.ci !== 'SUCCESS') return false; }
      else if (f.ci === 'running') { if (pr.ci !== 'IN_PROGRESS') return false; }
      else if (f.ci === 'need') { if (pr.ci !== null && pr.ci !== 'NEEDS_LABEL') return false; }
      else if (f.ci === 'fail') { if (!pr.ci || pr.ci === 'SUCCESS' || pr.ci === 'IN_PROGRESS' || pr.ci === 'NEEDS_LABEL') return false; }
      if (f.q) {
        var hay = ('#' + pr.n + ' ' + pr.title.toLowerCase() + ' ' + (pr.author || '') + ' ' + pr.myFiles.join(' ').toLowerCase());
        if (hay.indexOf(f.q) < 0) return false;
      }
      return true;
    });
  }

  function sortPrs(list, f) {
    var get = {
      wait: function (p) { return p.waitDays; },
      age: function (p) { return p.ageDays; },
      size: function (p) { return p.add + p.del; },
      number: function (p) { return p.n; }
    }[f.sort] || function (p) { return p.waitDays; };
    var dir = f.dir === 'asc' ? 1 : -1;
    return list.slice().sort(function (a, b) { return (get(a) - get(b)) * dir || a.n - b.n; });
  }

  function opt(v, label, cur) { return '<option value="' + esc(v) + '"' + (v === cur ? ' selected' : '') + '>' + esc(label) + '</option>'; }
  function sel(id, label, name, inner) { return '<div class="field"><label for="' + id + '">' + label + '</label><select id="' + id + '" data-f="' + name + '">' + inner + '</select></div>'; }

  function myScopeStrip(f) {
    var sc = SUM.scope, counts = sc.byMyState || {}, total = sc.matchedTotal || 0;
    var bar = '<div class="state-bar" role="img" aria-label="命中我的 Open PR 状态分布">' +
      MY_ORDER.map(function (s) {
        var n = counts[s] || 0;
        return n ? '<span style="width:' + (n / Math.max(1, total) * 100).toFixed(2) + '%;background:var(--' + MY_STATES[s].tok + ')"></span>' : '';
      }).join('') + '</div>';
    var leg = '<ul class="legend">' + MY_ORDER.map(function (s) {
      var n = counts[s] || 0;
      var active = f.myState === s;
      return '<li><a href="' + q('prs', { myState: active ? '' : s, view: f.view }) + '"' + (active ? ' aria-current="true"' : '') + '>' +
        dot(s) + '<span>' + MY_STATES[s].label + '</span><span class="n num">' + fmt(n) + '</span><span class="p num">' + pct(n, total) + '%</span></a></li>';
    }).join('') + '</ul>';
    return '<div class="scope"><div class="scope-hero"><span class="v num">' + fmt(sc.actionable) + '</span><span class="k">个 PR 待我处理 · 命中共 ' + fmt(total) + ' 个（全仓 open ' + fmt(sc.openTotal) + ' 个）</span></div><div>' + bar + leg + '</div></div>';
  }

  function prsFilterBar(f) {
    var ms = opt('', '全部我的状态', f.myState) + opt('actionable', '仅待我处理（待首审+复审）', f.myState) +
      MY_ORDER.map(function (s) { return opt(s, MY_STATES[s].label, f.myState); }).join('');
    var ps = opt('', '全部门禁阶段', f.state) + PR_ORDER.map(function (s) { return opt(s, PR_STATES[s], f.state); }).join('');
    var rules = (SUM.rules || []).map(function (r) { return r.pattern; });
    if (f.rule && rules.indexOf(f.rule) < 0) rules.push(f.rule);
    var rl = opt('', '全部负责规则', f.rule) + rules.map(function (r) { return opt(r, r, f.rule); }).join('');
    var ci = opt('', '全部 CI 状态', f.ci) + opt('ok', '通过', f.ci) + opt('running', '进行中', f.ci) + opt('need', '未触发', f.ci) + opt('fail', '未通过', f.ci);
    var viewSeg = '<div class="field"><span class="sr-only">视图模式</span><div class="seg" role="group" aria-label="视图模式">' +
      '<button type="button" data-act="view" data-v="group" aria-pressed="' + (f.view === 'group') + '">按状态分组</button>' +
      '<button type="button" data-act="view" data-v="flat" aria-pressed="' + (f.view === 'flat') + '">平铺列表</button></div></div>';
    var ageBar = '<div class="age-bar" role="group" aria-label="存在时长筛选（可多选）">' +
      '<span class="age-bar-label">存在时长（可多选）</span>' +
      '<button type="button" class="pill-btn" data-act="age-clear" aria-pressed="' + (f.ages.length === 0) + '">全部</button>' +
      AGE_OPTIONS.map(function (o) {
        return '<button type="button" class="pill-btn" data-act="age-toggle" data-age="' + esc(o.id) + '" aria-pressed="' + (f.ages.indexOf(o.id) >= 0) + '">' + esc(o.label) + '</button>';
      }).join('') + '</div>';
    return '<div class="filters">' +
      sel('f-mystate', '我的状态', 'myState', ms) +
      sel('f-state', '门禁阶段', 'state', ps) +
      sel('f-rule', 'CODEOWNERS 规则', 'rule', rl) +
      sel('f-ci', 'ci-gate', 'ci', ci) +
      '<div class="field"><label for="f-q">搜索</label><input id="f-q" type="search" data-f="q" placeholder="PR 号、标题、作者、文件" value="' + esc(f.q) + '"></div>' +
      viewSeg +
      '<button type="button" class="btn" data-act="clear">清除筛选</button></div>' + ageBar;
  }

  function thSort(keyName, label, f, cls) {
    var active = f.sort === keyName ? (f.dir === 'asc' ? 'ascending' : 'descending') : '';
    return '<th scope="col"' + (cls ? ' class="' + cls + '"' : '') + (active ? ' aria-sort="' + active + '"' : '') + '><button type="button" class="sb" data-act="sort" data-key="' + keyName + '">' + label +
      (active ? '<svg viewBox="0 0 8 12" aria-hidden="true"><path d="' + (active === 'descending' ? 'M0 2h8L4 10z' : 'M4 2l4 8H0z') + '" fill="currentColor"/></svg>' : '') + '</button></th>';
  }

  function prTableHead(f) {
    return '<thead><tr>' +
      thSort('number', 'PR', f, 'sticky-col') +
      '<th scope="col">我的状态</th>' +
      thSort('wait', '已等待', f, 'n') +
      '<th scope="col">门禁阶段</th>' +
      '<th scope="col">命中我的文件</th>' +
      '<th scope="col">Owner</th>' +
      '<th scope="col">作者</th>' +
      '<th scope="col">ci-gate</th>' +
      thSort('size', '改动规模', f, 'n') +
      '</tr></thead>';
  }

  function shortPath(p) { return p.split('/').slice(-2).join('/'); }

  function ownerChips(pr, limit) {
    var rank = { cr: 0, none: 1, seen: 1, ok: 2 };
    var cr = pr.reviews.filter(function (r) { return pr.owners.indexOf(r.who) >= 0; }).reduce(function (m, r) { m[r.who] = r.state; return m; }, {});
    var os = pr.owners.slice().sort(function (a, b) {
      if (a === TARGET && b !== TARGET) return -1;
      if (b === TARGET && a !== TARGET) return 1;
      return rank[pr.ost[a].st] - rank[pr.ost[b].st];
    });
    var shown = os.slice(0, limit), rest = os.length - shown.length;
    return '<div class="owners">' + shown.map(function (o) {
      var s = pr.ost[o], kind = s.st === 'ok' ? 'ok' : cr[o] === 'CHANGES_REQUESTED' ? 'cr' : s.st;
      var tip = kind === 'ok' ? '已批准' : kind === 'cr' ? '要求修改' : kind === 'seen' ? '已评审，名下文件未批准' : '未响应';
      return '<span class="chip ' + kind + (o === TARGET ? ' me' : '') + '" title="' + esc(tip) + '">@<span>' + esc(nameOf(o)) + '</span><i class="g"></i></span>';
    }).join('') + (rest > 0 ? '<button type="button" class="chip expand" data-act="more">+' + rest + '</button>' : '') + '</div>';
  }

  function ciCell(pr) {
    var t, tip = pr.ciWhy || '';
    if (!pr.ci) t = ['', '未运行'];
    else if (pr.ci === 'SUCCESS') t = ['ok', '通过'];
    else if (pr.ci === 'IN_PROGRESS') t = ['ci', '进行中'];
    else if (pr.ci === 'NEEDS_LABEL') t = ['ci', '未触发'];
    else t = ['fail', pr.ci === 'CANCELLED' ? '已取消' : pr.ci === 'TIMED_OUT' ? '超时' : '未通过'];
    if (REVIEW_SIDE[pr.state] && t[0] === 'fail') tip = (tip ? tip + '。' : '') + 'owner 尚未批准时 ci-gate 必然为失败状态，不代表测试失败';
    return '<td' + (tip ? ' title="' + esc(tip) + '"' : '') + '><div class="ci"><span class="st">' + dot(t[0]) + t[1] + '</span>' + (pr.ciLabel ? '<span class="mono">' + esc(pr.ciLabel) + '</span>' : '') + '</div></td>';
  }

  function prRow(pr) {
    var badges = [];
    if (pr.mySoleOwner) badges.push('<span class="badge badge-sole">唯一 owner</span>');
    if (pr.draft) badges.push('<span class="badge badge-draft">Draft</span>');
    if (pr.mergeable === 'CONFLICTING') badges.push('<span class="badge badge-conflict">合并冲突</span>');
    if (pr.isStale90) badges.push('<span class="badge badge-stale">&gt;90 天</span>');
    var prTd = '<td class="sticky-col"><div class="pr"><span class="no">#' + pr.n + '</span><div><span class="t"><a href="' + prUrl(pr) + '" target="_blank" rel="noopener">' + esc(pr.title) + '</a><a class="fl" href="' + prUrl(pr, '/files') + '" target="_blank" rel="noopener">Files</a></span>' +
      (badges.length ? '<div class="pr-badges">' + badges.join('') + '</div>' : '') + '</div></div></td>';
    var myTd = '<td><span class="st">' + dot(pr.myState) + esc(MY_STATES[pr.myState].label) + '</span><br><span class="sub">' + esc(pr.myReason) + '</span></td>';
    var waitTd = '<td class="n">' + days(pr.waitDays) + (pr.pushedSinceMyReview ? '<br><span class="sub">有新提交</span>' : '') + '</td>';
    var stageTd = '<td><span class="st">' + dot(pr.state) + esc(PR_STATES[pr.state] || pr.state) + '</span>' +
      (pr.hints && pr.hints.length ? '<br><span class="sub">' + esc(pr.hints.join('，')) + '</span>' : '') + '</td>';
    var filesTd = '<td><div class="files">' + pr.myFiles.slice(0, 3).map(function (p) { return '<span class="mono" title="' + esc(p) + '">' + esc(shortPath(p)) + '</span>'; }).join('') +
      (pr.myFiles.length > 3 ? '<span class="sub">+' + (pr.myFiles.length - 3) + ' 个</span>' : '') + '</div></td>';
    var ownersTd = '<td>' + (pr.owners.length ? ownerChips(pr, expanded[pr.n] ? 99 : 5) : '<span class="dash">—</span>') + '</td>';
    var authorTd = '<td>' + (pr.author ? '<span class="mono author" title="' + esc(pr.author) + '">' + esc(nameOf(pr.author)) + '</span>' : '<span class="dash">已注销</span>') +
      '<br><span class="tag">' + (ASSOC_LABEL[pr.assoc] || pr.assoc) + '</span></td>';
    var sizeTd = '<td class="n"><div class="cell2"><b>+' + fmt(pr.add) + ' −' + fmt(pr.del) + '</b><span class="sub">' + pr.nf + ' 个文件</span></div></td>';
    return '<tr data-pr="' + pr.n + '">' + prTd + myTd + waitTd + stageTd + filesTd + ownersTd + authorTd + ciCell(pr) + sizeTd + '</tr>';
  }

  function pager(f, total, pages) {
    function btn(pg, label, cur, dis) { return '<button type="button" class="btn" data-act="page" data-page="' + pg + '"' + (cur ? ' aria-current="page"' : '') + (dis ? ' disabled' : '') + '>' + label + '</button>'; }
    var nums = [], out = '', prev = 0;
    [1, f.page - 1, f.page, f.page + 1, pages].forEach(function (n) { if (n >= 1 && n <= pages && nums.indexOf(n) < 0) nums.push(n); });
    nums.sort(function (a, b) { return a - b; }).forEach(function (n) { if (n - prev > 1) out += '<span class="dash">…</span>'; out += btn(n, n, n === f.page); prev = n; });
    return '<nav class="pager" aria-label="分页">' + btn(f.page - 1, '上一页', false, f.page <= 1) + '<div class="pages">' + out + '</div>' + btn(f.page + 1, '下一页', false, f.page >= pages) + '<span>第 ' + f.page + ' / ' + pages + ' 页，每页 ' + PER + ' 条</span></nav>';
  }

  function renderPrs(el, p, keepBarFlag) {
    var f = prsFilters(p);
    var list = sortPrs(filterPrs(f), f), total = list.length;
    var bar = '<p class="lede">仅展示 <code>vllm-project/vllm-ascend</code> 中 <code>CODEOWNERS</code> 涉及 <b>@' + esc(SUM.targetOwnerDisplay || 'Angazenn') + '</b> 的 Open PR（已排除本人提交）。</p>' +
      myScopeStrip(f) + prsFilterBar(f);
    var html = '<p class="result"><span>共 <b>' + fmt(total) + '</b> 个符合条件的 PR</span></p>';
    if (!PRS.length) {
      html = emptyBox('暂无命中你的 Open PR', '当前没有 CODEOWNERS 涉及你的 Open PR，或首次采集尚未完成。', '<button type="button" class="btn dark" data-act="retry">重新加载</button><a class="btn" href="' + actionsUrl() + '" target="_blank" rel="noopener">采集运行记录</a>');
    } else if (!total) {
      html += emptyBox('无符合筛选条件的 PR', '请调整筛选条件或清除筛选。', '<button type="button" class="btn dark" data-act="clear">清除筛选</button>');
    } else if (f.view === 'group') {
      html += '<div class="group-block">' + MY_ORDER.map(function (st) {
        var rows = list.filter(function (pr) { return pr.myState === st; });
        if (!rows.length) return '';
        var meta = MY_STATES[st];
        var isOpen = meta.openDefault || f.myState === st || total <= 20;
        return '<details class="group-box"' + (isOpen ? ' open' : '') + '><summary class="group-head">' +
          dot(st) + '<span>' + meta.label + '</span><span class="cnt num">' + fmt(rows.length) + '</span>' +
          '<span class="desc">' + meta.desc + '</span><span class="chev">▶</span></summary>' +
          '<div class="tbl-wrap"><table>' + prTableHead(f) + '<tbody>' + rows.map(prRow).join('') + '</tbody></table></div></details>';
      }).join('') + '</div>';
    } else {
      var pages = Math.max(1, Math.ceil(total / PER));
      if (f.page > pages) f.page = pages;
      var pageRows = list.slice((f.page - 1) * PER, f.page * PER);
      html += '<div class="tbl-wrap"><table>' + prTableHead(f) + '<tbody>' + pageRows.map(prRow).join('') + '</tbody></table></div>' + pager(f, total, pages);
    }
    var host = keepBarFlag && el.querySelector('#prs-body');
    if (host) { host.innerHTML = html; return; }
    el.innerHTML = bar + '<div id="prs-body">' + html + '</div>';
  }

  // ===== 概览 =====
  function barList(items) {
    var max = Math.max.apply(null, items.map(function (it) { return it.n; })) || 1;
    return '<ul class="bars">' + items.map(function (it) {
      var inner = '<span class="lb">' + esc(it.label) + '</span><span class="bar"><i style="width:' + (it.n / max * 100).toFixed(1) + '%"></i></span><span class="n num">' + fmt(it.n) + '</span>';
      return '<li>' + (it.href ? '<a href="' + esc(it.href) + '">' + inner + '</a>' : inner) + '</li>';
    }).join('') + '</ul>';
  }

  function renderOverview(el) {
    var sc = SUM.scope, counts = sc.byMyState || {}, total = sc.matchedTotal || 0;
    var jumps = [['scope', '统计范围'], ['dist', '状态与等待时长'], ['dims', '多维分布'], ['rules', '按规则分布']];
    var jumpHtml = '<nav class="jump"><span>本页：</span>' + jumps.map(function (j) { return '<a href="' + q('overview', { at: j[0] }) + '">' + j[1] + '</a>'; }).join('') + '</nav>';

    var scopeBlock = '<section class="block" id="overview-scope" tabindex="-1"><h3>统计范围</h3>' +
      myScopeStrip({ myState: '', view: 'group' }) +
      '<p class="note">全仓共 ' + fmt(sc.openTotal) + ' 个 Open PR，其中 CODEOWNERS 命中 @' + esc(SUM.targetOwnerDisplay || 'Angazenn') + ' 的共 ' + fmt(total) + ' 个（已排除本人提交的 ' + fmt(sc.excludedSelf) + ' 个 PR）。</p></section>';

    var actionableAge = AGE_OPTIONS.map(function (o) {
      return {
        label: o.label,
        n: PRS.filter(function (p) { return (p.myState === 'need_review' || p.myState === 'recheck') && ageBucketId(p.ageDays) === o.id; }).length,
        href: hrefFor('prs', { myState: 'actionable', age: o.id })
      };
    });
    var stateBars = MY_ORDER.map(function (s) {
      return { label: MY_STATES[s].label, n: counts[s] || 0, href: hrefFor('prs', { myState: s }) };
    });
    var distBlock = '<section class="block" id="overview-dist" tabindex="-1"><h3>状态与等待时长</h3><div class="cols">' +
      '<div><p class="sub-h">我的处理状态分布</p>' + barList(stateBars) + '</div>' +
      '<div><p class="sub-h">待我处理（待首审 + 复审）PR 存在时长</p>' + barList(actionableAge) + '</div></div></section>';

    var prStages = PR_ORDER.map(function (s) {
      return { label: PR_STATES[s], n: (sc.byPrState || {})[s] || 0, href: hrefFor('prs', { state: s }) };
    });
    var assocItems = ASSOC_ORDER.map(function (k) {
      return { label: ASSOC_LABEL[k], n: PRS.filter(function (p) { return p.assoc === k; }).length };
    });
    var sizeItems = SIZE_BUCKETS.map(function (b) {
      return { label: b, n: PRS.filter(function (p) { return sizeBucket(p) === b; }).length };
    });
    var dimsBlock = '<section class="block" id="overview-dims" tabindex="-1"><h3>多维分布</h3><div class="cols-3">' +
      '<div><p class="sub-h">PR 门禁阶段</p>' + barList(prStages) + '</div>' +
      '<div><p class="sub-h">作者类型</p>' + barList(assocItems) + '</div>' +
      '<div><p class="sub-h">改动规模（增删行数）</p>' + barList(sizeItems) + '</div></div></section>';

    var ruleRows = (SUM.rules || []).slice().sort(function (a, b) { return b.actionableCount - a.actionableCount || b.matchedCount - a.matchedCount; });
    var rulesBlock = '<section class="block" id="overview-rules" tabindex="-1"><h3>按负责规则分布</h3>' +
      '<div class="tbl-wrap"><table><thead><tr><th scope="col">规则路径</th><th scope="col">分区</th><th class="n" scope="col">命中 PR</th><th class="n" scope="col">待我处理</th><th class="n" scope="col">最长等待</th></tr></thead><tbody>' +
      ruleRows.map(function (r) {
        return '<tr><td class="mono"><a href="' + q('prs', { rule: r.pattern }) + '">' + esc(r.pattern) + '</a></td><td>' + esc(r.section) + '</td><td class="n">' + fmt(r.matchedCount) + '</td><td class="n"><b>' + fmt(r.actionableCount) + '</b></td><td class="n">' + days(r.oldestDays) + '</td></tr>';
      }).join('') + '</tbody></table></div></section>';

    el.innerHTML = jumpHtml + scopeBlock + distBlock + dimsBlock + rulesBlock;
  }

  // ===== CODEOWNERS 规则 =====
  function renderRules(el) {
    var rules = SUM.rules || [];
    var codeownersUrl = repoBase() + '/blob/main/.github/CODEOWNERS';
    var head = '<p class="lede">以下规则来自 <a href="' + codeownersUrl + '" target="_blank" rel="noopener"><code>.github/CODEOWNERS</code></a>（SHA: <code>' + esc((SUM.sources && SUM.sources.codeowners || '').slice(0, 7)) + '</code>），共 ' + rules.length + ' 条规则涉及 @' + esc(SUM.targetOwnerDisplay || 'Angazenn') + '。</p>';
    if (!rules.length) { el.innerHTML = head + emptyBox('未匹配到任何规则', '请检查 CODEOWNERS 配置。', ''); return; }
    el.innerHTML = head + '<div class="tbl-wrap"><table><thead><tr><th scope="col">行号</th><th scope="col">分区</th><th scope="col">路径规则</th><th scope="col">共同 Owner</th><th class="n" scope="col">命中 PR</th><th class="n" scope="col">待我处理</th><th class="n" scope="col">最长等待</th></tr></thead><tbody>' +
      rules.map(function (r) {
        var co = r.coOwners && r.coOwners.length ? r.coOwners.map(function (o) { return '<span class="chip">@' + esc(o) + '</span>'; }).join('') : '<span class="badge badge-sole">仅我一人</span>';
        return '<tr><td class="mono"><a href="' + codeownersUrl + '#L' + r.line + '" target="_blank" rel="noopener">L' + r.line + '</a></td>' +
          '<td>' + esc(r.section) + '</td>' +
          '<td class="mono"><a href="' + q('prs', { rule: r.pattern }) + '">' + esc(r.pattern) + '</a></td>' +
          '<td><div class="owners">' + co + '</div></td>' +
          '<td class="n">' + fmt(r.matchedCount) + '</td>' +
          '<td class="n"><b>' + fmt(r.actionableCount) + '</b></td>' +
          '<td class="n">' + days(r.oldestDays) + '</td></tr>';
      }).join('') + '</tbody></table></div>';
  }

  // ===== 状态盒与骨架屏 =====
  function emptyBox(title, body, acts) {
    return '<div class="state-box"><div class="empty"><h3>' + title + '</h3><p>' + body + '</p><div class="acts">' + acts + '</div></div></div>';
  }
  function errorBox() {
    return '<div class="err" role="alert"><h3>数据加载失败</h3><p>' + esc(LOAD_ERROR) + '</p><p>可能原因：网络中断，或首次采集尚未完成。</p><div class="acts"><button type="button" class="btn dark" data-act="retry">重试</button><a class="btn" href="' + actionsUrl() + '" target="_blank" rel="noopener">采集运行记录</a></div></div>';
  }
  function skeletonFor() {
    return '<p class="status" role="status"><span id="slow">加载数据中…</span></p><div aria-hidden="true"><div class="sk h32" style="width:220px"></div><div class="sk h28" style="margin-top:16px"></div><div class="sk" style="width:45%;margin-top:24px"></div></div>';
  }

  // ===== 事件 =====
  function onField(e) {
    var c = e.target.closest ? e.target.closest('[data-f]') : null;
    if (!c) return;
    var route = parseHash(), p = route.params, name = c.getAttribute('data-f'), isText = c.tagName === 'INPUT';
    if (e.type === 'change' && isText && typed[name] === c.value) return;
    if (isText) typed[name] = c.value;
    p[name] = c.value;
    if (route.tab === 'prs') p.page = 1;
    if (e.type === 'input') keepBars = true; else pendingFocus = '#' + c.id;
    go(route.tab, p, e.type === 'input');
  }
  document.addEventListener('change', onField);
  document.addEventListener('input', function (e) { if (e.target.matches && e.target.matches('input[type="search"]')) onField(e); });
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('[data-act]') : null;
    if (!b) return;
    var act = b.getAttribute('data-act'), route = parseHash(), p = route.params, keyName, cur, n;
    if (act === 'retry') { load(); return; }
    if (act === 'clear') { go(route.tab, { view: p.view }, false); return; }
    if (act === 'age-clear') { delete p.age; p.page = 1; go(route.tab, p, false); return; }
    if (act === 'age-toggle') {
      var ageId = b.getAttribute('data-age');
      var ageList = parseAges(p.age);
      var idx = ageList.indexOf(ageId);
      if (idx >= 0) ageList.splice(idx, 1); else ageList.push(ageId);
      ageList = AGE_OPTIONS.map(function (o) { return o.id; }).filter(function (id) { return ageList.indexOf(id) >= 0; });
      p.age = ageList.join(',');
      p.page = 1;
      pendingFocus = '[data-act="age-toggle"][data-age="' + ageId + '"]';
      go(route.tab, p, false);
      return;
    }
    if (act === 'view') { p.view = b.getAttribute('data-v'); p.page = 1; go(route.tab, p, false); return; }
    if (act === 'page') { p.page = b.getAttribute('data-page'); go(route.tab, p, false); window.scrollTo(0, 0); return; }
    if (act === 'more') { n = b.closest('tr').getAttribute('data-pr'); expanded[+n] = true; render(); return; }
    if (act === 'sort') {
      keyName = b.getAttribute('data-key');
      cur = p.sort || 'wait';
      if (cur === keyName) p.dir = (p.dir || DEFAULT_DIR[keyName]) === 'asc' ? 'desc' : 'asc';
      else { p.sort = keyName; p.dir = DEFAULT_DIR[keyName]; }
      p.page = 1;
      pendingFocus = '[data-act="sort"][data-key="' + keyName + '"]';
      go(route.tab, p, false);
    }
  });

  TABS.forEach(function (t) { viewEls[t] = document.getElementById('view-' + t); });
  window.addEventListener('hashchange', render);
  render();
  load();
})();
