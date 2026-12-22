import { API_BASE, dom, state } from './state.js';
import { showToast, updatePresetHintUI } from './room_ui.js';

const normalize = value => value.toLocaleLowerCase('tr').replaceAll('ı', 'i');

export function initPracticeJobs() {
  const panel = document.getElementById('practiceJobs');
  const filter = document.getElementById('jobFilter');
  const source = document.getElementById('jobSource');
  const results = document.getElementById('jobResults');
  const status = document.getElementById('jobStatus');
  const notice = document.getElementById('jobNotice');
  const reload = document.getElementById('refreshJobs');
  const editor = dom.jobDescriptionInput.closest('details');
  let jobs = null;

  function select(job) {
    panel.open = false;
    editor.open = true;
    state.interviewConfig.presetId = 'job_posting';
    dom.interviewPresetSelect.value = 'job_posting';
    updatePresetHintUI();
    if (job) {
      dom.roleTitleInput.value = job.title;
      dom.jobDescriptionInput.value = [
        job.title, job.company && 'Şirket: ' + job.company, job.location, job.description
      ].filter(Boolean).join('\n');
      dom.jobDescriptionInput.scrollTop = 0;
      dom.roleTitleInput.focus();
      showToast('İlan hazır. Tercihlerini kontrol edip mülakata başlayabilirsin.', 'success');
    } else {
      dom.jobDescriptionInput.focus();
      dom.jobDescriptionInput.select();
      showToast('İlan metnini yapıştır ve hedef pozisyonu güncelle.', 'info');
    }
  }

  function render() {
    if (!jobs) return;
    const terms = normalize(filter.value).split(/[\s,]+/).filter(Boolean);
    const matches = jobs.filter(job => {
      if (source.value && source.value !== job.source) return false;
      const text = normalize([job.title, job.company, job.location, job.description].join(' '));
      return terms.every(term => text.includes(term));
    });
    status.textContent = matches.length ? matches.length + ' ilan' : 'Eşleşen ilan bulunamadı.';
    results.replaceChildren();
    for (const job of matches) {
      const card = document.createElement('article');
      const heading = document.createElement('strong');
      heading.textContent = job.title;
      const meta = document.createElement('small');
      meta.textContent = [job.company, job.location, job.source].filter(Boolean).join(' · ');
      const preview = document.createElement('details');
      const summary = document.createElement('summary');
      summary.textContent = ['LinkedIn', 'Kariyer.net'].includes(job.source) ? 'Arama özeti' : 'İlan detayları';
      const description = document.createElement('p');
      description.textContent = job.description;
      preview.append(summary, description);
      const link = document.createElement('a');
      link.href = job.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = 'Kaynağı aç ↗';
      const choose = document.createElement('button');
      choose.type = 'button';
      choose.textContent = 'İlanı seç';
      choose.setAttribute('aria-label', job.company + ' ' + job.title + ' ilanını seç');
      choose.addEventListener('click', () => select(job));
      card.append(heading, meta, link, choose, preview);
      results.append(card);
    }
    results.scrollTop = 0;
  }

  async function load() {
    if (reload.disabled) return;
    reload.disabled = true;
    jobs = null;
    results.replaceChildren();
    status.textContent = 'İlanlar aranıyor…';
    notice.textContent = '';
    try {
      const response = await fetch(API_BASE + '/api/v1/interviews/practice-jobs');
      if (!response.ok) {
        if (response.status === 401) {
          status.textContent = 'İlanları görmek için giriş yap.';
          return;
        }
        throw new Error('İlan servisine ulaşılamadı.');
      }
      const data = await response.json();
      const notes = [];
      notes.push(data.search_enabled
        ? 'LinkedIn ve Kariyer.net için arama özetleri gösterilir. İlanın güncelliğini ve tam metnini kaynaktan kontrol et.'
        : 'LinkedIn ve Kariyer.net için otomatik arama kapalı. Sunucuda Tavily anahtarı gerekiyor.');
      if (data.failed.length) notes.push('Şu kaynaklara ulaşılamadı: ' + data.failed.join(', ') + '. Bir dakika sonra tekrar deneyebilirsin.');
      notice.textContent = notes.join(' ');
      jobs = data.jobs;
      render();
    } catch {
      status.textContent = 'İlanlar alınamadı. Yeniden dene.';
    } finally {
      reload.disabled = false;
    }
  }

  panel.addEventListener('toggle', () => { if (panel.open && !jobs) load(); });
  reload.addEventListener('click', load);
  filter.addEventListener('input', render);
  source.addEventListener('change', render);
  document.getElementById('pasteJob').addEventListener('click', () => select(null));
}
