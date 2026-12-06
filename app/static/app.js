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

  const state = {
    user: null,
    route: null,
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
    if (!path || !routeAllowed(path)) {
      path = '/draw';
      setHash(path, true);
    }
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
    if (event.key === 'Escape') closeNav();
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

    if (user) enterApp(user);
    else if (offline) showLogin({ error: LOGIN_MESSAGES.network_error });
    else showLogin();
  }

  boot();
})();
