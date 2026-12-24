import { API_BASE, state, dom } from './state.js';
import { showToast, logTelemetry, escapeHtml } from './room_ui.js';

import { setupPracticeAudio } from './practice_audio.js';

let disposePractice = () => {};
window.addEventListener('pagehide', () => disposePractice());

export let latestEvaluationReport = null;

export async function openEvaluationReportModal() {
    if (!state.sessionId) {
      showToast("Rapor üretmek için önce bir mülakat oturumu başlatın.", "warning");
      return;
    }

    dom.reportModal.classList.remove("hidden");
    dom.reportModal.classList.add("flex");
    dom.reportModalBody.innerHTML = `<p class="text-slate-400 italic py-6 text-center">Yanıtlar ve değerlendirme kanıtları inceleniyor…</p>`;

    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/report`, {
        method: state.finished ? "GET" : "POST",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const report = await res.json();
      latestEvaluationReport = report;
      renderEvaluationReport(report);
      logTelemetry(
        "REST",
        "EVALUATION_REPORT",
        `score=${report.overall_score ?? 'unrated'} rec=${report.hiring_recommendation}`
      );
    } catch (err) {
      dom.reportModalBody.innerHTML = `<p class="text-red-400">Rapor oluşturulamadı: ${escapeHtml(err.message)}</p>`;
      logTelemetry("ERR", "REPORT_ERROR", err.message);
    }
  }

export function renderEvaluationReport(report) {
    const generatedAt = report.generated_at
      ? new Date(report.generated_at).toLocaleString("tr-TR", { dateStyle: "medium", timeStyle: "short" })
      : "";
    dom.reportModalSubtitle.textContent = [
      report.candidate_name,
      report.role_title,
      `${report.turn_count || 0} Tur`,
      generatedAt,
    ].filter(Boolean).join(" • ");

    const hasIntegrityAlert = (report.integrity_incidents || []).length > 0;
    const overallNum = report.overall_score == null ? null : Number(report.overall_score);
    const recColor = hasIntegrityAlert
      ? "bg-red-500/20 border-red-400/60 text-red-200"
      : overallNum == null
      ? "bg-slate-900 border-slate-700 text-slate-300"
      : overallNum >= 82
      ? "bg-emerald-500/20 border-emerald-400/50 text-emerald-200"
      : overallNum >= 68
      ? "bg-cyan-500/20 border-cyan-400/50 text-cyan-200"
      : overallNum >= 52
      ? "bg-amber-500/20 border-amber-400/50 text-amber-200"
      : "bg-rose-500/20 border-rose-400/50 text-rose-200";

    const scoreAccent = hasIntegrityAlert || (overallNum != null && overallNum < 52)
      ? "text-rose-300"
      : overallNum != null && overallNum >= 75
      ? "text-emerald-300"
      : overallNum != null && overallNum >= 55
      ? "text-amber-300"
      : "text-white";

    const dimMeta = [
      ["technical_depth", "Teknik Derinlik & Pratik Hakimiyet"],
      ["system_design", "Sistem Tasarımı & Mimari Ödünleşim"],
      ["analytical_problem_solving", "Analitik Düşünme & Problem Parçalama"],
      ["communication_clarity", "İletişim Netliği & Yapılandırma"],
      ["adaptability_curveball", "Beklenmedik Senaryo & Kriz Adaptasyonu"],
      ["emotional_composure", "Stres Kontrolü & Baskı Altında Denge"],
      ["resume_consistency", "CV–Yanıt Tutarlılığı (RAG)"],
      ["barge_in_composure", "Diyalog Ritmi"],
    ];

    const dims = report.dimensions || {};
    const measuredDims = [];
    const unmeasuredLabels = [];
    for (const [key, label] of dimMeta) {
      const d = dims[key];
      if (!d) continue;
      if (d.score === null || d.score === undefined) {
        unmeasuredLabels.push(label);
        continue;
      }
      const score = Math.max(0, Math.min(100, Number(d.score) || 0));
      const barTone =
        score >= 75
          ? "from-emerald-500 to-cyan-400"
          : score >= 52
          ? "from-amber-500 to-yellow-400"
          : "from-rose-600 to-orange-400";
      const valTone =
        score >= 75 ? "text-emerald-300" : score >= 52 ? "text-amber-300" : "text-rose-300";
      measuredDims.push(`
        <div class="p-4 rounded-2xl bg-slate-950/90 border border-slate-800/90 space-y-2">
          <div class="flex items-center justify-between gap-2">
            <span class="font-semibold text-slate-100 text-xs sm:text-sm">${escapeHtml(label)}</span>
            <span class="font-mono font-bold text-sm ${valTone} shrink-0">${score}/100</span>
          </div>
          <div class="w-full h-2 rounded-full bg-slate-800/90 overflow-hidden">
            <div class="h-full bg-gradient-to-r ${barTone}" style="width:${score}%"></div>
          </div>
          <p class="text-xs text-slate-300 leading-relaxed">${escapeHtml(d.rationale || "-")}</p>
          ${(d.sources || []).slice(0, 2).map(s =>
            `<blockquote class="text-[11px] text-slate-400 border-l-2 border-slate-700 pl-2.5 py-0.5 italic">Tur #${Number(s.turn)} · “${escapeHtml(s.quote)}”</blockquote>`
          ).join("")}
        </div>
      `);
    }
    const dimSectionHtml = `
      <section class="space-y-3">
        <div class="flex items-center justify-between">
          <h3 class="text-xs font-bold uppercase tracking-wider text-slate-300">Yetkinlik Bazlı Değerlendirme</h3>
          <span class="text-[11px] text-slate-400 font-mono">${measuredDims.length} / ${measuredDims.length + unmeasuredLabels.length} boyut ölçüldü</span>
        </div>
        ${measuredDims.length
          ? `<div class="grid grid-cols-1 md:grid-cols-2 gap-3">${measuredDims.join("")}</div>`
          : `<div class="p-4 rounded-xl bg-slate-950/70 border border-slate-800 text-xs text-slate-400">Bu oturumda puanlanabilir yetkinlik kanıtı oluşmadı.</div>`
        }
        ${unmeasuredLabels.length
          ? `<div class="flex flex-wrap items-center gap-1.5 pt-1 text-[11px] text-slate-400">
               <span class="font-semibold text-slate-500">Bu görüşmede kapsanmayan:</span>
               ${unmeasuredLabels.map(l => `<span class="px-2 py-0.5 rounded-full bg-slate-900 border border-slate-800 text-slate-400">${escapeHtml(l)}</span>`).join("")}
             </div>`
          : ""
        }
      </section>
    `;

    // Kural ihlali / bütünlük uyarı bandı
    const integrityIncidents = report.integrity_incidents || [];
    const integrityBannerHtml = integrityIncidents.length
      ? `
        <section class="p-4 rounded-2xl bg-red-950/50 border border-red-500/50 space-y-2">
          <div class="flex items-center gap-2 text-red-200 font-bold text-xs uppercase tracking-wider">
            <span>⚠️ Oturum Bütünlüğü & Kural İhlali Uyarısı</span>
          </div>
          <ul class="space-y-1 text-xs text-red-100">
            ${integrityIncidents.map(inc => `<li>• ${escapeHtml(inc)}</li>`).join("")}
          </ul>
        </section>
      `
      : "";

    // Duygu, Stres Kontrolü & Konu Bazlı Stres Haritası
    const affect = report.affect_summary;
    const topicStressMap = (report.topic_stress_map && report.topic_stress_map.length)
      ? report.topic_stress_map
      : (affect && Array.isArray(affect.topic_stress_breakdown) ? affect.topic_stress_breakdown : []);

    let affectHtml = "";
    if (affect && affect.dominant_emotion) {
      const distHtml = (affect.emotion_distribution || [])
        .slice(0, 5)
        .map(d => `<span class="text-[11px] px-2.5 py-0.5 rounded-full bg-slate-900 border border-slate-700/90 text-slate-200 font-mono">${escapeHtml(d.label_tr || d.emotion)} %${Number(d.percent) || 0}</span>`)
        .join("");
      const eyeLabel = affect.avg_eye_contact_pct != null ? `%${Number(affect.avg_eye_contact_pct)}` : "—";
      const latencyLabel = affect.avg_response_latency_sec != null ? `${Number(affect.avg_response_latency_sec)} sn` : "—";
      const timeline = affect.turn_timeline || [];
      const timelineBarsHtml = timeline.length
        ? `
          <div class="space-y-1.5 pt-1">
            <div class="flex items-center justify-between text-[11px] text-slate-400">
              <span class="font-semibold text-slate-300">Tur Bazlı Stres Seyri</span>
              <span class="font-mono">0–100 ölçeği</span>
            </div>
            <div class="grid grid-cols-6 sm:grid-cols-10 gap-1.5 items-end h-20 p-2.5 rounded-xl bg-slate-950/90 border border-slate-800/80">
              ${timeline.slice(-10).map(t => {
                const st = Math.max(8, Math.min(100, Number(t.stress_score) || 0));
                const barColor = st >= 60 ? "bg-rose-500" : st >= 45 ? "bg-amber-400" : "bg-emerald-400";
                return `
                  <div class="flex flex-col items-center justify-end h-full gap-1" title="Tur #${Number(t.turn)} · Stres ${st}/100 · ${escapeHtml(t.emotion_label_tr || '')}">
                    <span class="text-[9px] font-mono text-slate-400">${st}</span>
                    <div class="w-full max-w-[22px] rounded-t ${barColor}" style="height:${Math.round(st * 0.52)}px"></div>
                    <span class="text-[9px] font-mono text-slate-500">T${Number(t.turn)}</span>
                  </div>
                `;
              }).join("")}
            </div>
          </div>
        `
        : "";

      const topicMapHtml = topicStressMap.length
        ? `
          <div class="space-y-1.5 pt-1">
            <div class="text-[11px] font-semibold text-slate-300">Konu Bazlı Stres Haritası (En Yüksek Stres Yaratan Başlıklar)</div>
            <div class="space-y-1.5">
              ${topicStressMap.slice(0, 6).map(item => {
                const peakVal = item.peak_stress ?? item.peak_stress_score ?? item.stress_score ?? item.avg_stress;
                const lvl = item.stress_level || (peakVal >= 60 ? "Yüksek" : peakVal >= 42 ? "Orta" : "Düşük");
                const pillTone = lvl === "Yüksek"
                  ? "bg-rose-950 text-rose-200 border-rose-500/50"
                  : lvl === "Orta"
                  ? "bg-amber-950 text-amber-200 border-amber-500/50"
                  : "bg-emerald-950 text-emerald-200 border-emerald-500/50";
                const turnTag = Array.isArray(item.turns) && item.turns.length
                  ? `Tur #${item.turns.join(", #")}`
                  : item.turn ? `Tur #${Number(item.turn)}` : "";
                return `
                  <div class="p-2.5 rounded-xl bg-slate-950/90 border border-slate-800/90 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
                    <div class="min-w-0 space-y-0.5">
                      <div class="font-semibold text-slate-100">${escapeHtml(item.topic || "-")} ${turnTag ? `<span class="text-[10px] font-mono text-slate-500 ml-1">${escapeHtml(turnTag)}</span>` : ""}</div>
                      <div class="text-[11px] text-slate-400">${escapeHtml(item.observation || item.reaction || "")}</div>
                    </div>
                    <span class="shrink-0 text-[11px] font-mono px-2.5 py-0.5 rounded-full border ${pillTone}">
                      ${escapeHtml(lvl)}${peakVal != null ? ` · ${Number(peakVal)}/100` : ""}
                    </span>
                  </div>
                `;
              }).join("")}
            </div>
          </div>
        `
        : "";

      const notesList = [
        ...(affect.stress_correlations || []),
        ...(affect.behavioral_insights || []),
      ]
        .slice(0, 6)
        .map(n => `<li class="text-slate-300">• ${escapeHtml(n)}</li>`)
        .join("");

      affectHtml = `
        <section class="p-4 rounded-2xl bg-slate-950/75 border border-cyan-500/30 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 class="text-xs font-bold uppercase tracking-wider text-cyan-300">Duygu, Stres Kontrolü & Davranış Analizi</h3>
              <p class="text-[11px] text-slate-400 mt-0.5">${affect.has_facial_data ? `Kamera yüz (${Number(affect.facial_samples_count) || 0} örnek) + konuşma teslimatı füzyonu` : "Konuşma teslimatı analizi"}</p>
            </div>
            <span class="text-xs px-3 py-1 rounded-full bg-cyan-950 border border-cyan-500/40 text-cyan-200 font-semibold">
              ${escapeHtml(affect.dominant_emotion_label_tr || "-")} • Denge ${Number(affect.composure_score) || 0}/100
            </span>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
            <div class="p-3 rounded-xl bg-slate-900/90 border border-slate-800"><div class="text-slate-400 text-[10px] uppercase">Stres Kontrolü</div><div class="font-mono font-bold text-base text-cyan-300 mt-0.5">${Number(affect.composure_score) || 0}/100</div></div>
            <div class="p-3 rounded-xl bg-slate-900/90 border border-slate-800"><div class="text-slate-400 text-[10px] uppercase">Ort. / Zirve Stres</div><div class="font-mono font-bold text-base text-rose-300 mt-0.5">${Number(affect.avg_stress_score) || 0} / ${Number(affect.peak_stress_score) || 0}</div></div>
            <div class="p-3 rounded-xl bg-slate-900/90 border border-slate-800"><div class="text-slate-400 text-[10px] uppercase">Ort. Özgüven</div><div class="font-mono font-bold text-base text-emerald-300 mt-0.5">${Number(affect.avg_confidence_score) || 0}/100</div></div>
            <div class="p-3 rounded-xl bg-slate-900/90 border border-slate-800"><div class="text-slate-400 text-[10px] uppercase">Göz Teması / Gecikme</div><div class="font-mono font-bold text-base text-slate-100 mt-0.5">${eyeLabel} · ${latencyLabel}</div></div>
          </div>
          ${timelineBarsHtml}
          ${topicMapHtml}
          ${distHtml ? `<div class="flex flex-wrap gap-1.5 pt-1">${distHtml}</div>` : ""}
          ${notesList ? `<ul class="space-y-1 text-xs pt-1 border-t border-slate-800/80">${notesList}</ul>` : ""}
        </section>
      `;
    } else if (topicStressMap.length) {
      const topicCardsOnly = topicStressMap.slice(0, 6).map(item => {
        const lvl = item.stress_level || "Orta";
        const pillTone = lvl === "Yüksek"
          ? "bg-rose-950 text-rose-200 border-rose-500/50"
          : lvl === "Orta"
          ? "bg-amber-950 text-amber-200 border-amber-500/50"
          : "bg-emerald-950 text-emerald-200 border-emerald-500/50";
        const turnTag = Array.isArray(item.turns) && item.turns.length ? `Tur #${item.turns.join(", #")}` : "";
        return `
          <div class="p-2.5 rounded-xl bg-slate-950/90 border border-slate-800/90 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
            <div class="min-w-0 space-y-0.5">
              <div class="font-semibold text-slate-100">${escapeHtml(item.topic || "-")} ${turnTag ? `<span class="text-[10px] font-mono text-slate-500 ml-1">${escapeHtml(turnTag)}</span>` : ""}</div>
              <div class="text-[11px] text-slate-400">${escapeHtml(item.observation || "")}</div>
            </div>
            <span class="shrink-0 text-[11px] font-mono px-2.5 py-0.5 rounded-full border ${pillTone}">${escapeHtml(lvl)}</span>
          </div>
        `;
      }).join("");
      affectHtml = `
        <section class="p-4 rounded-2xl bg-slate-950/75 border border-cyan-500/30 space-y-2.5">
          <h3 class="text-xs font-bold uppercase tracking-wider text-cyan-300">Konu Bazlı Stres & Baskı Altında Tepki Haritası</h3>
          <div class="space-y-1.5">${topicCardsOnly}</div>
        </section>
      `;
    }

    const greenFlags = report.green_flags || [];
    const redFlags = report.red_flags || [];
    const flagsHtml =
      greenFlags.length > 0 || redFlags.length > 0
        ? `
      <section class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div class="p-4 rounded-2xl bg-emerald-950/20 border border-emerald-500/30 space-y-2">
          <div class="text-xs font-bold uppercase tracking-wider text-emerald-300">Olumlu Karar Sinyalleri (Yeşil Bayraklar)</div>
          <ul class="space-y-1.5 text-xs">${
            greenFlags.length
              ? greenFlags.map(g => `<li class="text-emerald-100 leading-relaxed">✓ ${escapeHtml(g)}</li>`).join("")
              : `<li class="text-slate-500 italic">Belirgin olumlu karar sinyali kaydedilmedi.</li>`
          }</ul>
        </div>
        <div class="p-4 rounded-2xl bg-rose-950/25 border border-rose-500/35 space-y-2">
          <div class="text-xs font-bold uppercase tracking-wider text-rose-300">Risk & Uyarı Sinyalleri (Kırmızı Bayraklar)</div>
          <ul class="space-y-1.5 text-xs">${
            redFlags.length
              ? redFlags.map(r => `<li class="text-rose-100 leading-relaxed">• ${escapeHtml(r)}</li>`).join("")
              : `<li class="text-emerald-300/80 italic">Kritik risk sinyali tespit edilmedi.</li>`
          }</ul>
        </div>
      </section>
    `
        : "";

    const qAudit = report.question_audit || [];
    const qAuditHtml =
      qAudit.length > 0
        ? `
      <section class="space-y-2.5">
        <div class="flex items-center justify-between">
          <h3 class="text-xs font-bold uppercase tracking-wider text-slate-300">Soru-Soru Değerlendirme Dökümü</h3>
          <span class="text-[11px] font-mono text-slate-400">${qAudit.length} tur incelendi</span>
        </div>
        <div class="space-y-2.5 max-h-[420px] overflow-y-auto pr-1">
          ${qAudit
            .map(qa => {
              const hasScore = qa.score !== null && qa.score !== undefined;
              const sc = Number(qa.score) || 0;
              const scCls =
                !hasScore
                  ? "text-slate-300 bg-slate-900 border-slate-700"
                  : sc >= 75
                  ? "text-emerald-200 bg-emerald-950 border-emerald-500/40"
                  : sc >= 55
                  ? "text-amber-200 bg-amber-950 border-amber-500/40"
                  : "text-rose-200 bg-rose-950 border-rose-500/40";
              const stressVal = qa.stress_score != null ? Number(qa.stress_score) : null;
              const stressBadge = stressVal != null
                ? `<span class="text-[10px] px-2 py-0.5 rounded-full border font-mono ${stressVal >= 60 ? "bg-rose-950/90 border-rose-500/40 text-rose-200" : stressVal >= 42 ? "bg-amber-950/80 border-amber-500/40 text-amber-200" : "bg-slate-900 border-slate-700 text-slate-300"}">Stres ${stressVal}/100${qa.emotion_label_tr ? " · " + escapeHtml(qa.emotion_label_tr) : ""}</span>`
                : "";
              return `
                <div class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2 text-xs">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="font-bold text-cyan-300">Tur #${escapeHtml(qa.turn)}</span>
                      <span class="text-slate-300 font-medium">${escapeHtml(qa.scenario_type || "Görüşme")}</span>
                      ${stressBadge}
                    </div>
                    <span class="px-2.5 py-0.5 rounded-full border font-mono text-[11px] font-semibold ${scCls}">
                      ${hasScore ? `${sc}/100 · ` : ""}${escapeHtml(qa.verdict || "İncelendi")}
                    </span>
                  </div>
                  ${qa.question ? `<div class="text-slate-400 leading-relaxed"><strong class="text-slate-300">Soru:</strong> ${escapeHtml(qa.question)}</div>` : ""}
                  ${qa.candidate_answer_excerpt ? `<blockquote class="border-l-2 border-slate-700 pl-3 py-0.5 text-slate-200 italic">“${escapeHtml(qa.candidate_answer_excerpt)}”</blockquote>` : ""}
                  <div class="space-y-1">
                    ${qa.strength ? `<p class="text-emerald-200"><strong>✓ Güçlü:</strong> ${escapeHtml(qa.strength)}</p>` : ""}
                    ${qa.gap ? `<p class="text-amber-200"><strong>! Eksik / Risk:</strong> ${escapeHtml(qa.gap)}</p>` : ""}
                    ${qa.follow_up ? `<p class="text-cyan-200"><strong>→ Doğrulama Sorusu:</strong> ${escapeHtml(qa.follow_up)}</p>` : ""}
                  </div>
                </div>
              `;
            })
            .join("")}
        </div>
      </section>
    `
        : "";

    const nextFocus = report.next_round_focus || [];
    const nextFocusHtml =
      nextFocus.length > 0
        ? `
      <section class="p-4 rounded-2xl bg-violet-950/25 border border-violet-500/35 space-y-2">
        <h3 class="text-xs font-bold uppercase tracking-wider text-violet-300">İK & Teknik Komisyon İçin Sonraki Adım</h3>
        <ul class="space-y-1.5 text-xs text-slate-200">${nextFocus.map(n => `<li>• ${escapeHtml(n)}</li>`).join("")}</ul>
      </section>
    `
        : "";

    const strengthsHtml = (report.strengths || [])
      .map(s => `<li class="text-emerald-100 leading-relaxed">✓ ${escapeHtml(s)}</li>`)
      .join("");
    const improvementsHtml = (report.improvement_areas || [])
      .map(s => `<li class="text-amber-100 leading-relaxed">• ${escapeHtml(s)}</li>`)
      .join("");

    const jdGap = report.jd_gap_analysis;
    const jdGapHtml =
      jdGap && jdGap.has_jd
        ? `
      <section class="p-4 rounded-2xl bg-violet-950/25 border border-violet-500/30 space-y-1.5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-bold uppercase tracking-wider text-violet-300">İş İlanı (JD) ↔ CV Uyum Analizi</span>
          <span class="font-mono font-bold text-sm text-violet-200">%${Number(jdGap.match_score) || 0} (${escapeHtml(jdGap.match_level || "-")})</span>
        </div>
        <p class="text-xs text-slate-300">${escapeHtml(jdGap.summary || "")}</p>
        <div class="text-xs text-emerald-300"><strong>Örtüşen:</strong> ${escapeHtml((jdGap.matched_skills || []).join(", ") || "-")}</div>
        <div class="text-xs text-rose-300"><strong>Kritik Eksikler:</strong> ${escapeHtml((jdGap.missing_must_have_skills || []).join(", ") || "Yok")}</div>
      </section>
    `
        : "";

    const adaptiveSum = report.adaptive_summary;
    const adaptiveHtml =
      adaptiveSum && adaptiveSum.final_difficulty_level && Number(adaptiveSum.coverage_percent || 0) > 0
        ? `
      <div class="p-3.5 rounded-xl bg-slate-950/80 border border-indigo-500/30 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div>
          <span class="font-bold text-indigo-300">Adaptif Zorluk & Kapsam:</span>
          <span class="text-slate-200 ml-1">${escapeHtml(adaptiveSum.final_difficulty_label || adaptiveSum.final_difficulty_level)}</span>
          <span class="text-slate-400 ml-2">Ort. Derinlik: <strong class="text-cyan-300">${Number(adaptiveSum.avg_depth_score) || 0}/100</strong></span>
        </div>
        <span class="font-mono text-emerald-300">Konu Kapsamı: %${Number(adaptiveSum.coverage_percent) || 0}</span>
      </div>
    `
        : "";

    const stamp = report.decision_stamp || {
      code: hasIntegrityAlert ? "reject_integrity" : overallNum == null ? "insufficient" : overallNum >= 82 ? "hire_strong" : overallNum >= 68 ? "hire" : overallNum >= 52 ? "consider" : "reject",
      label: report.hiring_recommendation || "Yetersiz Veri",
      tone: hasIntegrityAlert ? "red" : overallNum == null ? "slate" : overallNum >= 82 ? "emerald" : overallNum >= 68 ? "cyan" : overallNum >= 52 ? "amber" : "rose",
      headline: "",
      reasons: [],
    };
    const stampStyles = {
      emerald: "border-emerald-400 text-emerald-200 bg-emerald-950/70 shadow-emerald-500/20",
      cyan: "border-cyan-400 text-cyan-200 bg-cyan-950/70 shadow-cyan-500/20",
      amber: "border-amber-400 text-amber-200 bg-amber-950/70 shadow-amber-500/20",
      rose: "border-rose-500 text-rose-200 bg-rose-950/75 shadow-rose-500/25",
      red: "border-red-500 text-red-100 bg-red-950/85 shadow-red-600/30",
      slate: "border-slate-500 text-slate-200 bg-slate-900/80 shadow-slate-500/10",
    };
    const stampCls = stampStyles[stamp.tone] || stampStyles.slate;
    const scaleSteps = [
      { key: "hire_strong", text: "Kesin Önerilir", active: stamp.code === "hire_strong", cls: "bg-emerald-500/25 border-emerald-400 text-emerald-200" },
      { key: "hire", text: "İşe Alınabilir", active: stamp.code === "hire", cls: "bg-cyan-500/25 border-cyan-400 text-cyan-200" },
      { key: "consider", text: "Değerlendirilebilir", active: stamp.code === "consider", cls: "bg-amber-500/25 border-amber-400 text-amber-200" },
      { key: "reject", text: "İşe Alınamaz", active: stamp.code === "reject" || stamp.code === "reject_integrity", cls: "bg-rose-500/25 border-rose-400 text-rose-200" },
    ];
    const stampReasons = (stamp.reasons && stamp.reasons.length)
      ? stamp.reasons
      : (stamp.code === "reject" || stamp.code === "reject_integrity" ? (report.red_flags || []) : (report.strengths || [])).slice(0, 4);

    dom.reportModalBody.innerHTML = `
      ${integrityBannerHtml}
      ${report.architecture_summary ? `<section class="p-4 rounded-2xl bg-slate-950 border border-slate-800 space-y-1"><h3 class="text-xs font-bold uppercase tracking-wider text-slate-300">Mimari Tasarım Özeti</h3><p class="text-xs text-slate-300 leading-relaxed">${escapeHtml(report.architecture_summary)}</p></section>` : ""}

      <section class="p-5 rounded-2xl bg-gradient-to-br from-slate-950 via-slate-950 to-slate-900 border border-slate-800 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-4">
          <div class="space-y-2 max-w-xl">
            <div class="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Nihai İK Karar Damgası</div>
            <div class="inline-flex items-center px-5 py-2.5 rounded-xl border-2 border-dashed font-black tracking-wider uppercase text-lg sm:text-xl shadow-lg -rotate-1 ${stampCls}">
              ${escapeHtml(stamp.label)}
            </div>
            ${stamp.headline ? `<p class="text-sm text-slate-200 leading-relaxed pt-1">${escapeHtml(stamp.headline)}</p>` : ""}
          </div>
          <div class="text-right px-4 py-3 rounded-xl bg-slate-900/90 border border-slate-800 shrink-0">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Destekleyici Skor</div>
            <div class="text-2xl font-extrabold font-mono ${scoreAccent}">
              ${overallNum == null ? "—" : `${overallNum}<span class="text-xs text-slate-500">/100</span>`}
            </div>
            ${affect && affect.composure_score != null ? `<div class="text-[11px] text-cyan-300 font-mono mt-0.5">Stres Kontrolü: ${Number(affect.composure_score)}/100</div>` : ""}
          </div>
        </div>

        <div class="grid grid-cols-2 sm:grid-cols-4 gap-1.5 text-[11px] text-center font-semibold">
          ${scaleSteps.map(s => `<div class="py-1.5 px-2 rounded-lg border ${s.active ? s.cls : "bg-slate-950/60 border-slate-800/80 text-slate-500"}">${escapeHtml(s.text)}</div>`).join("")}
        </div>

        ${stampReasons.length ? `
          <div class="p-3.5 rounded-xl bg-slate-900/85 border border-slate-800 space-y-1.5">
            <div class="text-[11px] font-bold uppercase tracking-wider text-slate-300">Bu Karar Neden Verildi?</div>
            <ul class="space-y-1.5 text-xs text-slate-100">
              ${stampReasons.map(r => `<li class="leading-relaxed">• ${escapeHtml(r)}</li>`).join("")}
            </ul>
          </div>
        ` : ""}
      </section>

      <section class="p-4 rounded-2xl bg-indigo-950/25 border border-indigo-500/30 space-y-1.5">
        <h3 class="text-xs font-bold uppercase tracking-wider text-indigo-300">Yönetici Özeti</h3>
        <p class="text-sm text-slate-100 leading-relaxed">${escapeHtml(report.executive_summary || "")}</p>
      </section>

      ${dimSectionHtml}
      ${affectHtml}
      ${flagsHtml}

      ${strengthsHtml || improvementsHtml ? `
      <section class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div class="p-4 rounded-2xl bg-emerald-950/20 border border-emerald-500/25 space-y-2">
          <h3 class="text-xs font-bold uppercase tracking-wider text-emerald-300">Öne Çıkan Güçlü Yönler</h3>
          <ul class="space-y-1.5 text-xs">${strengthsHtml || "<li class='text-slate-500 italic'>Belirgin güçlü yön kanıtı oluşmadı.</li>"}</ul>
        </div>
        <div class="p-4 rounded-2xl bg-amber-950/20 border border-amber-500/25 space-y-2">
          <h3 class="text-xs font-bold uppercase tracking-wider text-amber-300">Gelişim & Eksik Alanlar</h3>
          <ul class="space-y-1.5 text-xs">${improvementsHtml || "<li class='text-slate-500 italic'>Ek gelişim gözlemi yok.</li>"}</ul>
        </div>
      </section>` : ""}

      ${jdGapHtml}
      ${adaptiveHtml}
      ${qAuditHtml}
      ${nextFocusHtml}

      ${
        report.integrity_signals
          ? `<div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-1 text-xs">
              <div class="font-bold text-slate-200">Oturum Dürüstlük Sinyalleri (Şeffaf Bilgilendirme)</div>
              <div class="text-slate-300">Sekme Değişimi: ${report.integrity_signals.tab_switches || 0} (Toplam ${report.integrity_signals.total_away_seconds || 0} sn) · Kod Editörü Toplu Yapıştırma: ${report.integrity_signals.bulk_paste_count || 0} (${report.integrity_signals.total_pasted_chars || 0} karakter)</div>
              <div class="text-[11px] text-slate-500">${escapeHtml(report.integrity_signals.notice || "")}</div>
            </div>`
          : ""
      }

      <section data-csat-box class="p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-2 text-xs">
        <div class="font-semibold text-amber-300">Mülakat Deneyiminizi Puanlayın (CSAT · 1–5 Yıldız)</div>
        <form data-csat-form class="flex flex-wrap items-center gap-2">
          <select name="rating" class="px-2.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100">
            <option value="5">★★★★★ (5 - Mükemmel)</option>
            <option value="4">★★★★ (4 - İyi)</option>
            <option value="3">★★★ (3 - Orta)</option>
            <option value="2">★★ (2 - Geliştirilmeli)</option>
            <option value="1">★ (1 - Sorunlu)</option>
          </select>
          <input type="text" name="feedback" placeholder="Kısa görüşünüz (opsiyonel)..." class="flex-1 px-2.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
          <button type="submit" class="px-3 py-1.5 rounded bg-indigo-600 text-white font-semibold cursor-pointer">Anketi Gönder</button>
        </form>
        <div data-csat-status class="text-emerald-300"></div>
      </section>

      <section data-team-review-box class="p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-3 text-xs">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <strong class="text-slate-200 uppercase tracking-wider text-[11px]">İnsan Onayı, Ekip Yorumları &amp; Rapor Paylaşımı (P-09)</strong>
          <button type="button" data-share-report class="px-2.5 py-1 rounded bg-indigo-600 text-white text-[11px] font-semibold cursor-pointer">Paylaşım Linki Üret</button>
        </div>
        <div data-share-out class="text-cyan-300 font-mono text-[11px]"></div>
        <form data-human-eval-form class="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <input type="number" name="score" min="0" max="100" placeholder="İnsan Puanı (0-100)" required class="px-2.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
          <select name="decision" class="px-2.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100">
            <option value="Strong Hire">Strong Hire</option>
            <option value="Hire">Hire</option>
            <option value="Lean Hire">Lean Hire</option>
            <option value="No Hire">No Hire</option>
          </select>
          <button type="submit" class="px-3 py-1.5 rounded bg-emerald-600 text-white font-semibold cursor-pointer">İnsan Puanını Kaydet</button>
          <input type="text" name="rationale" placeholder="Kısa karar gerekçesi..." class="sm:col-span-2 px-2.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
        </form>
        <div data-human-eval-summary class="text-emerald-300"></div>
        <form data-comment-form class="flex gap-2">
          <input type="text" name="body" required placeholder="Ekip notu yaz (@etiket destekli)..." class="flex-1 px-2.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
          <button type="submit" class="px-3 py-1.5 rounded bg-slate-800 text-slate-200 font-semibold cursor-pointer">Not Ekle</button>
        </form>
        <div data-comments-list class="space-y-1 text-slate-300"></div>
      </section>
    `;

    const sid = report.session_id || state.sessionId;
    const csatForm = dom.reportModalBody.querySelector("[data-csat-form]");
    if (csatForm && sid) {
      csatForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        const r = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(sid)}/csat`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            rating: Number(fd.get("rating")),
            feedback: String(fd.get("feedback") || ""),
          }),
        });
        if (r.ok) {
          dom.reportModalBody.querySelector("[data-csat-status]").textContent = "Geri bildiriminiz için teşekkür ederiz!";
          showToast("CSAT anketiniz kaydedildi.", "success");
        }
      });
    }
    const reviewBox = dom.reportModalBody.querySelector("[data-team-review-box]");
    if (reviewBox && sid) {
      const commentsList = reviewBox.querySelector("[data-comments-list]");
      const evalSummary = reviewBox.querySelector("[data-human-eval-summary]");
      const loadReviews = async () => {
        try {
          const r = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(sid)}/reviews`);
          if (!r.ok) return;
          const d = await r.json();
          if (d.human_evaluation) {
            evalSummary.textContent = `İnsan Değerlendirmesi: ${d.human_evaluation.human_score}/100 · ${d.human_evaluation.decision_override} (${d.human_evaluation.reviewer_name})`;
          }
          commentsList.innerHTML = (d.comments || [])
            .map((c) => `<div><strong>${escapeHtml(c.author_name)}</strong>: ${escapeHtml(c.body)}</div>`)
            .join("");
        } catch (_) {}
      };
      loadReviews();
      reviewBox.querySelector("[data-human-eval-form]")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        const r = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(sid)}/human-evaluation`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            human_score: Number(fd.get("score")),
            decision_override: fd.get("decision"),
            rationale: String(fd.get("rationale") || ""),
          }),
        });
        if (r.ok) {
          showToast("İnsan değerlendirmesi kaydedildi.", "success");
          loadReviews();
        }
      });
      reviewBox.querySelector("[data-comment-form]")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const input = e.currentTarget.querySelector('input[name="body"]');
        const r = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(sid)}/comments`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ body: input.value.trim() }),
        });
        if (r.ok) {
          input.value = "";
          loadReviews();
        }
      });
      reviewBox.querySelector("[data-share-report]")?.addEventListener("click", async () => {
        const r = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(sid)}/share-link`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ expires_in_hours: 72 }),
        });
        if (r.ok) {
          const d = await r.json();
          reviewBox.querySelector("[data-share-out]").textContent = `Paylaşım bağlantısı: ${window.location.origin}${d.share_url}`;
          showToast("Salt-okunur paylaşım bağlantısı oluşturuldu.", "success");
        }
      });
    }
  }

export function closeEvaluationReportModal() {
    dom.reportModal.classList.add("hidden");
    dom.reportModal.classList.remove("flex");
  }

export function closeAnalyticsModal() {
    if (!dom.analyticsModal) return;
    dom.analyticsModal.classList.add("hidden");
    dom.analyticsModal.classList.remove("flex");
  }

export async function loadAndRenderAnalyticsDashboard() {
    if (!dom.analyticsModalBody) return;
    dom.analyticsModalBody.innerHTML = `<p class="text-slate-400 italic">Analitik özet ve oturum telemetrisi hesaplanıyor...</p>`;

    try {
      const overviewPromise = fetch(`${API_BASE}/api/v1/interviews/analytics/overview?limit=30`).then((r) =>
        r.ok ? r.json() : null
      );
      const currentPromise = state.sessionId
        ? fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/analytics`).then((r) =>
            r.ok ? r.json() : null
          )
        : Promise.resolve(null);

      const [overview, currentAnalytics] = await Promise.all([overviewPromise, currentPromise]);
      if (!overview) throw new Error("Analitik verisi alınamadı.");

      const k = overview.kpis || {};
      const dims = overview.dimension_averages || {};
      const recDist = overview.recommendation_distribution || {};
      const trend = overview.score_trend || [];

      const dimBarsHtml = Object.values(dims)
        .map((d) => {
          const sc = Math.max(0, Math.min(100, Number(d.avg_score) || 0));
          return `
            <div class="space-y-1">
              <div class="flex items-center justify-between text-[11px]">
                <span class="text-slate-300">${escapeHtml(d.label || "-")}</span>
                <span class="font-mono text-cyan-300 font-bold">${sc}/100</span>
              </div>
              <div class="w-full h-1.5 rounded-full bg-slate-950 border border-slate-800 overflow-hidden">
                <div class="h-full bg-gradient-to-r from-indigo-500 to-cyan-400" style="width:${sc}%"></div>
              </div>
            </div>
          `;
        })
        .join("");

      const recBadgesHtml = Object.entries(recDist)
        .map(([label, cnt]) => {
          const cls =
            label === "Strong Hire"
              ? "bg-emerald-950 text-emerald-300 border-emerald-500/40"
              : label === "Hire"
              ? "bg-cyan-950 text-cyan-300 border-cyan-500/40"
              : label === "Lean Hire"
              ? "bg-amber-950 text-amber-300 border-amber-500/40"
              : "bg-rose-950 text-rose-300 border-rose-500/40";
          return `<span class="px-2.5 py-1 rounded-lg border text-[11px] font-semibold ${cls}">${escapeHtml(label)}: ${cnt}</span>`;
        })
        .join("");

      let activeSessionSectionHtml = "";
      if (currentAnalytics) {
        const ttfb = currentAnalytics.ttfb_stats || {};
        const prog = currentAnalytics.depth_progression || [];
        const depthBars =
          prog.length > 0
            ? prog
                .map((p) => {
                  const h = Math.max(12, Math.min(100, Number(p.depth_score) || 0));
                  return `<div class="flex flex-col items-center gap-1 flex-1 min-w-[28px]" title="Tur ${p.turn}: ${p.depth_score}/100 (${p.level})">
                    <div class="w-full h-16 bg-slate-950 border border-slate-800 rounded flex items-end p-0.5">
                      <div class="w-full rounded-sm bg-gradient-to-t from-indigo-600 to-emerald-400" style="height:${h}%"></div>
                    </div>
                    <span class="text-[9px] font-mono text-slate-400">T${p.turn}</span>
                  </div>`;
                })
                .join("")
            : `<p class="text-[11px] text-slate-500 italic">Henüz tur derinlik verisi birikmedi.</p>`;

        activeSessionSectionHtml = `
          <div class="p-4 rounded-xl bg-slate-950/70 border border-indigo-500/30 space-y-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="font-bold text-indigo-300 text-xs uppercase tracking-wider">
                Aktif Oturum Telemetrisi — ${escapeHtml(currentAnalytics.candidate_name)}
              </h3>
              <div class="flex flex-wrap gap-2 text-[11px] font-mono">
                <span class="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300">TTFB Ort: ${ttfb.avg_ms || 0}ms</span>
                <span class="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-violet-300">P95: ${ttfb.p95_ms || 0}ms</span>
              </div>
            </div>
            <div>
              <div class="text-[10px] uppercase tracking-wider text-slate-400 mb-1.5">Tur Bazlı Yanıt Derinlik Trendi</div>
              <div class="flex items-end gap-1.5 overflow-x-auto">${depthBars}</div>
            </div>
          </div>
        `;
      }

      const tableRowsHtml =
        trend.length > 0
          ? trend
              .map((row) => {
                const scoreCell =
                  typeof row.overall_score === "number"
                    ? `<span class="font-mono font-bold text-emerald-300">${row.overall_score}/100</span>`
                    : `<span class="text-slate-500">—</span>`;
                const jdCell =
                  typeof row.jd_match_score === "number" ? `%${row.jd_match_score}` : "—";
                return `
                  <tr class="border-b border-slate-800/80 hover:bg-slate-800/30">
                    <td class="py-2 px-2 font-semibold text-slate-200"><label><input type="checkbox" data-compare-id="${escapeHtml(row.session_id)}"> ${escapeHtml(row.candidate_name)}</label></td>
                    <td class="py-2 px-2 text-slate-400 truncate max-w-[170px]">${escapeHtml(row.role_title)}</td>
                    <td class="py-2 px-2 text-center">${scoreCell}</td>
                    <td class="py-2 px-2 text-center font-mono text-cyan-300">${row.avg_depth_score || 0}</td>
                    <td class="py-2 px-2 text-center font-mono text-violet-300">${row.avg_ttfb_ms || 0}ms</td>
                    <td class="py-2 px-2 text-center font-mono text-slate-300">${jdCell}</td>
                    <td class="py-2 px-2 text-right whitespace-nowrap space-x-1">
                      <button type="button" data-replay-sid="${escapeHtml(row.session_id)}" class="analytics-replay-btn px-1.5 py-0.5 rounded bg-cyan-950 border border-cyan-500/40 text-cyan-200 hover:bg-cyan-800 text-[10px] cursor-pointer">Replay</button>
                      <a href="${API_BASE}/api/v1/interviews/${encodeURIComponent(row.session_id)}/report/export?format=json" data-report-export target="_blank" class="px-1.5 py-0.5 rounded bg-violet-950 border border-violet-500/40 text-violet-200 hover:bg-violet-800 text-[10px]">JSON</a>
                      <a href="${API_BASE}/api/v1/interviews/${encodeURIComponent(row.session_id)}/report/export?format=html" data-report-export target="_blank" class="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-200 hover:bg-slate-700 text-[10px]">Rapor / PDF</a>
                    </td>
                  </tr>
                `;
              })
              .join("")
          : `<tr><td colspan="7" class="py-4 text-center text-slate-500 italic">Henüz kıyaslanacak mülakat oturumu yok.</td></tr>`;

      dom.analyticsModalBody.innerHTML = `
        <button type="button" data-overview aria-pressed="true">Genel bakış</button>
        <button type="button" data-compare class="text-cyan-300" aria-pressed="false">👥 Adayları Kıyasla</button>
        <span>Tablodan 2–10 oturum seçin.</span>
        <div data-comparison aria-live="polite" class="overflow-x-auto" hidden></div>
        <section data-overview-body>
        <div class="grid grid-cols-2 md:grid-cols-4 gap-3">
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Toplam Oturum</div>
            <div class="text-2xl font-extrabold text-white mt-0.5">${k.total_sessions || 0}</div>
            <div class="text-[10px] text-slate-500">${k.evaluated_sessions || 0} raporlu • ${k.total_turns || 0} tur</div>
          </div>
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Ortalama Skor</div>
            <div class="text-2xl font-extrabold text-emerald-300 mt-0.5">${k.avg_overall_score || 0}<span class="text-xs text-slate-500 font-normal">/100</span></div>
            <div class="text-[10px] text-slate-500">En yüksek: ${k.best_score || 0}/100</div>
          </div>
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Ortalama TTFB</div>
            <div class="text-2xl font-extrabold text-cyan-300 mt-0.5">${k.avg_ttfb_ms || 0}<span class="text-xs text-slate-500 font-normal"> ms</span></div>
            <div class="text-[10px] text-slate-500">Ort. Derinlik: ${k.avg_depth_score || 0}/100</div>
          </div>
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Ortalama ilan uyumu</div>
            <div class="text-2xl font-extrabold text-amber-300 mt-0.5">${typeof k.avg_jd_match_score === "number" ? "%" + k.avg_jd_match_score : "—"}</div>
          </div>
        </div>
        <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span class="text-slate-400 uppercase tracking-wider text-[10px]">Tahmini Kullanım &amp; Maliyet Özeti</span>
          <div class="flex flex-wrap gap-3 font-mono text-[11px]">
            <span class="text-cyan-300">TTS: ${k.total_tts_chars || 0} karakter</span>
            <span class="text-violet-300">LiveAvatar: ${k.total_liveavatar_minutes || 0} dk</span>
            <span class="text-amber-300">Ort. Aday CSAT: ${typeof k.avg_csat_rating === "number" ? k.avg_csat_rating + "/5 (" + (k.csat_responses_count || 0) + ")" : "—"}</span>
            <span class="text-emerald-300">Tahmini Maliyet: $${Number(k.total_estimated_cost_usd || 0).toFixed(4)} (Ort. $${Number(k.avg_cost_per_session_usd || 0).toFixed(4)}/oturum)</span>
          </div>
        </div>

        ${activeSessionSectionHtml}

        <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div class="p-4 rounded-xl bg-slate-950/70 border border-slate-800 space-y-2.5">
            <h3 class="font-bold text-slate-200 text-xs uppercase tracking-wider">8 Boyutlu Ortalama Yetkinlik</h3>
            ${dimBarsHtml}
          </div>
          <div class="p-4 rounded-xl bg-slate-950/70 border border-slate-800 space-y-3">
            <h3 class="font-bold text-slate-200 text-xs uppercase tracking-wider">İşe Alım Öneri Dağılımı</h3>
            <div class="flex flex-wrap gap-2">${recBadgesHtml}</div>
          </div>
        </div>

        <div class="p-4 rounded-xl bg-slate-950/70 border border-slate-800 space-y-2">
          <h3 class="font-bold text-slate-200 text-xs uppercase tracking-wider">Mülakat Oturumları Kıyaslama Tablosu</h3>
          <div class="overflow-x-auto">
            <table class="w-full text-left text-[11px]">
              <thead>
                <tr class="text-slate-400 border-b border-slate-800">
                  <th class="py-2 px-2">Aday</th>
                  <th class="py-2 px-2">Pozisyon</th>
                  <th class="py-2 px-2 text-center">Skor</th>
                  <th class="py-2 px-2 text-center">Derinlik</th>
                  <th class="py-2 px-2 text-center">TTFB</th>
                  <th class="py-2 px-2 text-center">JD</th>
                  <th class="py-2 px-2 text-right">Dışa Aktar</th>
                </tr>
              </thead>
              <tbody>${tableRowsHtml}</tbody>
            </table>
          </div>
        </div>
        </section>
      `;

      const switchView = comparing => {
        dom.analyticsModalBody.querySelector("[data-comparison]").hidden = !comparing;
        dom.analyticsModalBody.querySelector("[data-overview-body]").hidden = comparing;
        dom.analyticsModalBody.querySelector("[data-compare]").setAttribute("aria-pressed", String(comparing));
        dom.analyticsModalBody.querySelector("[data-overview]").setAttribute("aria-pressed", String(!comparing));
      };
      dom.analyticsModalBody.querySelector("[data-overview]").onclick = () => switchView(false);
      dom.analyticsModalBody.querySelector("[data-compare]").onclick = () => {
        switchView(true);
        compareSelected();
      };
      dom.analyticsModalBody.querySelectorAll('[data-report-export]').forEach(link => {
        link.onclick = async event => {
          event.preventDefault();
          try {
            const res = await fetch(link.href);
            if (!res.ok) throw new Error();
            const url = URL.createObjectURL(await res.blob());
            const file = document.createElement('a');
            file.href = url;
            if (link.href.endsWith('json')) file.download = 'rapor.json';
            else { file.target = '_blank'; file.rel = 'noopener'; }
            file.click();
            setTimeout(() => URL.revokeObjectURL(url), 60000);
          } catch {
            showToast('Rapor açılamadı.', 'error');
          }
        };
      });
      dom.analyticsModalBody.querySelectorAll(".analytics-replay-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const targetSid = btn.getAttribute("data-replay-sid");
          closeAnalyticsModal();
          if (targetSid) openReplayModalForSession(targetSid);
        });
      });
    } catch (err) {
      dom.analyticsModalBody.innerHTML = `<p class="text-rose-400">Analitik verileri yüklenemedi: ${escapeHtml(err.message)}</p>`;
    }
  }

export function stopReplayPlayback() {
    state.replay.playing = false;
    if (state.replay.timerId) {
      window.clearTimeout(state.replay.timerId);
      state.replay.timerId = null;
    }
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }
    if (dom.replayPlayToggleBtn) {
      dom.replayPlayToggleBtn.textContent = "Oynat";
    }
  }

export function closeReplayModal() {
    disposePractice();
    disposePractice = () => {};
    stopReplayPlayback();
    if (!dom.replayModal) return;
    dom.replayModal.classList.add("hidden");
    dom.replayModal.classList.remove("flex");
  }

export function speakReplayTurnIfEnabled(turn) {
    if (!dom.replayVoiceToggle || !dom.replayVoiceToggle.checked) return;
    if (!("speechSynthesis" in window) || !turn) return;
    try {
      window.speechSynthesis.cancel();
      const text = `Soru: ${turn.interviewer_question}. Aday yanıtı: ${turn.candidate_answer}`;
      const utt = new SpeechSynthesisUtterance(text);
      utt.lang = "tr-TR";
      utt.rate = 1.05;
      window.speechSynthesis.speak(utt);
    } catch (_) {}
  }

export function renderReplayTimelineAndBody() {
    disposePractice();
    disposePractice = () => {};
    const payload = state.replay.payload;
    if (!payload || !dom.replayTimelineBar || !dom.replayModalBody) return;

    const turns = payload.turns || [];
    const summary = payload.replay_summary || {};
    if (dom.replayModalSubtitle) {
      dom.replayModalSubtitle.textContent = `${payload.candidate_name} • ${payload.role_title} • ${summary.total_turns || 0} Tur • Ort. Derinlik: ${summary.avg_depth_score || 0}/100`;
    }

    if (turns.length === 0) {
      dom.replayTimelineBar.innerHTML = `<span class="text-[11px] text-slate-500 italic">Bu oturumda henüz aday yanıtı bulunmuyor.</span>`;
      dom.replayModalBody.innerHTML = `<div class="p-6 text-center text-slate-400">Tekrar oynatma ve yapay zeka koçluğu için mülakatta en az bir soru-cevap turu tamamlanmalıdır.</div>`;
      return;
    }

    state.replay.currentIdx = Math.max(0, Math.min(turns.length - 1, state.replay.currentIdx));

    dom.replayTimelineBar.innerHTML = turns
      .map((t, idx) => {
        const isActive = idx === state.replay.currentIdx;
        const depth = Number(t.depth_score) || 0;
        const baseCls =
          depth >= 75
            ? "bg-emerald-950/70 border-emerald-500/40 text-emerald-200"
            : depth >= 50
            ? "bg-amber-950/70 border-amber-500/40 text-amber-200"
            : "bg-rose-950/70 border-rose-500/45 text-rose-200";
        const ringCls = isActive ? "ring-2 ring-cyan-400 scale-[1.03]" : "opacity-80 hover:opacity-100";
        const coachMark = t.coaching ? " · Koçluk" : "";
        return `<button type="button" data-replay-idx="${idx}" class="replay-pill px-2.5 py-1 rounded-lg border text-[11px] font-mono transition cursor-pointer ${baseCls} ${ringCls}">T${t.turn_index} • ${depth}${coachMark}</button>`;
      })
      .join("");

    dom.replayTimelineBar.querySelectorAll(".replay-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        stopReplayPlayback();
        state.replay.currentIdx = Number(btn.getAttribute("data-replay-idx")) || 0;
        renderReplayTimelineAndBody();
        speakReplayTurnIfEnabled(turns[state.replay.currentIdx]);
      });
    });

    const turn = turns[state.replay.currentIdx];
    const coach = turn.coaching;

    let coachingCardHtml = "";
    if (coach) {
      const verdictCls =
        coach.verdict === "Güçlü Yanıt"
          ? "bg-emerald-950 text-emerald-300 border-emerald-500/40"
          : coach.verdict === "Geliştirilebilir"
          ? "bg-amber-950 text-amber-300 border-amber-500/40"
          : "bg-rose-950 text-rose-300 border-rose-500/40";
      const workedLi = (coach.what_worked || [])
        .map((w) => `<li class="text-emerald-200">✓ ${escapeHtml(w)}</li>`)
        .join("");
      const missedLi = (coach.missed_opportunities || [])
        .map((m) => `<li class="text-amber-200">• ${escapeHtml(m)}</li>`)
        .join("");

      coachingCardHtml = `
        <div class="p-4 rounded-xl bg-violet-950/25 border border-violet-500/40 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="font-bold text-violet-300 text-xs uppercase tracking-wider">AI Koçluk — Bu Soruya Nasıl Daha Güçlü Yanıt Verilebilirdi?</span>
            <span class="px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${verdictCls}">${escapeHtml(coach.verdict || "-")}</span>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div class="p-3 rounded-lg bg-emerald-950/30 border border-emerald-500/25 space-y-1">
              <div class="font-semibold text-emerald-300 text-[11px]">İyi Yaptıklarınız</div>
              <ul class="space-y-1 text-[11px]">${workedLi}</ul>
            </div>
            <div class="p-3 rounded-lg bg-amber-950/30 border border-amber-500/25 space-y-1">
              <div class="font-semibold text-amber-300 text-[11px]">Kaçırılan Fırsatlar</div>
              <ul class="space-y-1 text-[11px]">${missedLi}</ul>
            </div>
          </div>
          <div class="p-3 rounded-lg bg-slate-950/90 border border-cyan-500/35 space-y-1">
            <div class="font-semibold text-cyan-300 text-[11px]">Daha Güçlü Örnek Yanıt</div>
            <p class="text-slate-200 leading-relaxed">${escapeHtml(coach.stronger_answer_rewrite || "")}</p>
          </div>
          ${
            coach.follow_up_drill_question
              ? `<div class="p-2.5 rounded-lg bg-slate-950/70 border border-slate-800 text-[11px] text-indigo-200"><strong>Pratik Takip Sorusu:</strong> ${escapeHtml(coach.follow_up_drill_question)}</div>`
              : ""
          }
        </div>
      `;
    } else {
      coachingCardHtml = `
        <div class="p-4 rounded-xl bg-slate-950/70 border border-dashed border-violet-500/40 flex flex-wrap items-center justify-between gap-3">
          <div>
            <div class="font-bold text-violet-300">Tur #${turn.turn_index} İçin Yapay Zeka Koçluğu</div>
            <p class="text-[11px] text-slate-400 mt-0.5">Bu turda kaçırılan metrik/trade-off fırsatlarını ve yeniden yazılmış güçlü yanıt örneğini üretin.</p>
          </div>
          <button id="coachSingleTurnBtn" type="button" class="px-3.5 py-2 rounded-xl bg-violet-600 hover:bg-violet-500 text-white font-semibold text-xs transition cursor-pointer">
            Bu Turu Analiz Et
          </button>
        </div>
      `;
    }

    const actionPlanHtml =
      state.replay.actionPlan && state.replay.actionPlan.length > 0
        ? `
          <div class="p-3.5 rounded-xl bg-indigo-950/30 border border-indigo-500/30 space-y-1.5">
            <div class="font-bold text-indigo-300 text-[11px] uppercase tracking-wider">Öncelikli 3 Adımlı Gelişim Planı</div>
            <ul class="space-y-1 text-[11px] text-slate-200">
              ${state.replay.actionPlan.map((a) => `<li>• ${escapeHtml(a)}</li>`).join("")}
            </ul>
          </div>
        `
        : "";

    dom.replayModalBody.innerHTML = `
      <div class="flex flex-wrap items-center gap-2 text-[11px] font-mono">
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-cyan-300">Tur #${turn.turn_index}/${turns.length}</span>
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-indigo-300 uppercase">${escapeHtml(turn.stage)}</span>
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-violet-300">Seviye: ${escapeHtml(turn.difficulty_level)}</span>
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-emerald-300">Derinlik: ${turn.depth_score}/100</span>
        ${turn.ttfb_ms ? `<span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-300">TTFB: ${turn.ttfb_ms}ms</span>` : ""}
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div class="p-3.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-1.5">
          <div class="font-bold text-cyan-300 text-[11px]">Mülakatçı Sorusu</div>
          <p class="text-slate-300 leading-relaxed whitespace-pre-wrap">${escapeHtml(turn.interviewer_question || "")}</p>
        </div>
        <div class="p-3.5 rounded-xl bg-indigo-950/35 border border-indigo-500/35 space-y-1.5">
          <div class="flex items-center justify-between">
            <span class="font-bold text-indigo-300 text-[11px]">Aday Yanıtı</span>
            <span class="text-[10px] font-mono text-slate-400">${turn.candidate_word_count || 0} kelime</span>
          </div>
          <p class="text-slate-100 leading-relaxed whitespace-pre-wrap">${escapeHtml(turn.candidate_answer || "")}</p>
          ${
            turn.recording_url
              ? `<div class="pt-2"><audio controls preload="metadata" class="w-full" src="${API_BASE}${escapeHtml(turn.recording_url)}"></audio></div>`
              : ""
          }
        </div>
      </div>

      ${coachingCardHtml}
      <form id="retryTurn" class="grid gap-2 p-3 border border-slate-700 rounded-xl">
        <label for="retryPersona">Aynı soruyu yeniden yanıtla · Yalnız bu ekranda</label>
        <select class="bg-slate-900 p-2" id="retryPersona">${Object.entries(turn.practice_profiles || {}).map(([key, value]) =>
          `<option value="${escapeHtml(key)}">${escapeHtml(value.label)}</option>`).join('')}</select>
        <textarea required class="bg-slate-900 p-2" aria-label="Yeni yanıt" placeholder="Yanıtını yaz"></textarea>
        <button type="submit" class="bg-indigo-700 rounded-lg p-2">Takip sorusunu göster</button>
        <output aria-live="polite"></output>
        <p>İsteğe bağlı sesli prova yalnız bu tarayıcıda kalır. Tur değiştiğinde veya pencere kapandığında silinir.</p>
        <button type="button" data-record>Mikrofon izni ver ve kaydet</button>
        <button type="button" data-erase>Kaydı sil</button>
        <audio controls hidden aria-label="Sesli prova"></audio>
        <span data-status aria-live="polite"></span>
      </form>
      ${
        payload.integrity_signals
          ? `<div class="p-3 rounded-xl bg-slate-950 border border-slate-800 text-[11px] text-slate-300">
              <strong class="text-slate-200">Oturum Dürüstlük Sinyalleri:</strong>
              Sekme değişimi ${payload.integrity_signals.tab_switches || 0} (${payload.integrity_signals.total_away_seconds || 0} sn) · Toplu yapıştırma ${payload.integrity_signals.bulk_paste_count || 0} (${payload.integrity_signals.total_pasted_chars || 0} karakter)
            </div>`
          : ""
      }
      ${actionPlanHtml}
    `;

    const retry = dom.replayModalBody.querySelector('#retryTurn');
    const releaseAudio = setupPracticeAudio(retry, stopReplayPlayback);
    disposePractice = () => {
      releaseAudio();
      retry.reset();
      retry.querySelector('output').textContent = '';
    };
    retry.onsubmit = event => {
      event.preventDefault();
      stopReplayPlayback();
      const answer = retry.querySelector('textarea').value.trim();
      if (!answer) return;
      const persona = turn.practice_profiles?.[retry.querySelector('select').value];
      retry.querySelector('output').textContent = 'Yeni yanıtın — ' + answer + ' · ' +
        (persona?.followup || 'Bu kararının sonucunu nasıl ölçtün?');
    };
    const singleBtn = document.getElementById("coachSingleTurnBtn");
    if (singleBtn) {
      singleBtn.addEventListener("click", () => requestTurnCoaching(turn.turn_index, singleBtn));
    }
  }

export async function openReplayModalForSession(targetSessionId) {
    disposePractice();
    disposePractice = () => {};
    const sid = targetSessionId || state.sessionId;
    if (!sid) {
      showToast("Önce bir mülakat oturumu başlatın veya geçmiş oturumlardan birini seçin.", "warning");
      return;
    }
    state.replay.sessionId = sid;
    state.replay.currentIdx = 0;
    state.replay.actionPlan = [];
    stopReplayPlayback();

    if (dom.replayModal) {
      dom.replayModal.classList.remove("hidden");
      dom.replayModal.classList.add("flex");
    }
    if (dom.replayModalBody) {
      dom.replayModalBody.innerHTML = `<p class="text-slate-400 italic">Oturum zaman çizelgesi yükleniyor...</p>`;
    }

    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(sid)}/replay`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.replay.payload = await res.json();
      renderReplayTimelineAndBody();
    } catch (err) {
      if (dom.replayModalBody) {
        dom.replayModalBody.innerHTML = `<p class="text-rose-400">Replay verisi yüklenemedi: ${escapeHtml(err.message)}</p>`;
      }
    }
  }

export async function requestTurnCoaching(turnIndex, btnEl) {
    if (!state.replay.sessionId) return;
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Koçluk Üretiliyor...";
    }
    try {
      const res = await fetch(
        `${API_BASE}/api/v1/interviews/${encodeURIComponent(state.replay.sessionId)}/replay/coach`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ turn_index: turnIndex, force_refresh: false }),
        }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data.coaching && state.replay.payload && Array.isArray(state.replay.payload.turns)) {
        const target = state.replay.payload.turns.find((t) => t.turn_index === turnIndex);
        if (target) {
          target.coaching = data.coaching;
          target.has_cached_coaching = true;
        }
      }
      renderReplayTimelineAndBody();
      logTelemetry("REST", "REPLAY_TURN_COACHED", `turn=${turnIndex}`);
    } catch (err) {
      logTelemetry("ERR", "REPLAY_COACH_ERROR", err.message);
      showToast(`Koçluk Hatası: ${err.message}`, "error");
    }
  }

export async function requestFullSessionCoaching() {
    if (!state.replay.sessionId) return;
    if (dom.coachAllTurnsBtn) {
      dom.coachAllTurnsBtn.disabled = true;
      dom.coachAllTurnsBtn.textContent = "Tüm Turlar Analiz Ediliyor...";
    }
    try {
      const res = await fetch(
        `${API_BASE}/api/v1/interviews/${encodeURIComponent(state.replay.sessionId)}/replay/coach`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ turn_index: null, force_refresh: false }),
        }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const map = data.turn_coaching || {};
      if (state.replay.payload && Array.isArray(state.replay.payload.turns)) {
        state.replay.payload.turns.forEach((t) => {
          if (map[String(t.turn_index)]) {
            t.coaching = map[String(t.turn_index)];
            t.has_cached_coaching = true;
          }
        });
      }
      state.replay.actionPlan = data.action_plan || [];
      renderReplayTimelineAndBody();
      logTelemetry("REST", "REPLAY_FULL_COACHED", `turns=${data.total_coached_turns || 0}`);
    } catch (err) {
      logTelemetry("ERR", "REPLAY_FULL_COACH_ERROR", err.message);
      showToast(`Toplu Koçluk Hatası: ${err.message}`, "error");
    } finally {
      if (dom.coachAllTurnsBtn) {
        dom.coachAllTurnsBtn.disabled = false;
        dom.coachAllTurnsBtn.textContent = "Tüm Turları Koçla";
      }
    }
  }

export function scheduleNextReplayStep() {
    if (!state.replay.playing || !state.replay.payload) return;
    const turns = state.replay.payload.turns || [];
    if (state.replay.currentIdx >= turns.length - 1) {
      stopReplayPlayback();
      return;
    }
    state.replay.timerId = window.setTimeout(() => {
      if (!state.replay.playing) return;
      state.replay.currentIdx += 1;
      renderReplayTimelineAndBody();
      speakReplayTurnIfEnabled(turns[state.replay.currentIdx]);
      scheduleNextReplayStep();
    }, 4500);
  }

async function compareSelected() {
  const panel = dom.analyticsModalBody.querySelector("[data-comparison]");
  const ids = [...dom.analyticsModalBody.querySelectorAll("[data-compare-id]:checked")].map(el => el.dataset.compareId);
  if (ids.length < 2 || ids.length > 10) {
    panel.textContent = "2 ile 10 farklı oturum seçin.";
    return;
  }
  panel.textContent = "Yükleniyor…";
  try {
    const res = await fetch(`${API_BASE}/api/v1/interviews/compare?ids=${encodeURIComponent(ids.join(","))}`);
    if (!res.ok) throw new Error("Kıyaslama için aynı şirkete bağlı bir İK hesabı gerekir.");
    const {candidates} = await res.json();
    const labels = {candidate:"Aday",role:"Rol",technical_depth:"Teknik",system_design:"Sistem tasarımı",
      analytical_problem_solving:"Analiz",communication_clarity:"İletişim",adaptability_curveball:"Uyum",
      jd_match:"İlan uyumu (%)",code_status:"Kod",tests:"Testler"};
    const rows = Object.entries(labels).map(([key,label]) => [label, ...candidates.map(c => String(c[key] ?? "—"))]);
    const table = document.createElement("table");
    for (const values of rows) {
      const row = table.insertRow();
      for (const value of values) {
        const cell = row.insertCell();
        cell.textContent = value;
        cell.className = "px-3 py-2";
      }
    }
    const button = document.createElement("button");
    button.textContent = "CSV indir";
    button.onclick = () => {
      const quote = value => '"' + value.replace(/^([\s]*[=+@-])/, "'$1").replaceAll('"','""') + '"';
      const csv = rows.map(row => row.map(quote).join(",")).join("\r\n");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob(["\uFEFF", csv], {type:"text/csv;charset=utf-8"}));
      link.download = "aday-kiyaslama.csv";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
    panel.replaceChildren(table, button);
  } catch (err) { panel.textContent = err.message; }
}
