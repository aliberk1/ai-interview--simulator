import { API_BASE } from './state.js';
import { logTelemetry, showToast } from './room_ui.js';

let activeScheduledToken = '';

const schedDom = {
  scheduleLaterBtn: document.getElementById('scheduleLaterBtn'),
  scheduleModal: document.getElementById('scheduleModal'),
  closeScheduleModalBtn: document.getElementById('closeScheduleModalBtn'),
  scheduleInterviewForm: document.getElementById('scheduleInterviewForm'),
  scheduleInviteTokenInput: document.getElementById('scheduleInviteTokenInput'),
  scheduleDateTimeInput: document.getElementById('scheduleDateTimeInput'),
  scheduleTimezoneSelect: document.getElementById('scheduleTimezoneSelect'),
  scheduleDurationSelect: document.getElementById('scheduleDurationSelect'),
  scheduleEmailInput: document.getElementById('scheduleEmailInput'),
  scheduleSubmitBtn: document.getElementById('scheduleSubmitBtn'),
  scheduleConfirmationBox: document.getElementById('scheduleConfirmationBox'),
  scheduleStatusBadge: document.getElementById('scheduleStatusBadge'),
  scheduleConfirmedSummary: document.getElementById('scheduleConfirmedSummary'),
  scheduleGoogleLink: document.getElementById('scheduleGoogleLink'),
  scheduleOutlookLink: document.getElementById('scheduleOutlookLink'),
  scheduleIcsDownloadLink: document.getElementById('scheduleIcsDownloadLink'),
  scheduleCancelBtn: document.getElementById('scheduleCancelBtn'),
};

function setDefaultFutureDateTime() {
  if (!schedDom.scheduleDateTimeInput || schedDom.scheduleDateTimeInput.value) return;
  const dt = new Date(Date.now() + 24 * 60 * 60 * 1000);
  dt.setMinutes(0, 0, 0);
  const pad = (n) => String(n).padStart(2, '0');
  schedDom.scheduleDateTimeInput.value = `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(
    dt.getDate()
  )}T${pad(dt.getHours())}:00`;
}

function prefillInviteFromUrl() {
  try {
    const params = new URLSearchParams(window.location.search);
    const inviteToken = (params.get('invite') || '').trim();
    if (inviteToken && schedDom.scheduleInviteTokenInput) {
      schedDom.scheduleInviteTokenInput.value = inviteToken;
    }
  } catch (_) {}
}

export function openScheduleModal() {
  if (!schedDom.scheduleModal) return;
  prefillInviteFromUrl();
  setDefaultFutureDateTime();
  schedDom.scheduleModal.classList.remove('hidden');
  schedDom.scheduleModal.classList.add('flex');
}

export function closeScheduleModal() {
  if (!schedDom.scheduleModal) return;
  schedDom.scheduleModal.classList.add('hidden');
  schedDom.scheduleModal.classList.remove('flex');
}

export function initCalendarScheduling() {
  prefillInviteFromUrl();
  if (schedDom.scheduleLaterBtn) {
    schedDom.scheduleLaterBtn.addEventListener('click', openScheduleModal);
  }
  if (schedDom.closeScheduleModalBtn) {
    schedDom.closeScheduleModalBtn.addEventListener('click', closeScheduleModal);
  }
  if (schedDom.scheduleModal) {
    schedDom.scheduleModal.addEventListener('click', (e) => {
      if (e.target === schedDom.scheduleModal) closeScheduleModal();
    });
  }

  if (schedDom.scheduleInterviewForm) {
    schedDom.scheduleInterviewForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const token = (schedDom.scheduleInviteTokenInput && schedDom.scheduleInviteTokenInput.value.trim()) || '';
      const rawDt = (schedDom.scheduleDateTimeInput && schedDom.scheduleDateTimeInput.value) || '';
      if (!token || !rawDt) {
        showToast('Davet kodu ve tarih/saat zorunludur.', 'warning');
        return;
      }
      const isoStart = rawDt.length === 16 ? `${rawDt}:00` : rawDt;
      try {
        const res = await fetch(`${API_BASE}/api/v1/invites/${encodeURIComponent(token)}/schedule`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            scheduled_start: isoStart,
            timezone: (schedDom.scheduleTimezoneSelect && schedDom.scheduleTimezoneSelect.value) || 'Europe/Istanbul',
            duration_minutes: Number(schedDom.scheduleDurationSelect && schedDom.scheduleDurationSelect.value) || 30,
            candidate_email: (schedDom.scheduleEmailInput && schedDom.scheduleEmailInput.value.trim()) || null,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

        activeScheduledToken = token;
        const sched = data.schedule;
        if (schedDom.scheduleStatusBadge) schedDom.scheduleStatusBadge.textContent = sched.status;
        if (schedDom.scheduleConfirmedSummary) {
          schedDom.scheduleConfirmedSummary.textContent = `${sched.role_title} — ${sched.scheduled_local_display} (${sched.duration_minutes} dk)`;
        }
        if (schedDom.scheduleGoogleLink) schedDom.scheduleGoogleLink.href = data.google_calendar_url;
        if (schedDom.scheduleOutlookLink) schedDom.scheduleOutlookLink.href = data.outlook_calendar_url;
        if (schedDom.scheduleIcsDownloadLink) schedDom.scheduleIcsDownloadLink.href = data.ics_download_url;
        if (schedDom.scheduleConfirmationBox) schedDom.scheduleConfirmationBox.classList.remove('hidden');

        showToast('Mülakat planlandı ve .ics takvim daveti gönderildi.', 'success');
        logTelemetry('CAL', 'INTERVIEW_SCHEDULED', sched.scheduled_local_display);
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (schedDom.scheduleCancelBtn) {
    schedDom.scheduleCancelBtn.addEventListener('click', async () => {
      const token =
        activeScheduledToken ||
        (schedDom.scheduleInviteTokenInput && schedDom.scheduleInviteTokenInput.value.trim()) ||
        '';
      if (!token) return;
      try {
        const res = await fetch(`${API_BASE}/api/v1/invites/${encodeURIComponent(token)}/schedule`, {
          method: 'DELETE',
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (schedDom.scheduleStatusBadge) schedDom.scheduleStatusBadge.textContent = 'cancelled';
        showToast('Randevu iptal edildi ve iptal .ics bildirimi gönderildi.', 'info');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }
}
