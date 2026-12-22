import { API_BASE, state } from './state.js';
import { escapeHtml, logTelemetry, refreshPastSessionsList, showToast } from './room_ui.js';

const AUTH_STORAGE_KEY = 'ai_interview_auth_token_v1';
let fetchInterceptorInstalled = false;

const authDom = {
  openAuthModalBtn: document.getElementById('openAuthModalBtn'),
  authHeaderLabel: document.getElementById('authHeaderLabel'),
  openTeamModalBtn: document.getElementById('openTeamModalBtn'),
  authModal: document.getElementById('authModal'),
  closeAuthModalBtn: document.getElementById('closeAuthModalBtn'),
  authAccountSummaryPanel: document.getElementById('authAccountSummaryPanel'),
  authFormsPanel: document.getElementById('authFormsPanel'),
  authAccountName: document.getElementById('authAccountName'),
  authAccountRoleBadge: document.getElementById('authAccountRoleBadge'),
  authAccountEmail: document.getElementById('authAccountEmail'),
  authEmailVerifiedBadge: document.getElementById('authEmailVerifiedBadge'),
  resendVerifyBtn: document.getElementById('resendVerifyBtn'),
  verifyEmailBox: document.getElementById('verifyEmailBox'),
  verifyEmailTokenInput: document.getElementById('verifyEmailTokenInput'),
  verifyEmailSubmitBtn: document.getElementById('verifyEmailSubmitBtn'),
  authOrgSwitchBox: document.getElementById('authOrgSwitchBox'),
  authOrgSelect: document.getElementById('authOrgSelect'),
  authSwitchOrgBtn: document.getElementById('authSwitchOrgBtn'),
  authOpenTeamShortcutBtn: document.getElementById('authOpenTeamShortcutBtn'),
  authLogoutBtn: document.getElementById('authLogoutBtn'),

  authTabLoginBtn: document.getElementById('authTabLoginBtn'),
  authTabRegisterBtn: document.getElementById('authTabRegisterBtn'),
  authTabForgotBtn: document.getElementById('authTabForgotBtn'),
  authLoginForm: document.getElementById('authLoginForm'),
  loginEmailInput: document.getElementById('loginEmailInput'),
  loginPasswordInput: document.getElementById('loginPasswordInput'),
  loginSubmitBtn: document.getElementById('loginSubmitBtn'),

  authRegisterForm: document.getElementById('authRegisterForm'),
  registerFullNameInput: document.getElementById('registerFullNameInput'),
  registerOrgNameInput: document.getElementById('registerOrgNameInput'),
  registerRoleSelect: document.getElementById('registerRoleSelect'),
  registerTeamInviteTokenInput: document.getElementById('registerTeamInviteTokenInput'),
  registerEmailInput: document.getElementById('registerEmailInput'),
  registerPasswordInput: document.getElementById('registerPasswordInput'),
  registerSubmitBtn: document.getElementById('registerSubmitBtn'),

  authForgotSection: document.getElementById('authForgotSection'),
  authForgotForm: document.getElementById('authForgotForm'),
  forgotEmailInput: document.getElementById('forgotEmailInput'),
  forgotSubmitBtn: document.getElementById('forgotSubmitBtn'),
  authResetForm: document.getElementById('authResetForm'),
  resetTokenInput: document.getElementById('resetTokenInput'),
  resetNewPasswordInput: document.getElementById('resetNewPasswordInput'),
  resetSubmitBtn: document.getElementById('resetSubmitBtn'),

  teamModal: document.getElementById('teamModal'),
  closeTeamModalBtn: document.getElementById('closeTeamModalBtn'),
  refreshTeamBtn: document.getElementById('refreshTeamBtn'),
  teamOrgMetaSubtitle: document.getElementById('teamOrgMetaSubtitle'),
  teamInviteForm: document.getElementById('teamInviteForm'),
  teamInviteEmailInput: document.getElementById('teamInviteEmailInput'),
  teamInviteRoleSelect: document.getElementById('teamInviteRoleSelect'),
  teamInviteResultBox: document.getElementById('teamInviteResultBox'),
  teamInviteSubmitBtn: document.getElementById('teamInviteSubmitBtn'),
  createOrgForm: document.getElementById('createOrgForm'),
  newOrgNameInput: document.getElementById('newOrgNameInput'),
  createOrgSubmitBtn: document.getElementById('createOrgSubmitBtn'),
  teamMembersList: document.getElementById('teamMembersList'),
  teamPendingInvitesList: document.getElementById('teamPendingInvitesList'),
};

function installAuthFetchInterceptor() {
  if (fetchInterceptorInstalled || typeof window === 'undefined' || !window.fetch) return;
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const token = state.inviteAccess || state.auth?.token;
    if (!token) return nativeFetch(input, init);
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    const isApiCall = url.startsWith('/api/v1/') || url.startsWith(`${API_BASE}/api/v1/`);
    if (!isApiCall) return nativeFetch(input, init);

    const headers = new Headers(init.headers || (typeof input !== 'string' && input.headers) || {});
    if (!headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    return nativeFetch(input, { ...init, headers });
  };
  fetchInterceptorInstalled = true;
}

function persistAuthToken(token) {
  state.auth.token = token || '';
  try {
    if (token) {
      window.localStorage.setItem(AUTH_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(AUTH_STORAGE_KEY);
    }
  } catch (_) {}
}

function loadStoredToken() {
  try {
    return window.localStorage.getItem(AUTH_STORAGE_KEY) || '';
  } catch (_) {
    return '';
  }
}

function setAuthTab(tabName) {
  const tabs = [
    { name: 'login', btn: authDom.authTabLoginBtn, el: authDom.authLoginForm },
    { name: 'register', btn: authDom.authTabRegisterBtn, el: authDom.authRegisterForm },
    { name: 'forgot', btn: authDom.authTabForgotBtn, el: authDom.authForgotSection },
  ];
  for (const item of tabs) {
    const active = item.name === tabName;
    if (item.el) item.el.classList.toggle('hidden', !active);
    if (item.btn) {
      item.btn.className = active
        ? 'px-2 py-1.5 rounded-lg bg-indigo-600 text-white font-semibold cursor-pointer'
        : 'px-2 py-1.5 rounded-lg text-slate-400 hover:text-white font-medium cursor-pointer';
    }
  }
}

function renderAuthUI() {
  const user = state.auth.user;
  const org = state.auth.organization;
  const isLoggedIn = Boolean(state.auth.token && user);

  if (authDom.authHeaderLabel) {
    if (isLoggedIn) {
      const label = org ? `${org.name} (${org.role || user.org_role || user.role})` : (user.full_name || user.email);
      authDom.authHeaderLabel.textContent = label.length > 26 ? `${label.slice(0, 24)}…` : label;
    } else {
      authDom.authHeaderLabel.textContent = 'Giriş yap';
    }
  }

  if (authDom.openTeamModalBtn) {
    authDom.openTeamModalBtn.classList.toggle('hidden', !(isLoggedIn && org));
    authDom.openTeamModalBtn.classList.toggle('inline-flex', Boolean(isLoggedIn && org));
  }

  if (authDom.authAccountSummaryPanel) {
    authDom.authAccountSummaryPanel.classList.toggle('hidden', !isLoggedIn);
  }
  if (authDom.authFormsPanel) {
    authDom.authFormsPanel.classList.toggle('hidden', isLoggedIn);
  }

  if (!isLoggedIn) return;

  if (authDom.authAccountName) {
    authDom.authAccountName.textContent = user.full_name || user.email || 'Kullanıcı';
  }
  if (authDom.authAccountEmail) {
    authDom.authAccountEmail.textContent = user.email || '';
  }
  if (authDom.authAccountRoleBadge) {
    authDom.authAccountRoleBadge.textContent = (org && org.role) || user.org_role || user.role || 'member';
  }
  if (authDom.authEmailVerifiedBadge) {
    if (user.is_email_verified) {
      authDom.authEmailVerifiedBadge.textContent = '✓ E-posta doğrulandı';
      authDom.authEmailVerifiedBadge.className = 'text-[11px] text-emerald-400 font-medium';
    } else {
      authDom.authEmailVerifiedBadge.textContent = 'E-posta henüz doğrulanmadı';
      authDom.authEmailVerifiedBadge.className = 'text-[11px] text-amber-300';
    }
  }
  if (authDom.verifyEmailBox) {
    authDom.verifyEmailBox.classList.toggle('hidden', Boolean(user.is_email_verified));
  }
  if (authDom.verifyEmailTokenInput && state.auth.pendingVerificationToken && !authDom.verifyEmailTokenInput.value) {
    authDom.verifyEmailTokenInput.value = state.auth.pendingVerificationToken;
  }

  if (authDom.authOrgSelect) {
    const orgs = state.auth.organizations || [];
    authDom.authOrgSelect.innerHTML = orgs.length
      ? orgs
          .map(
            (o) =>
              `<option value="${escapeHtml(o.id)}" ${org && o.id === org.id ? 'selected' : ''}>${escapeHtml(o.name)} (${escapeHtml(o.role || 'member')})</option>`
          )
          .join('')
      : '<option value="">Çalışma alanı yok</option>';
  }
  if (authDom.authOrgSwitchBox) {
    authDom.authOrgSwitchBox.classList.toggle('hidden', !(state.auth.organizations && state.auth.organizations.length));
  }
}

export async function refreshAuthProfile() {
  if (!state.auth.token) {
    state.auth.user = null;
    state.auth.organization = null;
    state.auth.organizations = [];
    renderAuthUI();
    return false;
  }
  try {
    const res = await fetch(`${API_BASE}/api/v1/auth/me`);
    if (!res.ok) {
      persistAuthToken('');
      state.auth.user = null;
      state.auth.organization = null;
      state.auth.organizations = [];
      renderAuthUI();
      return false;
    }
    const data = await res.json();
    state.auth.user = data;
    state.auth.organization = data.organization || null;
    state.auth.organizations = data.organizations || [];
    renderAuthUI();
    return true;
  } catch (_) {
    renderAuthUI();
    return false;
  }
}

export function openAuthModal(defaultTab = 'login') {
  if (!authDom.authModal) return;
  setAuthTab(defaultTab);
  renderAuthUI();
  authDom.authModal.classList.remove('hidden');
  authDom.authModal.classList.add('flex');
}

export function closeAuthModal() {
  if (!authDom.authModal) return;
  authDom.authModal.classList.add('hidden');
  authDom.authModal.classList.remove('flex');
}

export async function loadTeamMembers() {
  if (!state.auth.token) return;
  try {
    const res = await fetch(`${API_BASE}/api/v1/orgs/members`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

    const org = data.organization;
    const myRole = (state.auth.organization && state.auth.organization.role) || (state.auth.user && state.auth.user.org_role);
    const isAdmin = myRole === 'admin';

    if (authDom.teamOrgMetaSubtitle && org) {
      authDom.teamOrgMetaSubtitle.textContent = `${org.name} · slug: ${org.slug} · plan: ${org.plan.toUpperCase()}`;
    }

    if (authDom.teamMembersList) {
      const members = data.members || [];
      if (!members.length) {
        authDom.teamMembersList.innerHTML = '<p class="text-slate-500 italic">Henüz ekip üyesi yok.</p>';
      } else {
        authDom.teamMembersList.innerHTML = members
          .map((m) => {
            const roleControls = isAdmin
              ? `<div class="flex items-center gap-1.5">
                  <select data-member-role-id="${escapeHtml(m.user_id)}" class="team-role-select rounded bg-slate-900 border border-slate-700 px-2 py-1 text-[11px] text-slate-200">
                    ${['admin', 'recruiter', 'hiring_manager', 'viewer']
                      .map((r) => `<option value="${r}" ${m.role === r ? 'selected' : ''}>${r}</option>`)
                      .join('')}
                  </select>
                  <button type="button" data-remove-member-id="${escapeHtml(m.user_id)}" class="team-remove-btn px-2 py-1 rounded bg-rose-600/20 hover:bg-rose-600 text-rose-300 hover:text-white text-[11px] cursor-pointer">Çıkar</button>
                </div>`
              : `<span class="px-2 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-cyan-300 text-[11px]">${escapeHtml(m.role)}</span>`;
            return `<div class="flex items-center justify-between gap-3 rounded-xl bg-slate-950 border border-slate-800 px-3.5 py-2.5">
              <div class="min-w-0">
                <div class="font-semibold text-slate-100 truncate">${escapeHtml(m.full_name || m.email)}</div>
                <div class="text-[11px] text-slate-400 truncate">${escapeHtml(m.email)} ${m.is_email_verified ? '· ✓ Doğrulanmış' : ''}</div>
              </div>
              ${roleControls}
            </div>`;
          })
          .join('');

        authDom.teamMembersList.querySelectorAll('.team-role-select').forEach((sel) => {
          sel.addEventListener('change', async () => {
            const uid = sel.getAttribute('data-member-role-id');
            try {
              const r = await fetch(`${API_BASE}/api/v1/orgs/members/${uid}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ role: sel.value }),
              });
              const body = await r.json();
              if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
              showToast('Üye rolü güncellendi.', 'success');
              await loadTeamMembers();
            } catch (err) {
              showToast(err.message, 'error');
              await loadTeamMembers();
            }
          });
        });

        authDom.teamMembersList.querySelectorAll('.team-remove-btn').forEach((btn) => {
          btn.addEventListener('click', async () => {
            const uid = btn.getAttribute('data-remove-member-id');
            try {
              const r = await fetch(`${API_BASE}/api/v1/orgs/members/${uid}`, { method: 'DELETE' });
              const body = await r.json();
              if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
              showToast('Üye organizasyondan çıkarıldı.', 'info');
              await loadTeamMembers();
            } catch (err) {
              showToast(err.message, 'error');
            }
          });
        });
      }
    }

    if (authDom.teamPendingInvitesList) {
      const invites = data.pending_invites || [];
      if (!invites.length) {
        authDom.teamPendingInvitesList.innerHTML = '<p class="text-slate-500 italic">Bekleyen davet bulunmuyor.</p>';
      } else {
        authDom.teamPendingInvitesList.innerHTML = invites
          .map(
            (inv) => `<div class="flex items-center justify-between gap-2 rounded-xl bg-slate-950/70 border border-slate-800 px-3.5 py-2">
              <div class="min-w-0">
                <div class="text-slate-200 font-medium truncate">${escapeHtml(inv.email)} <span class="text-indigo-300">(${escapeHtml(inv.role)})</span></div>
                <div class="text-[10px] text-slate-500 font-mono truncate">Kod: ${escapeHtml(inv.token)}</div>
              </div>
              <span class="text-[10px] px-2 py-0.5 rounded bg-slate-800 ${inv.is_expired ? 'text-rose-300' : 'text-amber-300'}">${inv.is_expired ? 'Süresi Doldu' : 'Bekliyor'}</span>
            </div>`
          )
          .join('');
      }
    }
  } catch (err) {
    showToast(`Ekip listesi yüklenemedi: ${err.message}`, 'error');
  }
}

export async function openTeamModal() {
  if (!authDom.teamModal) return;
  if (!state.auth.token) {
    openAuthModal('login');
    showToast('Ekip yönetimi için önce giriş yapın.', 'warning');
    return;
  }
  closeAuthModal();
  authDom.teamModal.classList.remove('hidden');
  authDom.teamModal.classList.add('flex');
  await loadTeamMembers();
}

export function closeTeamModal() {
  if (!authDom.teamModal) return;
  authDom.teamModal.classList.add('hidden');
  authDom.teamModal.classList.remove('flex');
}

export function initAuthWorkspace() {
  installAuthFetchInterceptor();
  const stored = loadStoredToken();
  if (stored) {
    state.auth.token = stored;
    refreshAuthProfile();
  } else {
    renderAuthUI();
  }

  if (authDom.openAuthModalBtn) {
    authDom.openAuthModalBtn.addEventListener('click', () => openAuthModal('login'));
  }
  if (authDom.closeAuthModalBtn) {
    authDom.closeAuthModalBtn.addEventListener('click', closeAuthModal);
  }
  if (authDom.authModal) {
    authDom.authModal.addEventListener('click', (e) => {
      if (e.target === authDom.authModal) closeAuthModal();
    });
  }

  if (authDom.openTeamModalBtn) {
    authDom.openTeamModalBtn.addEventListener('click', openTeamModal);
  }
  if (authDom.authOpenTeamShortcutBtn) {
    authDom.authOpenTeamShortcutBtn.addEventListener('click', openTeamModal);
  }
  if (authDom.closeTeamModalBtn) {
    authDom.closeTeamModalBtn.addEventListener('click', closeTeamModal);
  }
  if (authDom.refreshTeamBtn) {
    authDom.refreshTeamBtn.addEventListener('click', loadTeamMembers);
  }
  if (authDom.teamModal) {
    authDom.teamModal.addEventListener('click', (e) => {
      if (e.target === authDom.teamModal) closeTeamModal();
    });
  }

  if (authDom.authTabLoginBtn) authDom.authTabLoginBtn.addEventListener('click', () => setAuthTab('login'));
  if (authDom.authTabRegisterBtn) authDom.authTabRegisterBtn.addEventListener('click', () => setAuthTab('register'));
  if (authDom.authTabForgotBtn) authDom.authTabForgotBtn.addEventListener('click', () => setAuthTab('forgot'));

  if (authDom.authLoginForm) {
    authDom.authLoginForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await fetch(`${API_BASE}/api/v1/auth/login`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            email: authDom.loginEmailInput.value.trim(),
            password: authDom.loginPasswordInput.value,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        persistAuthToken(data.access_token);
        await refreshAuthProfile();
        refreshPastSessionsList();
        showToast('Başarıyla giriş yapıldı.', 'success');
        logTelemetry('AUTH', 'LOGIN_OK', data.user && data.user.email);
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.authRegisterForm) {
    authDom.authRegisterForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const body = {
          email: authDom.registerEmailInput.value.trim(),
          password: authDom.registerPasswordInput.value,
          role: authDom.registerRoleSelect.value,
          full_name: authDom.registerFullNameInput.value.trim() || null,
          organization_name: authDom.registerOrgNameInput.value.trim() || null,
          team_invite_token: authDom.registerTeamInviteTokenInput.value.trim() || null,
        };
        const res = await fetch(`${API_BASE}/api/v1/auth/register`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        persistAuthToken(data.access_token);
        if (data.verification_token) {
          state.auth.pendingVerificationToken = data.verification_token;
        }
        await refreshAuthProfile();
        refreshPastSessionsList();
        showToast('Hesabınız ve çalışma alanınız oluşturuldu.', 'success');
        logTelemetry('AUTH', 'REGISTER_OK', data.user && data.user.email);
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.verifyEmailSubmitBtn) {
    authDom.verifyEmailSubmitBtn.addEventListener('click', async () => {
      const token = (authDom.verifyEmailTokenInput && authDom.verifyEmailTokenInput.value.trim()) || '';
      if (!token) {
        showToast('Lütfen doğrulama jetonunu girin.', 'warning');
        return;
      }
      try {
        const res = await fetch(`${API_BASE}/api/v1/auth/verify-email`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ token }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        state.auth.pendingVerificationToken = '';
        await refreshAuthProfile();
        showToast('E-posta adresiniz başarıyla doğrulandı.', 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.resendVerifyBtn) {
    authDom.resendVerifyBtn.addEventListener('click', async () => {
      try {
        const res = await fetch(`${API_BASE}/api/v1/auth/resend-verification`, { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (data.verification_token && authDom.verifyEmailTokenInput) {
          state.auth.pendingVerificationToken = data.verification_token;
          authDom.verifyEmailTokenInput.value = data.verification_token;
        }
        showToast(data.message || 'Yeni doğrulama kodu üretildi.', 'info');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.authForgotForm) {
    authDom.authForgotForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await fetch(`${API_BASE}/api/v1/auth/forgot-password`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: authDom.forgotEmailInput.value.trim() }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (data.reset_token && authDom.resetTokenInput) {
          authDom.resetTokenInput.value = data.reset_token;
        }
        showToast(data.message || 'Sıfırlama talimatı oluşturuldu.', 'info');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.authResetForm) {
    authDom.authResetForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await fetch(`${API_BASE}/api/v1/auth/reset-password`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            token: authDom.resetTokenInput.value.trim(),
            new_password: authDom.resetNewPasswordInput.value,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        authDom.resetTokenInput.value = '';
        authDom.resetNewPasswordInput.value = '';
        setAuthTab('login');
        showToast(data.message || 'Şifreniz güncellendi.', 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.authSwitchOrgBtn) {
    authDom.authSwitchOrgBtn.addEventListener('click', async () => {
      const orgId = authDom.authOrgSelect && authDom.authOrgSelect.value;
      if (!orgId) return;
      try {
        const res = await fetch(`${API_BASE}/api/v1/orgs/switch`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ org_id: orgId }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        persistAuthToken(data.access_token);
        await refreshAuthProfile();
        refreshPastSessionsList();
        showToast(`Çalışma alanı değiştirildi: ${data.organization.name}`, 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.authLogoutBtn) {
    authDom.authLogoutBtn.addEventListener('click', () => {
      persistAuthToken('');
      state.auth.user = null;
      state.auth.organization = null;
      state.auth.organizations = [];
      state.auth.pendingVerificationToken = '';
      renderAuthUI();
      closeTeamModal();
      refreshPastSessionsList();
      showToast('Oturum kapatıldı.', 'info');
    });
  }

  if (authDom.teamInviteForm) {
    authDom.teamInviteForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await fetch(`${API_BASE}/api/v1/orgs/members/invite`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            email: authDom.teamInviteEmailInput.value.trim(),
            role: authDom.teamInviteRoleSelect.value,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        authDom.teamInviteEmailInput.value = '';
        if (authDom.teamInviteResultBox) {
          authDom.teamInviteResultBox.textContent = `Davet kodu: ${data.token}`;
        }
        showToast(`${data.email} için ekip daveti oluşturuldu.`, 'success');
        await loadTeamMembers();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (authDom.createOrgForm) {
    authDom.createOrgForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await fetch(`${API_BASE}/api/v1/orgs`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: authDom.newOrgNameInput.value.trim() }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        authDom.newOrgNameInput.value = '';
        persistAuthToken(data.access_token);
        await refreshAuthProfile();
        await loadTeamMembers();
        refreshPastSessionsList();
        showToast(`Yeni çalışma alanı oluşturuldu: ${data.organization.name}`, 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  initSsoButtons();
  loadPublicBrandingFromQuery();
}

function applyCompanyBranding(branding) {
  if (!branding || typeof branding !== 'object') return;
  if (branding.brand_color) {
    document.documentElement.style.setProperty('--brand-color', branding.brand_color);
  }
  const brandEl = document.querySelector('.brand');
  if (brandEl && branding.company_name) {
    const logoSrc = branding.logo_url || '/frontend/favicon.svg';
    brandEl.innerHTML = `<img src="${escapeHtml(logoSrc)}" alt="" width="36" height="36">${escapeHtml(branding.company_name)}`;
  }
  const introSub = document.querySelector('#setup .landscape p');
  if (introSub && branding.welcome_message) {
    introSub.textContent = branding.welcome_message;
  }
}

async function loadPublicBrandingFromQuery() {
  try {
    const params = new URLSearchParams(window.location.search);
    const orgSlug = params.get('org');
    const url = orgSlug
      ? `${API_BASE}/api/v1/orgs/public/${encodeURIComponent(orgSlug)}/branding`
      : `${API_BASE}/api/v1/orgs/branding`;
    const res = await fetch(url);
    if (res.ok) applyCompanyBranding(await res.json());
  } catch (_) {}
}

function initSsoButtons() {
  if (!authDom.authLoginForm || authDom.authLoginForm.querySelector('[data-sso-box]')) return;
  const box = document.createElement('div');
  box.setAttribute('data-sso-box', '1');
  box.className = 'pt-2 border-t border-slate-800 space-y-2';
  box.innerHTML = `
    <div class="text-[11px] text-slate-400 text-center">Kurumsal Tek Oturum (SSO)</div>
    <div class="grid grid-cols-2 gap-2">
      <button type="button" data-sso-provider="google" class="px-3 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 text-xs font-semibold cursor-pointer">Google ile Devam Et</button>
      <button type="button" data-sso-provider="microsoft" class="px-3 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 text-xs font-semibold cursor-pointer">Microsoft ile Devam Et</button>
    </div>
  `;
  authDom.authLoginForm.appendChild(box);
  box.querySelectorAll('[data-sso-provider]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const provider = btn.getAttribute('data-sso-provider');
      try {
        const res = await fetch(`${API_BASE}/api/v1/auth/oauth/${encodeURIComponent(provider)}`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        window.location.href = data.authorization_url;
      } catch (err) {
        showToast(err.message, 'warning');
      }
    });
  });
}
