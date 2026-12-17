import { API_BASE } from './state.js';
import { escapeHtml, logTelemetry, showToast } from './room_ui.js';

let jobsCache = [];
let selectedJobId = null;

const jobsDom = {
  openJobsModalBtn: document.getElementById('openJobsModalBtn'),
  jobsModal: document.getElementById('jobsModal'),
  closeJobsModalBtn: document.getElementById('closeJobsModalBtn'),
  refreshJobsBtn: document.getElementById('refreshJobsBtn'),
  jobsTabPoolBtn: document.getElementById('jobsTabPoolBtn'),
  jobsTabWizardBtn: document.getElementById('jobsTabWizardBtn'),
  jobsPoolPanel: document.getElementById('jobsPoolPanel'),
  jobWizardForm: document.getElementById('jobWizardForm'),
  jobsCountBadge: document.getElementById('jobsCountBadge'),
  jobsListContainer: document.getElementById('jobsListContainer'),
  selectedJobEmptyState: document.getElementById('selectedJobEmptyState'),
  selectedJobDetailPanel: document.getElementById('selectedJobDetailPanel'),
  selectedJobTitle: document.getElementById('selectedJobTitle'),
  selectedJobRulesBadge: document.getElementById('selectedJobRulesBadge'),
  selectedJobMeta: document.getElementById('selectedJobMeta'),
  deleteSelectedJobBtn: document.getElementById('deleteSelectedJobBtn'),

  addSingleCandidateForm: document.getElementById('addSingleCandidateForm'),
  singleCandNameInput: document.getElementById('singleCandNameInput'),
  singleCandEmailInput: document.getElementById('singleCandEmailInput'),
  singleCandSkillsInput: document.getElementById('singleCandSkillsInput'),
  singleCandSubmitBtn: document.getElementById('singleCandSubmitBtn'),

  jobCsvUploadInput: document.getElementById('jobCsvUploadInput'),
  jobCsvUploadBtn: document.getElementById('jobCsvUploadBtn'),
  jobMultiCvInput: document.getElementById('jobMultiCvInput'),
  jobMultiCvUploadBtn: document.getElementById('jobMultiCvUploadBtn'),
  jobBulkImportStatus: document.getElementById('jobBulkImportStatus'),

  jobCandidateStageFilter: document.getElementById('jobCandidateStageFilter'),
  jobCandidatesTableBody: document.getElementById('jobCandidatesTableBody'),

  jobWizTitleInput: document.getElementById('jobWizTitleInput'),
  jobWizDepartmentInput: document.getElementById('jobWizDepartmentInput'),
  jobWizLocationInput: document.getElementById('jobWizLocationInput'),
  jobWizLanguageSelect: document.getElementById('jobWizLanguageSelect'),
  jobWizPresetSelect: document.getElementById('jobWizPresetSelect'),
  jobWizDurationInput: document.getElementById('jobWizDurationInput'),
  jobWizPassingScoreInput: document.getElementById('jobWizPassingScoreInput'),
  jobWizCodingCheckbox: document.getElementById('jobWizCodingCheckbox'),
  jobWizDescriptionInput: document.getElementById('jobWizDescriptionInput'),
  jobWizQuestionsInput: document.getElementById('jobWizQuestionsInput'),
  jobWizCancelBtn: document.getElementById('jobWizCancelBtn'),
  jobWizSubmitBtn: document.getElementById('jobWizSubmitBtn'),
};

function setJobsTab(tab) {
  const isWizard = tab === 'wizard';
  if (jobsDom.jobsPoolPanel) jobsDom.jobsPoolPanel.classList.toggle('hidden', isWizard);
  if (jobsDom.jobWizardForm) jobsDom.jobWizardForm.classList.toggle('hidden', !isWizard);
  if (jobsDom.jobsTabPoolBtn) {
    jobsDom.jobsTabPoolBtn.className = !isWizard
      ? 'px-3 py-1.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold cursor-pointer'
      : 'px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold cursor-pointer';
  }
  if (jobsDom.jobsTabWizardBtn) {
    jobsDom.jobsTabWizardBtn.className = isWizard
      ? 'px-3 py-1.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold cursor-pointer'
      : 'px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold cursor-pointer';
  }
}

function renderJobsList() {
  if (jobsDom.jobsCountBadge) jobsDom.jobsCountBadge.textContent = String(jobsCache.length);
  if (!jobsDom.jobsListContainer) return;

  if (!jobsCache.length) {
    jobsDom.jobsListContainer.innerHTML =
      '<p class="text-slate-500 italic">Henüz pozisyon oluşturulmadı.</p>';
    return;
  }

  jobsDom.jobsListContainer.innerHTML = jobsCache
    .map((job) => {
      const active = job.id === selectedJobId;
      return `<button type="button" data-select-job-id="${escapeHtml(job.id)}" class="job-select-card w-full text-left rounded-xl p-3 border transition cursor-pointer ${
        active
          ? 'bg-indigo-600/20 border-indigo-500 text-white'
          : 'bg-slate-950 border-slate-800 hover:border-slate-700 text-slate-200'
      }">
        <div class="flex items-center justify-between gap-2">
          <span class="font-semibold truncate">${escapeHtml(job.title)}</span>
          <span class="text-[10px] px-2 py-0.5 rounded-full bg-slate-800 text-cyan-300 shrink-0">${job.candidate_count || 0} aday</span>
        </div>
        <div class="text-[11px] text-slate-400 mt-1 truncate">
          ${escapeHtml(job.department || 'Genel')} · ${escapeHtml(job.language.toUpperCase())} · ${job.duration_minutes} dk · Eşik ${job.passing_score}
        </div>
      </button>`;
    })
    .join('');

  jobsDom.jobsListContainer.querySelectorAll('.job-select-card').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-select-job-id');
      if (id) selectJob(id);
    });
  });
}

async function loadSelectedJobCandidates() {
  if (!selectedJobId || !jobsDom.jobCandidatesTableBody) return;
  const stageFilter = (jobsDom.jobCandidateStageFilter && jobsDom.jobCandidateStageFilter.value) || '';
  const query = stageFilter ? `?stage=${encodeURIComponent(stageFilter)}` : '';
  try {
    const res = await fetch(`${API_BASE}/api/v1/jobs/${selectedJobId}/candidates${query}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    const cands = data.candidates || [];
    if (!cands.length) {
      jobsDom.jobCandidatesTableBody.innerHTML =
        '<tr><td colspan="6" class="px-3 py-4 text-center text-slate-500 italic">Bu pozisyonda aday bulunmuyor.</td></tr>';
      return;
    }

    jobsDom.jobCandidatesTableBody.innerHTML = cands
      .map((c) => {
        const skillsHtml = (c.detected_skills || [])
          .slice(0, 4)
          .map(
            (s) =>
              `<span class="inline-block px-1.5 py-0.5 rounded bg-slate-800 text-cyan-300 text-[10px] mr-1 mb-0.5">${escapeHtml(s)}</span>`
          )
          .join('');
        const matchHtml =
          typeof c.cv_match_score === 'number'
            ? `<span class="font-mono font-semibold ${
                c.cv_match_score >= 70 ? 'text-emerald-400' : 'text-amber-300'
              }">%${c.cv_match_score}</span>`
            : '<span class="text-slate-500">—</span>';
        return `<tr class="hover:bg-slate-900/50">
          <td class="px-3 py-2">
            <div class="font-semibold text-slate-100">${escapeHtml(c.full_name)}</div>
            <div class="text-[11px] text-slate-400">${escapeHtml(c.email)}</div>
          </td>
          <td class="px-3 py-2 text-[11px] text-slate-300">${escapeHtml(c.source)}</td>
          <td class="px-3 py-2">${skillsHtml || '<span class="text-slate-500">—</span>'}</td>
          <td class="px-3 py-2">${matchHtml}</td>
          <td class="px-3 py-2">
            <select data-cand-stage-id="${escapeHtml(c.id)}" class="cand-stage-select rounded bg-slate-900 border border-slate-700 px-1.5 py-1 text-[11px] text-slate-200">
              ${['new', 'invited', 'interviewed', 'shortlisted', 'rejected', 'hired']
                .map((st) => `<option value="${st}" ${c.stage === st ? 'selected' : ''}>${st}</option>`)
                .join('')}
            </select>
          </td>
          <td class="px-3 py-2 text-right">
            <button type="button" data-cand-invite-id="${escapeHtml(c.id)}" class="cand-invite-btn px-2.5 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-[11px] font-semibold cursor-pointer">Davet Et</button>
          </td>
        </tr>`;
      })
      .join('');

    jobsDom.jobCandidatesTableBody.querySelectorAll('.cand-stage-select').forEach((sel) => {
      sel.addEventListener('change', async () => {
        const cid = sel.getAttribute('data-cand-stage-id');
        try {
          const r = await fetch(`${API_BASE}/api/v1/jobs/${selectedJobId}/candidates/${cid}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ stage: sel.value }),
          });
          const body = await r.json();
          if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
          showToast('Aday aşaması güncellendi.', 'success');
        } catch (err) {
          showToast(err.message, 'error');
        }
      });
    });

    jobsDom.jobCandidatesTableBody.querySelectorAll('.cand-invite-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const cid = btn.getAttribute('data-cand-invite-id');
        try {
          const r = await fetch(`${API_BASE}/api/v1/jobs/${selectedJobId}/candidates/${cid}/invite`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({}),
          });
          const body = await r.json();
          if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
          const url = (body.invite && body.invite.invite_url) || '';
          if (jobsDom.jobBulkImportStatus && url) {
            jobsDom.jobBulkImportStatus.textContent = `Aday davet linki: ${url}`;
          }
          showToast('Tek kullanımlık aday davet linki üretildi.', 'success');
          await loadSelectedJobCandidates();
        } catch (err) {
          showToast(err.message, 'error');
        }
      });
    });
  } catch (err) {
    showToast(`Aday listesi yüklenemedi: ${err.message}`, 'error');
  }
}

async function selectJob(jobId) {
  selectedJobId = jobId;
  renderJobsList();
  const job = jobsCache.find((j) => j.id === jobId);
  if (!job) {
    if (jobsDom.selectedJobEmptyState) jobsDom.selectedJobEmptyState.classList.remove('hidden');
    if (jobsDom.selectedJobDetailPanel) jobsDom.selectedJobDetailPanel.classList.add('hidden');
    return;
  }
  if (jobsDom.selectedJobEmptyState) jobsDom.selectedJobEmptyState.classList.add('hidden');
  if (jobsDom.selectedJobDetailPanel) jobsDom.selectedJobDetailPanel.classList.remove('hidden');
  if (jobsDom.selectedJobTitle) jobsDom.selectedJobTitle.textContent = job.title;
  if (jobsDom.selectedJobRulesBadge) {
    jobsDom.selectedJobRulesBadge.textContent = `${job.language.toUpperCase()} · ${job.duration_minutes} dk · Eşik ${job.passing_score} · Kodlama: ${
      job.coding_enabled ? 'Açık' : 'Kapalı'
    }`;
  }
  if (jobsDom.selectedJobMeta) {
    const skills = (job.required_skills || []).slice(0, 8).join(', ');
    jobsDom.selectedJobMeta.textContent = `${job.department || 'Genel'} · ${job.location || 'Belirtilmedi'}${
      skills ? ` · Yetkinlikler: ${skills}` : ''
    }`;
  }
  await loadSelectedJobCandidates();
}

export async function loadJobsDashboard() {
  try {
    const res = await fetch(`${API_BASE}/api/v1/jobs`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    jobsCache = data.jobs || [];
    renderJobsList();
    if (selectedJobId && jobsCache.some((j) => j.id === selectedJobId)) {
      await selectJob(selectedJobId);
    } else if (jobsCache.length) {
      await selectJob(jobsCache[0].id);
    } else {
      selectedJobId = null;
      if (jobsDom.selectedJobEmptyState) jobsDom.selectedJobEmptyState.classList.remove('hidden');
      if (jobsDom.selectedJobDetailPanel) jobsDom.selectedJobDetailPanel.classList.add('hidden');
    }
  } catch (err) {
    showToast(`İlanlar yüklenemedi: ${err.message}`, 'error');
  }
}

export async function openJobsModal() {
  if (!jobsDom.jobsModal) return;
  setJobsTab('pool');
  jobsDom.jobsModal.classList.remove('hidden');
  jobsDom.jobsModal.classList.add('flex');
  await loadJobsDashboard();
}

export function closeJobsModal() {
  if (!jobsDom.jobsModal) return;
  jobsDom.jobsModal.classList.add('hidden');
  jobsDom.jobsModal.classList.remove('flex');
}

export function initJobsPanel() {
  if (jobsDom.openJobsModalBtn) jobsDom.openJobsModalBtn.addEventListener('click', openJobsModal);
  if (jobsDom.closeJobsModalBtn) jobsDom.closeJobsModalBtn.addEventListener('click', closeJobsModal);
  if (jobsDom.refreshJobsBtn) jobsDom.refreshJobsBtn.addEventListener('click', loadJobsDashboard);
  if (jobsDom.jobsModal) {
    jobsDom.jobsModal.addEventListener('click', (e) => {
      if (e.target === jobsDom.jobsModal) closeJobsModal();
    });
  }
  if (jobsDom.jobsTabPoolBtn) jobsDom.jobsTabPoolBtn.addEventListener('click', () => setJobsTab('pool'));
  if (jobsDom.jobsTabWizardBtn) jobsDom.jobsTabWizardBtn.addEventListener('click', () => setJobsTab('wizard'));
  if (jobsDom.jobWizCancelBtn) jobsDom.jobWizCancelBtn.addEventListener('click', () => setJobsTab('pool'));
  if (jobsDom.jobCandidateStageFilter) {
    jobsDom.jobCandidateStageFilter.addEventListener('change', loadSelectedJobCandidates);
  }

  if (jobsDom.jobWizardForm) {
    jobsDom.jobWizardForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const rawQs = (jobsDom.jobWizQuestionsInput && jobsDom.jobWizQuestionsInput.value) || '';
      const mandatoryQuestions = rawQs
        .split('\n')
        .map((q) => q.trim())
        .filter(Boolean);
      try {
        const res = await fetch(`${API_BASE}/api/v1/jobs`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            title: jobsDom.jobWizTitleInput.value.trim(),
            department: jobsDom.jobWizDepartmentInput.value.trim() || null,
            location: jobsDom.jobWizLocationInput.value.trim() || null,
            language: jobsDom.jobWizLanguageSelect.value,
            interview_preset: jobsDom.jobWizPresetSelect.value,
            duration_minutes: Number(jobsDom.jobWizDurationInput.value) || 30,
            passing_score: Number(jobsDom.jobWizPassingScoreInput.value) || 70,
            coding_enabled: Boolean(jobsDom.jobWizCodingCheckbox.checked),
            description: jobsDom.jobWizDescriptionInput.value.trim(),
            mandatory_questions: mandatoryQuestions,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        jobsDom.jobWizardForm.reset();
        selectedJobId = data.id;
        setJobsTab('pool');
        await loadJobsDashboard();
        showToast(`Pozisyon oluşturuldu: ${data.title}`, 'success');
        logTelemetry('JOBS', 'JOB_CREATED', data.title);
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (jobsDom.deleteSelectedJobBtn) {
    jobsDom.deleteSelectedJobBtn.addEventListener('click', async () => {
      if (!selectedJobId) return;
      try {
        const res = await fetch(`${API_BASE}/api/v1/jobs/${selectedJobId}`, { method: 'DELETE' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        selectedJobId = null;
        showToast('Pozisyon silindi.', 'info');
        await loadJobsDashboard();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (jobsDom.addSingleCandidateForm) {
    jobsDom.addSingleCandidateForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!selectedJobId) return;
      const skills = (jobsDom.singleCandSkillsInput.value || '')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      try {
        const res = await fetch(`${API_BASE}/api/v1/jobs/${selectedJobId}/candidates`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            full_name: jobsDom.singleCandNameInput.value.trim(),
            email: jobsDom.singleCandEmailInput.value.trim(),
            detected_skills: skills,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        jobsDom.addSingleCandidateForm.reset();
        showToast(`${data.full_name} aday havuzuna eklendi.`, 'success');
        await loadJobsDashboard();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (jobsDom.jobCsvUploadBtn) {
    jobsDom.jobCsvUploadBtn.addEventListener('click', async () => {
      if (!selectedJobId) return;
      const file = jobsDom.jobCsvUploadInput && jobsDom.jobCsvUploadInput.files && jobsDom.jobCsvUploadInput.files[0];
      if (!file) {
        showToast('Lütfen bir .csv veya .xlsx dosyası seçin.', 'warning');
        return;
      }
      const fd = new FormData();
      fd.append('file', file);
      try {
        const res = await fetch(`${API_BASE}/api/v1/jobs/${selectedJobId}/candidates/import-csv`, {
          method: 'POST',
          body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        jobsDom.jobCsvUploadInput.value = '';
        const summary = `${data.imported_count} aday eklendi (${data.skipped_duplicates} mükerrer, ${data.invalid_rows} hatalı).`;
        if (jobsDom.jobBulkImportStatus) jobsDom.jobBulkImportStatus.textContent = summary;
        showToast(summary, 'success');
        await loadJobsDashboard();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  if (jobsDom.jobMultiCvUploadBtn) {
    jobsDom.jobMultiCvUploadBtn.addEventListener('click', async () => {
      if (!selectedJobId) return;
      const files = jobsDom.jobMultiCvInput && jobsDom.jobMultiCvInput.files;
      if (!files || !files.length) {
        showToast('Lütfen en az bir PDF CV seçin.', 'warning');
        return;
      }
      const fd = new FormData();
      for (const file of files) {
        fd.append('files', file);
      }
      try {
        const res = await fetch(`${API_BASE}/api/v1/jobs/${selectedJobId}/candidates/upload-cvs`, {
          method: 'POST',
          body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        jobsDom.jobMultiCvInput.value = '';
        const summary = `${data.imported_count}/${data.processed_count} CV ayrıştırılıp havuza eklendi.`;
        if (jobsDom.jobBulkImportStatus) jobsDom.jobBulkImportStatus.textContent = summary;
        showToast(summary, 'success');
        await loadJobsDashboard();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  }

  initAtsPipelinePanel();
}

function initAtsPipelinePanel() {
  const hostParent = jobsDom.jobsModal && jobsDom.jobsModal.querySelector('.overflow-y-auto');
  if (!hostParent || hostParent.querySelector('[data-ats-pipeline]')) return;
  const section = document.createElement('section');
  section.setAttribute('data-ats-pipeline', '1');
  section.className = 'p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-3 text-xs';
  section.innerHTML = `
    <div class="flex flex-wrap items-center justify-between gap-2">
      <strong class="text-slate-200 uppercase tracking-wider text-[11px]">Mini-ATS Süreç Panosu (Kanban)</strong>
      <div class="flex flex-wrap gap-2">
        <select data-ats-bulk-stage class="px-2 py-1 rounded bg-slate-900 border border-slate-700 text-slate-200 text-[11px]">
          <option value="in_review">İncelemede</option>
          <option value="shortlisted">Kısa Liste</option>
          <option value="second_round">2. Tur</option>
          <option value="rejected">Elendi</option>
        </select>
        <button type="button" data-ats-bulk-apply class="px-2.5 py-1 rounded bg-indigo-600 text-white text-[11px] font-semibold cursor-pointer">Seçilileri Güncelle</button>
        <a href="${API_BASE}/api/v1/applications/export?format=csv" target="_blank" class="px-2.5 py-1 rounded bg-slate-800 text-slate-200 text-[11px]">CSV İndir</a>
        <button type="button" data-ats-refresh class="px-2 py-1 rounded bg-slate-800 text-slate-200 text-[11px] cursor-pointer">Yenile</button>
      </div>
    </div>
    <div data-ats-board class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-2"></div>
    <div data-ats-preview class="hidden p-3 rounded-lg bg-slate-900 border border-indigo-500/40 space-y-2">
      <div class="font-semibold text-indigo-300" data-ats-preview-title>E-posta Önizleme</div>
      <input type="text" data-ats-preview-subject class="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-slate-100" />
      <textarea rows="4" data-ats-preview-body class="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-slate-100"></textarea>
      <div class="flex gap-2">
        <button type="button" data-ats-send-confirmed class="px-3 py-1 rounded bg-emerald-600 text-white font-semibold cursor-pointer">Gönder</button>
        <button type="button" data-ats-preview-cancel class="px-3 py-1 rounded bg-slate-800 text-slate-300 cursor-pointer">İptal</button>
      </div>
    </div>
  `;
  hostParent.appendChild(section);

  const board = section.querySelector('[data-ats-board]');
  const previewBox = section.querySelector('[data-ats-preview]');
  let pendingDecision = null;

  async function refreshPipeline() {
    try {
      const res = await fetch(`${API_BASE}/api/v1/applications/pipeline`);
      if (!res.ok) return;
      const data = await res.json();
      const visibleStages = ['invited', 'interviewed', 'in_review', 'shortlisted', 'second_round', 'rejected'];
      board.innerHTML = visibleStages
        .map((st) => {
          const rows = (data.columns && data.columns[st]) || [];
          const label = (data.stage_labels && data.stage_labels[st]) || st;
          const cards = rows
            .map(
              (a) => `<div class="p-2 rounded bg-slate-900 border border-slate-800 space-y-1">
                <label class="flex items-center gap-1.5 font-semibold text-slate-200"><input type="checkbox" data-ats-select="${escapeHtml(a.id)}">${escapeHtml(a.full_name)}</label>
                <div class="text-[10px] text-slate-400 truncate">${escapeHtml(a.job_title || '')}</div>
                <div class="flex flex-wrap gap-1 pt-1">
                  <button type="button" data-ats-decision="second_round" data-ats-app="${escapeHtml(a.id)}" class="px-1.5 py-0.5 rounded bg-emerald-950 text-emerald-300 text-[10px] cursor-pointer">2. Tur</button>
                  <button type="button" data-ats-decision="reject" data-ats-app="${escapeHtml(a.id)}" class="px-1.5 py-0.5 rounded bg-rose-950 text-rose-300 text-[10px] cursor-pointer">Ret Maili</button>
                </div>
              </div>`
            )
            .join('');
          return `<div class="p-2 rounded-lg bg-slate-900 border border-slate-800 space-y-2">
            <div class="font-semibold text-cyan-300 text-[11px]">${escapeHtml(label)} (${rows.length})</div>
            ${cards || '<div class="text-[10px] text-slate-500 italic">Aday yok</div>'}
          </div>`;
        })
        .join('');
    } catch (_) {}
  }

  section.querySelector('[data-ats-refresh]')?.addEventListener('click', refreshPipeline);
  section.querySelector('[data-ats-bulk-apply]')?.addEventListener('click', async () => {
    const ids = [...board.querySelectorAll('[data-ats-select]:checked')].map((el) =>
      el.getAttribute('data-ats-select')
    );
    const stage = section.querySelector('[data-ats-bulk-stage]')?.value;
    if (!ids.length) {
      showToast('Toplu güncelleme için en az bir aday seçin.', 'warning');
      return;
    }
    const res = await fetch(`${API_BASE}/api/v1/applications/bulk-stage`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ application_ids: ids, stage }),
    });
    if (res.ok) {
      showToast(`${ids.length} aday güncellendi.`, 'success');
      await refreshPipeline();
    }
  });

  board.addEventListener('click', async (e) => {
    const decision = e.target?.getAttribute?.('data-ats-decision');
    const appId = e.target?.getAttribute?.('data-ats-app');
    if (!decision || !appId) return;
    const res = await fetch(`${API_BASE}/api/v1/applications/${encodeURIComponent(appId)}/decision-email`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision, preview_only: true }),
    });
    if (!res.ok) return;
    const data = await res.json();
    pendingDecision = { appId, decision };
    previewBox.querySelector('[data-ats-preview-title]').textContent = `Önizleme → ${data.recipient_email}`;
    previewBox.querySelector('[data-ats-preview-subject]').value = data.subject;
    previewBox.querySelector('[data-ats-preview-body]').value = data.body;
    previewBox.classList.remove('hidden');
  });

  section.querySelector('[data-ats-preview-cancel]')?.addEventListener('click', () => {
    pendingDecision = null;
    previewBox.classList.add('hidden');
  });

  section.querySelector('[data-ats-send-confirmed]')?.addEventListener('click', async () => {
    if (!pendingDecision) return;
    const res = await fetch(
      `${API_BASE}/api/v1/applications/${encodeURIComponent(pendingDecision.appId)}/decision-email`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          decision: pendingDecision.decision,
          preview_only: false,
          subject: previewBox.querySelector('[data-ats-preview-subject]').value,
          body: previewBox.querySelector('[data-ats-preview-body]').value,
        }),
      }
    );
    if (res.ok) {
      showToast('Karar e-postası gönderildi ve aday aşaması güncellendi.', 'success');
      pendingDecision = null;
      previewBox.classList.add('hidden');
      await refreshPipeline();
    }
  });

  if (jobsDom.openJobsModalBtn) {
    jobsDom.openJobsModalBtn.addEventListener('click', refreshPipeline);
  }
}
