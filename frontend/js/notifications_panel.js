import { API_BASE } from './state.js';
import { escapeHtml, logTelemetry, showToast } from './room_ui.js';

let currentNotifSettings = null;

const notifDom = {
  openNotificationsModalBtn: document.getElementById('openNotificationsModalBtn'),
  notificationsModal: document.getElementById('notificationsModal'),
  closeNotificationsModalBtn: document.getElementById('closeNotificationsModalBtn'),
  notifTabRulesBtn: document.getElementById('notifTabRulesBtn'),
  notifTabTestBtn: document.getElementById('notifTabTestBtn'),
  notifTabLogsBtn: document.getElementById('notifTabLogsBtn'),
  notifRulesPanel: document.getElementById('notifRulesPanel'),
  notifTestPanel: document.getElementById('notifTestPanel'),
  notifLogsPanel: document.getElementById('notifLogsPanel'),

  notifSettingsForm: document.getElementById('notifSettingsForm'),
  notifEnabledCheckbox: document.getElementById('notifEnabledCheckbox'),
  notifOnCompleteCheckbox: document.getElementById('notifOnCompleteCheckbox'),
  notifOnTechIssueCheckbox: document.getElementById('notifOnTechIssueCheckbox'),
  notifMinScoreInput: document.getElementById('notifMinScoreInput'),
  notifEmailRecipientsInput: document.getElementById('notifEmailRecipientsInput'),
  notifSlackWebhookInput: document.getElementById('notifSlackWebhookInput'),
  notifSlackChannelInput: document.getElementById('notifSlackChannelInput'),
  notifTeamsWebhookInput: document.getElementById('notifTeamsWebhookInput'),
  notifWebhookStatusBadge: document.getElementById('notifWebhookStatusBadge'),
  notifSettingsSaveBtn: document.getElementById('notifSettingsSaveBtn'),

  notifAddRuleForm: document.getElementById('notifAddRuleForm'),
  notifRuleNameInput: document.getElementById('notifRuleNameInput'),
  notifRuleEventSelect: document.getElementById('notifRuleEventSelect'),
  notifRuleMinScoreInput: document.getElementById('notifRuleMinScoreInput'),
  notifRuleSlackChannelInput: document.getElementById('notifRuleSlackChannelInput'),
  notifRuleEmailsInput: document.getElementById('notifRuleEmailsInput'),
  notifRuleChEmailCheckbox: document.getElementById('notifRuleChEmailCheckbox'),
  notifRuleChSlackCheckbox: document.getElementById('notifRuleChSlackCheckbox'),
  notifRuleChTeamsCheckbox: document.getElementById('notifRuleChTeamsCheckbox'),
  notifAddRuleBtn: document.getElementById('notifAddRuleBtn'),
  notifRulesList: document.getElementById('notifRulesList'),

  notifTestForm: document.getElementById('notifTestForm'),
  notifTestChannelSelect: document.getElementById('notifTestChannelSelect'),
  notifTestEventSelect: document.getElementById('notifTestEventSelect'),
  notifTestScoreInput: document.getElementById('notifTestScoreInput'),
  notifTestEmailInput: document.getElementById('notifTestEmailInput'),
  notifTestSendBtn: document.getElementById('notifTestSendBtn'),
  notifTestStatusLabel: document.getElementById('notifTestStatusLabel'),
  notifTestPreviewBox: document.getElementById('notifTestPreviewBox'),

  notifRefreshLogsBtn: document.getElementById('notifRefreshLogsBtn'),
  notifLogsTableBody: document.getElementById('notifLogsTableBody'),
};

function parseEmailList(raw) {
  return String(raw || '')
    .split(/[,;\n]+/)
    .map((x) => x.trim())
    .filter((x) => x.includes('@'));
}

function setNotifTab(tab) {
  const tabs = [
    { name: 'rules', btn: notifDom.notifTabRulesBtn, panel: notifDom.notifRulesPanel },
    { name: 'test', btn: notifDom.notifTabTestBtn, panel: notifDom.notifTestPanel },
    { name: 'logs', btn: notifDom.notifTabLogsBtn, panel: notifDom.notifLogsPanel },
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

function renderRulesList(rules) {
  if (!notifDom.notifRulesList) return;
  if (!rules || !rules.length) {
    notifDom.notifRulesList.innerHTML =
      '<div class="rounded-lg border border-dashed border-slate-800 p-3 text-slate-500 italic text-center">Henüz özel kural yok. Varsayılan şirket kanalları kullanılır.</div>';
    return;
  }
  const eventLabels = {
    interview_completed: 'Mülakat Tamamlandı',
    technical_issue: 'Teknik Sorun',
    all: 'Tüm Olaylar',
  };
  notifDom.notifRulesList.innerHTML = rules
    .map((rule) => {
      const chBadges = (rule.channels || [])
        .map(
          (ch) =>
            `<span class="px-1.5 py-0.5 rounded bg-indigo-500/15 border border-indigo-500/35 text-indigo-300 font-mono text-[10px]">${escapeHtml(ch)}</span>`
        )
        .join(' ');
      const condParts = [];
      if (rule.min_score !== null && rule.min_score !== undefined) {
        condParts.push(`Skor >= ${rule.min_score}`);
      }
      if (rule.slack_channel) {
        condParts.push(`Kanal: ${rule.slack_channel}`);
      }
      if (rule.email_recipients && rule.email_recipients.length) {
        condParts.push(`Mail: ${rule.email_recipients.join(', ')}`);
      }
      return `<div class="rounded-lg bg-slate-900 border border-slate-800 p-3 flex items-start justify-between gap-3">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-semibold text-white">${escapeHtml(rule.name)}</span>
            <span class="px-2 py-0.5 rounded-full bg-slate-800 text-cyan-300 text-[10px]">${escapeHtml(eventLabels[rule.event_type] || rule.event_type)}</span>
            ${chBadges}
          </div>
          ${
            condParts.length
              ? `<div class="text-[11px] text-slate-400">${escapeHtml(condParts.join(' · '))}</div>`
              : ''
          }
        </div>
        <button type="button" data-delete-rule-id="${escapeHtml(rule.id)}" class="notif-delete-rule-btn shrink-0 px-2 py-1 rounded bg-rose-500/15 hover:bg-rose-600 border border-rose-500/30 text-rose-300 hover:text-white text-[11px] font-semibold cursor-pointer">Sil</button>
      </div>`;
    })
    .join('');

  notifDom.notifRulesList.querySelectorAll('.notif-delete-rule-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const ruleId = btn.getAttribute('data-delete-rule-id');
      if (!ruleId) return;
      try {
        const res = await fetch(
          `${API_BASE}/api/v1/notifications/rules/${encodeURIComponent(ruleId)}`,
          { method: 'DELETE' }
        );
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        currentNotifSettings = data.settings;
        renderRulesList(data.settings.rules || []);
        showToast('Bildirim kuralı silindi.', 'info');
      } catch (err) {
        showToast(`Kural silinemedi: ${err.message}`, 'error');
      }
    });
  });
}

function applySettingsToForm(data) {
  currentNotifSettings = data;
  if (notifDom.notifEnabledCheckbox) notifDom.notifEnabledCheckbox.checked = Boolean(data.enabled);
  if (notifDom.notifOnCompleteCheckbox) {
    notifDom.notifOnCompleteCheckbox.checked = Boolean(data.notify_on_interview_complete);
  }
  if (notifDom.notifOnTechIssueCheckbox) {
    notifDom.notifOnTechIssueCheckbox.checked = Boolean(data.notify_on_technical_issue);
  }
  if (notifDom.notifMinScoreInput) {
    notifDom.notifMinScoreInput.value = String(data.min_score_threshold || 0);
  }
  if (notifDom.notifEmailRecipientsInput) {
    notifDom.notifEmailRecipientsInput.value = (data.email_recipients || []).join(', ');
  }
  if (notifDom.notifSlackChannelInput) {
    notifDom.notifSlackChannelInput.value = data.slack_channel || '#hiring-alerts';
  }
  if (notifDom.notifSlackWebhookInput) notifDom.notifSlackWebhookInput.value = '';
  if (notifDom.notifTeamsWebhookInput) notifDom.notifTeamsWebhookInput.value = '';
  if (notifDom.notifWebhookStatusBadge) {
    const slackText = data.has_slack_webhook ? 'Slack ✓' : 'Slack —';
    const teamsText = data.has_teams_webhook ? 'Teams ✓' : 'Teams —';
    notifDom.notifWebhookStatusBadge.textContent = `${slackText} · ${teamsText}`;
  }
  renderRulesList(data.rules || []);
}

async function loadNotificationSettings() {
  try {
    const res = await fetch(`${API_BASE}/api/v1/notifications/settings`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    applySettingsToForm(data);
  } catch (err) {
    showToast(`Bildirim ayarları yüklenemedi: ${err.message}`, 'error');
  }
}

async function loadNotificationLogs() {
  if (!notifDom.notifLogsTableBody) return;
  try {
    const res = await fetch(`${API_BASE}/api/v1/notifications/logs`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    const logs = data.logs || [];
    if (!logs.length) {
      notifDom.notifLogsTableBody.innerHTML =
        '<tr><td colspan="5" class="px-3 py-4 text-center text-slate-500 italic">Henüz bildirim gönderimi bulunmuyor.</td></tr>';
      return;
    }
    const statusClass = {
      sent: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35',
      mock_sent: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35',
      failed: 'bg-rose-500/15 text-rose-300 border-rose-500/35',
      skipped: 'bg-slate-800 text-slate-400 border-slate-700',
    };
    notifDom.notifLogsTableBody.innerHTML = logs
      .map(
        (l) => `<tr class="hover:bg-slate-900/50">
          <td class="px-3 py-2 font-mono text-[11px] text-cyan-300">${escapeHtml(l.event_type)}</td>
          <td class="px-3 py-2 uppercase font-semibold text-[10px] text-indigo-300">${escapeHtml(l.channel)}</td>
          <td class="px-3 py-2 text-slate-300 truncate max-w-[180px]">${escapeHtml(l.rule_name || '-')}</td>
          <td class="px-3 py-2 text-slate-300 truncate max-w-[200px]">${escapeHtml(l.target)}</td>
          <td class="px-3 py-2"><span class="px-2 py-0.5 rounded-full border text-[10px] font-semibold ${
            statusClass[l.status] || 'bg-slate-800 text-slate-300 border-slate-700'
          }">${escapeHtml(l.status)}</span></td>
        </tr>`
      )
      .join('');
  } catch (err) {
    showToast(`Bildirim geçmişi yüklenemedi: ${err.message}`, 'error');
  }
}

export async function openNotificationsModal() {
  if (!notifDom.notificationsModal) return;
  setNotifTab('rules');
  notifDom.notificationsModal.classList.remove('hidden');
  notifDom.notificationsModal.classList.add('flex');
  await Promise.all([loadNotificationSettings(), loadNotificationLogs()]);
}

export function closeNotificationsModal() {
  if (!notifDom.notificationsModal) return;
  notifDom.notificationsModal.classList.add('hidden');
  notifDom.notificationsModal.classList.remove('flex');
}

export function initNotificationsPanel() {
  if (notifDom.openNotificationsModalBtn) {
    notifDom.openNotificationsModalBtn.addEventListener('click', openNotificationsModal);
  }
  if (notifDom.closeNotificationsModalBtn) {
    notifDom.closeNotificationsModalBtn.addEventListener('click', closeNotificationsModal);
  }
  if (notifDom.notificationsModal) {
    notifDom.notificationsModal.addEventListener('click', (e) => {
      if (e.target === notifDom.notificationsModal) closeNotificationsModal();
    });
  }
  if (notifDom.notifTabRulesBtn) {
    notifDom.notifTabRulesBtn.addEventListener('click', () => {
      setNotifTab('rules');
      loadNotificationSettings();
    });
  }
  if (notifDom.notifTabTestBtn) {
    notifDom.notifTabTestBtn.addEventListener('click', () => setNotifTab('test'));
  }
  if (notifDom.notifTabLogsBtn) {
    notifDom.notifTabLogsBtn.addEventListener('click', () => {
      setNotifTab('logs');
      loadNotificationLogs();
    });
  }

  if (notifDom.notifSettingsForm) {
    notifDom.notifSettingsForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const body = {
          enabled: Boolean(notifDom.notifEnabledCheckbox && notifDom.notifEnabledCheckbox.checked),
          notify_on_interview_complete: Boolean(
            notifDom.notifOnCompleteCheckbox && notifDom.notifOnCompleteCheckbox.checked
          ),
          notify_on_technical_issue: Boolean(
            notifDom.notifOnTechIssueCheckbox && notifDom.notifOnTechIssueCheckbox.checked
          ),
          min_score_threshold: Number(
            (notifDom.notifMinScoreInput && notifDom.notifMinScoreInput.value) || 0
          ),
          email_recipients: parseEmailList(
            notifDom.notifEmailRecipientsInput && notifDom.notifEmailRecipientsInput.value
          ),
          slack_channel:
            (notifDom.notifSlackChannelInput && notifDom.notifSlackChannelInput.value.trim()) ||
            '#hiring-alerts',
        };
        const slackUrl =
          notifDom.notifSlackWebhookInput && notifDom.notifSlackWebhookInput.value.trim();
        const teamsUrl =
          notifDom.notifTeamsWebhookInput && notifDom.notifTeamsWebhookInput.value.trim();
        if (slackUrl) body.slack_webhook_url = slackUrl;
        if (teamsUrl) body.teams_webhook_url = teamsUrl;

        const res = await fetch(`${API_BASE}/api/v1/notifications/settings`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        applySettingsToForm(data);
        showToast('Bildirim kanalları ve ayarları kaydedildi.', 'success');
        logTelemetry('NOTIFY', 'SETTINGS_SAVED', `rules=${(data.rules || []).length}`);
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (notifDom.notifAddRuleForm) {
    notifDom.notifAddRuleForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const channels = [];
      if (notifDom.notifRuleChEmailCheckbox && notifDom.notifRuleChEmailCheckbox.checked) {
        channels.push('email');
      }
      if (notifDom.notifRuleChSlackCheckbox && notifDom.notifRuleChSlackCheckbox.checked) {
        channels.push('slack');
      }
      if (notifDom.notifRuleChTeamsCheckbox && notifDom.notifRuleChTeamsCheckbox.checked) {
        channels.push('teams');
      }
      if (!channels.length) {
        showToast('En az bir bildirim kanalı seçin (E-posta / Slack / MS Teams).', 'warning');
        return;
      }
      const minScoreRaw =
        notifDom.notifRuleMinScoreInput && notifDom.notifRuleMinScoreInput.value.trim();
      const payload = {
        name:
          (notifDom.notifRuleNameInput && notifDom.notifRuleNameInput.value.trim()) ||
          'Yeni Bildirim Kuralı',
        event_type:
          (notifDom.notifRuleEventSelect && notifDom.notifRuleEventSelect.value) ||
          'interview_completed',
        min_score: minScoreRaw !== '' ? Number(minScoreRaw) : null,
        channels,
        slack_channel:
          (notifDom.notifRuleSlackChannelInput &&
            notifDom.notifRuleSlackChannelInput.value.trim()) ||
          null,
        email_recipients: parseEmailList(
          notifDom.notifRuleEmailsInput && notifDom.notifRuleEmailsInput.value
        ),
        enabled: true,
      };
      try {
        const res = await fetch(`${API_BASE}/api/v1/notifications/rules`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        applySettingsToForm(data.settings);
        if (notifDom.notifRuleNameInput) notifDom.notifRuleNameInput.value = '';
        if (notifDom.notifRuleMinScoreInput) notifDom.notifRuleMinScoreInput.value = '';
        if (notifDom.notifRuleEmailsInput) notifDom.notifRuleEmailsInput.value = '';
        showToast(`Kural eklendi: ${data.rule.name}`, 'success');
        logTelemetry('NOTIFY', 'RULE_ADDED', data.rule.id);
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (notifDom.notifTestForm) {
    notifDom.notifTestForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await fetch(`${API_BASE}/api/v1/notifications/test`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            channel:
              (notifDom.notifTestChannelSelect && notifDom.notifTestChannelSelect.value) || 'slack',
            event_type:
              (notifDom.notifTestEventSelect && notifDom.notifTestEventSelect.value) ||
              'interview_completed',
            sample_score: Number(
              (notifDom.notifTestScoreInput && notifDom.notifTestScoreInput.value) || 88
            ),
            target_email:
              (notifDom.notifTestEmailInput && notifDom.notifTestEmailInput.value.trim()) || null,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        const statusMsg = data.sent
          ? `✓ Test bildirimi gönderildi (${data.log.channel} · ${data.log.status})`
          : `Test bildirimi başarısız: ${data.log.error_message || 'Hata'}`;
        if (notifDom.notifTestStatusLabel) notifDom.notifTestStatusLabel.textContent = statusMsg;
        if (notifDom.notifTestPreviewBox) {
          notifDom.notifTestPreviewBox.textContent = JSON.stringify(
            data.log.payload_preview || {},
            null,
            2
          );
        }
        showToast(statusMsg, data.sent ? 'success' : 'warning');
        await loadNotificationLogs();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (notifDom.notifRefreshLogsBtn) {
    notifDom.notifRefreshLogsBtn.addEventListener('click', loadNotificationLogs);
  }

  initOrgUsageAndWebhooksPanel();
}

async function initOrgUsageAndWebhooksPanel() {
  if (!notifDom.notifLogsPanel) return;
  const host = document.createElement('section');
  host.className = 'p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-3 text-xs';
  host.innerHTML = `
    <div class="flex flex-wrap items-center justify-between gap-2">
      <strong class="text-slate-200 uppercase tracking-wider text-[11px]">Şirket Kullanım &amp; Dış ATS Webhooks (P-12)</strong>
      <button type="button" data-wh-refresh class="px-2 py-1 rounded bg-slate-800 text-slate-200 text-[11px] cursor-pointer">Yenile</button>
    </div>
    <div data-org-usage class="text-slate-300">Kullanım yükleniyor...</div>
    <form data-wh-form class="flex flex-wrap gap-2">
      <input type="url" name="url" required placeholder="https://ats.sirket.com/webhooks/interview" class="flex-1 min-w-0 px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700 text-slate-100" />
      <button type="submit" class="px-3 py-1.5 rounded-lg bg-indigo-600 text-white font-semibold cursor-pointer">Webhook Ekle</button>
    </form>
    <div data-wh-list class="space-y-2"></div>
    <div data-wh-deliveries class="space-y-1 text-[11px] text-slate-400"></div>
  `;
  notifDom.notifLogsPanel.appendChild(host);

  const usageBox = host.querySelector('[data-org-usage]');
  const listBox = host.querySelector('[data-wh-list]');
  const deliveriesBox = host.querySelector('[data-wh-deliveries]');

  async function refreshAll() {
    try {
      const [uRes, wRes] = await Promise.all([
        fetch(`${API_BASE}/api/v1/orgs/usage`),
        fetch(`${API_BASE}/api/v1/orgs/webhooks`),
      ]);
      if (uRes.ok) {
        const u = await uRes.json();
        usageBox.innerHTML = `Plan: <strong>${escapeHtml(u.plan.label)}</strong> · Bu ay mülakat: ${u.completed_interviews_this_month}/${u.plan.monthly_interviews} (Kalan: ${u.remaining_interview_credits}) · Avatar: ${u.avatar_minutes_used}/${u.plan.monthly_avatar_minutes} dk · Aktif İlan: ${u.active_jobs_count}/${u.active_jobs_limit}`;
      }
      if (wRes.ok) {
        const w = await wRes.json();
        listBox.innerHTML = (w.webhooks || []).length
          ? w.webhooks
              .map(
                (ep) => `<div class="p-2 rounded-lg bg-slate-900 border border-slate-800 flex items-center justify-between gap-2">
                  <span class="truncate text-slate-200">${escapeHtml(ep.url)} <span class="text-slate-500">(${escapeHtml((ep.events || []).join(', '))})</span></span>
                  <span class="flex gap-1">
                    <button type="button" data-wh-test="${escapeHtml(ep.id)}" class="px-2 py-0.5 rounded bg-cyan-950 text-cyan-200 text-[10px] cursor-pointer">Test Gönder</button>
                    <button type="button" data-wh-del="${escapeHtml(ep.id)}" class="px-2 py-0.5 rounded bg-rose-950 text-rose-200 text-[10px] cursor-pointer">Sil</button>
                  </span>
                </div>`
              )
              .join('')
          : '<p class="text-slate-500 italic">Kayıtlı dış ATS webhook yok.</p>';
        deliveriesBox.innerHTML = (w.deliveries || []).length
          ? w.deliveries
              .slice(0, 8)
              .map(
                (d) => `<div>${escapeHtml(d.event)} · ${escapeHtml(d.url)} · ${d.delivered ? '✓' : '✕'} HTTP ${d.status_code || '-'} (${d.attempts} deneme)</div>`
              )
              .join('')
          : 'Henüz webhook teslimat kaydı yok.';
      }
    } catch (_) {}
  }

  host.querySelector('[data-wh-refresh]')?.addEventListener('click', refreshAll);
  host.querySelector('[data-wh-form]')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const urlInput = e.currentTarget.querySelector('input[name="url"]');
    try {
      const res = await fetch(`${API_BASE}/api/v1/orgs/webhooks`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: urlInput.value.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      urlInput.value = '';
      showToast('ATS Webhook eklendi.', 'success');
      await refreshAll();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
  listBox.addEventListener('click', async (e) => {
    const testId = e.target?.getAttribute?.('data-wh-test');
    const delId = e.target?.getAttribute?.('data-wh-del');
    if (testId) {
      const res = await fetch(`${API_BASE}/api/v1/orgs/webhooks/${encodeURIComponent(testId)}/test`, { method: 'POST' });
      const data = await res.json();
      showToast(data.delivered ? 'Test webhook teslim edildi.' : `Teslimat başarısız: ${data.error || 'Hata'}`, data.delivered ? 'success' : 'warning');
      await refreshAll();
    } else if (delId) {
      await fetch(`${API_BASE}/api/v1/orgs/webhooks/${encodeURIComponent(delId)}`, { method: 'DELETE' });
      await refreshAll();
    }
  });
  if (notifDom.openNotificationsModalBtn) {
    notifDom.openNotificationsModalBtn.addEventListener('click', refreshAll);
  }
}

export function getCachedNotificationSettings() {
  return currentNotifSettings;
}
