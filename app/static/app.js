/* ============================================================
   Laoyuan Image — front-end shell
   Hash routes, auth flow and the shared fetch helper live here.
   Later feature views register into #routeView (see LY.registerView).
   ============================================================ */

(() => {
  'use strict';

  /* ----------------------------------------------------------
     Route table
     ---------------------------------------------------------- */

  const ROUTES = [
    {
      path: '/draw',
      index: '01',
      label: '画图',
      en: 'Draw',
      eyebrow: 'COMPOSE',
      title: '画图',
      desc: '把脑海里的画面写下来，设定尺寸与参考，交给工作室完成。',
      placeholderTitle: '生成工作台',
      placeholderNote: '提示词、参数与生成队列将在这里展开。',
    },
    {
      path: '/gallery',
      index: '02',
      label: '画廊',
      en: 'Gallery',
      eyebrow: 'GALLERY',
      title: '画廊',
      desc: '浏览社区公开的作品，为下一次创作收集灵感。',
      placeholderTitle: '作品陈列',
      placeholderNote: '公开作品、筛选与收藏将在这里展开。',
    },
    {
      path: '/creations',
      index: '03',
      label: '我的创作',
      en: 'Archive',
      eyebrow: 'ARCHIVE',
      title: '我的创作',
      desc: '你生成并保留的作品会在这里归档，随时回看与导出。',
      placeholderTitle: '个人档案',
      placeholderNote: '作品归档、下载与分享将在这里展开。',
    },
    {
      path: '/admin',
      index: '04',
      label: '管理',
      en: 'Control',
      eyebrow: 'CONTROL',
      title: '管理',
      desc: '账号、每日额度与画廊审核，都收在这一处。',
      placeholderTitle: '控制台',
      placeholderNote: '用户管理、配额与内容审核将在这里展开。',
      adminOnly: true,
    },
  ];

  const ROUTE_MAP = new Map(ROUTES.map((route) => [route.path, route]));
  const customViews = new Map();

  const MODEL_LABEL_FALLBACK = {
    'workbuddy-ai/hy-image-3.5': '混元图像 3.5',
    'workbuddy/hunyuan-image-alpha': '混元图像 Alpha',
    'hhj/agnes-image-2.5-flash': 'Agnes 2.5 Flash',
    'qwen/qwen-image-3.0': 'Qwen 图像 3.0',
    'insta/gpt-6-luna-image': 'GPT-6 Luna Image',
    'minimax-code-global/MiniMax-Image': 'MiniMax Image',
  };

  const state = {
    user: null,
    route: null,
    /* Model catalog shared by the draw page and the admin panel. */
    models: [], // [{ id, label }]
    modelLabels: new Map(), // id -> label
    modelState: 'idle', // 'idle' | 'loading' | 'ready' | 'error'
    defaultModel: '',
  };

  /* ----------------------------------------------------------
     Small utilities
     ---------------------------------------------------------- */

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  const delay = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms));

  const finePointer = () =>
    window.matchMedia ? window.matchMedia('(pointer: fine)').matches : true;

  class ApiError extends Error {
    constructor(status, detail) {
      super(detail || `http_${status}`);
      this.name = 'ApiError';
      this.status = status;
      this.detail = detail;
    }
  }

  const els = {
    bootScreen: $('#bootScreen'),
    announcer: $('#announcer'),

    viewLogin: $('#viewLogin'),
    loginNotice: $('#loginNotice'),
    loginError: $('#loginError'),
    loginForm: $('#loginForm'),
    loginUsername: $('#loginUsername'),
    loginPassword: $('#loginPassword'),
    togglePassword: $('#togglePassword'),
    loginSubmit: $('#loginSubmit'),

    viewChange: $('#viewChange'),
    changeUsername: $('#changeUsername'),
    changeError: $('#changeError'),
    changeForm: $('#changeForm'),
    oldPassword: $('#oldPassword'),
    newPassword: $('#newPassword'),
    confirmPassword: $('#confirmPassword'),
    changeSubmit: $('#changeSubmit'),
    changeLogout: $('#changeLogout'),

    viewApp: $('#viewApp'),
    appShell: $('#appShell'),
    navBackdrop: $('#navBackdrop'),
    sidebar: $('#sidebar'),
    sideClose: $('#sideClose'),
    navAdmin: $('#navAdmin'),
    sideAvatar: $('#sideAvatar'),
    sideUsername: $('#sideUsername'),
    sideRole: $('#sideRole'),
    logoutBtn: $('#logoutBtn'),

    menuBtn: $('#menuBtn'),
    crumbCurrent: $('#crumbCurrent'),
    quotaValue: $('#quotaValue'),
    topAvatar: $('#topAvatar'),
    topUsername: $('#topUsername'),
    topRole: $('#topRole'),
    mainContent: $('#mainContent'),

    toast: $('#toast'),

    lightbox: $('#lightbox'),
    lightboxFrame: $('#lightboxFrame'),
    lightboxImage: $('#lightboxImage'),
    lightboxCaption: $('#lightboxCaption'),
    lightboxClose: $('#lightboxClose'),
    lightboxDownload: $('#lightboxDownload'),
    lightboxPrev: $('#lightboxPrev'),
    lightboxNext: $('#lightboxNext'),
    lightboxCounter: $('#lightboxCounter'),
    lightboxHint: $('#lightboxHint'),
    lightboxDetail: $('#lightboxDetail'),
    lightboxDetailKicker: $('#lightboxDetailKicker'),
    lightboxPrompt: $('#lightboxPrompt'),
    lightboxFacts: $('#lightboxFacts'),
    lightboxActions: $('#lightboxActions'),
    lightboxMobileCta: $('#lightboxMobileCta'),
  };

  let toastTimer = 0;

  function announce(message) {
    if (!message || !els.announcer) return;
    els.announcer.textContent = '';
    window.setTimeout(() => {
      els.announcer.textContent = message;
    }, 30);
  }

  function toast(message) {
    if (!message || !els.toast) return;
    els.toast.textContent = message;
    els.toast.classList.add('is-visible');
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      els.toast.classList.remove('is-visible');
    }, 3200);
  }

  function clearToast() {
    if (!els.toast) return;
    window.clearTimeout(toastTimer);
    els.toast.classList.remove('is-visible');
  }

  /* ----------------------------------------------------------
     Fetch helper — CSRF, auth, password gate
     ---------------------------------------------------------- */

  function cookieValue(name) {
    const prefix = `${name}=`;
    const parts = document.cookie ? document.cookie.split('; ') : [];
    for (const part of parts) {
      if (part.startsWith(prefix)) {
        try {
          return decodeURIComponent(part.slice(prefix.length));
        } catch {
          return part.slice(prefix.length);
        }
      }
    }
    return '';
  }

  function readDetail(payload) {
    if (!payload) return '';
    if (typeof payload.detail === 'string') return payload.detail;
    if (Array.isArray(payload.detail)) return 'invalid_input';
    return '';
  }

  const CSRF_FAILURE_DETAILS = new Set([
    'csrf_failed',
    'csrf token missing or invalid',
  ]);

  function isCsrfFailure(detail) {
    return CSRF_FAILURE_DETAILS.has(detail);
  }

  async function api(path, options = {}) {
    const { allow401 = false, ...rest } = options;
    const method = (rest.method || 'GET').toUpperCase();
    const headers = new Headers(rest.headers || {});

    if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
      const csrf = cookieValue('ly_csrf');
      if (csrf) headers.set('X-CSRF-Token', csrf);
    }
    if (typeof rest.body === 'string' && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }

    let response;
    try {
      response = await fetch(path, {
        ...rest,
        method,
        headers,
        credentials: 'same-origin',
      });
    } catch {
      throw new ApiError(0, 'network_error');
    }

    let payload = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      try {
        payload = await response.json();
      } catch {
        payload = null;
      }
    }

    if (!response.ok) {
      const detail = readDetail(payload) || `http_${response.status}`;
      if (response.status === 401 && !allow401) handleUnauthorized();
      if (response.status === 403 && !allow401) {
        if (detail === 'password_change_required') handlePasswordGate();
        else if (isCsrfFailure(detail)) handleCsrfFailure();
      }
      throw new ApiError(response.status, detail);
    }

    return payload;
  }

  /* ----------------------------------------------------------
     View switching
     ---------------------------------------------------------- */

  function compactLayout() {
    return window.matchMedia('(max-width: 960px)').matches;
  }

  function syncSidebarInert(open) {
    if (!els.sidebar) return;
    els.sidebar.inert = compactLayout() && !open;
  }

  function setNavOpen(open) {
    if (!els.appShell) return;
    const visible = Boolean(open) && !els.viewApp.hidden;
    els.appShell.classList.toggle('nav-open', visible);
    if (els.navBackdrop) els.navBackdrop.hidden = !visible;
    if (els.menuBtn) els.menuBtn.setAttribute('aria-expanded', String(visible));
    document.body.classList.toggle('nav-locked', visible);
    syncSidebarInert(visible);
  }

  function closeNav() {
    setNavOpen(false);
  }

  function showView(name) {
    els.viewLogin.hidden = name !== 'login';
    els.viewChange.hidden = name !== 'change';
    els.viewApp.hidden = name !== 'app';
    clearToast();
    closeLightbox();
    closeAdminDialog();
    if (adminCtx) adminCtx.alive = false;
    closeNav();
    document.body.classList.remove('nav-locked');

    if (name === 'login') {
      document.title = 'Laoyuan Image · 生图网关';
    } else if (name === 'change') {
      document.title = '更新密码 · Laoyuan Image';
    }
  }

  function hideLoginMessages() {
    els.loginError.hidden = true;
    els.loginError.textContent = '';
    els.loginNotice.hidden = true;
    els.loginNotice.textContent = '';
  }

  function showLoginError(message) {
    els.loginNotice.hidden = true;
    els.loginNotice.textContent = '';
    els.loginError.textContent = message;
    els.loginError.hidden = false;
    announce(message);
  }

  function showLoginNotice(message) {
    els.loginError.hidden = true;
    els.loginError.textContent = '';
    els.loginNotice.textContent = message;
    els.loginNotice.hidden = false;
    announce(message);
  }

  function setInvalid(inputs, invalid) {
    for (const input of inputs) {
      if (!input) continue;
      if (invalid) input.setAttribute('aria-invalid', 'true');
      else input.removeAttribute('aria-invalid');
    }
  }

  function showLogin(options = {}) {
    const { notice = '', error = '', username = '', focus = 'username' } = options;
    state.user = null;
    state.route = null;
    resetDrawForNewUser();
    showView('login');
    hideLoginMessages();
    setInvalid([els.loginUsername, els.loginPassword], false);
    els.loginUsername.value = username || '';
    els.loginPassword.value = '';
    els.loginSubmit.disabled = false;
    els.togglePassword.setAttribute('aria-pressed', 'false');
    els.togglePassword.textContent = '显示';
    els.loginPassword.type = 'password';

    if (notice) showLoginNotice(notice);
    if (error) showLoginError(error);

    if (!finePointer()) return;
    if (focus === 'password') els.loginPassword.focus({ preventScroll: true });
    else els.loginUsername.focus({ preventScroll: true });
  }

  function showChangePassword() {
    if (!state.user) {
      showLogin({ notice: '请先登录。' });
      return;
    }
    showView('change');
    els.changeUsername.textContent = state.user.username;
    els.changeError.hidden = true;
    els.changeError.textContent = '';
    els.changeForm.reset();
    setInvalid([els.oldPassword, els.newPassword, els.confirmPassword], false);
    els.changeSubmit.disabled = false;
    if (finePointer()) els.oldPassword.focus({ preventScroll: true });
  }

  function showChangeError(message) {
    els.changeError.textContent = message;
    els.changeError.hidden = false;
    announce(message);
  }

  function handleUnauthorized() {
    const wasAuthed = Boolean(state.user);
    if (!wasAuthed && els.viewLogin.hidden === false) return;
    state.user = null;
    showLogin({ notice: wasAuthed ? '登录状态已失效，请重新登录。' : '' });
  }

  function handlePasswordGate() {
    if (!state.user) {
      showLogin();
      return;
    }
    state.user.must_change_password = true;
    showChangePassword();
  }

  function handleCsrfFailure() {
    if (!state.user && els.viewLogin.hidden === false) return;
    state.user = null;
    showLogin({ notice: '登录状态校验失败，请重新登录。' });
  }

  /* ----------------------------------------------------------
     User + app frame
     ---------------------------------------------------------- */

  function initials(name) {
    const first = Array.from((name || '').trim())[0];
    return first ? first.toUpperCase() : '?';
  }

  function applyUser(user) {
    const isAdmin = user.role === 'admin';
    const roleLabel = isAdmin ? '管理员' : '成员';
    const letter = initials(user.username);

    els.sideAvatar.textContent = letter;
    els.topAvatar.textContent = letter;
    els.sideUsername.textContent = user.username;
    els.topUsername.textContent = user.username;
    els.sideRole.textContent = roleLabel;
    els.topRole.textContent = roleLabel;
    els.navAdmin.hidden = !isAdmin;

    const limit = user.daily_image_limit;
    els.quotaValue.textContent =
      typeof limit === 'number' && Number.isFinite(limit) ? `${limit} 张` : '不限';
  }

  function enterApp(user) {
    state.user = user;
    applyUser(user);
    showView('app');
    window.scrollTo(0, 0);
    if (user.must_change_password) {
      showChangePassword();
      return;
    }
    resolveRoute({ force: true });
    els.mainContent.focus({ preventScroll: true });
  }

  /* ----------------------------------------------------------
     Routing
     ---------------------------------------------------------- */

  function isAdmin() {
    return Boolean(state.user && state.user.role === 'admin');
  }

  function routeAllowed(path) {
    const route = ROUTE_MAP.get(path);
    if (!route) return false;
    if (route.adminOnly && !isAdmin()) return false;
    return true;
  }

  function currentHashPath() {
    const raw = window.location.hash.replace(/^#/, '');
    if (!raw) return null;
    return raw.charAt(0) === '/' ? raw : `/${raw}`;
  }

  function setHash(path, replace) {
    const target = `#${path}`;
    if (window.location.hash === target) return;
    if (replace) window.history.replaceState(null, '', target);
    else window.location.hash = target;
  }

  function resolveRoute(options = {}) {
    let path = currentHashPath();
    let deniedAdmin = false;
    if (!path || !routeAllowed(path)) {
      const blocked = path ? ROUTE_MAP.get(path) : null;
      deniedAdmin = Boolean(blocked && blocked.adminOnly && !isAdmin());
      path = '/draw';
      setHash(path, true);
    }
    if (deniedAdmin) toast('管理后台仅对管理员开放。');
    const changed = path !== state.route;
    state.route = path;
    if (!options.force && !changed) return;
    renderRoute(ROUTE_MAP.get(path));
  }

  function buildPlaceholder(route) {
    const wrap = el('div', 'placeholder');
    for (const corner of ['tl', 'tr', 'bl', 'br']) {
      const mark = el('span', `ph-corner ph-corner--${corner}`);
      mark.setAttribute('aria-hidden', 'true');
      wrap.append(mark);
    }

    const inner = el('div', 'ph-inner');
    const mark = el('div', 'ph-mark');
    mark.setAttribute('aria-hidden', 'true');
    inner.append(
      mark,
      el('p', 'ph-kicker', 'AREA RESERVED'),
      el('p', 'ph-title', route.placeholderTitle),
      el('p', 'ph-note', route.placeholderNote),
    );
    wrap.append(inner);
    return wrap;
  }

  function renderRoute(route) {
    if (!route) return;
    closeAdminDialog();
    if (adminCtx && route.path !== '/admin') adminCtx.alive = false;

    els.crumbCurrent.textContent = route.label;
    document.title = `${route.label} · Laoyuan Image`;

    for (const item of $$('.nav-item')) {
      const active = item.dataset.route === route.path;
      item.classList.toggle('is-active', active);
      if (active) item.setAttribute('aria-current', 'page');
      else item.removeAttribute('aria-current');
    }

    const page = el('section', 'page');
    page.dataset.route = route.path.slice(1);
    page.classList.add(`page--${route.path.slice(1)}`);
    page.setAttribute('aria-labelledby', 'pageTitle');

    const head = el('header', 'page-head');
    const title = el('h1', 'page-title', route.title);
    title.id = 'pageTitle';
    const ghost = el('span', 'page-ghost', route.index);
    ghost.setAttribute('aria-hidden', 'true');
    head.append(
      el('p', 'eyebrow', `${route.index} — ${route.eyebrow}`),
      title,
      el('p', 'page-desc', route.desc),
      ghost,
    );

    const body = el('div', 'page-body');
    body.id = 'routeView';
    const custom = customViews.get(route.path);
    if (typeof custom === 'function') {
      custom(body, route);
    } else {
      body.append(buildPlaceholder(route));
    }

    page.append(head, body);
    els.mainContent.replaceChildren(page);
    announce(`已切换到${route.label}`);
  }

  /* ----------------------------------------------------------
     Draw view — composer, queue polling and results
     ---------------------------------------------------------- */

  const DRAW_MAX_REFS = 4;
  const DRAW_MAX_UPLOAD = 10 * 1024 * 1024;
  const DRAW_LAST_KEY = 'ly.draw.lastGeneration';

  /* ---- Model catalog ----------------------------------------- */

  function catalogHasModel(model) {
    return Boolean(model) && state.models.some((item) => item.id === model);
  }

  function catalogDefaultModel() {
    if (state.defaultModel && catalogHasModel(state.defaultModel)) {
      return state.defaultModel;
    }
    return state.models.length ? state.models[0].id : '';
  }

  function catalogSelectOptions() {
    return state.models.map((item) => [item.id, item.label]);
  }

  function refreshDrawModelControl() {
    const select = draw.els.modelSelect;
    if (!select) return;
    select.textContent = '';
    if (!state.models.length) {
      const option = el('option', null, '暂无可用模型');
      option.value = '';
      option.disabled = true;
      option.selected = true;
      select.append(option);
      select.disabled = true;
      draw.values.model = '';
      updateSubmitAvailability();
      return;
    }
    select.disabled = false;
    for (const [value, label] of catalogSelectOptions()) {
      const option = el('option', null, label);
      option.value = value;
      select.append(option);
    }
    if (!catalogHasModel(draw.values.model)) {
      draw.values.model = catalogDefaultModel();
    }
    select.value = draw.values.model;
    updateSubmitAvailability();
  }

  async function loadModelsCatalog() {
    state.modelState = 'loading';
    try {
      const payload = await api('/api/models');
      const list = Array.isArray(payload && payload.models) ? payload.models : [];
      const models = [];
      const labels = new Map();
      for (const item of list) {
        if (!item || !item.id) continue;
        const id = String(item.id);
        if (labels.has(id)) continue;
        const label = String(item.label || id);
        models.push({ id, label });
        labels.set(id, label);
      }
      state.models = models;
      state.modelLabels = labels;
      state.defaultModel =
        payload && payload.default_model ? String(payload.default_model) : '';
      state.modelState = 'ready';
    } catch (error) {
      state.modelState = 'error';
      refreshDrawModelControl();
      throw error;
    }
    if (!catalogHasModel(draw.values.model)) {
      draw.values.model = catalogDefaultModel();
    }
    refreshDrawModelControl();
    return state.models;
  }

  const DRAW_SIZES = [
    ['1024x1024', '1024 × 1024 方图'],
    ['1536x1024', '1536 × 1024 横图'],
    ['1024x1536', '1024 × 1536 竖图'],
    ['16:9', '16:9 宽银幕'],
    ['9:16', '9:16 竖屏'],
    ['1:1', '1:1 正方形'],
    ['4:3', '4:3 横向'],
    ['3:4', '3:4 纵向'],
  ];

  const DRAW_RESOLUTIONS = [
    ['auto', '自动'],
    ['1K', '1K'],
    ['2K', '2K'],
    ['4K', '4K'],
  ];

  const DRAW_QUALITIES = [
    ['auto', '自动'],
    ['low', '低'],
    ['medium', '中'],
    ['high', '高'],
    ['xhigh', '超高'],
    ['max', '最高'],
  ];

  const DRAW_STATUS = {
    queued: '排队中',
    running: '生成中',
    succeeded: '已完成',
    failed: '未完成',
  };

  const DRAW_ERRORS = {
    'daily quota exceeded': '今日额度已经用完。',
    'prompt must be 1-2000 characters': '提示词需要 1–2000 个字。',
    'model not allowed': '这个模型暂时不可用。',
    'n must be between 1 and 4': '张数需要在 1–4 之间。',
    'invalid size': '画面尺寸不正确，请重新选择。',
    'invalid resolution': '分辨率不正确，请重新选择。',
    'invalid quality': '质量选项不正确，请重新选择。',
    'too many reference images': '参考图最多 4 张。',
    'reference image too large': '单张参考图不能超过 10MB。',
    'empty reference image': '参考图文件是空的，请换一张。',
    'invalid reference image': '这张参考图无法读取，请换一张。',
    'invalid image type': '只能上传图片文件。',
    'invalid filename': '参考图文件名不正确。',
    'user not available': '账号状态异常，请重新登录后再试。',
    'generation not found': '这条生成记录已经不在了。',
    'generation image not found': '这张图已经不在了。',
    'generation is not ready': '作品还没有准备好，请稍后再试。',
    'generation is missing': '作品文件已经不在了。',
    'generation image is missing': '作品文件已经不在了。',
    'generation has no images': '这次生成没有返回图片。',
    'generation already saved': '已保存到我的创作，不能删除源记录。',
    'generation still running': '还在生成中，暂时不能删除。',
    'generation not active': '这次生成已经结束了。',
    forbidden: '没有权限进行这个操作。',
  };

  const DRAW_ICONS = {
    download: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11"></path><path d="M7.5 10.5 12 15l4.5-4.5"></path><path d="M5 19.5h14"></path></svg>',
    save: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M6 4.5h12v16l-6-3.6-6 3.6z"></path></svg>',
    share: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M14 5h5v5"></path><path d="M19 5l-7 7"></path><path d="M18 13.5V18a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 18V9a1.5 1.5 0 0 1 1.5-1.5H12"></path></svg>',
    delete: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 7.5h14"></path><path d="M9.5 7.5V5h5v2.5"></path><path d="M7 7.5l.8 11h8.4l.8-11"></path><path d="M10.5 11v4.5M13.5 11v4.5"></path></svg>',
    retry: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12a7 7 0 1 1-2.1-5"></path><path d="M19 4.5V9h-4.5"></path></svg>',
    spark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M12 3.5c.7 4.5 2.8 6.6 7.3 7.3-4.5.7-6.6 2.8-7.3 7.3-.7-4.5-2.8-6.6-7.3-7.3 4.5-.7 6.6-2.8 7.3-7.3Z"></path></svg>',
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M12 6v12M6 12h12"></path></svg>',
    copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="8.5" y="8.5" width="11" height="11" rx="2"></rect><path d="M15.5 8.5v-2a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2"></path></svg>',
    hide: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 12s3-6.5 8.5-6.5S20.5 12 20.5 12s-3 6.5-8.5 6.5S3.5 12 3.5 12Z"></path><path d="M4 20 20 4"></path></svg>',
    reference: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="5.5" width="13" height="13" rx="2"></rect><path d="M3.5 15.2l3.4-3.2 3 2.8 2.3-2.1 1.3 1.2"></path><path d="M18.5 12.5v5M16 15h5"></path></svg>',
    stop: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="7.5" y="7.5" width="9" height="9" rx="1.6"></rect></svg>',
  };

  const draw = {
    values: {
      prompt: '',
      model: '',
      size: DRAW_SIZES[0][0],
      resolution: 'auto',
      quality: 'auto',
      n: 1,
    },
    refs: [],
    current: null,
    els: {},
    renderedKey: '',
    pollTimer: 0,
    loadingId: '',
    refAlertTimer: 0,
    submitting: false,
    saved: new Set(),
    shared: new Set(),
    savedGroup: false,
    sharedGroup: false,
    quota: null,
    prefill: false,
    prefillNotice: null,
  };

  let lightboxTarget = null;
  let lightboxReturnFocus = null;
  let lightboxView = null;

  function drawIcon(name) {
    const span = el('span', 'draw-icon');
    span.setAttribute('aria-hidden', 'true');
    span.innerHTML = DRAW_ICONS[name] || '';
    return span;
  }

  function modelLabel(model) {
    if (!model) {
      return state.models.length ? '默认模型' : '暂无可用模型';
    }
    return state.modelLabels.get(model) || MODEL_LABEL_FALLBACK[model] || model;
  }

  function qualityLabel(quality) {
    const found = DRAW_QUALITIES.find((item) => item[0] === quality);
    return found ? found[1] : quality || '自动';
  }

  function pad2(value) {
    return String(value).padStart(2, '0');
  }

  function aspectFor(size) {
    if (!size) return '1 / 1';
    const dimensions = /^(\d+)x(\d+)$/i.exec(size);
    if (dimensions) return `${dimensions[1]} / ${dimensions[2]}`;
    const named = {
      '1:1': '1 / 1',
      '16:9': '16 / 9',
      '9:16': '9 / 16',
      '4:3': '4 / 3',
      '3:4': '3 / 4',
      '3:2': '3 / 2',
      '2:3': '2 / 3',
    };
    return named[size] || '1 / 1';
  }

  function formatClock(timestamp) {
    if (!timestamp) return '—';
    const date = new Date(Number(timestamp) * 1000);
    if (Number.isNaN(date.getTime())) return '—';
    return date.toLocaleTimeString('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  function elapsedText(generation) {
    const start = Number(generation.started_at || generation.created_at || 0);
    if (!start) return '正在准备';
    const seconds = Math.max(0, Math.floor(Date.now() / 1000 - start));
    if (seconds < 60) return `已用时 ${seconds} 秒`;
    return `已用时 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
  }

  function drawStoreKey() {
    const owner = state.user && state.user.id ? state.user.id : 'anon';
    return `${DRAW_LAST_KEY}.${owner}`;
  }

  function storedGenerationId() {
    try {
      return window.localStorage.getItem(drawStoreKey()) || '';
    } catch {
      return '';
    }
  }

  function storeGenerationId(generationId) {
    try {
      if (generationId) window.localStorage.setItem(drawStoreKey(), generationId);
      else window.localStorage.removeItem(drawStoreKey());
    } catch {
      /* storage can be unavailable; the page still works in-session */
    }
  }

  function drawIndexKey(generationId, kind) {
    const owner = state.user && state.user.id ? state.user.id : 'anon';
    return `ly.draw.${kind}.${owner}.${generationId}`;
  }

  function readDrawIndexes(generationId, kind) {
    try {
      const raw = window.localStorage.getItem(drawIndexKey(generationId, kind));
      const parsed = raw ? JSON.parse(raw) : [];
      if (!Array.isArray(parsed)) return [];
      return parsed
        .map((value) => Number(value))
        .filter((value) => Number.isInteger(value) && value >= 0 && value < 100);
    } catch {
      return [];
    }
  }

  function writeDrawIndexes(generationId, kind, values) {
    try {
      window.localStorage.setItem(
        drawIndexKey(generationId, kind),
        JSON.stringify(Array.from(values).sort((a, b) => a - b)),
      );
    } catch {
      /* best effort only */
    }
  }

  function clearDrawIndexes(generationId) {
    try {
      window.localStorage.removeItem(drawIndexKey(generationId, 'saved'));
      window.localStorage.removeItem(drawIndexKey(generationId, 'shared'));
    } catch {
      /* best effort only */
    }
  }

  function loadDrawIndexes(generationId) {
    draw.saved = new Set(readDrawIndexes(generationId, 'saved'));
    draw.shared = new Set(readDrawIndexes(generationId, 'shared'));
    draw.savedGroup = false;
    draw.sharedGroup = false;
  }

  function persistDrawIndexes(generationId) {
    writeDrawIndexes(generationId, 'saved', draw.saved);
    writeDrawIndexes(generationId, 'shared', draw.shared);
  }

  function resetDrawForNewUser() {
    stopPolling();
    for (const ref of draw.refs) {
      try {
        URL.revokeObjectURL(ref.url);
      } catch {
        /* already gone */
      }
    }
    draw.refs = [];
    draw.values.prompt = '';
    draw.current = null;
    draw.saved = new Set();
    draw.shared = new Set();
    draw.savedGroup = false;
    draw.sharedGroup = false;
    draw.renderedKey = '';
    draw.loadingId = '';
    draw.quota = null;
    draw.submitting = false;
    draw.prefill = false;
    draw.prefillNotice = null;

    const ui = draw.els;
    if (ui.prompt) ui.prompt.value = '';
    if (ui.promptClear) ui.promptClear.disabled = true;
    if (ui.counter) {
      ui.counter.textContent = '0 / 2000';
      ui.counter.classList.remove('is-warn');
    }
    if (ui.refSlots) {
      hideRefAlert();
      renderReferences();
    }
    if (ui.stageBody) renderStage();
    if (ui.submit) updateSubmitAvailability();
  }

  function drawErrorMessage(error, fallback) {
    if (!error) return fallback || '操作没有完成，请稍后重试。';
    if (error.status === 0) return '无法连接服务器，请检查网络后重试。';
    return DRAW_ERRORS[error.detail] || fallback || '操作没有完成，请稍后重试。';
  }

  function isActiveStatus(status) {
    return status === 'queued' || status === 'running';
  }

  /* ---- Quota ------------------------------------------------- */

  async function refreshDrawQuota() {
    try {
      const quota = await api('/api/generations/quota');
      draw.quota = quota;
      updateDrawQuota();
    } catch (error) {
      if (error.status === 401) return;
      draw.quota = null;
      updateDrawQuota(true);
    }
    updateSubmitAvailability();
  }

  function updateDrawQuota(failed) {
    const ui = draw.els;
    if (!ui.quotaCount) return;
    if (!draw.quota) {
      ui.quotaCount.textContent = '—';
      ui.quotaUnit.textContent = '张';
      ui.quotaBar.style.width = '0%';
      ui.quotaNote.textContent = failed ? '额度暂时无法获取。' : '正在读取今日额度…';
      ui.quotaNote.classList.remove('is-low');
      return;
    }
    const limit = Number(draw.quota.daily_limit) || 0;
    const remaining = Math.max(0, Number(draw.quota.remaining_today) || 0);
    const used = Math.max(0, Number(draw.quota.used_today) || 0);
    ui.quotaCount.textContent = String(remaining);
    ui.quotaUnit.textContent = '张';
    const percent = limit > 0 ? Math.min(100, (remaining / limit) * 100) : 0;
    ui.quotaBar.style.width = `${percent}%`;
    ui.quotaNote.textContent = `今日已用 ${used} 张 · 每日上限 ${limit} 张`;
    ui.quotaNote.classList.toggle('is-low', remaining <= 0);
  }

  function updateSubmitAvailability() {
    const ui = draw.els;
    if (!ui.submit) return;
    const active = Boolean(draw.current && isActiveStatus(draw.current.status));
    const n = Number(draw.values.n) || 1;
    const remaining = draw.quota ? Number(draw.quota.remaining_today) : null;
    const insufficient = remaining !== null && remaining < n;
    const noModel = !catalogHasModel(draw.values.model);
    const blocked = draw.submitting || active || insufficient || noModel;

    ui.submit.disabled = blocked;
    ui.submit.classList.toggle(
      'is-blocked',
      (insufficient || noModel) && !draw.submitting && !active,
    );
    if (draw.submitting) {
      ui.submitLabel.textContent = '正在提交';
      ui.submitMeta.textContent = '把参数交给工作室';
    } else if (active) {
      ui.submitLabel.textContent = '生成中…';
      ui.submitMeta.textContent = '完成前无法提交新任务';
    } else if (noModel) {
      ui.submitLabel.textContent = '暂无可用模型';
      ui.submitMeta.textContent =
        state.modelState === 'error'
          ? '模型列表加载失败，请刷新页面重试'
          : '请联系管理员启用模型';
    } else if (insufficient) {
      ui.submitLabel.textContent = '额度不足';
      ui.submitMeta.textContent = `今日只剩 ${remaining} 张`;
    } else {
      ui.submitLabel.textContent = '开始生成';
      ui.submitMeta.textContent = `预计消耗 ${n} 张额度`;
    }
    if (draw.submitting || active) ui.submit.setAttribute('aria-busy', 'true');
    else ui.submit.removeAttribute('aria-busy');
  }

  /* ---- Composer ---------------------------------------------- */

  function fieldLabel(text, hint, htmlFor) {
    const label = el('label', null, text);
    if (htmlFor) label.htmlFor = htmlFor;
    if (hint) label.append(el('span', 'label-hint', hint));
    return label;
  }

  function makeSelectField(options, value, onchangeId, labelText) {
    const field = el('div', 'field');
    const selectId = `draw${onchangeId}`;
    const label = fieldLabel(labelText, '', selectId);
    const wrap = el('div', 'select-wrap');
    const select = el('select', 'input select');
    select.id = selectId;
    if (!options.length) {
      const option = el('option', null, '暂无可用模型');
      option.value = '';
      option.disabled = true;
      option.selected = true;
      select.append(option);
      select.disabled = true;
    } else {
      for (const [optionValue, optionText] of options) {
        const option = el('option', null, optionText);
        option.value = optionValue;
        select.append(option);
      }
      select.value = value;
    }
    wrap.append(select);
    field.append(label, wrap);
    return { field, select };
  }

  function buildComposer() {
    const form = el('form', 'composer');
    form.setAttribute('novalidate', '');
    form.setAttribute('aria-label', '生成设置');
    const scroll = el('div', 'composer-scroll');
    const foot = el('div', 'composer-foot');

    const head = el('header', 'composer-head');
    head.append(
      el('p', 'eyebrow', '01 / PROMPT'),
      el('h2', 'composer-title', '写下你的画面'),
    );
    scroll.append(head);

    const prefillNote = el('div', 'prefill-note');
    prefillNote.hidden = true;
    prefillNote.setAttribute('role', 'status');
    const prefillText = el('p', 'prefill-note-text');
    const prefillBody = el('div', 'prefill-note-body');
    prefillBody.append(el('p', 'prefill-note-title', '已填入同款参数'), prefillText);
    const prefillClose = el('button', 'prefill-note-close', '×');
    prefillClose.type = 'button';
    prefillClose.setAttribute('aria-label', '关闭提示');
    prefillClose.addEventListener('click', () => {
      prefillNote.hidden = true;
      draw.prefillNotice = null;
    });
    prefillNote.append(drawIcon('spark'), prefillBody, prefillClose);
    scroll.append(prefillNote);

    /* Prompt */
    const promptField = el('div', 'field prompt-field');
    const promptHead = el('div', 'prompt-head');
    const counter = el('span', 'label-hint char-count', '0 / 2000');
    counter.setAttribute('aria-hidden', 'true');
    const clearPrompt = el('button', 'prompt-clear');
    clearPrompt.type = 'button';
    clearPrompt.title = '清空提示词';
    clearPrompt.setAttribute('aria-label', '清除提示词');
    clearPrompt.append(
      el('span', 'prompt-clear-mark', '×'),
      el('span', 'prompt-clear-text', '清除'),
    );
    const promptTools = el('div', 'prompt-tools');
    promptTools.append(counter, clearPrompt);
    const promptLabel = fieldLabel('提示词', '', 'drawPrompt');
    promptHead.append(promptLabel, promptTools);
    const prompt = el('textarea', 'input textarea');
    prompt.id = 'drawPrompt';
    prompt.name = 'prompt';
    prompt.rows = 5;
    prompt.maxLength = 2000;
    prompt.spellcheck = false;
    prompt.placeholder = '例如：黄昏时的海边小站，暖色灯光，潮湿站台，胶片颗粒。';
    prompt.value = draw.values.prompt;
    promptField.append(promptHead, prompt);
    scroll.append(promptField);

    function syncPrompt() {
      draw.values.prompt = prompt.value;
      const used = prompt.value.length;
      counter.textContent = `${used} / 2000`;
      counter.classList.toggle('is-warn', used > 1900);
      clearPrompt.disabled = used === 0;
    }

    function clearPromptText() {
      if (!prompt.value) {
        prompt.focus();
        return;
      }
      prompt.value = '';
      draw.values.prompt = '';
      syncPrompt();
      clearDrawError();
      prompt.focus({ preventScroll: true });
      announce('提示词已清空');
    }

    prompt.addEventListener('input', () => {
      syncPrompt();
      clearDrawError();
    });
    clearPrompt.addEventListener('click', clearPromptText);
    syncPrompt();

    /* References */
    scroll.append(buildReferenceField());

    /* Model / size / resolution / quality */
    const config = el('div', 'draw-config');

    const modelField = makeSelectField(
      catalogSelectOptions(),
      draw.values.model,
      'Model',
      '模型',
    );
    draw.els.modelSelect = modelField.select;
    modelField.select.addEventListener('change', () => {
      draw.values.model = modelField.select.value;
      updateSubmitAvailability();
    });
    config.append(modelField.field);

    const sizeField = makeSelectField(DRAW_SIZES, draw.values.size, 'Size', '画面尺寸');
    sizeField.select.addEventListener('change', () => {
      draw.values.size = sizeField.select.value;
    });
    config.append(sizeField.field);

    const resolutionField = makeSelectField(
      DRAW_RESOLUTIONS,
      draw.values.resolution,
      'Resolution',
      '分辨率',
    );
    resolutionField.select.addEventListener('change', () => {
      draw.values.resolution = resolutionField.select.value;
    });
    const qualityField = makeSelectField(
      DRAW_QUALITIES,
      draw.values.quality,
      'Quality',
      '画面质量',
    );
    qualityField.select.addEventListener('change', () => {
      draw.values.quality = qualityField.select.value;
    });
    config.append(resolutionField.field, qualityField.field);

    const nField = el('div', 'field field--wide');
    nField.append(fieldLabel('张数', '一次最多 4 张'));
    const seg = el('div', 'seg');
    seg.setAttribute('role', 'radiogroup');
    seg.setAttribute('aria-label', '生成张数');
    const nButtons = [];
    for (let count = 1; count <= 4; count += 1) {
      const button = el('button', 'seg-btn', `×${count}`);
      button.type = 'button';
      button.setAttribute('role', 'radio');
      button.setAttribute('aria-checked', String(count === draw.values.n));
      button.addEventListener('click', () => {
        draw.values.n = count;
        for (const item of nButtons) {
          item.setAttribute('aria-checked', String(item === button));
        }
        updateSubmitAvailability();
      });
      nButtons.push(button);
      seg.append(button);
    }
    nField.append(seg);
    config.append(nField);

    scroll.append(config);
    form.append(scroll, foot);

    /* Quota */
    const quota = el('div', 'draw-quota');
    const qHead = el('div', 'dq-head');
    const qCount = el('span', 'dq-count');
    const qCountValue = el('strong', null, '—');
    const qUnit = el('span', 'dq-unit', '张');
    qCount.append(qCountValue, qUnit);
    qHead.append(el('span', 'dq-label', '今日剩余'), qCount);
    const qBar = el('div', 'dq-bar');
    const qFill = el('span');
    qBar.append(qFill);
    const qNote = el('p', 'dq-note', '正在读取今日额度…');
    quota.append(qHead, qBar, qNote);
    foot.append(quota);

    /* Submit */
    const submit = el('button', 'btn-primary btn-generate');
    submit.type = 'submit';
    const submitText = el('span', 'btn-text');
    const submitLabel = el('span', 'btn-label', '开始生成');
    const submitMeta = el('span', 'btn-meta', '预计消耗 1 张额度');
    submitText.append(submitLabel, submitMeta);
    submit.append(submitText, drawIcon('spark'));
    foot.append(submit);

    const error = el('div', 'form-error draw-error');
    error.hidden = true;
    error.setAttribute('role', 'alert');
    error.id = 'drawError';
    foot.append(error);

    form.addEventListener('submit', handleDrawSubmit);

    draw.els.prompt = prompt;
    draw.els.promptClear = clearPrompt;
    draw.els.prefillNote = prefillNote;
    draw.els.prefillText = prefillText;
    draw.els.submit = submit;
    draw.els.submitLabel = submitLabel;
    draw.els.submitMeta = submitMeta;
    draw.els.error = error;
    draw.els.quotaCount = qCountValue;
    draw.els.quotaUnit = qUnit;
    draw.els.quotaBar = qFill;
    draw.els.quotaNote = qNote;

    return form;
  }

  function buildReferenceField() {
    const field = el('div', 'field');
    const label = el('div', 'ref-label');
    label.append(
      el('span', 'ref-label-text', '参考图'),
      el('span', 'ref-label-hint', '最多 4 张 · 单张 ≤ 10MB'),
    );

    const zone = el('div', 'ref-zone');
    zone.setAttribute('role', 'group');
    zone.setAttribute('aria-label', '参考图，最多 4 张。可以把图片拖进来。');

    const slots = el('div', 'ref-slots');
    const meta = el('div', 'ref-meta');
    const metaText = el('span', 'ref-meta-text', '拖拽图片到这里，或点击空位添加');
    const metaRight = el('span', 'ref-meta-right');
    const tally = el('span', 'ref-tally', `0 / ${DRAW_MAX_REFS}`);
    const clear = el('button', 'ref-clear', '清空');
    clear.type = 'button';
    clear.hidden = true;
    metaRight.append(tally, clear);
    meta.append(metaText, metaRight);

    const input = el('input', 'ref-input');
    input.type = 'file';
    input.accept = 'image/*';
    input.multiple = true;
    input.tabIndex = -1;

    const alert = el('div', 'ref-alert');
    alert.hidden = true;
    const alertText = el('p', 'ref-alert-text');
    alertText.setAttribute('role', 'status');
    const alertAction = el('button', 'ref-alert-action', '清空参考图');
    alertAction.type = 'button';
    alertAction.hidden = true;
    alertAction.addEventListener('click', clearReferenceFiles);
    alert.append(alertText, alertAction);

    zone.append(slots, meta, input);
    field.append(label, zone, alert);

    input.addEventListener('change', () => {
      addReferenceFiles(input.files);
      input.value = '';
    });

    zone.addEventListener('click', (event) => {
      if (event.target.closest('button') || event.target.closest('.ref-slot.is-filled')) {
        return;
      }
      input.click();
    });

    zone.addEventListener('dragover', (event) => {
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      zone.classList.add('is-drag');
    });
    zone.addEventListener('dragleave', (event) => {
      if (!zone.contains(event.relatedTarget)) zone.classList.remove('is-drag');
    });
    zone.addEventListener('drop', (event) => {
      event.preventDefault();
      zone.classList.remove('is-drag');
      addReferenceFiles(event.dataTransfer ? event.dataTransfer.files : null);
    });

    clear.addEventListener('click', clearReferenceFiles);

    draw.els.refSlots = slots;
    draw.els.refTally = tally;
    draw.els.refClear = clear;
    draw.els.refInput = input;
    draw.els.refAlert = alert;
    draw.els.refAlertText = alertText;
    draw.els.refAlertAction = alertAction;
    renderReferences();
    return field;
  }

  function clearReferenceFiles() {
    for (const ref of draw.refs) {
      try {
        URL.revokeObjectURL(ref.url);
      } catch {
        /* already gone */
      }
    }
    draw.refs = [];
    hideRefAlert();
    renderReferences();
  }

  function renderReferences() {
    const ui = draw.els;
    if (!ui.refSlots) return;
    ui.refSlots.replaceChildren();
    for (let index = 0; index < DRAW_MAX_REFS; index += 1) {
      const ref = draw.refs[index];
      if (ref) {
        const slot = el('div', 'ref-slot is-filled');
        const img = el('img', 'ref-thumb');
        img.src = ref.url;
        img.alt = `参考图 ${index + 1}`;
        const remove = el('button', 'ref-remove', '×');
        remove.type = 'button';
        remove.setAttribute('aria-label', `移除参考图 ${index + 1}`);
        remove.addEventListener('click', () => {
          URL.revokeObjectURL(ref.url);
          draw.refs.splice(index, 1);
          hideRefAlert();
          renderReferences();
        });
        slot.append(img, remove);
        ui.refSlots.append(slot);
      } else {
        const slot = el('button', 'ref-slot ref-slot--empty');
        slot.type = 'button';
        slot.setAttribute('aria-label', `添加第 ${index + 1} 张参考图`);
        slot.append(drawIcon('plus'), el('span', 'ref-slot-index', pad2(index + 1)));
        slot.addEventListener('click', () => {
          if (ui.refInput) ui.refInput.click();
        });
        ui.refSlots.append(slot);
      }
    }
    if (ui.refTally) ui.refTally.textContent = `${draw.refs.length} / ${DRAW_MAX_REFS}`;
    if (ui.refClear) ui.refClear.hidden = draw.refs.length === 0;
  }

  function showRefAlert(message, allowClear) {
    const alert = draw.els.refAlert;
    if (!alert) return;
    if (draw.els.refAlertText) draw.els.refAlertText.textContent = message;
    if (draw.els.refAlertAction) draw.els.refAlertAction.hidden = !allowClear;
    alert.hidden = false;
    window.clearTimeout(draw.refAlertTimer);
    draw.refAlertTimer = window.setTimeout(hideRefAlert, 5000);
  }

  function hideRefAlert() {
    window.clearTimeout(draw.refAlertTimer);
    const alert = draw.els.refAlert;
    if (!alert) return;
    alert.hidden = true;
    if (draw.els.refAlertText) draw.els.refAlertText.textContent = '';
    if (draw.els.refAlertAction) draw.els.refAlertAction.hidden = true;
  }

  function addReferenceFiles(fileList) {
    const incoming = Array.from(fileList || []);
    if (!incoming.length) return;
    const added = [];
    let rejectedForLimit = 0;
    let rejectedForType = false;
    let rejectedForSize = false;

    for (const file of incoming) {
      if (draw.refs.length + added.length >= DRAW_MAX_REFS) {
        rejectedForLimit += 1;
        continue;
      }
      if (!file.type || !file.type.startsWith('image/')) {
        rejectedForType = true;
        continue;
      }
      if (file.size > DRAW_MAX_UPLOAD) {
        rejectedForSize = true;
        continue;
      }
      added.push(file);
    }

    for (const file of added) {
      draw.refs.push({ file, url: URL.createObjectURL(file) });
    }
    renderReferences();

    let message = '';
    if (rejectedForLimit > 0) {
      message = `参考图最多 4 张，超出的 ${rejectedForLimit} 张已忽略。`;
    } else if (rejectedForSize) {
      message = '单张参考图不能超过 10MB，已忽略过大的文件。';
    } else if (rejectedForType) {
      message = '只能上传图片文件，其他文件已忽略。';
    }
    if (message) {
      showRefAlert(message, draw.refs.length > 0);
      toast(message);
    } else if (added.length) {
      hideRefAlert();
    }
    return added.length;
  }

  function safeReferenceSlug(value) {
    const cleaned = String(value || '')
      .replace(/[^A-Za-z0-9_-]/g, '')
      .slice(0, 24);
    return cleaned || 'image';
  }

  function referenceExtension(type) {
    if (type === 'image/jpeg') return 'jpg';
    if (type === 'image/webp') return 'webp';
    if (type === 'image/gif') return 'gif';
    return 'png';
  }

  async function useImageAsReference(url, idHint, button) {
    if (!url) {
      toast('这张图暂时不能用作参考。');
      return;
    }
    if (draw.refs.length >= DRAW_MAX_REFS) {
      toast('参考图最多 4 张，先移除一张再试。');
      return;
    }
    if (button) {
      if (button.disabled) return;
      button.disabled = true;
      button.classList.add('is-busy');
    }
    try {
      const response = await fetch(url, { credentials: 'same-origin' });
      if (!response.ok) throw new Error('reference_fetch_failed');
      const blob = await response.blob();
      if (!blob.type || !blob.type.startsWith('image/')) {
        throw new Error('reference_not_image');
      }
      if (blob.size > DRAW_MAX_UPLOAD) throw new Error('reference_too_large');
      if (draw.refs.length >= DRAW_MAX_REFS) {
        toast('参考图最多 4 张，先移除一张再试。');
        return;
      }
      const filename = `reference-${safeReferenceSlug(idHint)}.${referenceExtension(blob.type)}`;
      const file = new File([blob], filename, { type: blob.type });
      const added = addReferenceFiles([file]);
      if (!added) throw new Error('reference_rejected');
      toast('已添加到参考图');
      if (state.route !== '/draw') {
        closeLightbox();
        window.LY.navigate('/draw');
      } else {
        const field = draw.els.refSlots ? draw.els.refSlots.closest('.field') : null;
        if (field) field.scrollIntoView({ block: 'center', behavior: 'smooth' });
        announce(`参考图已添加，现在是 ${draw.refs.length} / ${DRAW_MAX_REFS} 张。`);
      }
    } catch (error) {
      const message = error && error.message;
      if (message === 'reference_not_image') toast('这张图不是图片格式，无法用作参考。');
      else if (message === 'reference_too_large') toast('这张图超过 10MB，无法用作参考。');
      else if (message === 'reference_rejected') toast('参考图没有添加成功，请换一张再试。');
      else toast('参考图没有添加成功，请稍后再试。');
    } finally {
      if (button) {
        button.disabled = false;
        button.classList.remove('is-busy');
      }
    }
  }

  function showDrawError(message) {
    const error = draw.els.error;
    if (!error) return;
    error.textContent = message;
    error.hidden = false;
    announce(message);
  }

  function clearDrawError() {
    const error = draw.els.error;
    if (!error) return;
    error.hidden = true;
    error.textContent = '';
  }

  /* ---- Stage ------------------------------------------------- */

  function buildStageShell() {
    const section = el('section', 'draw-stage');
    section.setAttribute('aria-label', '当前生成任务');
    const head = el('header', 'stage-head');
    const left = el('div');
    left.append(el('p', 'eyebrow', '02 / OUTPUT'), el('h2', 'stage-title', '当前任务'));
    const hint = el('p', 'stage-hint', '等待下一次生成');
    head.append(left, hint);
    const body = el('div', 'draw-stage-body');
    section.append(head, body);
    draw.els.stageHint = hint;
    draw.els.stageBody = body;
    return section;
  }

  function buildStageEmpty() {
    const wrap = el('div', 'stage-empty');
    for (const corner of ['tl', 'tr', 'bl', 'br']) {
      const mark = el('span', `ph-corner ph-corner--${corner}`);
      mark.setAttribute('aria-hidden', 'true');
      wrap.append(mark);
    }
    const inner = el('div', 'stage-empty-inner');
    const orbit = el('div', 'stage-orbit');
    orbit.setAttribute('aria-hidden', 'true');
    orbit.append(
      el('span', 'so-ring so-ring--outer'),
      el('span', 'so-ring so-ring--mid'),
      el('span', 'so-ring so-ring--inner'),
      el('span', 'so-core'),
    );
    const tips = el('div', 'stage-tips');
    for (const text of ['主体 · 光线 · 质感', '参考图最多 4 张', '一次最多 4 张']) {
      const tip = el('span', 'stage-tip');
      tip.append(el('span', 'tip-dot'), el('span', null, text));
      tips.append(tip);
    }
    inner.append(
      orbit,
      el('p', 'eyebrow', 'STANDBY'),
      el('h3', 'stage-empty-title', '画布还没有开始'),
      el('p', 'stage-empty-note', '写下提示词，设定比例与质量，交给工作室去完成。'),
      tips,
    );
    wrap.append(inner);
    return wrap;
  }

  function buildStatusChip(status, cancelled) {
    if (cancelled) {
      const chip = el('span', 'st st--cancelled');
      chip.append(el('span', 'st-dot'), el('span', null, '已取消'));
      return chip;
    }
    const chip = el('span', `st st--${status}`);
    chip.append(el('span', 'st-dot'), el('span', null, DRAW_STATUS[status] || status));
    return chip;
  }

  function buildTaskPanel(generation) {
    const panel = el('article', 'task');
    const head = el('header', 'task-head');
    const lead = el('div', 'task-lead');
    const statusLine = el('div', 'task-status-line');
    statusLine.append(
      buildStatusChip(generation.status, generation.error === 'cancelled by user'),
      el('span', 'task-id', `#${String(generation.id).slice(0, 8)}`),
    );
    lead.append(el('p', 'eyebrow', 'CURRENT RUN'), statusLine);
    head.append(lead);

    if (isActiveStatus(generation.status)) {
      const side = el('div', 'task-head-side');
      const time = el('span', 'task-time', elapsedText(generation));
      time.dataset.elapsed = '';
      const cancel = el('button', 'task-cancel');
      cancel.type = 'button';
      cancel.title = '停止这次生成，预扣的额度会退回';
      const cancelLabel = el('span', 'task-cancel-label', '取消生成');
      cancel.append(drawIcon('stop'), cancelLabel);
      cancel.addEventListener('click', () =>
        cancelGeneration(generation.id, cancel, cancelLabel),
      );
      side.append(time, cancel);
      head.append(side);
    } else {
      head.append(
        el(
          'span',
          'task-time',
          `${generation.status === 'succeeded' ? '完成于' : '结束于'} ${formatClock(generation.finished_at || generation.created_at)}`,
        ),
      );
    }
    panel.append(head);

    const prompt = el('p', 'task-prompt', generation.prompt || '');
    prompt.title = generation.prompt || '';
    panel.append(prompt);

    const meta = el('div', 'task-meta');
    const metaItems = [modelLabel(generation.model)];
    if (generation.size) metaItems.push(generation.size.replace('x', ' × '));
    if (generation.resolution && generation.resolution !== 'auto') {
      metaItems.push(generation.resolution);
    }
    if (generation.quality && generation.quality !== 'auto') {
      metaItems.push(`质量 ${qualityLabel(generation.quality)}`);
    }
    metaItems.push(`${Number(generation.n) || 1} 张`);
    for (const text of metaItems) meta.append(el('span', 'meta-chip', text));
    panel.append(meta);

    if (isActiveStatus(generation.status)) {
      const progress = el('div', 'task-progress');
      progress.setAttribute('aria-hidden', 'true');
      progress.append(el('span'));
      panel.append(progress);
    }
    return panel;
  }

  function buildSkeleton(generation) {
    const grid = el('div', 'skeleton-grid');
    const count = Math.max(1, Number(generation.n) || 1);
    grid.dataset.n = String(count);
    for (let index = 0; index < count; index += 1) {
      const cell = el('div', 'skeleton');
      cell.style.setProperty('--ar', aspectFor(generation.size));
      cell.append(el('span', 'skeleton-label', `显影中 · ${pad2(index + 1)}`));
      grid.append(cell);
    }
    return grid;
  }

  function buildResults(generation) {
    const wrap = el('div', 'results');
    const cap = el('div', 'results-cap');
    const capLeft = el('div');
    capLeft.append(el('p', 'eyebrow', 'RESULTS / 生成结果'));
    const hint =
      Number(generation.n) > 1 || generation.results.length > 1
        ? '点击看大图 · 删除会移除整组'
        : '点击看大图';
    cap.append(capLeft, el('span', 'results-hint', hint));
    if (generation.results.length < Number(generation.n)) {
      cap.append(
        el(
          'p',
          'results-note',
          `本次只返回了 ${generation.results.length} / ${generation.n} 张。`,
        ),
      );
    }
    const grid = el('div', 'result-grid');
    grid.dataset.n = String(generation.results.length || generation.n || 1);
    generation.results.forEach((result, index) => {
      grid.append(buildResultCard(generation, index, result));
    });
    wrap.append(cap, grid);
    return wrap;
  }

  function armResultAction(button, labelEl, baseLabel, confirmLabel, run) {
    let armed = false;
    let timer = 0;
    const disarm = () => {
      armed = false;
      button.classList.remove('is-confirm');
      labelEl.textContent = baseLabel;
    };
    button.addEventListener('click', () => {
      if (!armed) {
        armed = true;
        button.classList.add('is-confirm');
        labelEl.textContent = confirmLabel;
        window.clearTimeout(timer);
        timer = window.setTimeout(disarm, 3200);
        return;
      }
      window.clearTimeout(timer);
      disarm();
      run();
    });
  }

  function buildResultCard(generation, index, result) {
    const card = el('article', 'result-card');
    card.style.setProperty('--ar', aspectFor(generation.size));
    card.style.setProperty('--i', String(index));

    const media = el('button', 'result-media');
    media.type = 'button';
    media.setAttribute('aria-label', `查看第 ${index + 1} 张结果大图`);
    const img = el('img', 'result-img');
    img.src = result.thumb_url || result.url;
    img.alt = `${String(generation.prompt || '').slice(0, 60)} · 第 ${index + 1} 张`;
    img.loading = 'lazy';
    img.decoding = 'async';
    let fellBack = false;
    img.addEventListener('error', () => {
      if (fellBack || !result.url) return;
      fellBack = true;
      img.src = result.url;
    });
    const badge = el('span', 'result-index', pad2(index + 1));
    const zoom = el('span', 'result-zoom', '查看大图');
    media.append(img, badge, zoom);
    media.addEventListener('click', () => {
      openLightbox(generation, index);
    });

    const actionFor = (name, label, title) => {
      const button = el('button', 'result-act');
      button.type = 'button';
      if (title) button.title = title;
      const labelEl = el('span', 'result-act-label', label);
      button.append(drawIcon(name), labelEl);
      return { button, labelEl };
    };

    const actions = el('div', 'result-actions');
    const download = actionFor('download', '下载', '下载原图');
    download.button.addEventListener('click', () => downloadResult(generation, index));
    const reference = actionFor('reference', '参考', '用作参考图');
    reference.button.addEventListener('click', () =>
      useImageAsReference(result.url, generation.id, reference.button),
    );
    const save = actionFor('save', '保存', '保存到我的创作');
    const share = actionFor('share', '分享', '分享到画廊');
    const remove = actionFor('delete', '删除', '删除整组生成记录');

    actions.append(
      download.button,
      reference.button,
      save.button,
      share.button,
      remove.button,
    );

    if (draw.saved.has(index)) {
      save.button.classList.add('is-saved');
      save.button.disabled = true;
      save.labelEl.textContent = '已保存';
    } else if (draw.savedGroup) {
      save.labelEl.textContent = '再存';
      save.button.title = '这组已有保存记录，再次保存会新建一条';
      armResultAction(save.button, save.labelEl, '再存', '确认', () =>
        saveResult(generation, index, save.button, save.labelEl),
      );
    } else {
      save.button.addEventListener('click', () =>
        saveResult(generation, index, save.button, save.labelEl),
      );
    }

    if (draw.shared.has(index)) {
      share.button.classList.add('is-shared');
      share.button.disabled = true;
      share.labelEl.textContent = '已分享';
    } else if (draw.sharedGroup) {
      share.labelEl.textContent = '再分享';
      share.button.title = '这组可能已经分享过，再次分享会新建一条';
      armResultAction(share.button, share.labelEl, '再分享', '确认', () =>
        shareResult(generation, index, share.button, share.labelEl),
      );
    } else {
      share.button.addEventListener('click', () =>
        shareResult(generation, index, share.button, share.labelEl),
      );
    }

    let armed = false;
    let armTimer = 0;
    const disarm = () => {
      armed = false;
      remove.button.classList.remove('is-danger');
      remove.labelEl.textContent = '删除';
    };
    remove.button.addEventListener('click', () => {
      if (!armed) {
        armed = true;
        remove.button.classList.add('is-danger');
        remove.labelEl.textContent = '确认删除';
        window.clearTimeout(armTimer);
        armTimer = window.setTimeout(disarm, 3500);
        return;
      }
      window.clearTimeout(armTimer);
      disarm();
      deleteGeneration(generation, remove.button);
    });

    card.append(media, actions);
    return card;
  }

  function buildFailure(generation) {
    const cancelled = generation.error === 'cancelled by user';
    const card = el('div', cancelled ? 'fail-card fail-card--cancelled' : 'fail-card');
    if (cancelled) {
      card.append(
        el('p', 'eyebrow', 'GENERATION CANCELLED'),
        el('h3', 'fail-title', '已取消这次生成'),
        el(
          'p',
          'fail-note',
          '这次生成已经停下，预扣的额度已经退回。可以直接重试，也可以改改提示词再开始。',
        ),
      );
    } else {
      const detail = String(generation.error || '模型没有返回可用的结果。').slice(0, 300);
      card.append(
        el('p', 'eyebrow', 'GENERATION FAILED'),
        el('h3', 'fail-title', '这次生成没有完成'),
        el('p', 'fail-note', '模型服务这次没有返回可用的图像。可以直接重试；如果反复失败，请稍后再试。'),
        el('p', 'fail-detail', `技术信息：${detail}`),
      );
    }
    const actions = el('div', 'fail-actions');
    const retry = el('button', 'action-btn action-btn--primary');
    retry.type = 'button';
    retry.append(drawIcon('retry'), el('span', null, '重试'));
    retry.addEventListener('click', () => retryGeneration(generation, retry));
    const remove = el('button', 'action-btn action-btn--ghost');
    remove.type = 'button';
    remove.append(drawIcon('delete'), el('span', null, '移除记录'));
    remove.addEventListener('click', () => deleteGeneration(generation, remove));
    actions.append(retry, remove);
    card.append(actions);
    return card;
  }

  function renderStage() {
    const body = draw.els.stageBody;
    if (!body) return;
    const generation = draw.current;
    const key = generation
      ? `${generation.id}:${generation.status}:${(generation.results || []).length}`
      : 'idle';
    if (key === draw.renderedKey) {
      updateTaskTime();
      return;
    }
    draw.renderedKey = key;
    body.replaceChildren();
    if (draw.els.stageHint) {
      if (!generation) draw.els.stageHint.textContent = '等待下一次生成';
      else if (isActiveStatus(generation.status)) draw.els.stageHint.textContent = '状态每 2 秒自动刷新';
      else draw.els.stageHint.textContent = '本次任务已结束';
    }

    if (!generation) {
      body.append(buildStageEmpty());
      return;
    }
    body.append(buildTaskPanel(generation));
    if (isActiveStatus(generation.status)) {
      body.append(buildSkeleton(generation));
    } else if (generation.status === 'succeeded') {
      body.append(buildResults(generation));
    } else if (generation.status === 'failed') {
      body.append(buildFailure(generation));
    }
  }

  function updateTaskTime() {
    const generation = draw.current;
    if (!generation || !draw.els.stageBody) return;
    if (!isActiveStatus(generation.status)) return;
    const node = $('[data-elapsed]', draw.els.stageBody);
    if (node) node.textContent = elapsedText(generation);
  }

  /* ---- Generation actions ------------------------------------ */

  function buildGenerationForm(payload) {
    const data = new FormData();
    data.append('prompt', payload.prompt);
    if (payload.model) data.append('model', payload.model);
    if (payload.size) data.append('size', payload.size);
    if (payload.resolution) data.append('resolution', payload.resolution);
    if (payload.quality) data.append('quality', payload.quality);
    data.append('n', String(payload.n || 1));
    for (const ref of payload.refs || []) {
      data.append('reference_images', ref.file, ref.file.name);
    }
    return data;
  }

  async function submitGenerationPayload(payload) {
    const response = await api('/api/generations', {
      method: 'POST',
      body: buildGenerationForm(payload),
    });
    const now = Math.floor(Date.now() / 1000);
    const generation = {
      id: response.id,
      status: response.status || 'queued',
      prompt: payload.prompt,
      model: payload.model,
      size: payload.size || null,
      resolution: payload.resolution || null,
      quality: payload.quality || null,
      n: Number(payload.n) || 1,
      results: [],
      error: null,
      created_at: now,
      started_at: null,
      finished_at: null,
    };
    beginGeneration(generation);
    return generation;
  }

  function galleryPostMatchesGeneration(post, generation) {
    if (!post || !state.user || post.user_id !== state.user.id) return false;
    if (post.prompt !== generation.prompt) return false;
    if (post.model !== generation.model) return false;
    const params = post.params || {};
    if (Number(params.n || 1) !== Number(generation.n || 1)) return false;
    for (const key of ['size', 'resolution', 'quality']) {
      if (generation[key] && params[key] && params[key] !== generation[key]) return false;
    }
    if (post.created_at && generation.created_at) {
      if (Number(post.created_at) + 120 < Number(generation.created_at)) return false;
    }
    return true;
  }

  async function fetchGenerationUsage(generation) {
    const usage = { savedGroup: false, sharedGroup: false };
    if (!generation || !generation.id || !state.user) return usage;
    const [creations, gallery] = await Promise.allSettled([
      api('/api/creations?limit=100'),
      api('/api/gallery?limit=100'),
    ]);
    if (creations.status === 'fulfilled') {
      const items = (creations.value && creations.value.items) || [];
      usage.savedGroup = items.some((item) => item.generation_id === generation.id);
    }
    if (gallery.status === 'fulfilled') {
      const items = (gallery.value && gallery.value.items) || [];
      usage.sharedGroup = items.some((post) => galleryPostMatchesGeneration(post, generation));
    }
    return usage;
  }

  function applyGenerationUsage(generation, usage) {
    draw.savedGroup = Boolean(usage.savedGroup);
    draw.sharedGroup = Boolean(usage.sharedGroup);
    if (generation.results && generation.results.length === 1) {
      if (draw.savedGroup) draw.saved.add(0);
      if (draw.sharedGroup) draw.shared.add(0);
    }
    if (draw.saved.size || draw.shared.size) persistDrawIndexes(generation.id);
  }

  async function syncDrawUsage(generation) {
    if (!generation || generation.status !== 'succeeded') return;
    if (!generation.results || !generation.results.length) return;
    const previousSaved = draw.savedGroup;
    const previousShared = draw.sharedGroup;
    const usage = await fetchGenerationUsage(generation);
    if (!draw.current || draw.current.id !== generation.id) return;
    applyGenerationUsage(generation, usage);
    if (previousSaved !== draw.savedGroup || previousShared !== draw.sharedGroup) {
      draw.renderedKey = '';
      renderStage();
    }
  }

  function beginGeneration(generation) {
    const previousId = draw.current ? draw.current.id : null;
    if (previousId !== generation.id) {
      loadDrawIndexes(generation.id);
    }
    stopPolling();
    draw.current = generation;
    storeGenerationId(generation.id);
    draw.renderedKey = '';
    renderStage();
    updateSubmitAvailability();
    startPolling(0);
    refreshDrawQuota();
  }

  async function handleDrawSubmit(event) {
    event.preventDefault();
    if (!draw.els.submit || draw.els.submit.disabled) return;

    clearDrawError();
    const prompt = draw.values.prompt.trim();
    const n = Number(draw.values.n) || 1;

    if (!catalogHasModel(draw.values.model)) {
      showDrawError('当前没有可用模型，请联系管理员启用后再试。');
      return;
    }

    if (!prompt) {
      showDrawError('先写一句提示词，再开始生成。');
      if (draw.els.prompt) draw.els.prompt.focus();
      return;
    }
    if (draw.quota && Number(draw.quota.remaining_today) < n) {
      showDrawError(`今日只剩 ${draw.quota.remaining_today} 张额度，不够本次的 ${n} 张。`);
      return;
    }

    draw.submitting = true;
    updateSubmitAvailability();
    try {
      await submitGenerationPayload({
        prompt,
        model: draw.values.model,
        size: draw.values.size,
        resolution: draw.values.resolution,
        quality: draw.values.quality,
        n,
        refs: draw.refs.slice(),
      });
      draw.submitting = false;
      updateSubmitAvailability();
    } catch (error) {
      draw.submitting = false;
      const message = drawErrorMessage(error, '生成没有提交成功，请稍后再试。');
      showDrawError(message);
      toast(message);
      updateSubmitAvailability();
    }
  }

  async function saveResult(generation, index, button, labelEl) {
    if (button.disabled) return;
    button.disabled = true;
    try {
      await api('/api/creations', {
        method: 'POST',
        body: JSON.stringify({ generation_id: generation.id, index }),
      });
      draw.saved.add(index);
      draw.savedGroup = true;
      persistDrawIndexes(generation.id);
      button.classList.add('is-saved');
      labelEl.textContent = '已保存';
      toast('已保存到我的创作');
    } catch (error) {
      button.disabled = false;
      toast(drawErrorMessage(error, '保存没有完成，请稍后再试。'));
    }
  }

  async function shareResult(generation, index, button, labelEl) {
    if (button.disabled) return;
    button.disabled = true;
    try {
      await api('/api/gallery', {
        method: 'POST',
        body: JSON.stringify({ generation_id: generation.id, index }),
      });
      draw.shared.add(index);
      draw.sharedGroup = true;
      persistDrawIndexes(generation.id);
      button.classList.add('is-shared');
      labelEl.textContent = '已分享';
      toast('已分享到画廊');
    } catch (error) {
      button.disabled = false;
      toast(drawErrorMessage(error, '分享没有完成，请稍后再试。'));
    }
  }

  async function deleteGeneration(generation, button) {
    if (button) button.disabled = true;
    try {
      await api(`/api/generations/${encodeURIComponent(generation.id)}`, {
        method: 'DELETE',
      });
      clearDrawIndexes(generation.id);
      if (draw.current && draw.current.id === generation.id) {
        stopPolling();
        draw.current = null;
        draw.renderedKey = '';
        draw.saved = new Set();
        draw.shared = new Set();
        draw.savedGroup = false;
        draw.sharedGroup = false;
        storeGenerationId('');
        renderStage();
        updateSubmitAvailability();
        refreshDrawQuota();
      }
      toast('已删除这组生成记录');
    } catch (error) {
      if (button) button.disabled = false;
      toast(drawErrorMessage(error, '删除没有完成，请稍后再试。'));
    }
  }

  async function retryGeneration(generation, button) {
    if (draw.submitting) return;
    const n = Number(generation.n) || 1;
    if (draw.quota && Number(draw.quota.remaining_today) < n) {
      toast(`今日只剩 ${draw.quota.remaining_today} 张额度，不够本次的 ${n} 张。`);
      return;
    }
    draw.submitting = true;
    updateSubmitAvailability();
    button.disabled = true;
    try {
      await submitGenerationPayload({
        prompt: generation.prompt,
        model: generation.model || draw.values.model,
        size: generation.size || draw.values.size,
        resolution: generation.resolution || draw.values.resolution,
        quality: generation.quality || draw.values.quality,
        n,
        refs: draw.refs.slice(),
      });
      if (generation.status === 'failed') {
        api(`/api/generations/${encodeURIComponent(generation.id)}`, {
          method: 'DELETE',
        }).catch(() => {});
      }
      toast('已经重新提交');
    } catch (error) {
      button.disabled = false;
      toast(drawErrorMessage(error, '重试没有提交成功，请稍后再试。'));
    } finally {
      draw.submitting = false;
      updateSubmitAvailability();
    }
  }

  async function refreshCurrentGeneration(generationId) {
    try {
      const fresh = await api(`/api/generations/${encodeURIComponent(generationId)}`);
      if (!draw.current || draw.current.id !== generationId) return;
      draw.current = fresh;
      draw.renderedKey = '';
      renderStage();
      updateSubmitAvailability();
      if (isActiveStatus(fresh.status)) {
        startPolling(2000);
      } else {
        stopPolling();
        refreshDrawQuota();
      }
    } catch {
      /* keep the current view; the next poll or reload will sort it out */
    }
  }

  async function cancelGeneration(generationId, button, labelEl) {
    const current = draw.current;
    if (!current || current.id !== generationId) return;
    if (!isActiveStatus(current.status)) return;
    if (button) {
      if (button.disabled) return;
      button.disabled = true;
      button.classList.add('is-busy');
      button.setAttribute('aria-busy', 'true');
    }
    if (labelEl) labelEl.textContent = '正在取消';

    try {
      await api(`/api/generations/${encodeURIComponent(generationId)}/cancel`, {
        method: 'POST',
      });
      if (draw.current && draw.current.id === generationId) {
        stopPolling();
        draw.current = {
          ...draw.current,
          status: 'failed',
          error: 'cancelled by user',
          finished_at: Math.floor(Date.now() / 1000),
        };
        draw.renderedKey = '';
        renderStage();
        updateSubmitAvailability();
      }
      toast('已取消生成，额度已退回');
      announce('生成已取消，额度已经退回。');
      refreshDrawQuota();
    } catch (error) {
      const rearm = () => {
        if (!button) return;
        button.disabled = false;
        button.classList.remove('is-busy');
        button.removeAttribute('aria-busy');
        if (labelEl) labelEl.textContent = '取消生成';
      };
      if (error.status === 409) {
        toast('这次生成已经结束了');
        rearm();
        await refreshCurrentGeneration(generationId);
        return;
      }
      toast(drawErrorMessage(error, '取消没有完成，请稍后再试。'));
      rearm();
    }
  }

  /* ---- Polling ----------------------------------------------- */

  function stopPolling() {
    if (draw.pollTimer) {
      window.clearTimeout(draw.pollTimer);
      draw.pollTimer = 0;
    }
  }

  function startPolling(delay) {
    stopPolling();
    draw.pollTimer = window.setTimeout(pollGeneration, delay || 0);
  }

  async function pollGeneration() {
    draw.pollTimer = 0;
    const generation = draw.current;
    if (!generation || !state.user) {
      stopPolling();
      return;
    }
    const id = generation.id;
    try {
      const fresh = await api(`/api/generations/${encodeURIComponent(id)}`);
      if (!draw.current || draw.current.id !== id) return;
      const previousStatus = draw.current.status;
      draw.current = fresh;
      renderStage();
      updateSubmitAvailability();

      if (fresh.status === 'succeeded' || fresh.status === 'failed') {
        stopPolling();
        refreshDrawQuota();
        if (fresh.status === 'succeeded' && previousStatus !== 'succeeded') {
          toast('作品已经生成');
          announce('生成完成，结果已经可以查看。');
        } else if (fresh.status === 'failed' && previousStatus !== 'failed') {
          if (fresh.error === 'cancelled by user') {
            toast('已取消生成，额度已退回');
            announce('生成已取消，额度已经退回。');
          } else {
            toast('这次生成没有完成');
          }
        }
      } else {
        draw.pollTimer = window.setTimeout(pollGeneration, 2000);
      }
    } catch (error) {
      if (error.status === 404 || error.status === 403) {
        stopPolling();
        draw.current = null;
        draw.renderedKey = '';
        draw.saved = new Set();
        draw.shared = new Set();
        draw.savedGroup = false;
        draw.sharedGroup = false;
        storeGenerationId('');
        renderStage();
        updateSubmitAvailability();
        if (error.status === 404) toast('上次的生成记录已经不在了');
        return;
      }
      if (error.status === 401) return;
      draw.pollTimer = window.setTimeout(pollGeneration, 2500);
    }
  }

  function restoreLastGeneration() {
    const id = storedGenerationId();
    if (!id || draw.loadingId) return;
    const ownerId = state.user && state.user.id;
    draw.loadingId = id;
    api(`/api/generations/${encodeURIComponent(id)}`)
      .then(async (generation) => {
        if (!draw.els.stageBody || !draw.els.stageBody.isConnected) return;
        loadDrawIndexes(generation.id);
        if (generation.status === 'succeeded' && generation.results.length) {
          const usage = await fetchGenerationUsage(generation);
          if (!state.user || state.user.id !== ownerId) return;
          if (draw.current && draw.current.id !== generation.id) return;
          if (!draw.els.stageBody || !draw.els.stageBody.isConnected) return;
          applyGenerationUsage(generation, usage);
        }
        draw.current = generation;
        draw.renderedKey = '';
        renderStage();
        updateSubmitAvailability();
        if (isActiveStatus(generation.status)) startPolling(0);
      })
      .catch((error) => {
        if (error.status === 404 || error.status === 403) storeGenerationId('');
      })
      .finally(() => {
        draw.loadingId = '';
      });
  }

  /* ---- Downloads + lightbox ---------------------------------- */

  function promptSlug(value, maxLength = 24) {
    const cleaned = String(value || '')
      .replace(/[\u0000-\u001f<>:"/\\|?*]/g, ' ')
      .replace(/\s+/g, '-')
      .replace(/^[.\-]+|[.\-]+$/g, '');
    return Array.from(cleaned).slice(0, maxLength).join('');
  }

  function downloadFilename(generation, index) {
    const slug = promptSlug(generation.prompt);
    const shortId = String(generation.id || 'image').slice(0, 8);
    const base = slug ? `laoyuan-${slug}` : `laoyuan-${shortId}`;
    return `${base}-${pad2(index + 1)}.png`;
  }

  async function downloadUrl(url, filename, toastMessage) {
    if (!url) return;
    try {
      const response = await fetch(url, { credentials: 'same-origin' });
      if (!response.ok) throw new Error('download failed');
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = filename;
      link.rel = 'noopener';
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
      toast(toastMessage || '已开始下载');
    } catch {
      toast('下载没有开始，请稍后再试。');
    }
  }

  function downloadResult(generation, index) {
    const result = generation.results[index];
    if (!result) return;
    downloadUrl(result.url, downloadFilename(generation, index));
  }

  function buildLightboxAction(action, extraClass) {
    const button = el(
      'button',
      `lb-action${action.tone ? ` lb-action--${action.tone}` : ''}${
        extraClass ? ` ${extraClass}` : ''
      }`,
    );
    button.type = 'button';
    if (action.icon) button.append(collectionIcon(action.icon));
    const labelEl = el('span', 'lb-action-label', action.label);
    button.append(labelEl);
    if (action.confirmLabel) {
      armResultAction(button, labelEl, action.label, action.confirmLabel, () =>
        action.onClick(button, labelEl),
      );
    } else {
      button.addEventListener('click', () => action.onClick(button, labelEl));
    }
    return button;
  }

  function renderLightbox() {
    if (!lightboxView || !els.lightboxImage) return;
    const items = lightboxView.items || [];
    if (!items.length) return;
    const index = Math.max(0, Math.min(lightboxView.index, items.length - 1));
    lightboxView.index = index;
    const item = items[index];
    if (!item || !item.url) return;
    const total = items.length;
    const view = lightboxView;

    els.lightboxImage.src = item.url;
    els.lightboxImage.alt =
      item.alt || (view.alt ? view.alt(item, index, total) : '');
    els.lightboxCaption.textContent = view.caption
      ? view.caption(item, index, total)
      : '';
    if (els.lightboxCounter) {
      els.lightboxCounter.textContent = `${pad2(index + 1)} / ${pad2(total)}`;
    }
    if (els.lightboxHint) {
      els.lightboxHint.textContent = total > 1 ? 'Esc 关闭 · ← → 切换' : 'Esc 关闭';
    }
    if (els.lightboxPrev) els.lightboxPrev.hidden = total < 2;
    if (els.lightboxNext) els.lightboxNext.hidden = total < 2;

    lightboxTarget = view.download ? view.download(item, index) : null;

    const detail = view.detail ? view.detail(item, index, total) : null;
    const hasDetail = Boolean(detail);
    if (els.lightboxDownload) {
      els.lightboxDownload.hidden = !lightboxTarget || hasDetail;
    }
    if (els.lightboxFrame) els.lightboxFrame.classList.toggle('is-detail', hasDetail);
    if (!els.lightboxDetail) return;

    els.lightboxDetail.hidden = !hasDetail;
    if (!hasDetail) {
      els.lightboxPrompt.textContent = '';
      els.lightboxFacts.replaceChildren();
      els.lightboxActions.replaceChildren();
      if (els.lightboxMobileCta) {
        els.lightboxMobileCta.replaceChildren();
        els.lightboxMobileCta.hidden = true;
      }
      return;
    }

    els.lightboxDetailKicker.textContent = detail.kicker || '';
    els.lightboxPrompt.textContent = detail.prompt || '';
    els.lightboxPrompt.hidden = !detail.prompt;

    els.lightboxFacts.replaceChildren();
    for (const fact of detail.facts || []) {
      const [label, value] = fact;
      if (value === null || value === undefined || value === '') continue;
      els.lightboxFacts.append(el('dt', null, label), el('dd', null, String(value)));
    }
    els.lightboxFacts.hidden = !els.lightboxFacts.childElementCount;

    els.lightboxActions.replaceChildren();
    for (const action of detail.actions || []) {
      els.lightboxActions.append(buildLightboxAction(action));
    }
    els.lightboxActions.hidden = !els.lightboxActions.childElementCount;

    if (els.lightboxMobileCta) {
      els.lightboxMobileCta.replaceChildren();
      const primary = (detail.actions || []).find(
        (action) => action.tone === 'primary',
      );
      if (primary) {
        els.lightboxMobileCta.append(
          buildLightboxAction(primary, 'lb-action--mobile'),
        );
        els.lightboxMobileCta.hidden = false;
      } else {
        els.lightboxMobileCta.hidden = true;
      }
    }
  }

  function openLightboxView(view) {
    if (!els.lightbox || !view || !view.items || !view.items.length) return;
    lightboxView = {
      ...view,
      index: Number.isInteger(view.index) ? view.index : 0,
    };
    lightboxReturnFocus = document.activeElement;
    renderLightbox();
    els.lightbox.hidden = false;
    document.body.classList.add('lightbox-open');
    els.lightboxClose.focus({ preventScroll: true });
  }

  function stepLightbox(delta) {
    if (!lightboxView) return;
    const total = (lightboxView.items || []).length;
    if (total < 2) return;
    lightboxView.index = (lightboxView.index + delta + total) % total;
    renderLightbox();
  }

  function openLightbox(generation, index) {
    if (!generation) return;
    const results = generation.results || [];
    if (!results[index]) return;
    const promptText = String(generation.prompt || '');
    openLightboxView({
      items: results.map((result, i) => ({
        url: result.url,
        alt: `${promptText.slice(0, 60)} · 第 ${i + 1} 张`,
      })),
      index,
      caption: (item, i) => `${promptText.slice(0, 110)} · 第 ${i + 1} 张`,
      download: (item, i) => ({
        url: item.url,
        filename: downloadFilename(generation, i),
      }),
      detail: (item, i) => ({
        kicker: 'RESULT · 生成结果',
        prompt: promptText || '未填写提示词',
        facts: [
          ['模型', modelLabel(generation.model)],
          ['尺寸', displaySize(generation.size)],
          [
            '分辨率',
            generation.resolution && generation.resolution !== 'auto'
              ? generation.resolution
              : '自动',
          ],
          ['质量', qualityLabel(generation.quality || 'auto')],
          ['第几张', `${i + 1} / ${results.length}`],
        ],
        actions: [
          {
            label: '用作参考',
            icon: 'reference',
            onClick: (button) => useImageAsReference(item.url, generation.id, button),
          },
          {
            label: '下载原图',
            icon: 'download',
            tone: 'primary',
            onClick: () => downloadUrl(item.url, downloadFilename(generation, i)),
          },
        ],
      }),
    });
  }

  function closeLightbox() {
    if (!els.lightbox || els.lightbox.hidden) return;
    els.lightbox.hidden = true;
    els.lightboxImage.src = '';
    els.lightboxCaption.textContent = '';
    if (els.lightboxCounter) els.lightboxCounter.textContent = '';
    if (els.lightboxPrev) els.lightboxPrev.hidden = true;
    if (els.lightboxNext) els.lightboxNext.hidden = true;
    if (els.lightboxFrame) els.lightboxFrame.classList.remove('is-detail');
    if (els.lightboxDetail) els.lightboxDetail.hidden = true;
    if (els.lightboxDetailKicker) els.lightboxDetailKicker.textContent = '';
    if (els.lightboxPrompt) {
      els.lightboxPrompt.textContent = '';
      els.lightboxPrompt.hidden = false;
    }
    if (els.lightboxFacts) els.lightboxFacts.replaceChildren();
    if (els.lightboxActions) els.lightboxActions.replaceChildren();
    if (els.lightboxMobileCta) {
      els.lightboxMobileCta.replaceChildren();
      els.lightboxMobileCta.hidden = true;
    }
    if (els.lightboxDownload) els.lightboxDownload.hidden = false;
    lightboxView = null;
    lightboxTarget = null;
    document.body.classList.remove('lightbox-open');
    if (lightboxReturnFocus && lightboxReturnFocus.isConnected) {
      lightboxReturnFocus.focus({ preventScroll: true });
    }
    lightboxReturnFocus = null;
  }

  /* ---- View entry -------------------------------------------- */

  function renderPrefillNotice() {
    const note = draw.els.prefillNote;
    if (!note) return;
    if (!draw.prefillNotice) {
      note.hidden = true;
      return;
    }
    if (draw.els.prefillText) draw.els.prefillText.textContent = draw.prefillNotice;
    note.hidden = false;
  }

  function renderDrawView(body) {
    draw.els = {};
    draw.renderedKey = '';
    if (
      draw.current &&
      state.user &&
      draw.current.user_id &&
      draw.current.user_id !== state.user.id
    ) {
      resetDrawForNewUser();
    }

    const layout = el('div', 'draw-layout');
    layout.append(buildComposer(), buildStageShell());
    body.append(layout);
    renderPrefillNotice();

    if (draw.prefill) {
      draw.prefill = false;
      layout.classList.add('is-prefilled');
      window.setTimeout(() => layout.classList.remove('is-prefilled'), 2400);
    }

    updateDrawQuota();
    renderStage();
    updateSubmitAvailability();
    refreshDrawQuota();

    if (draw.current) {
      if (isActiveStatus(draw.current.status)) startPolling(2000);
      else syncDrawUsage(draw.current);
    } else {
      restoreLastGeneration();
    }
  }

  customViews.set('/draw', renderDrawView);

  function prefillDraw(params = {}) {
    if (!state.user) return false;
    const values = draw.values;
    const applied = [];
    const kept = [];

    if (typeof params.prompt === 'string') {
      values.prompt = params.prompt.slice(0, 2000);
      applied.push('提示词');
      if (params.prompt.length > 2000) {
        kept.push('提示词超过 2000 字，已截断');
      }
    }

    if (params.model) {
      if (catalogHasModel(params.model)) {
        values.model = params.model;
        applied.push('模型');
      } else {
        kept.push(`模型「${modelLabel(params.model)}」当前不可用`);
      }
    }

    if (params.size) {
      if (DRAW_SIZES.some(([value]) => value === params.size)) {
        values.size = params.size;
        applied.push('尺寸');
      } else {
        kept.push(`尺寸 ${params.size} 当前不可用`);
      }
    }

    if (params.resolution) {
      if (DRAW_RESOLUTIONS.some(([value]) => value === params.resolution)) {
        values.resolution = params.resolution;
        applied.push('分辨率');
      } else {
        kept.push(`分辨率 ${params.resolution} 当前不可用`);
      }
    }

    if (params.quality) {
      if (DRAW_QUALITIES.some(([value]) => value === params.quality)) {
        values.quality = params.quality;
        applied.push('质量');
      } else {
        kept.push(`质量 ${params.quality} 当前不可用`);
      }
    }

    if (params.n !== undefined && params.n !== null && params.n !== '') {
      const count = Number(params.n);
      if (Number.isInteger(count) && count >= 1 && count <= 4) {
        values.n = count;
        applied.push('张数');
      } else {
        kept.push(`张数 ${params.n} 不在 1–4 之间`);
      }
    }

    const appliedText = applied.length ? applied.join('、') : '可用参数';
    draw.prefillNotice = kept.length
      ? `已填入${appliedText}。${kept.join('；')}，已保留你的设置。`
      : `已填入${appliedText}，可调整后开始生成。`;
    draw.prefill = true;

    closeLightbox();
    if (state.route === '/draw') {
      renderRoute(ROUTE_MAP.get('/draw'));
    } else {
      setHash('/draw', false);
      onHashChange();
    }
    window.scrollTo(0, 0);
    window.requestAnimationFrame(() => {
      const composer = $('.composer');
      if (composer) composer.scrollIntoView({ block: 'start', behavior: 'smooth' });
    });
    return true;
  }

  /* ----------------------------------------------------------
     Shared collection browser — gallery & my creations
     ---------------------------------------------------------- */

  const COLLECTION_PAGE_SIZE = 24;

  const COLLECTION_ERRORS = {
    network_error: '无法连接服务器，请检查网络后重试。',
    'invalid cursor': '翻页状态失效了，请刷新页面重新载入。',
    csrf_failed: '登录状态校验失败，请重新登录。',
    'csrf token missing or invalid': '登录状态校验失败，请重新登录。',
    forbidden: '没有权限进行这个操作。',
    'gallery post not found': '这条分享已经不在了。',
    'creation not found': '这条创作已经不在了。',
  };

  function collectionErrorMessage(error, fallback) {
    if (!error) return fallback || '操作没有完成，请稍后再试。';
    if (error.status === 0) return COLLECTION_ERRORS.network_error;
    return COLLECTION_ERRORS[error.detail] || fallback || '操作没有完成，请稍后再试。';
  }

  function formatStamp(timestamp) {
    const seconds = Number(timestamp);
    if (!Number.isFinite(seconds) || seconds <= 0) return '—';
    const date = new Date(seconds * 1000);
    if (Number.isNaN(date.getTime())) return '—';
    const year = date.getFullYear();
    const month = pad2(date.getMonth() + 1);
    const day = pad2(date.getDate());
    const hour = pad2(date.getHours());
    const minute = pad2(date.getMinutes());
    return `${year}.${month}.${day} ${hour}:${minute}`;
  }

  function formatWhen(timestamp) {
    const seconds = Number(timestamp);
    if (!Number.isFinite(seconds) || seconds <= 0) return '—';
    const ago = Math.max(0, Math.floor(Date.now() / 1000 - seconds));
    if (ago < 60) return '刚刚';
    if (ago < 3600) return `${Math.floor(ago / 60)} 分钟前`;
    if (ago < 86400) return `${Math.floor(ago / 3600)} 小时前`;
    if (ago < 86400 * 30) return `${Math.floor(ago / 86400)} 天前`;
    return formatStamp(seconds).slice(0, 10);
  }

  function modelShort(model) {
    const label = modelLabel(model);
    return label.length > 16 ? `${label.slice(0, 15)}…` : label;
  }

  function daysLabel(days) {
    const value = Math.max(0, Number(days) || 0);
    if (value <= 0) return '今天到期';
    return `剩余 ${value} 天`;
  }

  function displaySize(size) {
    if (!size) return '默认尺寸';
    return String(size).replace(/^(\d+)x(\d+)$/i, '$1 × $2');
  }

  function collectionIcon(name) {
    const span = el('span', 'collection-icon');
    span.setAttribute('aria-hidden', 'true');
    span.innerHTML = DRAW_ICONS[name] || '';
    return span;
  }

  function bindMediaFallback(img, thumb, full, card) {
    let stage = thumb && full && thumb !== full ? 'thumb' : 'full';
    img.dataset.fallbackStage = stage;
    img.addEventListener('error', () => {
      if (stage === 'thumb') {
        stage = 'full';
        img.dataset.fallbackStage = 'full';
        img.src = full;
        return;
      }
      card.classList.add('is-broken');
      img.alt = '图片暂时无法显示';
    });
  }

  function legacyCopy(text) {
    try {
      const area = document.createElement('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.top = '-1000px';
      area.style.opacity = '0';
      document.body.append(area);
      area.select();
      area.setSelectionRange(0, text.length);
      const copied = document.execCommand('copy');
      area.remove();
      return copied;
    } catch {
      return false;
    }
  }

  function selectNodeText(node) {
    if (!node) return;
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    if (!selection) return;
    selection.removeAllRanges();
    selection.addRange(range);
  }

  async function copyPromptText(text, button) {
    const value = String(text || '');
    if (!value.trim()) {
      toast('这条作品没有可复制的提示词。');
      return;
    }
    let copied = false;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(value);
        copied = true;
      } catch {
        copied = false;
      }
    }
    if (!copied) copied = legacyCopy(value);
    if (copied) {
      toast('提示词已复制');
      if (button) {
        button.classList.add('is-copied');
        window.setTimeout(() => button.classList.remove('is-copied'), 1400);
      }
      return;
    }
    selectNodeText(els.lightboxPrompt);
    toast('复制没有成功，已选中提示词，请手动复制。');
  }

  function armArchiveDelete(button, labelEl, hintEl, run) {
    let armed = false;
    let timer = 0;
    const disarm = () => {
      armed = false;
      button.classList.remove('is-confirm');
      labelEl.textContent = '删除';
      hintEl.hidden = true;
    };
    button.addEventListener('click', () => {
      if (!armed) {
        armed = true;
        button.classList.add('is-confirm');
        labelEl.textContent = '确认删除';
        hintEl.hidden = false;
        window.clearTimeout(timer);
        timer = window.setTimeout(disarm, 4000);
        return;
      }
      window.clearTimeout(timer);
      disarm();
      run();
    });
  }

  function buildMediaCard(item, kind, index, handlers) {
    const params = item.params || {};
    const promptText = String(item.prompt || '');
    const title = promptText.slice(0, 48) || '未命名作品';

    const card = el('article', `media-card media-card--${kind}`);
    card.style.setProperty('--i', String(index % 10));
    card.style.setProperty('--ar', aspectFor(params.size));

    const open = el('button', 'media-open');
    open.type = 'button';
    open.setAttribute('aria-label', `查看作品大图：${title}`);

    const mat = el('span', 'media-mat');
    const img = el('img', 'media-img');
    img.src = item.thumb_url || item.url;
    img.alt = title;
    img.loading = index < 4 ? 'eager' : 'lazy';
    img.decoding = 'async';
    bindMediaFallback(img, item.thumb_url, item.url, card);

    const mark = el('span', 'media-mark', modelShort(item.model));
    mark.title = modelLabel(item.model);
    mat.append(img, mark);

    if (kind === 'creations') {
      const days = Math.max(0, Number(item.days_left) || 0);
      const tone = days <= 1 ? ' is-urgent' : days <= 3 ? ' is-warning' : '';
      const pill = el('span', `days-pill${tone}`, daysLabel(days));
      pill.title = `作品将在 ${formatStamp(item.expires_at)} 到期`;
      mat.append(pill);
    }

    const sheen = el('span', 'media-sheen');
    sheen.setAttribute('aria-hidden', 'true');
    mat.append(sheen, el('span', 'media-peek', '查看大图'));
    open.append(mat);
    open.addEventListener('click', handlers.open);
    card.append(open);

    const bodyInfo = el('div', 'media-body');
    const prompt = el(
      'p',
      'media-prompt',
      promptText ? promptText.slice(0, 180) : '未填写提示词',
    );

    if (kind === 'gallery') {
      const meta = el('div', 'media-meta');
      const author = el('span', 'media-author');
      author.append(
        el('span', 'author-badge', initials(item.username || '')),
        el('span', 'author-name', item.username || '成员'),
      );
      meta.append(author, el('span', 'media-when', formatWhen(item.created_at)));
      const galleryActions = el('div', 'media-actions');
      const reference = el('button', 'media-ref');
      reference.type = 'button';
      reference.title = '把这张图加进画图页的参考图';
      reference.append(
        collectionIcon('reference'),
        el('span', 'media-ref-label', '用作参考'),
      );
      reference.addEventListener('click', () =>
        useImageAsReference(item.url, item.id, reference),
      );
      galleryActions.append(reference);
      bodyInfo.append(
        meta,
        prompt,
        el('p', 'media-dims', displaySize(params.size)),
        galleryActions,
      );
    } else {
      const meta = el('div', 'archive-meta');
      meta.append(
        el('span', 'archive-time', formatStamp(item.saved_at)),
        el('span', 'media-dims', displaySize(params.size)),
      );
      const actions = el('div', 'archive-actions');

      const download = el('button', 'archive-act');
      download.type = 'button';
      download.title = '下载原图';
      download.append(collectionIcon('download'), el('span', 'archive-act-label', '下载'));
      download.addEventListener('click', () => {
        downloadUrl(
          item.url,
          `laoyuan-creation-${String(item.id).slice(0, 8)}.png`,
        );
      });

      const remove = el('button', 'archive-act archive-act--danger');
      remove.type = 'button';
      remove.title = '删除这条创作';
      remove.append(collectionIcon('delete'));
      const removeLabel = el('span', 'archive-act-label', '删除');
      remove.append(removeLabel);
      const removeHint = el(
        'span',
        'archive-confirm',
        '再次点击「确认删除」将永久移除',
      );
      removeHint.hidden = true;
      removeHint.setAttribute('role', 'status');
      armArchiveDelete(remove, removeLabel, removeHint, () => {
        handlers.remove(remove, removeLabel);
      });

      actions.append(download, remove, removeHint);
      bodyInfo.append(meta, prompt, actions);
    }

    card.append(bodyInfo);
    return card;
  }

  function renderStreamPage(body, config) {
    const wrap = el('div', `collection collection--${config.kind}`);
    wrap.dataset.kind = config.kind;

    const bar = el('div', 'collection-bar');
    const tally = el('span', 'collection-tally');
    tally.setAttribute('aria-live', 'polite');
    const dot = el('span', 'tally-dot');
    dot.setAttribute('aria-hidden', 'true');
    const tallyText = el('span', 'tally-text', '正在载入');
    tally.append(dot, tallyText);
    bar.append(tally, el('p', 'collection-note', config.note));

    const stream = el('div', 'media-stream');
    const foot = el('div', 'collection-foot');
    const voidBox = el('div', 'void-state');
    voidBox.hidden = true;
    wrap.append(bar, stream, foot, voidBox);
    body.append(wrap);

    const ctx = {
      items: [],
      cards: new Map(),
      cursor: null,
      end: false,
      loading: false,
      requestId: 0,
      stream,
      foot,
      voidBox,
    };

    function updateTally() {
      const count = ctx.items.length;
      if (ctx.loading && count === 0) tallyText.textContent = '正在载入';
      else if (count === 0) tallyText.textContent = '暂无作品';
      else if (ctx.end) tallyText.textContent = `共 ${count} 件${config.unit}`;
      else tallyText.textContent = `已载入 ${count} 件${config.unit}`;
    }

    function buildSkeletons() {
      stream.replaceChildren();
      stream.classList.add('is-skeleton');
      for (let i = 0; i < 8; i += 1) {
        const card = el('article', 'media-card media-card--skel');
        card.style.setProperty('--i', String(i));
        card.style.setProperty('--ar', ['4 / 5', '1 / 1', '3 / 4'][i % 3]);
        const mat = el('span', 'skel-mat');
        const lines = el('span', 'skel-body');
        lines.append(
          el('span', 'skel-line skel-line--wide'),
          el('span', 'skel-line'),
        );
        card.append(mat, lines);
        stream.append(card);
      }
    }

    function footRule() {
      return el('span', 'foot-rule');
    }

    function showFootLoading() {
      foot.hidden = false;
      foot.replaceChildren(footRule());
      const button = el('button', 'load-more is-busy');
      button.type = 'button';
      button.disabled = true;
      button.append(el('span', 'load-spinner'), el('span', null, '正在载入'));
      foot.append(button, footRule());
    }

    function showFootEnd() {
      if (!ctx.items.length) {
        foot.hidden = true;
        foot.replaceChildren();
        return;
      }
      foot.hidden = false;
      foot.replaceChildren(
        el('span', 'foot-end', `END · 已展示全部 ${ctx.items.length} 件`),
      );
    }

    function showFootMore() {
      if (!ctx.items.length) {
        foot.hidden = true;
        return;
      }
      foot.hidden = false;
      foot.replaceChildren(footRule());
      const button = el('button', 'load-more');
      button.type = 'button';
      button.append(el('span', null, '加载更多'));
      button.append(el('span', 'load-more-key', 'MORE'));
      button.addEventListener('click', () => load(false));
      foot.append(button, footRule());
    }

    function showFootError(error) {
      foot.hidden = false;
      const row = el('div', 'foot-error');
      row.append(el('p', null, config.errorMessage(error)));
      const retry = el('button', 'ghost-retry', '重试');
      retry.type = 'button';
      retry.addEventListener('click', () => load(false));
      row.append(retry);
      foot.replaceChildren(row);
    }

    function hideVoid() {
      voidBox.hidden = true;
      stream.hidden = false;
    }

    function showVoid(mode, error) {
      stream.hidden = true;
      stream.replaceChildren();
      stream.classList.remove('is-skeleton');
      foot.hidden = true;
      foot.replaceChildren();
      const content = config.voidContent(mode, error, ctx);
      voidBox.replaceChildren(
        el('span', 'void-mark'),
        el('p', 'void-kicker', content.kicker),
        el('h2', 'void-title', content.title),
        el('p', 'void-note', content.note),
      );
      if (content.actionLabel) {
        const action = el('button', 'btn-primary void-action');
        action.type = 'button';
        action.append(
          el('span', 'btn-label', content.actionLabel),
          el('span', 'btn-arrow', '→'),
        );
        action.addEventListener('click', content.onAction);
        voidBox.append(action);
      }
      voidBox.hidden = false;
      if (mode === 'error') tallyText.textContent = '载入失败';
      else updateTally();
    }

    function appendCard(item, index) {
      const card = config.buildCard(item, index, {
        open: () => config.openItem(item, ctx),
        remove: (button) => config.removeItem(item, ctx, button),
      });
      ctx.cards.set(item.id, card);
      stream.append(card);
    }

    function afterListChange() {
      updateTally();
      if (!ctx.items.length) {
        if (ctx.end) showVoid('empty');
        else load(false);
        return;
      }
      if (ctx.end) showFootEnd();
      else showFootMore();
    }

    async function load(reset) {
      if (ctx.loading) return;
      ctx.loading = true;
      const requestId = ++ctx.requestId;

      if (reset) {
        ctx.items = [];
        ctx.cards.clear();
        ctx.cursor = null;
        ctx.end = false;
        hideVoid();
        buildSkeletons();
        foot.hidden = true;
        foot.replaceChildren();
        updateTally();
      } else {
        showFootLoading();
      }

      const query = new URLSearchParams({ limit: String(COLLECTION_PAGE_SIZE) });
      if (!reset && ctx.cursor) query.set('cursor', ctx.cursor);

      try {
        const data = await api(`${config.endpoint}?${query.toString()}`);
        if (requestId !== ctx.requestId) return;
        ctx.loading = false;
        const items = data && Array.isArray(data.items) ? data.items : [];
        ctx.cursor = data ? data.next_cursor : null;
        ctx.end = !ctx.cursor;

        if (reset) {
          stream.replaceChildren();
          stream.classList.remove('is-skeleton');
        }
        const base = ctx.items.length;
        items.forEach((item, offset) => {
          ctx.items.push(item);
          appendCard(item, base + offset);
        });
        hideVoid();
        updateTally();
        if (!ctx.items.length) showVoid('empty');
        else if (ctx.end) showFootEnd();
        else showFootMore();
      } catch (error) {
        if (requestId !== ctx.requestId) return;
        ctx.loading = false;
        if (error.status === 401) return;
        if (reset || !ctx.items.length) {
          showVoid('error', error);
        } else {
          updateTally();
          showFootError(error);
        }
      }
    }

    ctx.removeItemLocal = (item) => {
      ctx.items = ctx.items.filter((entry) => entry.id !== item.id);
      const card = ctx.cards.get(item.id);
      if (card) card.remove();
      ctx.cards.delete(item.id);
      afterListChange();
    };
    ctx.reload = () => load(true);

    load(true);
    return ctx;
  }

  /* ---- Gallery ---------------------------------------------- */

  async function removeGalleryPost(item, ctx, button) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
      await api(`/api/gallery/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
      closeLightbox();
      ctx.removeItemLocal(item);
      toast('已取消分享');
    } catch (error) {
      if (button) button.disabled = false;
      toast(collectionErrorMessage(error, '取消分享没有完成，请稍后再试。'));
    }
  }

  async function hideGalleryPost(item, ctx, button) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
      await api(`/api/admin/gallery/${encodeURIComponent(item.id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ status: 'hidden' }),
      });
      closeLightbox();
      ctx.removeItemLocal(item);
      toast('已下架这条分享，可在管理页恢复');
    } catch (error) {
      if (button) button.disabled = false;
      toast(collectionErrorMessage(error, '下架没有完成，请稍后再试。'));
    }
  }

  function openGalleryItem(item, ctx) {
    const params = item.params || {};
    const isOwner = Boolean(state.user && item.user_id === state.user.id);
    const canHide = isAdmin() && !isOwner;
    const promptText = String(item.prompt || '');
    openLightboxView({
      items: [{ url: item.url, alt: promptText.slice(0, 60) || '画廊作品' }],
      index: 0,
      caption: () => `${item.username || '成员'} · ${formatWhen(item.created_at)}`,
      download: () => ({
        url: item.url,
        filename: `laoyuan-gallery-${String(item.id).slice(0, 8)}.png`,
      }),
      detail: () => ({
        kicker: 'GALLERY · 公开作品',
        prompt: promptText || '未填写提示词',
        facts: [
          ['作者', item.username || '成员'],
          ['模型', modelLabel(item.model)],
          ['尺寸', displaySize(params.size)],
          ['分辨率', params.resolution || '自动'],
          ['质量', qualityLabel(params.quality)],
          ['张数', `${Number(params.n) || 1}`],
          ['分享时间', formatStamp(item.created_at)],
        ],
        actions: [
          {
            label: '复制提示词',
            icon: 'copy',
            onClick: (button) => copyPromptText(promptText, button),
          },
          {
            label: '用作参考',
            icon: 'reference',
            onClick: (button) => useImageAsReference(item.url, item.id, button),
          },
          {
            label: '同款生成',
            icon: 'spark',
            tone: 'primary',
            onClick: () =>
              prefillDraw({
                prompt: promptText,
                model: item.model,
                size: params.size,
                resolution: params.resolution,
                quality: params.quality,
                n: params.n,
              }),
          },
          {
            label: '下载原图',
            icon: 'download',
            onClick: () =>
              downloadUrl(
                item.url,
                `laoyuan-gallery-${String(item.id).slice(0, 8)}.png`,
              ),
          },
          ...(isOwner
            ? [
                {
                  label: '取消分享',
                  icon: 'delete',
                  tone: 'danger',
                  confirmLabel: '确认取消分享',
                  onClick: (button) => removeGalleryPost(item, ctx, button),
                },
              ]
            : canHide
              ? [
                  {
                    label: '下架这条分享',
                    icon: 'hide',
                    confirmLabel: '确认下架',
                    onClick: (button) => hideGalleryPost(item, ctx, button),
                  },
                ]
              : []),
        ],
      }),
    });
  }

  function renderGalleryView(body) {
    renderStreamPage(body, {
      kind: 'gallery',
      endpoint: '/api/gallery',
      unit: '作品',
      note: '按分享时间排列 · 最新在前',
      buildCard: (item, index, handlers) => buildMediaCard(item, 'gallery', index, handlers),
      openItem: openGalleryItem,
      removeItem: removeGalleryPost,
      errorMessage: (error) =>
        collectionErrorMessage(error, '加载更多没有完成，请稍后再试。'),
      voidContent: (mode, error, ctx) =>
        mode === 'error'
          ? {
              kicker: 'GALLERY OFFLINE',
              title: '画廊暂时没能载入',
              note: collectionErrorMessage(error, '请稍后再试，或刷新页面。'),
              actionLabel: '再试一次',
              onAction: () => ctx.reload(),
            }
          : {
              kicker: 'NOTHING PUBLISHED YET',
              title: '画廊还空着',
              note: '等你把第一件满意的作品分享出来，这里就会有光。',
              actionLabel: '去画图',
              onAction: () => {
                setHash('/draw', false);
                onHashChange();
              },
            },
    });
  }

  /* ---- My creations ----------------------------------------- */

  async function removeCreation(item, ctx, button) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
      await api(`/api/creations/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
      closeLightbox();
      ctx.removeItemLocal(item);
      toast('已删除这条创作');
    } catch (error) {
      if (button) button.disabled = false;
      toast(collectionErrorMessage(error, '删除没有完成，请稍后再试。'));
    }
  }

  function openCreationItem(item, ctx) {
    const params = item.params || {};
    const promptText = String(item.prompt || '');
    const filename = `laoyuan-creation-${String(item.id).slice(0, 8)}.png`;
    openLightboxView({
      items: [{ url: item.url, alt: promptText.slice(0, 60) || '我的创作' }],
      index: 0,
      caption: () =>
        `${formatStamp(item.saved_at)} 保存 · ${daysLabel(item.days_left)}`,
      download: () => ({ url: item.url, filename }),
      detail: () => ({
        kicker: 'ARCHIVE · 我的创作',
        prompt: promptText || '未填写提示词',
        facts: [
          ['保存时间', formatStamp(item.saved_at)],
          ['剩余天数', daysLabel(item.days_left)],
          ['模型', modelLabel(item.model)],
          ['尺寸', params.size || '默认'],
          ['分辨率', params.resolution || '自动'],
          ['质量', qualityLabel(params.quality)],
        ],
        actions: [
          {
            label: '下载原图',
            icon: 'download',
            tone: 'primary',
            onClick: () => downloadUrl(item.url, filename),
          },
          {
            label: '删除这条创作',
            icon: 'delete',
            tone: 'danger',
            confirmLabel: '确认删除',
            onClick: (button) => removeCreation(item, ctx, button),
          },
        ],
      }),
    });
  }

  function renderCreationsView(body) {
    renderStreamPage(body, {
      kind: 'creations',
      endpoint: '/api/creations',
      unit: '作品',
      note: '保存后保留 7 天 · 到期自动清理',
      buildCard: (item, index, handlers) =>
        buildMediaCard(item, 'creations', index, handlers),
      openItem: openCreationItem,
      removeItem: removeCreation,
      errorMessage: (error) =>
        collectionErrorMessage(error, '加载更多没有完成，请稍后再试。'),
      voidContent: (mode, error, ctx) =>
        mode === 'error'
          ? {
              kicker: 'ARCHIVE OFFLINE',
              title: '你的创作没能载入',
              note: collectionErrorMessage(error, '请稍后再试，或刷新页面。'),
              actionLabel: '再试一次',
              onAction: () => ctx.reload(),
            }
          : {
              kicker: 'NO WORKS SAVED YET',
              title: '还没有保存的作品',
              note: '在生成结果里点一下保存，作品就会在这里保留 7 天。',
              actionLabel: '去画图',
              onAction: () => {
                setHash('/draw', false);
                onHashChange();
              },
            },
    });
  }

  /* ----------------------------------------------------------
     Admin console — accounts, quota and gallery moderation
     ---------------------------------------------------------- */

  const ADMIN_ERRORS = {
    network_error: '无法连接服务器，请检查网络后重试。',
    invalid_input: '填写的信息格式不正确，请检查后重试。',
    'invalid username': '用户名需要 3–32 位，不能包含空格。',
    'username already exists': '这个用户名已经被占用，请换一个。',
    'password too short': '密码至少需要 8 位。',
    'invalid daily_image_limit': '每日额度需要是 0 或更大的整数。',
    'invalid role': '角色设置不正确。',
    'invalid status': '账号状态设置不正确。',
    'user not found': '这个成员已经不在了，列表可能已过期。',
    'cannot disable self': '不能停用当前登录的管理员账号。',
    'cannot delete self': '不能删除当前登录的管理员账号。',
    'cannot demote self': '不能更改自己的管理员角色。',
    'at least one active admin required': '系统需要至少保留一个启用中的管理员。',
    'gallery post not found': '这条分享已经不在了。',
    'at least one model required': '至少需要启用一个模型。',
    'model not supported by MCP': '这个模型当前不被上游 MCP 支持，请刷新后重试。',
    'default model must be enabled': '默认模型必须在已启用的模型里。',
    'generation service unavailable': '生成服务暂时不可用，请稍后再试。',
    forbidden: '没有权限进行这个操作。',
  };

  const ADMIN_ICONS = {
    refresh:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12a7 7 0 1 1-2.1-5"></path><path d="M19 4.5V9h-4.5"></path></svg>',
    plus:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M12 6v12M6 12h12"></path></svg>',
    key:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="3.4"></circle><path d="M10.6 10.6 19 19"></path><path d="M16 16l2-2M13.6 13.6l1.6-1.6"></path></svg>',
    gauge:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 17.5a8 8 0 1 1 15 0"></path><path d="M12 12.5l3-3"></path><circle cx="12" cy="12.5" r="1"></circle></svg>',
    power:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v8"></path><path d="M7.5 6.7a7 7 0 1 0 9 0"></path></svg>',
    trash:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 7.5h14"></path><path d="M9.5 7.5V5h5v2.5"></path><path d="M7 7.5l.8 11h8.4l.8-11"></path><path d="M10.5 11v4.5M13.5 11v4.5"></path></svg>',
    eye:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 12s3-6.5 8.5-6.5S20.5 12 20.5 12s-3 6.5-8.5 6.5S3.5 12 3.5 12Z"></path><circle cx="12" cy="12" r="2.4"></circle></svg>',
    eyeOff:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 12s3-6.5 8.5-6.5S20.5 12 20.5 12s-3 6.5-8.5 6.5S3.5 12 3.5 12Z"></path><path d="M4 20 20 4"></path></svg>',
    copy:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="8.5" y="8.5" width="11" height="11" rx="2"></rect><path d="M15.5 8.5v-2a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2"></path></svg>',
    check:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.3 4.3L19 7.5"></path></svg>',
    close:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"></path></svg>',
  };

  const ADMIN_FILTERS = [
    ['all', '全部'],
    ['published', '已发布'],
    ['hidden', '已隐藏'],
  ];

  let adminDialog = null;
  let adminDialogSeq = 0;
  let adminCtx = null;

  function adminErrorMessage(error, fallback) {
    if (!error) return fallback || '操作没有完成，请稍后再试。';
    if (error.status === 0) return ADMIN_ERRORS.network_error;
    return (
      ADMIN_ERRORS[error.detail] ||
      fallback ||
      '操作没有完成，请稍后再试。'
    );
  }

  function adminIcon(name) {
    const span = el('span', 'admin-icon');
    span.setAttribute('aria-hidden', 'true');
    span.innerHTML = ADMIN_ICONS[name] || '';
    return span;
  }

  function adminBadge(text, tone) {
    return el('span', `admin-badge admin-badge--${tone || 'muted'}`, text);
  }

  function adminButton(label, options = {}) {
    const { icon = '', tone = '', size = '', title = '', onClick = null } = options;
    const button = el(
      'button',
      `admin-btn${tone ? ` admin-btn--${tone}` : ''}${
        size === 'sm' ? ' admin-btn--sm' : ''
      }`,
    );
    button.type = 'button';
    if (title) button.title = title;
    if (icon) button.append(adminIcon(icon));
    button.append(el('span', 'admin-btn-label btn-label', label));
    if (onClick) button.addEventListener('click', () => onClick(button));
    return button;
  }

  function adminTip(button, text) {
    const wrap = el('span', 'admin-btn-tip');
    wrap.title = text;
    wrap.append(button);
    return wrap;
  }

  function adminIconButton(label, icon, onClick) {
    const button = el('button', 'admin-btn admin-btn--icon');
    button.type = 'button';
    button.title = label;
    button.setAttribute('aria-label', label);
    button.append(adminIcon(icon));
    button.addEventListener('click', () => onClick(button));
    return button;
  }

  function adminLoading(message) {
    const box = el('div', 'admin-loading');
    box.append(el('span', 'admin-loading-dot'), el('span', null, message));
    return box;
  }

  function adminVoid(title, note, options = {}) {
    const box = el('div', 'admin-void');
    box.append(
      el('p', 'admin-void-kicker', options.kicker || 'EMPTY'),
      el('h3', 'admin-void-title', title),
      el('p', 'admin-void-note', note),
    );
    if (options.actionLabel) {
      const action = adminButton(options.actionLabel, {
        tone: 'primary',
        size: 'sm',
        icon: options.actionIcon || '',
        onClick: options.onAction,
      });
      box.append(action);
    }
    return box;
  }

  function formatBytes(bytes) {
    const value = Math.max(0, Number(bytes) || 0);
    if (!value) return '0 MB';
    const gb = value / 1024 ** 3;
    if (gb >= 1) {
      return `${gb >= 10 ? Math.round(gb) : gb.toFixed(1)} GB`;
    }
    const mb = value / 1024 ** 2;
    if (mb >= 1) return `${mb >= 10 ? Math.round(mb) : mb.toFixed(1)} MB`;
    return `${Math.max(1, Math.round(value / 1024))} KB`;
  }

  function compactDate(timestamp) {
    const stamp = formatStamp(timestamp);
    return stamp === '—' ? '—' : stamp.slice(0, 10);
  }

  function randomPassword(length = 14) {
    const upper = 'ABCDEFGHJKLMNPQRSTUVWXYZ';
    const lower = 'abcdefghijkmnopqrstuvwxyz';
    const digits = '23456789';
    const all = upper + lower + digits;
    const pick = (max) => {
      if (window.crypto && window.crypto.getRandomValues) {
        const buffer = new Uint32Array(1);
        window.crypto.getRandomValues(buffer);
        return buffer[0] % max;
      }
      return Math.floor(Math.random() * max);
    };
    const chars = [
      upper[pick(upper.length)],
      lower[pick(lower.length)],
      digits[pick(digits.length)],
    ];
    while (chars.length < length) chars.push(all[pick(all.length)]);
    for (let i = chars.length - 1; i > 0; i -= 1) {
      const j = pick(i + 1);
      [chars[i], chars[j]] = [chars[j], chars[i]];
    }
    return chars.join('');
  }

  async function copyAdminSecret(value, button) {
    const text = String(value || '');
    if (!text) return;
    let copied = false;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch {
        copied = false;
      }
    }
    if (!copied) copied = legacyCopy(text);
    if (copied) {
      toast('已复制到剪贴板');
      if (button) {
        button.classList.add('is-copied');
        window.setTimeout(() => button.classList.remove('is-copied'), 1400);
      }
    } else {
      toast('复制没有成功，请手动选中后复制。');
    }
  }

  /* ---- Dialog shell ------------------------------------------ */

  function closeAdminDialog() {
    if (adminDialog) adminDialog.close();
  }

  function openAdminDialog(options = {}) {
    closeAdminDialog();
    const {
      kicker = '',
      title = '',
      subtitle = '',
      content = null,
      wide = false,
      initialFocus = null,
    } = options;

    adminDialogSeq += 1;
    const titleId = `adminDialogTitle${adminDialogSeq}`;
    const overlay = el('div', 'admin-dialog');
    const panel = el(
      'div',
      `admin-dialog-panel${wide ? ' admin-dialog-panel--wide' : ''}`,
    );
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-labelledby', titleId);

    const head = el('header', 'admin-dialog-head');
    if (kicker) head.append(el('p', 'eyebrow', kicker));
    const heading = el('h2', 'admin-dialog-title', title);
    heading.id = titleId;
    head.append(heading);
    if (subtitle) head.append(el('p', 'admin-dialog-subtitle', subtitle));

    const closeBtn = adminIconButton('关闭', 'close', () => dialog.close());
    closeBtn.classList.add('admin-dialog-close');

    const body = el('div', 'admin-dialog-body');
    if (content) body.append(content);
    panel.append(head, closeBtn, body);

    const previous = document.activeElement;
    let closed = false;

    const onKey = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        dialog.close();
      }
    };

    const dialog = {
      overlay,
      panel,
      body,
      close() {
        if (closed) return;
        closed = true;
        document.removeEventListener('keydown', onKey, true);
        overlay.remove();
        document.body.classList.remove('admin-dialog-open');
        if (adminDialog === dialog) adminDialog = null;
        if (previous && previous.isConnected) {
          previous.focus({ preventScroll: true });
        }
      },
    };

    overlay.addEventListener('click', (event) => {
      if (event.target === overlay) dialog.close();
    });
    document.addEventListener('keydown', onKey, true);
    document.body.classList.add('admin-dialog-open');
    overlay.append(panel);
    document.body.append(overlay);
    adminDialog = dialog;

    window.requestAnimationFrame(() => {
      const target =
        initialFocus ||
        panel.querySelector('input, textarea, select, button:not(.admin-dialog-close)') ||
        panel;
      if (target && target.focus) target.focus({ preventScroll: true });
      if (target && target.select && target.tagName === 'INPUT') target.select();
    });

    return dialog;
  }

  /* ---- Stats ------------------------------------------------- */

  function buildAdminStatSkeleton() {
    const wrap = el('div', 'admin-stats admin-stats--skel');
    for (let i = 0; i < 5; i += 1) {
      const card = el('div', 'admin-stat admin-stat--skel');
      card.style.setProperty('--i', String(i));
      card.append(
        el('span', 'skel-line skel-line--wide'),
        el('span', 'skel-line'),
        el('span', 'skel-line skel-line--short'),
      );
      wrap.append(card);
    }
    return wrap;
  }

  function buildAdminStatCard(spec, index) {
    const card = el(
      'article',
      `admin-stat${spec.className ? ` ${spec.className}` : ''}${
        spec.tone ? ` admin-stat--${spec.tone}` : ''
      }`,
    );
    card.style.setProperty('--i', String(index));
    card.append(el('p', 'admin-stat-kicker', spec.kicker));
    if (spec.split) {
      const split = el('div', 'admin-stat-split');
      for (const part of spec.split) {
        const cell = el('div', 'admin-stat-split-cell');
        cell.append(
          el('strong', 'admin-stat-split-value', String(part.value)),
          el('span', 'admin-stat-split-label', part.label),
        );
        split.append(cell);
      }
      card.append(split);
    } else {
      const line = el('p', 'admin-stat-value-line');
      line.append(el('strong', 'admin-stat-value', String(spec.value)));
      if (spec.suffix) line.append(el('span', 'admin-stat-suffix', spec.suffix));
      card.append(line);
    }
    if (spec.sub) card.append(el('p', 'admin-stat-sub', spec.sub));
    return card;
  }

  function renderAdminStats(ctx) {
    if (!ctx.dom.stats) return;
    if (ctx.statsError) {
      const alert = el('div', 'admin-stats-alert');
      alert.append(
        el('span', 'admin-stats-alert-mark', '!'),
        el('p', null, adminErrorMessage(ctx.statsError, '统计没有载入。')),
        adminButton('重试', {
          size: 'sm',
          icon: 'refresh',
          onClick: () => loadAdminStats(ctx),
        }),
      );
      ctx.dom.stats.className = 'admin-stats admin-stats--error';
      ctx.dom.stats.replaceChildren(alert);
      return;
    }
    if (!ctx.stats) {
      ctx.dom.stats.replaceChildren(...buildAdminStatSkeleton().childNodes);
      ctx.dom.stats.className = 'admin-stats';
      return;
    }

    const stats = ctx.stats;
    const admins = ctx.users.filter(
      (user) => user.role === 'admin' && user.status !== 'deleted',
    ).length;
    const usersReady = ctx.usersState === 'ready';
    const failed = Number(stats.failed) || 0;
    const queued = Number(stats.queued) || 0;
    const running = Number(stats.running) || 0;
    const selfUser = ctx.users.find(
      (entry) => state.user && entry.id === state.user.id,
    );
    const selfLimitRaw = selfUser
      ? Number(selfUser.daily_image_limit)
      : Number(state.user && state.user.daily_image_limit);
    const selfUsed = selfUser ? Math.max(0, Number(selfUser.used_today) || 0) : 0;
    const cards = [
      {
        kicker: 'ACCOUNTS',
        value: Number(stats.users) || 0,
        suffix: '位成员',
        sub: usersReady ? `${admins} 位管理员` : '账号总数',
      },
      {
        kicker: 'TODAY · IMAGES',
        value: Number(stats.today_images) || 0,
        suffix: '张',
        sub: '今日全部成员累计',
      },
      {
        kicker: 'STORAGE',
        value: formatBytes(stats.storage_bytes),
        suffix: '',
        sub: '创作文件占用',
      },
      {
        kicker: 'FAILED JOBS',
        value: failed,
        suffix: '次',
        tone: failed > 0 ? 'danger' : '',
        sub: failed > 0 ? '需要关注失败记录' : '没有失败任务',
      },
      {
        kicker: 'PIPELINE',
        split: [
          { value: queued, label: '排队中' },
          { value: running, label: '运行中' },
        ],
        tone: queued + running > 0 ? 'active' : '',
        sub: queued + running > 0 ? '生成队列正在工作' : '队列空闲',
        className: 'admin-stat--pipeline',
      },
      {
        kicker: 'MY DAILY QUOTA',
        value: Number.isFinite(selfLimitRaw) ? selfLimitRaw : '—',
        suffix: '张 / 天',
        sub: `今日已用 ${selfUsed} 张`,
        className: 'admin-stat--quota',
      },
    ];

    ctx.dom.stats.className = 'admin-stats';
    ctx.dom.stats.replaceChildren(
      ...cards.map((card, index) => buildAdminStatCard(card, index)),
    );
  }

  async function loadAdminStats(ctx) {
    ctx.statsError = null;
    try {
      const data = await api('/api/admin/stats');
      if (!ctx.alive) return;
      ctx.stats = data || {};
    } catch (error) {
      if (!ctx.alive) return;
      ctx.statsError = error;
    }
    renderAdminStats(ctx);
  }

  /* ---- Users ------------------------------------------------- */

  function adminCell(label, className) {
    const td = el('td', className || '');
    if (label) td.dataset.label = label;
    return td;
  }

  function buildAdminUserRow(ctx, user) {
    const row = el('tr', 'admin-user-row');
    const self = Boolean(state.user && state.user.id === user.id);

    const userCell = adminCell('');
    userCell.classList.add('admin-user-td');
    const avatar = el('span', 'admin-avatar', initials(user.username));
    avatar.setAttribute('aria-hidden', 'true');
    const identity = el('div', 'admin-user-identity');
    const nameLine = el('div', 'admin-user-name-line');
    nameLine.append(el('strong', 'admin-user-name', user.username));
    if (self) nameLine.append(el('span', 'admin-self-tag', '本人'));
    const meta = el('p', 'admin-user-meta');
    meta.append(document.createTextNode(`加入于 ${compactDate(user.created_at)}`));
    if (user.must_change_password) {
      meta.append(el('span', 'admin-user-flag', '待改密'));
    }
    identity.append(nameLine, meta);
    userCell.append(avatar, identity);

    const roleCell = adminCell('角色');
    roleCell.append(
      adminBadge(user.role === 'admin' ? '管理员' : '成员', user.role === 'admin' ? 'accent' : 'muted'),
    );

    const statusCell = adminCell('状态');
    statusCell.append(
      adminBadge(user.status === 'active' ? '正常' : '已停用', user.status === 'active' ? 'ok' : 'danger'),
    );

    const usageCell = adminCell('今日用量');
    const used = Math.max(0, Number(user.used_today) || 0);
    const limit = Math.max(0, Number(user.daily_image_limit) || 0);
    const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
    const tone = limit > 0 && used >= limit ? ' is-full' : pct >= 80 ? ' is-high' : '';
    const usage = el('div', `admin-usage${tone}`);
    const usageLine = el('div', 'admin-usage-line');
    usageLine.append(
      el('strong', 'admin-usage-value', String(used)),
      el('span', 'admin-usage-unit', '张已用'),
    );
    usage.append(usageLine);
    const meter = el('div', 'admin-meter');
    meter.setAttribute('role', 'progressbar');
    meter.setAttribute('aria-label', `${user.username} 今日已用 ${used} 张`);
    meter.setAttribute('aria-valuemin', '0');
    meter.setAttribute('aria-valuemax', String(Math.max(limit, used)));
    meter.setAttribute('aria-valuenow', String(used));
    const fill = el('span', 'admin-meter-fill');
    fill.style.setProperty('--pct', `${pct}%`);
    meter.append(fill);
    usage.append(meter);
    usageCell.append(usage);

    const limitCell = adminCell('每日额度');
    const limitLine = el('p', 'admin-limit-line');
    limitLine.append(
      el('strong', 'admin-limit-value', String(limit)),
      el('span', 'admin-limit-unit', '张 / 天'),
    );
    limitCell.append(limitLine);
    if (limit === 0) limitCell.append(el('span', 'admin-limit-note', '当天不可生成'));

    const loginCell = adminCell('最近登录');
    loginCell.append(
      el('span', 'admin-login-time', user.last_login_at ? formatWhen(user.last_login_at) : '从未登录'),
    );
    if (user.last_login_at) loginCell.title = formatStamp(user.last_login_at);

    const actionsCell = adminCell('操作', 'admin-actions-td');
    const actions = el('div', 'admin-actions');
    actions.append(
      adminButton('额度', {
        icon: 'gauge',
        size: 'sm',
        title: '调整每日额度',
        onClick: () => openAdminQuotaDialog(ctx, user),
      }),
      adminButton('重置密码', {
        icon: 'key',
        size: 'sm',
        onClick: () => openAdminResetDialog(ctx, user),
      }),
    );
    const statusToggle = adminButton(
      user.status === 'active' ? '停用' : '启用',
      {
        icon: 'power',
        size: 'sm',
        tone: user.status === 'active' ? '' : 'accent',
        title: user.status === 'active' ? '停用这个账号' : '重新启用这个账号',
        onClick: (button) => toggleAdminUserStatus(ctx, user, button),
      },
    );
    if (self) {
      statusToggle.disabled = true;
      statusToggle.title = '不能对自己执行停用';
    }
    const remove = adminButton('删除', {
      icon: 'trash',
      size: 'sm',
      tone: 'danger',
      onClick: () => openAdminDeleteUserDialog(ctx, user),
    });
    if (self) {
      remove.disabled = true;
      remove.title = '不能对自己执行删除';
    }
    actions.append(
      self ? adminTip(statusToggle, '不能对自己执行停用') : statusToggle,
      self ? adminTip(remove, '不能对自己执行删除') : remove,
    );
    actionsCell.append(actions);

    row.append(userCell, roleCell, statusCell, usageCell, limitCell, loginCell, actionsCell);
    return row;
  }

  function renderAdminUsers(ctx) {
    const host = ctx.dom.usersTable;
    if (!host) return;
    if (ctx.usersState === 'loading') {
      host.replaceChildren(adminLoading('正在载入成员'));
      return;
    }
    if (ctx.usersState === 'error' && !ctx.users.length) {
      host.replaceChildren(
        adminVoid(
          '成员列表没能载入',
          adminErrorMessage(ctx.usersError, '请稍后再试，或刷新页面。'),
          {
            kicker: 'ACCOUNTS OFFLINE',
            actionLabel: '再试一次',
            actionIcon: 'refresh',
            onAction: () => loadAdminUsers(ctx, true),
          },
        ),
      );
      return;
    }
    if (!ctx.users.length) {
      host.replaceChildren(
        adminVoid('还没有成员', '创建一个账号，把工作室的钥匙交给下一位成员。', {
          kicker: 'NO ACCOUNTS',
          actionLabel: '新建成员',
          actionIcon: 'plus',
          onAction: () => openAdminCreateDialog(ctx),
        }),
      );
      return;
    }

    const table = el('table', 'admin-table');
    table.append(el('caption', 'sr-only', '成员列表'));
    const thead = el('thead');
    const headRow = el('tr');
    const columns = ['成员', '角色', '状态', '今日用量', '每日额度', '最近登录', '操作'];
    for (const column of columns) {
      const th = el('th', column === '操作' ? 'is-right' : '', column);
      th.scope = 'col';
      headRow.append(th);
    }
    thead.append(headRow);
    const tbody = el('tbody');
    for (const user of ctx.users) tbody.append(buildAdminUserRow(ctx, user));
    table.append(thead, tbody);
    host.replaceChildren(table);
  }

  async function loadAdminUsers(ctx, showLoading = false) {
    if (showLoading || !ctx.users.length) {
      ctx.usersState = 'loading';
      renderAdminUsers(ctx);
    }
    ctx.usersError = null;
    try {
      const data = await api('/api/admin/users');
      if (!ctx.alive) return;
      ctx.users = data && Array.isArray(data.users) ? data.users : [];
      ctx.usersState = 'ready';
    } catch (error) {
      if (!ctx.alive) return;
      ctx.usersError = error;
      ctx.usersState = ctx.users.length ? 'ready' : 'error';
      if (ctx.users.length) toast(adminErrorMessage(error, '成员列表没有刷新。'));
    }
    renderAdminUsers(ctx);
    renderAdminStats(ctx);
  }

  async function toggleAdminUserStatus(ctx, user, button) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    const next = user.status === 'active' ? 'disabled' : 'active';
    try {
      const updated = await api(`/api/admin/users/${encodeURIComponent(user.id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ status: next }),
      });
      Object.assign(user, updated);
      renderAdminUsers(ctx);
      toast(next === 'disabled' ? `已停用 ${user.username}` : `已启用 ${user.username}`);
    } catch (error) {
      if (button) button.disabled = false;
      toast(adminErrorMessage(error, '账号状态没有更新，请稍后再试。'));
    }
  }

  function showAdminCredentialResult(dialog, config) {
    const box = el('div', 'admin-result');
    const mark = el('span', 'admin-result-mark');
    mark.innerHTML = ADMIN_ICONS.check;
    mark.setAttribute('aria-hidden', 'true');
    box.append(
      mark,
      el('p', 'eyebrow', config.kicker || 'READY'),
      el('h3', 'admin-result-title', config.title),
      el('p', 'admin-result-note', config.note),
    );

    const credentials = el('div', 'admin-credentials');
    for (const entry of config.credentials) {
      const row = el('div', 'admin-credential');
      row.append(el('span', 'admin-credential-label', entry.label));
      const value = el('code', 'admin-credential-value', entry.value);
      row.append(value);
      row.append(
        adminIconButton('复制', 'copy', (button) =>
          copyAdminSecret(entry.value, button),
        ),
      );
      credentials.append(row);
    }
    box.append(credentials);
    if (config.warning) {
      box.append(el('p', 'admin-result-warning', config.warning));
    }

    const actions = el('div', 'admin-dialog-actions');
    if (config.againLabel) {
      actions.append(
        adminButton(config.againLabel, {
          onClick: () => {
            dialog.close();
            config.again();
          },
        }),
      );
    }
    actions.append(
      adminButton(config.doneLabel || '完成', {
        tone: 'primary',
        onClick: () => dialog.close(),
      }),
    );
    box.append(actions);
    dialog.body.replaceChildren(box);
  }

  function adminFormError() {
    const error = el('div', 'form-error admin-form-error');
    error.hidden = true;
    error.setAttribute('role', 'alert');
    return error;
  }

  function showAdminFormError(errorBox, message, input) {
    errorBox.textContent = message;
    errorBox.hidden = false;
    if (input) {
      setInvalid([input], true);
      input.focus();
    }
    announce(message);
  }

  function adminSecretRow(input, onRegenerate) {
    const row = el('div', 'admin-secret-row');
    const regen = adminButton('随机生成', {
      icon: 'refresh',
      onClick: () => {
        input.value = randomPassword();
        if (onRegenerate) onRegenerate(input.value);
        input.focus();
        input.select();
      },
    });
    const copy = adminIconButton('复制密码', 'copy', (button) =>
      copyAdminSecret(input.value, button),
    );
    row.append(input, regen, copy);
    return row;
  }

  function adminField(labelText, input, hintText) {
    const field = el('div', 'field');
    const label = el('label');
    label.htmlFor = input.id;
    label.append(labelText);
    if (hintText) label.append(el('span', 'label-hint', hintText));
    field.append(label, input);
    return field;
  }

  function adminActions(cancelLabel, submitLabel, onSubmit, submitTone = 'primary') {
    const wrap = el('div', 'admin-dialog-actions');
    const cancel = adminButton(cancelLabel || '取消', {
      onClick: () => closeAdminDialog(),
    });
    const submit = el(
      'button',
      `admin-btn${submitTone ? ` admin-btn--${submitTone}` : ''} admin-dialog-submit`,
    );
    submit.type = 'submit';
    submit.append(el('span', 'admin-btn-label btn-label', submitLabel));
    wrap.append(cancel, submit);
    return { wrap, submit, cancel };
  }

  /* ---- Create user ------------------------------------------- */

  function openAdminCreateDialog(ctx) {
    const form = el('form', 'admin-form');
    form.noValidate = true;

    const usernameInput = el('input', 'input');
    usernameInput.id = 'adminNewUsername';
    usernameInput.type = 'text';
    usernameInput.maxLength = 32;
    usernameInput.autocomplete = 'off';
    usernameInput.spellcheck = false;
    usernameInput.required = true;
    usernameInput.placeholder = '例如 lin';

    const passwordInput = el('input', 'input admin-secret-input');
    passwordInput.id = 'adminNewPassword';
    passwordInput.type = 'text';
    passwordInput.maxLength = 128;
    passwordInput.autocomplete = 'new-password';
    passwordInput.spellcheck = false;
    passwordInput.value = randomPassword();

    const limitInput = el('input', 'input admin-limit-input');
    limitInput.id = 'adminNewLimit';
    limitInput.type = 'number';
    limitInput.min = '0';
    limitInput.step = '1';
    limitInput.inputMode = 'numeric';
    limitInput.value = '50';

    const chips = el('div', 'admin-chips');
    for (const preset of [0, 20, 50, 100]) {
      const chip = el('button', 'admin-chip', String(preset));
      chip.type = 'button';
      chip.addEventListener('click', () => {
        limitInput.value = String(preset);
        limitInput.focus();
      });
      chips.append(chip);
    }

    const passwordField = el('div', 'field');
    const passwordLabel = el('label');
    passwordLabel.htmlFor = passwordInput.id;
    passwordLabel.append('初始密码', el('span', 'label-hint', '至少 8 位 · 仅显示一次'));
    passwordField.append(passwordLabel, adminSecretRow(passwordInput));

    const limitField = adminField('每日额度', limitInput, '0 表示当天不能生成');
    limitField.append(chips);

    const errorBox = adminFormError();
    const { wrap, submit, cancel } = adminActions('取消', '创建成员', null);

    form.append(
      adminField('用户名', usernameInput, '3–32 个字符'),
      passwordField,
      limitField,
      errorBox,
      wrap,
    );

    const dialog = openAdminDialog({
      kicker: 'NEW MEMBER',
      title: '新建成员',
      subtitle: '初始密码只显示一次，创建后请转交成员。',
      content: form,
      initialFocus: usernameInput,
    });
    cancel.addEventListener('click', () => dialog.close());

    for (const input of [usernameInput, passwordInput, limitInput]) {
      input.addEventListener('input', () => {
        input.removeAttribute('aria-invalid');
        errorBox.hidden = true;
      });
    }

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      const username = usernameInput.value.trim();
      const password = passwordInput.value;
      const limitRaw = limitInput.value.trim();
      const limit = Number(limitRaw);

      setInvalid([usernameInput, passwordInput, limitInput], false);
      errorBox.hidden = true;

      if (!username || username.length < 3 || username.length > 32 || /\s/.test(username)) {
        showAdminFormError(errorBox, '用户名需要 3–32 个字符，且不能包含空格。', usernameInput);
        return;
      }
      if (password.length < 8) {
        showAdminFormError(errorBox, '初始密码至少需要 8 位。', passwordInput);
        return;
      }
      if (!limitRaw || !Number.isInteger(limit) || limit < 0) {
        showAdminFormError(errorBox, '每日额度需要是 0 或更大的整数。', limitInput);
        return;
      }

      setBusy(submit, true, '创建中');
      try {
        const created = await api('/api/admin/users', {
          method: 'POST',
          body: JSON.stringify({
            username,
            password,
            role: 'user',
            daily_image_limit: limit,
          }),
        });
        if (!ctx.alive) return;
        created.used_today = 0;
        ctx.users.push(created);
        ctx.usersState = 'ready';
        renderAdminUsers(ctx);
        loadAdminStats(ctx);
        showAdminCredentialResult(dialog, {
          kicker: 'ACCOUNT CREATED',
          title: '成员已创建',
          note: `把下面的凭据转交给 ${created.username}，对方首次登录后需要更换密码。`,
          credentials: [
            { label: '用户名', value: created.username },
            { label: '初始密码', value: password },
          ],
          warning: '初始密码只显示这一次，关闭后无法再查看。',
          doneLabel: '完成',
          againLabel: '再建一个',
          again: () => openAdminCreateDialog(ctx),
        });
      } catch (error) {
        setBusy(submit, false);
        if (isCsrfFailure(error.detail) || error.status === 401) return;
        showAdminFormError(
          errorBox,
          adminErrorMessage(error, '成员没有创建成功，请稍后再试。'),
        );
      }
    });
  }

  /* ---- Quota ------------------------------------------------ */

  function openAdminQuotaDialog(ctx, user) {
    const form = el('form', 'admin-form');
    form.noValidate = true;
    const input = el('input', 'input admin-limit-input');
    input.id = 'adminQuotaLimit';
    input.type = 'number';
    input.min = '0';
    input.step = '1';
    input.inputMode = 'numeric';
    input.value = String(Number(user.daily_image_limit) || 0);

    const chips = el('div', 'admin-chips');
    for (const preset of [0, 20, 50, 100]) {
      const chip = el('button', 'admin-chip', String(preset));
      chip.type = 'button';
      chip.addEventListener('click', () => {
        input.value = String(preset);
        input.focus();
      });
      chips.append(chip);
    }

    const used = Math.max(0, Number(user.used_today) || 0);
    const field = adminField('每日额度', input, '0 表示当天不能生成');
    field.append(chips);
    const note = el(
      'p',
      'admin-dialog-note',
      `${user.username} 今天已经生成 ${used} 张。调整后立即生效。`,
    );
    const errorBox = adminFormError();
    const { wrap, submit, cancel } = adminActions('取消', '保存额度', null);
    form.append(field, note, errorBox, wrap);

    const dialog = openAdminDialog({
      kicker: 'DAILY QUOTA',
      title: '调整每日额度',
      subtitle: `为 ${user.username} 设置每天的生成张数。`,
      content: form,
      initialFocus: input,
    });
    cancel.addEventListener('click', () => dialog.close());
    input.addEventListener('input', () => {
      input.removeAttribute('aria-invalid');
      errorBox.hidden = true;
    });

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      const raw = input.value.trim();
      const value = Number(raw);
      if (!raw || !Number.isInteger(value) || value < 0) {
        showAdminFormError(errorBox, '每日额度需要是 0 或更大的整数。', input);
        return;
      }
      setBusy(submit, true, '保存中');
      try {
        const updated = await api(`/api/admin/users/${encodeURIComponent(user.id)}`, {
          method: 'PATCH',
          body: JSON.stringify({ daily_image_limit: value }),
        });
        Object.assign(user, updated);
        if (ctx.alive) renderAdminUsers(ctx);
        dialog.close();
        toast(`已把 ${user.username} 的每日额度设为 ${value} 张`);
      } catch (error) {
        setBusy(submit, false);
        if (isCsrfFailure(error.detail) || error.status === 401) return;
        showAdminFormError(
          errorBox,
          adminErrorMessage(error, '额度没有更新，请稍后再试。'),
        );
      }
    });
  }

  /* ---- Reset password --------------------------------------- */

  function openAdminResetDialog(ctx, user) {
    const form = el('form', 'admin-form');
    form.noValidate = true;
    const input = el('input', 'input admin-secret-input');
    input.id = 'adminResetPassword';
    input.type = 'text';
    input.maxLength = 128;
    input.autocomplete = 'new-password';
    input.spellcheck = false;
    input.value = randomPassword();

    const field = el('div', 'field');
    const label = el('label');
    label.htmlFor = input.id;
    label.append('新密码', el('span', 'label-hint', '至少 8 位 · 提交后仅显示一次'));
    field.append(label, adminSecretRow(input));

    const note = el(
      'p',
      'admin-dialog-note admin-dialog-note--warn',
      `重置后 ${user.username} 当前的登录状态会立即失效，下次登录需要使用新密码并再次修改。`,
    );
    const errorBox = adminFormError();
    const { wrap, submit, cancel } = adminActions('取消', '确认重置', null, 'danger');
    form.append(field, note, errorBox, wrap);

    const dialog = openAdminDialog({
      kicker: 'RESET PASSWORD',
      title: '重置密码',
      subtitle: `为 ${user.username} 生成一个新的初始密码。`,
      content: form,
      initialFocus: input,
    });
    cancel.addEventListener('click', () => dialog.close());
    input.addEventListener('input', () => {
      input.removeAttribute('aria-invalid');
      errorBox.hidden = true;
    });

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      const password = input.value;
      if (password.length < 8) {
        showAdminFormError(errorBox, '密码至少需要 8 位。', input);
        return;
      }
      setBusy(submit, true, '重置中');
      try {
        const updated = await api(`/api/admin/users/${encodeURIComponent(user.id)}`, {
          method: 'PATCH',
          body: JSON.stringify({ password }),
        });
        Object.assign(user, updated);
        if (ctx.alive) renderAdminUsers(ctx);
        showAdminCredentialResult(dialog, {
          kicker: 'PASSWORD RESET',
          title: '密码已重置',
          note: `请把新密码转交给 ${user.username}。对方下次登录时会被要求修改密码。`,
          credentials: [{ label: '新密码', value: password }],
          warning: '新密码只显示这一次，关闭后无法再查看。',
          doneLabel: '完成',
        });
      } catch (error) {
        setBusy(submit, false);
        if (isCsrfFailure(error.detail) || error.status === 401) return;
        showAdminFormError(
          errorBox,
          adminErrorMessage(error, '密码没有重置成功，请稍后再试。'),
        );
      }
    });
  }

  /* ---- Delete user ------------------------------------------ */

  function openAdminDeleteUserDialog(ctx, user) {
    const body = el('div', 'admin-confirm');
    body.append(
      el('p', 'admin-confirm-lead', `确定要删除成员 ${user.username} 吗？`),
      el('p', 'admin-confirm-note', '这个操作会立即生效，并且不能撤销。'),
    );
    const list = el('ul', 'admin-confirm-list');
    list.append(
      el('li', null, '个人创作与生成记录会被清除，对应图片文件也会删除。'),
      el('li', null, '已经分享到画廊的作品会保留，其他成员仍可看到。'),
      el('li', null, '账号将不能再次登录，登录状态立即失效。'),
    );
    body.append(list);

    const actions = el('div', 'admin-dialog-actions');
    const cancel = adminButton('取消', { onClick: () => closeAdminDialog() });
    const confirm = adminButton('删除成员', {
      tone: 'danger',
      icon: 'trash',
      onClick: async (button) => {
        if (button.disabled) return;
        button.disabled = true;
        try {
          await api(`/api/admin/users/${encodeURIComponent(user.id)}`, {
            method: 'DELETE',
          });
          ctx.users = ctx.users.filter((entry) => entry.id !== user.id);
          renderAdminUsers(ctx);
          loadAdminStats(ctx);
          closeAdminDialog();
          toast(`已删除成员 ${user.username}`);
        } catch (error) {
          button.disabled = false;
          toast(adminErrorMessage(error, '成员没有删除成功，请稍后再试。'));
        }
      },
    });
    actions.append(cancel, confirm);
    body.append(actions);

    const dialog = openAdminDialog({
      kicker: 'DELETE MEMBER',
      title: '删除成员',
      subtitle: '画廊里的分享会保留，其余个人数据将被清除。',
      content: body,
      initialFocus: cancel,
    });
    cancel.addEventListener('click', () => dialog.close());
  }

  /* ---- Gallery moderation ----------------------------------- */

  function adminPostStatus(post) {
    return post.status === 'hidden' ? 'hidden' : 'published';
  }

  function buildAdminGalleryRow(ctx, post) {
    const promptText = String(post.prompt || '');
    const title = promptText.slice(0, 80) || '未填写提示词';
    const row = el('article', 'admin-gallery-row');

    const thumb = el('button', 'admin-thumb');
    thumb.type = 'button';
    thumb.setAttribute('aria-label', `查看大图：${title}`);
    const img = el('img', 'admin-thumb-img');
    img.src = post.thumb_url || post.url;
    img.alt = title;
    img.loading = 'lazy';
    img.decoding = 'async';
    bindMediaFallback(img, post.thumb_url, post.url, row);
    thumb.append(img);
    thumb.addEventListener('click', () => openAdminPostPreview(post));

    const main = el('div', 'admin-gallery-main');
    main.append(el('p', 'admin-gallery-prompt', promptText || '未填写提示词'));
    const meta = el('div', 'admin-gallery-meta');
    const author = el('span', 'admin-gallery-author');
    author.append(
      el('span', 'author-badge', initials(post.username || '')),
      el('span', 'author-name', post.username || '成员'),
    );
    meta.append(
      author,
      el('span', 'admin-gallery-time', formatStamp(post.created_at)),
      el('span', 'admin-gallery-id', `#${String(post.id).slice(0, 6)}`),
    );
    main.append(meta);

    const status = adminPostStatus(post);
    const side = el('div', 'admin-gallery-side');
    side.append(
      adminBadge(status === 'published' ? '已发布' : '已隐藏', status === 'published' ? 'ok' : 'muted'),
    );
    const actions = el('div', 'admin-gallery-actions');
    if (status === 'published') {
      actions.append(
        adminButton('隐藏', {
          icon: 'eyeOff',
          size: 'sm',
          onClick: (button) => setAdminPostStatus(ctx, post, 'hidden', button),
        }),
      );
    } else {
      actions.append(
        adminButton('恢复', {
          icon: 'eye',
          size: 'sm',
          tone: 'accent',
          onClick: (button) => setAdminPostStatus(ctx, post, 'published', button),
        }),
      );
    }
    actions.append(
      adminButton('永久删除', {
        icon: 'trash',
        size: 'sm',
        tone: 'danger',
        onClick: () => openAdminDeletePostDialog(ctx, post),
      }),
    );
    side.append(actions);

    row.append(thumb, main, side);
    return row;
  }

  function filteredAdminPosts(ctx) {
    if (ctx.filter === 'all') return ctx.posts;
    return ctx.posts.filter((post) => adminPostStatus(post) === ctx.filter);
  }

  function updateAdminFilters(ctx) {
    if (!ctx.dom.filterButtons) return;
    const published = ctx.posts.filter((post) => adminPostStatus(post) === 'published').length;
    const hidden = ctx.posts.length - published;
    const counts = { all: ctx.posts.length, published, hidden };
    for (const [key, entry] of ctx.dom.filterButtons) {
      entry.count.textContent = String(counts[key] || 0);
      entry.button.classList.toggle('is-active', ctx.filter === key);
      entry.button.setAttribute('aria-pressed', String(ctx.filter === key));
    }
    if (ctx.dom.postTally) {
      ctx.dom.postTally.textContent = ctx.posts.length
        ? `${ctx.posts.length} 条分享 · ${published} 已发布 · ${hidden} 已隐藏`
        : '还没有分享';
    }
  }

  function renderAdminPosts(ctx) {
    const host = ctx.dom.postsList;
    if (!host) return;
    updateAdminFilters(ctx);
    if (ctx.postsState === 'loading') {
      host.replaceChildren(adminLoading('正在载入画廊分享'));
      return;
    }
    if (ctx.postsState === 'error' && !ctx.posts.length) {
      host.replaceChildren(
        adminVoid(
          '画廊分享没能载入',
          adminErrorMessage(ctx.postsError, '请稍后再试，或刷新页面。'),
          {
            kicker: 'REVIEW OFFLINE',
            actionLabel: '再试一次',
            actionIcon: 'refresh',
            onAction: () => loadAdminPosts(ctx, true),
          },
        ),
      );
      return;
    }
    if (!ctx.posts.length) {
      host.replaceChildren(
        adminVoid('画廊还没有分享', '成员把作品分享出来后，审核会出现在这里。', {
          kicker: 'NOTHING TO REVIEW',
        }),
      );
      return;
    }
    const items = filteredAdminPosts(ctx);
    if (!items.length) {
      host.replaceChildren(
        adminVoid('这个筛选下没有作品', '换一个筛选条件，或等待新的分享。', {
          kicker: 'FILTER EMPTY',
        }),
      );
      return;
    }
    host.replaceChildren(
      ...items.map((post) => buildAdminGalleryRow(ctx, post)),
    );
  }

  async function loadAdminPosts(ctx, showLoading = false) {
    if (showLoading || !ctx.posts.length) {
      ctx.postsState = 'loading';
      renderAdminPosts(ctx);
    }
    ctx.postsError = null;
    try {
      const data = await api('/api/admin/gallery?limit=100');
      if (!ctx.alive) return;
      ctx.posts = data && Array.isArray(data.items) ? data.items : [];
      ctx.postsState = 'ready';
    } catch (error) {
      if (!ctx.alive) return;
      ctx.postsError = error;
      ctx.postsState = ctx.posts.length ? 'ready' : 'error';
      if (ctx.posts.length) toast(adminErrorMessage(error, '画廊分享没有刷新。'));
    }
    renderAdminPosts(ctx);
  }

  async function setAdminPostStatus(ctx, post, status, button) {
    if (button) button.disabled = true;
    try {
      const updated = await api(`/api/admin/gallery/${encodeURIComponent(post.id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ status }),
      });
      Object.assign(post, updated || { status });
      if (ctx.alive) renderAdminPosts(ctx);
      toast(status === 'hidden' ? '已隐藏这条分享' : '已恢复这条分享');
    } catch (error) {
      if (button) button.disabled = false;
      toast(adminErrorMessage(error, '画廊状态没有更新，请稍后再试。'));
    }
  }

  function openAdminPostPreview(post) {
    const promptText = String(post.prompt || '');
    openLightboxView({
      items: [{ url: post.url, alt: promptText.slice(0, 60) || '画廊作品' }],
      index: 0,
      caption: () =>
        `${post.username || '成员'} · ${promptText.slice(0, 80) || '未填写提示词'}`,
      download: () => ({
        url: post.url,
        filename: `laoyuan-gallery-${String(post.id).slice(0, 8)}.png`,
      }),
    });
  }

  function openAdminDeletePostDialog(ctx, post) {
    const body = el('div', 'admin-confirm');
    body.append(
      el('p', 'admin-confirm-lead', '确定要永久删除这条分享吗？'),
      el(
        'p',
        'admin-confirm-note',
        `作者：${post.username || '成员'} · ${compactDate(post.created_at)}`,
      ),
    );
    const prompt = el('p', 'admin-confirm-quote', String(post.prompt || '未填写提示词'));
    body.append(prompt);
    const list = el('ul', 'admin-confirm-list');
    list.append(
      el('li', null, '图片文件会从画廊中永久移除，无法恢复。'),
      el('li', null, '作者本人的「我的创作」不受影响。'),
    );
    body.append(list);

    const actions = el('div', 'admin-dialog-actions');
    const cancel = adminButton('取消', { onClick: () => closeAdminDialog() });
    const confirm = adminButton('永久删除', {
      tone: 'danger',
      icon: 'trash',
      onClick: async (button) => {
        if (button.disabled) return;
        button.disabled = true;
        try {
          await api(`/api/gallery/${encodeURIComponent(post.id)}`, {
            method: 'DELETE',
          });
          ctx.posts = ctx.posts.filter((entry) => entry.id !== post.id);
          if (ctx.alive) {
            renderAdminPosts(ctx);
            loadAdminStats(ctx);
          }
          closeAdminDialog();
          toast('这条分享已永久删除');
        } catch (error) {
          button.disabled = false;
          toast(adminErrorMessage(error, '分享没有删除成功，请稍后再试。'));
        }
      },
    });
    actions.append(cancel, confirm);
    body.append(actions);

    const dialog = openAdminDialog({
      kicker: 'HARD DELETE',
      title: '永久删除分享',
      subtitle: '这会移除画廊里的图片文件，请确认后再操作。',
      content: body,
      initialFocus: cancel,
    });
    cancel.addEventListener('click', () => dialog.close());
  }

  /* ---- Panels + view ---------------------------------------- */

  function buildAdminUsersPanel(ctx) {
    const panel = el('section', 'admin-panel admin-panel--accounts');
    const head = el('div', 'admin-panel-head');
    const titles = el('div', 'admin-panel-titles');
    titles.append(
      el('p', 'admin-panel-kicker', 'ACCOUNTS · 账号'),
      el('h2', 'admin-panel-title', '成员与额度'),
      el('p', 'admin-panel-note', '管理登录状态、每日额度和初始密码。'),
    );
    const actions = el('div', 'admin-panel-actions');
    actions.append(
      adminButton('刷新', {
        icon: 'refresh',
        size: 'sm',
        onClick: () => {
          loadAdminUsers(ctx, true);
          loadAdminStats(ctx);
        },
      }),
      adminButton('新建成员', {
        tone: 'primary',
        icon: 'plus',
        size: 'sm',
        onClick: () => openAdminCreateDialog(ctx),
      }),
    );
    head.append(titles, actions);

    const tableHost = el('div', 'admin-table-host');
    ctx.dom.usersTable = tableHost;
    panel.append(head, tableHost);
    return panel;
  }

  function buildAdminReviewPanel(ctx) {
    const panel = el('section', 'admin-panel admin-panel--review');
    const head = el('div', 'admin-panel-head');
    const titles = el('div', 'admin-panel-titles');
    titles.append(
      el('p', 'admin-panel-kicker', 'REVIEW · 审核'),
      el('h2', 'admin-panel-title', '画廊审核'),
      el('p', 'admin-panel-note', '隐藏不合适的内容，或恢复已经处理过的分享。'),
    );
    const actions = el('div', 'admin-panel-actions');
    actions.append(
      adminButton('刷新', {
        icon: 'refresh',
        size: 'sm',
        onClick: () => loadAdminPosts(ctx, true),
      }),
    );
    head.append(titles, actions);

    const bar = el('div', 'admin-review-bar');
    const tally = el('p', 'admin-review-tally', '正在载入分享');
    tally.setAttribute('aria-live', 'polite');
    ctx.dom.postTally = tally;
    const filters = el('div', 'admin-filters');
    filters.setAttribute('role', 'group');
    filters.setAttribute('aria-label', '画廊状态筛选');
    ctx.dom.filterButtons = new Map();
    for (const [key, label] of ADMIN_FILTERS) {
      const button = el('button', 'admin-filter');
      button.type = 'button';
      button.setAttribute('aria-pressed', String(key === ctx.filter));
      if (key === ctx.filter) button.classList.add('is-active');
      button.append(label);
      const count = el('span', 'admin-filter-count', '0');
      button.append(count);
      button.addEventListener('click', () => {
        ctx.filter = key;
        renderAdminPosts(ctx);
      });
      ctx.dom.filterButtons.set(key, { button, count });
      filters.append(button);
    }
    bar.append(tally, filters);

    const listHost = el('div', 'admin-gallery-list');
    ctx.dom.postsList = listHost;
    panel.append(head, bar, listHost);
    return panel;
  }

  /* ---- Model management ------------------------------------- */

  function buildAdminModelsPanel(ctx) {
    const panel = el('section', 'admin-panel admin-panel--models');
    const head = el('div', 'admin-panel-head');
    const titles = el('div', 'admin-panel-titles');
    titles.append(
      el('p', 'admin-panel-kicker', 'MODELS · 模型'),
      el('h2', 'admin-panel-title', '生图模型'),
      el(
        'p',
        'admin-panel-note',
        '从上游 MCP 获取全部模型，勾选后用户画图页只显示启用项。',
      ),
    );

    const actions = el('div', 'admin-panel-actions');
    const refresh = adminButton('从 MCP 刷新', {
      icon: 'refresh',
      size: 'sm',
      onClick: () => loadAdminModels(ctx, true),
    });
    const save = adminButton('保存启用模型', {
      tone: 'primary',
      icon: 'check',
      size: 'sm',
      onClick: (button) => saveAdminModels(ctx, button),
    });
    save.disabled = true;
    ctx.dom.modelRefresh = refresh;
    ctx.dom.modelSave = save;
    actions.append(refresh, save);
    head.append(titles, actions);

    const body = el('div', 'admin-models');
    ctx.dom.modelsBody = body;
    panel.append(head, body);
    return panel;
  }

  async function loadAdminModels(ctx, manual) {
    if (!ctx.alive) return;
    if (ctx.dom.modelRefresh) ctx.dom.modelRefresh.disabled = true;
    ctx.modelsState = ctx.models.length ? 'refreshing' : 'loading';
    renderAdminModels(ctx);
    try {
      const payload = await api('/api/admin/models');
      if (!ctx.alive) return;

      const available = Array.isArray(payload && payload.available) ? payload.available : [];
      const enabled = Array.isArray(payload && payload.enabled) ? payload.enabled : [];
      const catalog = [];
      const seen = new Set();
      for (const item of available) {
        const id = item && item.id ? String(item.id) : '';
        if (!id || seen.has(id)) continue;
        seen.add(id);
        catalog.push({ id, label: String(item.label || id) });
      }
      // Keep models that are already enabled visible even when MCP is down.
      for (const raw of enabled) {
        const id = String(raw || '');
        if (!id || seen.has(id)) continue;
        seen.add(id);
        catalog.push({ id, label: MODEL_LABEL_FALLBACK[id] || id, offline: true });
      }

      ctx.models = catalog;
      ctx.modelsError = payload && payload.error ? String(payload.error) : null;
      ctx.modelsLocked = !available.length;
      ctx.modelSelection = new Set(enabled.map(String));
      ctx.modelDefault =
        payload && payload.default_model ? String(payload.default_model) : '';
      if (!ctx.modelSelection.has(ctx.modelDefault)) {
        ctx.modelDefault = ctx.modelSelection.values().next().value || '';
      }
      ctx.modelsState = 'ready';
      renderAdminModels(ctx);
      if (manual) toast('模型列表已刷新');
    } catch (error) {
      if (!ctx.alive) return;
      ctx.modelsError = adminErrorMessage(error, '模型列表没有加载成功。');
      ctx.modelsState = ctx.models.length ? 'ready' : 'error';
      renderAdminModels(ctx);
      if (manual) toast(ctx.modelsError);
    } finally {
      if (ctx.alive && ctx.dom.modelRefresh) ctx.dom.modelRefresh.disabled = false;
    }
  }

  function renderAdminModels(ctx) {
    const host = ctx.dom.modelsBody;
    if (!host) return;
    host.textContent = '';

    if (ctx.modelsState === 'loading') {
      host.append(adminLoading('正在从 MCP 读取模型…'));
      if (ctx.dom.modelSave) ctx.dom.modelSave.disabled = true;
      return;
    }
    if (ctx.modelsState === 'error' && !ctx.models.length) {
      host.append(
        adminVoid('模型列表暂时不可用', ctx.modelsError || '请稍后重试。', {
          kicker: 'OFFLINE',
        }),
      );
      if (ctx.dom.modelSave) ctx.dom.modelSave.disabled = true;
      return;
    }

    if (ctx.modelsError) {
      const warning = el('div', 'admin-models-warning');
      warning.setAttribute('role', 'status');
      warning.append(
        adminIcon('power'),
        el(
          'p',
          'admin-models-warning-text',
          '上游 MCP 暂不可用，当前只显示已启用模型；恢复后可刷新获取全部模型。',
        ),
      );
      host.append(warning);
    }

    if (!ctx.models.length) {
      host.append(
        adminVoid('还没有可用的模型', '上游 MCP 没有返回任何模型，稍后刷新再试。', {
          kicker: 'EMPTY',
        }),
      );
      if (ctx.dom.modelSave) ctx.dom.modelSave.disabled = true;
      return;
    }

    const list = el('div', 'admin-model-list');
    list.setAttribute('role', 'group');
    list.setAttribute('aria-label', '可选生图模型');
    for (const model of ctx.models) {
      list.append(buildAdminModelRow(ctx, model));
    }
    host.append(list);

    const foot = el('div', 'admin-models-foot');
    const tally = el('p', 'admin-models-tally');
    tally.setAttribute('aria-live', 'polite');
    ctx.dom.modelTally = tally;
    const hint = el(
      'p',
      'admin-models-hint',
      ctx.modelsLocked
        ? '离线状态只能保持现有模型，默认模型仍可调整。'
        : '右侧「默认」用于选择新任务默认使用的模型。',
    );
    foot.append(tally, hint);
    host.append(foot);

    syncAdminModelsUI(ctx);
  }

  function buildAdminModelRow(ctx, model) {
    const row = el('div', 'admin-model-row');
    row.dataset.model = model.id;

    const checkLabel = el('label', 'admin-model-check');
    const box = el('input');
    box.type = 'checkbox';
    box.value = model.id;
    box.checked = ctx.modelSelection.has(model.id);
    box.disabled = ctx.modelsLocked;
    box.setAttribute('aria-label', `启用 ${model.label}`);
    const mark = el('span', 'admin-model-mark');
    mark.setAttribute('aria-hidden', 'true');
    mark.innerHTML = ADMIN_ICONS.check;
    checkLabel.append(box, mark);
    box.addEventListener('change', () => {
      if (box.checked) ctx.modelSelection.add(model.id);
      else ctx.modelSelection.delete(model.id);
      if (!ctx.modelSelection.size) {
        ctx.modelDefault = '';
      } else if (!ctx.modelSelection.has(ctx.modelDefault)) {
        ctx.modelDefault = ctx.modelSelection.values().next().value;
      }
      syncAdminModelsUI(ctx);
    });

    const info = el('div', 'admin-model-info');
    const labelLine = el('span', 'admin-model-label', model.label);
    if (!model.offline && model.label === model.id) {
      labelLine.append(adminBadge('新模型', 'muted'));
    }
    info.append(labelLine, el('span', 'admin-model-id', model.id));

    const defLabel = el('label', 'admin-model-default');
    const radio = el('input');
    radio.type = 'radio';
    radio.name = 'adminModelDefault';
    radio.value = model.id;
    radio.checked = ctx.modelSelection.has(model.id) && model.id === ctx.modelDefault;
    radio.disabled = !ctx.modelSelection.has(model.id);
    radio.setAttribute('aria-label', `把 ${model.label} 设为默认模型`);
    defLabel.append(radio, el('span', 'admin-model-default-text', '默认'));
    radio.addEventListener('change', () => {
      if (!radio.checked) return;
      ctx.modelDefault = model.id;
      syncAdminModelsUI(ctx);
    });

    row.append(checkLabel, info, defLabel);
    return row;
  }

  function syncAdminModelsUI(ctx) {
    const host = ctx.dom.modelsBody;
    const list = host ? $('.admin-model-list', host) : null;
    if (list) {
      for (const row of $$('.admin-model-row', list)) {
        const id = row.dataset.model;
        const enabled = ctx.modelSelection.has(id);
        const box = $('.admin-model-check input', row);
        const radio = $('.admin-model-default input', row);
        const defLabel = $('.admin-model-default', row);
        if (box) box.checked = enabled;
        if (radio) {
          radio.checked = enabled && id === ctx.modelDefault;
          radio.disabled = !enabled;
        }
        if (defLabel) {
          defLabel.classList.toggle(
            'is-active',
            enabled && id === ctx.modelDefault,
          );
        }
        row.classList.toggle('is-off', !enabled);
      }
    }
    if (ctx.dom.modelTally) {
      const count = ctx.modelSelection.size;
      ctx.dom.modelTally.textContent = `已启用 ${count} / 共 ${ctx.models.length} 个模型`;
    }
    if (ctx.dom.modelSave) {
      ctx.dom.modelSave.disabled = ctx.modelSelection.size === 0;
    }
  }

  async function saveAdminModels(ctx, button) {
    if (!ctx.alive) return;
    const enabled = ctx.models
      .map((model) => model.id)
      .filter((id) => ctx.modelSelection.has(id));
    if (!enabled.length) {
      toast('至少启用一个模型后再保存。');
      return;
    }
    let def = ctx.modelDefault;
    if (!enabled.includes(def)) def = enabled[0];

    setBusy(button, true, '保存中');
    try {
      const payload = await api('/api/admin/models', {
        method: 'PATCH',
        body: JSON.stringify({ enabled_models: enabled, default_model: def }),
      });
      if (ctx.alive) {
        const nextEnabled = Array.isArray(payload && payload.enabled)
          ? payload.enabled.map(String)
          : enabled;
        ctx.modelSelection = new Set(nextEnabled);
        ctx.modelDefault =
          payload && payload.default_model ? String(payload.default_model) : def;
        if (!ctx.modelSelection.has(ctx.modelDefault)) {
          ctx.modelDefault = ctx.modelSelection.values().next().value || '';
        }
        ctx.modelsError = payload && payload.error ? String(payload.error) : null;
        ctx.modelsLocked = !(
          payload &&
          Array.isArray(payload.available) &&
          payload.available.length
        );
        renderAdminModels(ctx);
      }
      toast('模型设置已保存');
      await loadModelsCatalog().catch(() => {});
    } catch (error) {
      toast(adminErrorMessage(error, '模型设置没有保存，请稍后再试。'));
    } finally {
      setBusy(button, false);
      if (ctx.alive) syncAdminModelsUI(ctx);
    }
  }

  function renderAdminView(body) {
    if (adminCtx) adminCtx.alive = false;
    const ctx = {
      alive: true,
      dom: {},
      stats: null,
      statsError: null,
      users: [],
      usersState: 'loading',
      usersError: null,
      posts: [],
      postsState: 'loading',
      postsError: null,
      filter: 'all',
      models: [],
      modelsState: 'loading',
      modelsError: null,
      modelsLocked: false,
      modelSelection: new Set(),
      modelDefault: '',
    };
    adminCtx = ctx;

    const wrap = el('div', 'admin');
    const stats = el('div', 'admin-stats');
    stats.classList.add('admin-stats--loading');
    stats.setAttribute('aria-live', 'polite');
    stats.append(...buildAdminStatSkeleton().childNodes);
    ctx.dom.stats = stats;

    wrap.append(
      stats,
      buildAdminModelsPanel(ctx),
      buildAdminUsersPanel(ctx),
      buildAdminReviewPanel(ctx),
    );
    body.append(wrap);

    loadAdminStats(ctx);
    loadAdminModels(ctx);
    loadAdminUsers(ctx);
    loadAdminPosts(ctx);
  }

  customViews.set('/admin', renderAdminView);
  customViews.set('/gallery', renderGalleryView);
  customViews.set('/creations', renderCreationsView);

  function onHashChange() {
    if (!state.user) return;
    if (state.user.must_change_password) {
      showChangePassword();
      return;
    }
    resolveRoute();
  }

  /* ----------------------------------------------------------
     Auth actions
     ---------------------------------------------------------- */

  const LOGIN_MESSAGES = {
    'invalid credentials': '用户名或密码不正确。',
    'too many login attempts': '尝试次数过多，请 15 分钟后再试。',
    network_error: '无法连接服务器，请检查网络后重试。',
    csrf_failed: '登录状态校验失败，请重新登录。',
    'csrf token missing or invalid': '登录状态校验失败，请重新登录。',
  };

  const CHANGE_MESSAGES = {
    'old password incorrect': '当前密码不正确。',
    'password too short': '新密码至少需要 8 位。',
    'new password must differ': '新密码不能与当前密码相同。',
    password_change_required: '请先更新密码。',
    network_error: '无法连接服务器，请检查网络后重试。',
    csrf_failed: '登录状态校验失败，请重新登录。',
    'csrf token missing or invalid': '登录状态校验失败，请重新登录。',
  };

  function messageFor(error, table) {
    if (error && error.status === 0) return table.network_error;
    return (error && table[error.detail]) || '操作没有完成，请稍后重试。';
  }

  function setBusy(button, busy, busyLabel) {
    if (!button) return;
    const label = $('.btn-label', button);
    if (busy) {
      if (label && !button.dataset.idleLabel) {
        button.dataset.idleLabel = label.textContent;
        label.textContent = busyLabel || '处理中';
      }
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
    } else {
      if (label && button.dataset.idleLabel) {
        label.textContent = button.dataset.idleLabel;
        delete button.dataset.idleLabel;
      }
      button.disabled = false;
      button.removeAttribute('aria-busy');
    }
  }

  async function handleLogin(event) {
    event.preventDefault();
    if (els.loginSubmit.disabled) return;

    const username = els.loginUsername.value.trim();
    const password = els.loginPassword.value;
    hideLoginMessages();
    setInvalid([els.loginUsername, els.loginPassword], false);

    if (!username || !password) {
      showLoginError('请输入用户名和密码。');
      (username ? els.loginPassword : els.loginUsername).focus();
      return;
    }

    setBusy(els.loginSubmit, true, '登录中');
    try {
      await api('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username, password }),
        allow401: true,
      });
      const user = await api('/api/auth/me', { allow401: true });
      els.loginPassword.value = '';
      await loadModelsCatalog().catch(() => {});
      enterApp(user);
    } catch (error) {
      if (error.status === 401 || error.detail === 'invalid credentials') {
        setInvalid([els.loginUsername, els.loginPassword], true);
        showLoginError(LOGIN_MESSAGES['invalid credentials']);
        els.loginPassword.focus();
        els.loginPassword.select();
      } else if (error.status === 429) {
        showLoginError(LOGIN_MESSAGES['too many login attempts']);
      } else {
        showLoginError(messageFor(error, LOGIN_MESSAGES));
      }
    } finally {
      setBusy(els.loginSubmit, false);
    }
  }

  async function handleChangePassword(event) {
    event.preventDefault();
    if (els.changeSubmit.disabled) return;

    const oldPassword = els.oldPassword.value;
    const newPassword = els.newPassword.value;
    const confirmPassword = els.confirmPassword.value;

    els.changeError.hidden = true;
    els.changeError.textContent = '';
    setInvalid([els.oldPassword, els.newPassword, els.confirmPassword], false);

    if (!oldPassword || !newPassword || !confirmPassword) {
      showChangeError('请填写全部三项。');
      return;
    }
    if (newPassword.length < 8) {
      setInvalid([els.newPassword], true);
      showChangeError(CHANGE_MESSAGES['password too short']);
      els.newPassword.focus();
      return;
    }
    if (newPassword === oldPassword) {
      setInvalid([els.newPassword], true);
      showChangeError(CHANGE_MESSAGES['new password must differ']);
      els.newPassword.focus();
      return;
    }
    if (newPassword !== confirmPassword) {
      setInvalid([els.confirmPassword], true);
      showChangeError('两次输入的新密码不一致。');
      els.confirmPassword.focus();
      return;
    }

    setBusy(els.changeSubmit, true, '更新中');
    try {
      await api('/api/auth/change-password', {
        method: 'POST',
        body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
      });
      const username = state.user ? state.user.username : '';
      els.changeForm.reset();
      showLogin({
        notice: '密码已更新，请使用新密码重新登录。',
        username,
        focus: 'password',
      });
    } catch (error) {
      if (error.status === 401) {
        showLogin({ notice: '登录状态已失效，请重新登录。' });
        return;
      }
      if (isCsrfFailure(error.detail)) return; // api() already routed back to login
      showChangeError(messageFor(error, CHANGE_MESSAGES));
      if (error.detail === 'old password incorrect') {
        setInvalid([els.oldPassword], true);
        els.oldPassword.focus();
        els.oldPassword.select();
      }
    } finally {
      setBusy(els.changeSubmit, false);
    }
  }

  async function logout(button) {
    if (button.disabled) return;
    button.disabled = true;
    try {
      await api('/api/auth/logout', { method: 'POST' });
      showLogin({ notice: '已退出登录。' });
    } catch (error) {
      if (error.status === 401) {
        showLogin({ notice: '已退出登录。' });
      } else if (isCsrfFailure(error.detail)) {
        // api() already moved the UI back to the login view.
      } else {
        toast(messageFor(error, LOGIN_MESSAGES));
      }
    } finally {
      button.disabled = false;
    }
  }

  /* ----------------------------------------------------------
     Event wiring
     ---------------------------------------------------------- */

  els.loginForm.addEventListener('submit', handleLogin);
  els.changeForm.addEventListener('submit', handleChangePassword);
  els.logoutBtn.addEventListener('click', () => logout(els.logoutBtn));
  els.changeLogout.addEventListener('click', () => logout(els.changeLogout));

  els.togglePassword.addEventListener('click', () => {
    const pressed = els.togglePassword.getAttribute('aria-pressed') === 'true';
    const show = !pressed;
    els.loginPassword.type = show ? 'text' : 'password';
    els.togglePassword.setAttribute('aria-pressed', String(show));
    els.togglePassword.textContent = show ? '隐藏' : '显示';
    els.loginPassword.focus({ preventScroll: true });
  });

  els.loginUsername.addEventListener('input', () => {
    els.loginUsername.removeAttribute('aria-invalid');
    hideLoginMessages();
  });
  els.loginPassword.addEventListener('input', () => {
    els.loginPassword.removeAttribute('aria-invalid');
    hideLoginMessages();
  });
  for (const input of [els.oldPassword, els.newPassword, els.confirmPassword]) {
    input.addEventListener('input', () => {
      input.removeAttribute('aria-invalid');
      if (!els.changeError.hidden) {
        els.changeError.hidden = true;
        els.changeError.textContent = '';
      }
    });
  }

  els.menuBtn.addEventListener('click', () => {
    setNavOpen(!els.appShell.classList.contains('nav-open'));
  });
  els.sideClose.addEventListener('click', closeNav);
  els.navBackdrop.addEventListener('click', closeNav);
  for (const item of $$('.nav-item')) {
    item.addEventListener('click', closeNav);
  }
  document.addEventListener('keydown', (event) => {
    if (els.lightbox && !els.lightbox.hidden) {
      if (event.key === 'Escape') {
        closeLightbox();
        return;
      }
      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        stepLightbox(-1);
        return;
      }
      if (event.key === 'ArrowRight') {
        event.preventDefault();
        stepLightbox(1);
        return;
      }
    }
    if (event.key !== 'Escape') return;
    closeNav();
  });

  els.lightbox.addEventListener('click', (event) => {
    if (event.target === els.lightbox) closeLightbox();
  });
  els.lightboxClose.addEventListener('click', closeLightbox);
  els.lightboxPrev.addEventListener('click', () => stepLightbox(-1));
  els.lightboxNext.addEventListener('click', () => stepLightbox(1));
  els.lightboxDownload.addEventListener('click', () => {
    if (lightboxTarget) downloadUrl(lightboxTarget.url, lightboxTarget.filename);
  });
  window.addEventListener('hashchange', onHashChange);
  window.addEventListener('resize', () => {
    if (window.innerWidth > 960) closeNav();
    else syncSidebarInert(els.appShell.classList.contains('nav-open'));
  });

  /* ----------------------------------------------------------
     Public surface for later feature tasks
     ---------------------------------------------------------- */

  window.LY = {
    api,
    state,
    routes: ROUTES,
    navigate(path) {
      if (!state.user) return;
      setHash(path, false);
      onHashChange();
    },
    registerView(path, render) {
      if (!ROUTE_MAP.has(path) || typeof render !== 'function') return false;
      customViews.set(path, render);
      if (state.route === path) renderRoute(ROUTE_MAP.get(path));
      return true;
    },
    refreshUser: async () => {
      const user = await api('/api/auth/me');
      state.user = user;
      applyUser(user);
      return user;
    },
    prefillDraw,
    toast,
  };

  /* ----------------------------------------------------------
     Boot
     ---------------------------------------------------------- */

  async function boot() {
    const started = performance.now();
    let user = null;
    let offline = false;

    try {
      user = await api('/api/auth/me', { allow401: true });
    } catch (error) {
      if (error.status === 0) offline = true;
    }

    const remaining = 420 - (performance.now() - started);
    if (remaining > 0) await delay(remaining);

    els.bootScreen.classList.add('is-gone');
    window.setTimeout(() => {
      els.bootScreen.hidden = true;
    }, 460);

    if (user) {
      await loadModelsCatalog().catch(() => {});
      enterApp(user);
    } else if (offline) showLogin({ error: LOGIN_MESSAGES.network_error });
    else showLogin();
  }

  boot();
})();
