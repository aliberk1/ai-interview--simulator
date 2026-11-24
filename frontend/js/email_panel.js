import { API_BASE } from './state.js';
import { escapeHtml, logTelemetry, showToast } from './room_ui.js';

let templatesByKey = {};

const emailDom = {
  openEmailModalBtn: document.getElementById('openEmailModalBtn'),
  emailModal: document.getElementById('emailModal'),
  closeEmailModalBtn: document.getElementById('closeEmailModalBtn'),
  emailTabTemplatesBtn: document.getElementById('emailTabTemplatesBtn'),
  emailTabSettingsBtn: document.getElementById('emailTabSettingsBtn'),
  emailTabLogsBtn: document.getElementById('emailTabLogsBtn'),
  emailTemplatesPanel: document.getElementById('emailTemplatesPanel'),
  emailSettingsForm: document.getElementById('emailSettingsForm'),
  emailLogsPanel: document.getElementById('emailLogsPanel'),

  emailTemplateForm: document.getElementById('emailTemplateForm'),
  emailTemplateKeySelect: document.getElementById('emailTemplateKeySelect'),
  emailTemplateSubjectInput: document.getElementById('emailTemplateSubjectInput'),
  emailTemplateHtmlInput: document.getElementById('emailTemplateHtmlInput'),
  emailTemplatePreviewBtn: document.getElementById('emailTemplatePreviewBtn'),
  emailTemplateSaveBtn: document.getElementById('emailTemplateSaveBtn'),
  emailTestRecipientInput: document.getElementById('emailTestRecipientInput'),
  emailTestSendBtn: document.getElementById('emailTestSendBtn'),
  emailTestStatusLabel: document.getElementById('emailTestStatusLabel'),
  emailPreviewSubject: document.getElementById('emailPreviewSubject'),
  emailPreviewHtmlBox: document.getElementById('emailPreviewHtmlBox'),

  emailProviderSelect: document.getElementById('emailProviderSelect'),
  emailFromAddressInput: document.getElementById('emailFromAddressInput'),
  emailFromNameInput: document.getElementById('emailFromNameInput'),
  emailReplyToInput: document.getElementById('emailReplyToInput'),
  emailSmtpHostInput: document.getElementById('emailSmtpHostInput'),
  emailSmtpPortInput: document.getElementById('emailSmtpPortInput'),
  emailSmtpUserInput: document.getElementById('emailSmtpUserInput'),
  emailSmtpPassInput: document.getElementById('emailSmtpPassInput'),
  emailApiKeyInput: document.getElementById('emailApiKeyInput'),
  emailSmtpTlsCheckbox: document.getElementById('emailSmtpTlsCheckbox'),
  emailSettingsSaveBtn: document.getElementById('emailSettingsSaveBtn'),

  emailRunRemindersBtn: document.getElementById('emailRunRemindersBtn'),
  emailRefreshLogsBtn: document.getElementById('emailRefreshLogsBtn'),
  emailLogsTableBody: document.getElementById('emailLogsTableBody'),
};

function setEmailTab(tab) {
  const tabs = [
    { name: 'templates', btn: emailDom.emailTabTemplatesBtn, panel: emailDom.emailTemplatesPanel },
    { name: 'settings', btn: emailDom.emailTabSettingsBtn, panel: emailDom.emailSettingsForm },
    { name: 'logs', btn: emailDom.emailTabLogsBtn, panel: emailDom.emailLogsPanel },
  ];
  for (const t of tabs) {
    const active = t.name === tab;
    if (t.panel) t.panel.classList.toggle('hidden', !active);
    if (t.btn) {
      t.btn.className = active
        ? 'px-3 py-1.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold cursor-pointer'
        : 'px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold cursor-pointer';
    }
  }
}

function populateSelectedTemplateEditor() {
  const key = (emailDom.emailTemplateKeySelect && emailDom.emailTemplateKeySelect.value) || 'interview_invite';
  const tpl = templatesByKey[key];
  if (!tpl) return;
  if (emailDom.emailTemplateSubjectInput) emailDom.emailTemplateSubjectInput.value = tpl.subject || '';
  if (emailDom.emailTemplateHtmlInput) emailDom.emailTemplateHtmlInput.value = tpl.html_body || '';
}

async function loadEmailTemplates() {
  try {
    const res = await fetch(`${API_BASE}/api/v1/emails/templates`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    templatesByKey = {};
    for (const t of data.templates || []) {
      templatesByKey[t.template_key] = t;
    }
    populateSelectedTemplateEditor();
  } catch (err) {
    showToast(`Şablonlar yüklenemedi: ${err.message}`, 'error');
  }
}

async function loadEmailSettings() {
  try {
    const res = await fetch(`${API_BASE}/api/v1/emails/settings`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    if (emailDom.emailProviderSelect) emailDom.emailProviderSelect.value = data.provider || 'mock';
    if (emailDom.emailFromAddressInput) emailDom.emailFromAddressInput.value = data.from_email || '';
    if (emailDom.emailFromNameInput) emailDom.emailFromNameInput.value = data.from_name || '';
    if (emailDom.emailReplyToInput) emailDom.emailReplyToInput.value = data.reply_to || '';
    if (emailDom.emailSmtpHostInput) emailDom.emailSmtpHostInput.value = data.smtp_host || '';
    if (emailDom.emailSmtpPortInput) emailDom.emailSmtpPortInput.value = String(data.smtp_port || 587);
    if (emailDom.emailSmtpUserInput) emailDom.emailSmtpUserInput.value = data.smtp_username || '';
    if (emailDom.emailSmtpTlsCheckbox) emailDom.emailSmtpTlsCheckbox.checked = Boolean(data.smtp_use_tls);
  } catch (err) {
    showToast(`E-posta ayarları yüklenemedi: ${err.message}`, 'error');
  }
}

async function loadEmailLogs() {
  if (!emailDom.emailLogsTableBody) return;
  try {
    const res = await fetch(`${API_BASE}/api/v1/emails/logs`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    const logs = data.logs || [];
    if (!logs.length) {
      emailDom.emailLogsTableBody.innerHTML =
        '<tr><td colspan="5" class="px-3 py-4 text-center text-slate-500 italic">Henüz e-posta gönderimi bulunmuyor.</td></tr>';
      return;
    }
    const badgeClass = {
      sent: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35',
      opened: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35',
      failed: 'bg-rose-500/15 text-rose-300 border-rose-500/35',
    };
    emailDom.emailLogsTableBody.innerHTML = logs
      .map(
        (l) => `<tr class="hover:bg-slate-900/50">
          <td class="px-3 py-2 text-slate-200">${escapeHtml(l.recipient_email)}</td>
          <td class="px-3 py-2 font-mono text-[11px] text-indigo-300">${escapeHtml(l.template_key)}</td>
          <td class="px-3 py-2 text-slate-300 truncate max-w-[240px]">${escapeHtml(l.subject)}</td>
          <td class="px-3 py-2 text-[11px] text-slate-400">${escapeHtml(l.provider)}</td>
          <td class="px-3 py-2"><span class="px-2 py-0.5 rounded-full border text-[10px] font-semibold ${
            badgeClass[l.status] || 'bg-slate-800 text-slate-300 border-slate-700'
          }">${escapeHtml(l.status)}</span></td>
        </tr>`
      )
      .join('');
  } catch (err) {
    showToast(`E-posta geçmişi yüklenemedi: ${err.message}`, 'error');
  }
}

export async function openEmailModal() {
  if (!emailDom.emailModal) return;
  setEmailTab('templates');
  emailDom.emailModal.classList.remove('hidden');
  emailDom.emailModal.classList.add('flex');
  await Promise.all([loadEmailTemplates(), loadEmailSettings(), loadEmailLogs()]);
}

export function closeEmailModal() {
  if (!emailDom.emailModal) return;
  emailDom.emailModal.classList.add('hidden');
  emailDom.emailModal.classList.remove('flex');
}

export function initEmailPanel() {
  if (emailDom.openEmailModalBtn) emailDom.openEmailModalBtn.addEventListener('click', openEmailModal);
  if (emailDom.closeEmailModalBtn) emailDom.closeEmailModalBtn.addEventListener('click', closeEmailModal);
  if (emailDom.emailModal) {
    emailDom.emailModal.addEventListener('click', (e) => {
      if (e.target === emailDom.emailModal) closeEmailModal();
    });
  }
  if (emailDom.emailTabTemplatesBtn) {
    emailDom.emailTabTemplatesBtn.addEventListener('click', () => setEmailTab('templates'));
  }
  if (emailDom.emailTabSettingsBtn) {
    emailDom.emailTabSettingsBtn.addEventListener('click', () => {
      setEmailTab('settings');
      loadEmailSettings();
    });
  }
  if (emailDom.emailTabLogsBtn) {
    emailDom.emailTabLogsBtn.addEventListener('click', () => {
      setEmailTab('logs');
      loadEmailLogs();
    });
  }
  if (emailDom.emailTemplateKeySelect) {
    emailDom.emailTemplateKeySelect.addEventListener('change', populateSelectedTemplateEditor);
  }

  if (emailDom.emailTemplatePreviewBtn) {
    emailDom.emailTemplatePreviewBtn.addEventListener('click', async () => {
      const key = emailDom.emailTemplateKeySelect.value;
      try {
        const res = await fetch(`${API_BASE}/api/v1/emails/templates/${key}/preview`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            subject: emailDom.emailTemplateSubjectInput.value,
            html_body: emailDom.emailTemplateHtmlInput.value,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (emailDom.emailPreviewSubject) {
          emailDom.emailPreviewSubject.textContent = `Konu: ${data.subject}`;
        }
        if (emailDom.emailPreviewHtmlBox) {
          emailDom.emailPreviewHtmlBox.innerHTML = data.rendered_html;
        }
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (emailDom.emailTemplateForm) {
    emailDom.emailTemplateForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const key = emailDom.emailTemplateKeySelect.value;
      try {
        const res = await fetch(`${API_BASE}/api/v1/emails/templates/${key}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            subject: emailDom.emailTemplateSubjectInput.value.trim(),
            html_body: emailDom.emailTemplateHtmlInput.value.trim(),
            is_active: true,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        templatesByKey[key] = data;
        showToast('E-posta şablonu kaydedildi.', 'success');
        logTelemetry('EMAIL', 'TEMPLATE_SAVED', key);
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (emailDom.emailTestSendBtn) {
    emailDom.emailTestSendBtn.addEventListener('click', async () => {
      const toEmail = (emailDom.emailTestRecipientInput && emailDom.emailTestRecipientInput.value.trim()) || '';
      if (!toEmail) {
        showToast('Test maili için bir e-posta adresi girin.', 'warning');
        return;
      }
      try {
        const res = await fetch(`${API_BASE}/api/v1/emails/test`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            to_email: toEmail,
            template_key: emailDom.emailTemplateKeySelect.value,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        const statusText = data.sent
          ? `✓ Test maili gönderildi (${data.log.provider})`
          : `⚠ Gönderim başarısız: ${data.log.error_message || 'Hata'}`;
        if (emailDom.emailTestStatusLabel) emailDom.emailTestStatusLabel.textContent = statusText;
        showToast(statusText, data.sent ? 'success' : 'warning');
        await loadEmailLogs();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (emailDom.emailSettingsForm) {
    emailDom.emailSettingsForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await fetch(`${API_BASE}/api/v1/emails/settings`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            provider: emailDom.emailProviderSelect.value,
            from_email: emailDom.emailFromAddressInput.value.trim(),
            from_name: emailDom.emailFromNameInput.value.trim(),
            reply_to: emailDom.emailReplyToInput.value.trim() || null,
            smtp_host: emailDom.emailSmtpHostInput.value.trim() || null,
            smtp_port: Number(emailDom.emailSmtpPortInput.value) || 587,
            smtp_username: emailDom.emailSmtpUserInput.value.trim() || null,
            smtp_password: emailDom.emailSmtpPassInput.value || null,
            api_key: emailDom.emailApiKeyInput.value || null,
            smtp_use_tls: Boolean(emailDom.emailSmtpTlsCheckbox.checked),
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        emailDom.emailSmtpPassInput.value = '';
        emailDom.emailApiKeyInput.value = '';
        showToast(`E-posta ayarları kaydedildi (${data.provider}).`, 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (emailDom.emailRefreshLogsBtn) {
    emailDom.emailRefreshLogsBtn.addEventListener('click', loadEmailLogs);
  }

  if (emailDom.emailRunRemindersBtn) {
    emailDom.emailRunRemindersBtn.addEventListener('click', async () => {
      try {
        const res = await fetch(`${API_BASE}/api/v1/emails/reminders/run`, { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        showToast(
          `Hatırlatma kontrolü tamamlandı: ${data.sent_24h} adet 24s, ${data.sent_2h} adet 2s maili gönderildi.`,
          'info'
        );
        await loadEmailLogs();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }
}
