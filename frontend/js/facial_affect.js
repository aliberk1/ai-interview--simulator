/**
 * Gerçek Zamanlı Tarayıcı İçi Yüz İfadesi & Göz Teması Analiz Motoru
 * MediaPipe Tasks Vision (FaceLandmarker — 52 ARKit Blendshape + Baş Pozu + İris Bakışı)
 *
 * - Sunucu GPU'su gerektirmez, kamera görüntüsü tarayıcı dışına çıkmaz (gizlilik dostu).
 * - ~5 FPS örnekleme ile canlı duygu, özgüven, stres, göz teması ve mikro ifadeleri hesaplar.
 * - Her ~1.6 sn'de bir WebSocket üzerinden `affect_telemetry` özet paketi gönderir.
 * - CDN/WASM yüklenemezse sessizce zarif fallback moduna geçer, mülakat akışını asla bozmaz.
 */

import { state, dom } from './state.js';
import { logTelemetry } from './room_ui.js';
import { sendWsJson } from './ws.js';

const MEDIAPIPE_VISION_ESM =
  'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/vision_bundle.mjs';
const MEDIAPIPE_WASM_ROOT =
  'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm';
const FACE_LANDMARKER_MODEL =
  'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task';

const EMOTION_META = {
  confident_calm: { label: 'Özgüvenli & Sakin', icon: '😌', tone: 'emerald' },
  focused_thinking: { label: 'Odaklı & Düşünceli', icon: '🤔', tone: 'cyan' },
  positive_engaged: { label: 'Pozitif & İlgili', icon: '🙂', tone: 'emerald' },
  stressed_tense: { label: 'Gergin / Stresli', icon: '😬', tone: 'rose' },
  confused_uncertain: { label: 'Kararsız / Şaşkın', icon: '😕', tone: 'amber' },
  distracted: { label: 'Odak Dağınık', icon: '👀', tone: 'amber' },
  neutral: { label: 'Nötr / Dengeli', icon: '😐', tone: 'slate' },
};

let faceLandmarker = null;
let landmarkerInitPromise = null;
let landmarkerFailed = false;
let analysisTimerId = null;
let targetVideoEl = null;
let lastVideoTime = -1;
let lastWsSentMs = 0;

// EMA yumuşatma & göz kırpma penceresi
let smoothed = {
  confidence: 65,
  stress: 26,
  engagement: 72,
  eyeContact: 78,
  smile: 18,
  browTension: 18,
  headStability: 82,
};
let blinkTimestamps = [];
let wasBlinking = false;
let prevHeadPose = null;

function clamp(val, min = 0, max = 100) {
  return Math.max(min, Math.min(max, Math.round(val)));
}

function ema(prev, next, alpha = 0.28) {
  return prev * (1 - alpha) + next * alpha;
}

async function ensureFaceLandmarker() {
  if (faceLandmarker) return faceLandmarker;
  if (landmarkerFailed) return null;
  if (landmarkerInitPromise) return landmarkerInitPromise;

  landmarkerInitPromise = (async () => {
    try {
      updateAffectStatusText('Yüz analiz modeli yükleniyor...');
      const vision = await import(/* @vite-ignore */ MEDIAPIPE_VISION_ESM);
      const fileset = await vision.FilesetResolver.forVisionTasks(MEDIAPIPE_WASM_ROOT);
      const instance = await vision.FaceLandmarker.createFromOptions(fileset, {
        baseOptions: {
          modelAssetPath: FACE_LANDMARKER_MODEL,
          delegate: 'GPU',
        },
        runningMode: 'VIDEO',
        numFaces: 1,
        outputFaceBlendshapes: true,
        outputFacialTransformationMatrixes: true,
      });
      faceLandmarker = instance;
      logTelemetry('AFFECT', 'MEDIAPIPE_READY', 'FaceLandmarker (52 blendshape) aktif');
      updateAffectStatusText('MediaPipe Yüz Analizi Aktif');
      return faceLandmarker;
    } catch (gpuErr) {
      // GPU başarısız olursa CPU delegate dene
      try {
        const vision = await import(/* @vite-ignore */ MEDIAPIPE_VISION_ESM);
        const fileset = await vision.FilesetResolver.forVisionTasks(MEDIAPIPE_WASM_ROOT);
        const instance = await vision.FaceLandmarker.createFromOptions(fileset, {
          baseOptions: {
            modelAssetPath: FACE_LANDMARKER_MODEL,
            delegate: 'CPU',
          },
          runningMode: 'VIDEO',
          numFaces: 1,
          outputFaceBlendshapes: true,
          outputFacialTransformationMatrixes: true,
        });
        faceLandmarker = instance;
        logTelemetry('AFFECT', 'MEDIAPIPE_CPU_READY', 'FaceLandmarker CPU modunda aktif');
        updateAffectStatusText('Yüz Analizi Aktif (CPU)');
        return faceLandmarker;
      } catch (cpuErr) {
        landmarkerFailed = true;
        logTelemetry('WARN', 'MEDIAPIPE_UNAVAILABLE', `Ses/metin duygu modu aktif (${cpuErr?.message || gpuErr?.message || 'offline'})`);
        updateAffectStatusText('Ses & Metin Duygu Modu');
        return null;
      }
    } finally {
      landmarkerInitPromise = null;
    }
  })();

  return landmarkerInitPromise;
}

function updateAffectStatusText(text) {
  if (dom.drawerAffectStatus) {
    dom.drawerAffectStatus.textContent = text;
  }
}

function extractBlendshapeMap(result) {
  const map = {};
  const cats = result?.faceBlendshapes?.[0]?.categories || [];
  for (const c of cats) {
    map[c.categoryName] = Number(c.score) || 0;
  }
  return map;
}

function extractHeadPose(result) {
  const mat = result?.facialTransformationMatrixes?.[0]?.data;
  if (!mat || mat.length < 16) {
    return { yawDeg: 0, pitchDeg: 0, rollDeg: 0 };
  }
  // 4x4 sütun/satır dönüşüm matrisinden yaklaşık baş açıları
  const r00 = mat[0], r01 = mat[1], r02 = mat[2];
  const r12 = mat[6], r22 = mat[10];
  const yawRad = Math.atan2(r02, Math.hypot(r00, r01));
  const pitchRad = Math.atan2(-r12, r22);
  return {
    yawDeg: (yawRad * 180) / Math.PI,
    pitchDeg: (pitchRad * 180) / Math.PI,
  };
}

function computeAffectFromLandmarks(result, nowMs) {
  const hasFace = Boolean(result?.faceLandmarks && result.faceLandmarks.length > 0);
  if (!hasFace) {
    return {
      face_detected: false,
      dominant_emotion: 'distracted',
      confidence_score: clamp(smoothed.confidence * 0.9),
      stress_score: clamp(smoothed.stress),
      engagement_score: 25,
      eye_contact_pct: 0,
      smile_score: 0,
      brow_tension: 0,
      head_stability: 40,
      blink_rate_per_min: 0,
      micro_expressions: ['looking_away'],
      source: 'mediapipe_face_landmarker',
      timestamp_ms: nowMs,
    };
  }

  const bs = extractBlendshapeMap(result);
  const pose = extractHeadPose(result);

  const smileRaw = ((bs.mouthSmileLeft || 0) + (bs.mouthSmileRight || 0)) / 2;
  const cheekSquint = ((bs.cheekSquintLeft || 0) + (bs.cheekSquintRight || 0)) / 2;
  const browDown = ((bs.browDownLeft || 0) + (bs.browDownRight || 0)) / 2;
  const browInnerUp = bs.browInnerUp || 0;
  const mouthPress = ((bs.mouthPressLeft || 0) + (bs.mouthPressRight || 0)) / 2;
  const mouthStretch = ((bs.mouthStretchLeft || 0) + (bs.mouthStretchRight || 0)) / 2;
  const mouthFrown = ((bs.mouthFrownLeft || 0) + (bs.mouthFrownRight || 0)) / 2;
  const eyeWide = ((bs.eyeWideLeft || 0) + (bs.eyeWideRight || 0)) / 2;
  const eyeBlink = ((bs.eyeBlinkLeft || 0) + (bs.eyeBlinkRight || 0)) / 2;

  // İris bakış sapması
  const gazeDeviation = Math.max(
    bs.eyeLookOutLeft || 0,
    bs.eyeLookOutRight || 0,
    bs.eyeLookInLeft || 0,
    bs.eyeLookInRight || 0,
    bs.eyeLookUpLeft || 0,
    bs.eyeLookUpRight || 0,
    bs.eyeLookDownLeft || 0,
    bs.eyeLookDownRight || 0
  );

  // Göz kırpma hızı (son 30 sn penceresi)
  const isBlinkingNow = eyeBlink > 0.48;
  if (isBlinkingNow && !wasBlinking) {
    blinkTimestamps.push(nowMs);
  }
  wasBlinking = isBlinkingNow;
  blinkTimestamps = blinkTimestamps.filter((t) => nowMs - t <= 30000);
  const blinkRatePerMin = Math.round(blinkTimestamps.length * 2 * 10) / 10;

  // Baş kararlılığı
  let headDelta = 0;
  if (prevHeadPose) {
    headDelta =
      Math.abs(pose.yawDeg - prevHeadPose.yawDeg) +
      Math.abs(pose.pitchDeg - prevHeadPose.pitchDeg);
  }
  prevHeadPose = pose;
  const rawHeadStability = clamp(100 - headDelta * 4.5, 25, 100);

  // Göz teması skoru (baş açısı + iris sapması)
  const headOffPenalty = Math.max(0, Math.abs(pose.yawDeg) - 10) * 2.2 + Math.max(0, Math.abs(pose.pitchDeg) - 12) * 1.8;
  const gazeOffPenalty = Math.max(0, gazeDeviation - 0.25) * 95;
  const rawEyeContact = clamp(100 - headOffPenalty - gazeOffPenalty, 5, 100);

  const rawSmile = clamp((smileRaw * 0.78 + cheekSquint * 0.22) * 115, 0, 100);
  const rawBrowTension = clamp((browDown * 0.75 + browInnerUp * 0.35) * 125, 0, 100);

  // Stres skoru: kaş çatma + dudak sıkma/germe/asık + yüksek göz kırpma + göz kaçırma
  const blinkStressBoost = blinkRatePerMin > 26 ? Math.min(20, (blinkRatePerMin - 24) * 1.5) : 0;
  const rawStress = clamp(
    14 +
      browDown * 52 +
      mouthPress * 38 +
      mouthStretch * 32 +
      mouthFrown * 35 +
      browInnerUp * 24 +
      blinkStressBoost +
      (rawEyeContact < 45 ? 12 : 0) -
      smileRaw * 20,
    6,
    98
  );

  // Özgüven skoru: göz teması + baş kararlılığı + rahat yüz tonu + doğal gülümseme - stres
  const rawConfidence = clamp(
    rawEyeContact * 0.36 +
      rawHeadStability * 0.24 +
      (100 - rawStress) * 0.30 +
      Math.min(25, rawSmile * 0.35),
    15,
    98
  );

  // Katılım / Odak skoru
  const rawEngagement = clamp(
    rawEyeContact * 0.55 + (100 - Math.min(60, Math.abs(pose.yawDeg) * 2)) * 0.25 + Math.min(25, (rawSmile + rawBrowTension) * 0.2),
    20,
    99
  );

  smoothed.confidence = ema(smoothed.confidence, rawConfidence);
  smoothed.stress = ema(smoothed.stress, rawStress);
  smoothed.engagement = ema(smoothed.engagement, rawEngagement);
  smoothed.eyeContact = ema(smoothed.eyeContact, rawEyeContact);
  smoothed.smile = ema(smoothed.smile, rawSmile);
  smoothed.browTension = ema(smoothed.browTension, rawBrowTension);
  smoothed.headStability = ema(smoothed.headStability, rawHeadStability);

  const micros = [];
  if (browDown > 0.32) micros.push('brow_furrow');
  if (browInnerUp > 0.35 || eyeWide > 0.38) micros.push('brow_raise');
  if (mouthPress > 0.32 || mouthStretch > 0.32) micros.push('lip_press');
  if (smileRaw > 0.32) micros.push('natural_smile');
  if (rawEyeContact < 45) micros.push('gaze_aversion');
  if (blinkRatePerMin > 26) micros.push('frequent_blink');

  let dominant = 'neutral';
  if (smoothed.eyeContact < 42) {
    dominant = 'distracted';
  } else if (smoothed.stress >= 60) {
    dominant = 'stressed_tense';
  } else if (browInnerUp > 0.32 && smoothed.stress >= 42) {
    dominant = 'confused_uncertain';
  } else if (smoothed.smile >= 36 && smoothed.stress < 45) {
    dominant = 'positive_engaged';
  } else if (smoothed.browTension >= 36 && smoothed.eyeContact >= 55) {
    dominant = 'focused_thinking';
  } else if (smoothed.confidence >= 68 && smoothed.stress <= 38) {
    dominant = 'confident_calm';
  }

  return {
    face_detected: true,
    dominant_emotion: dominant,
    confidence_score: clamp(smoothed.confidence),
    stress_score: clamp(smoothed.stress),
    engagement_score: clamp(smoothed.engagement),
    eye_contact_pct: clamp(smoothed.eyeContact),
    smile_score: clamp(smoothed.smile),
    brow_tension: clamp(smoothed.browTension),
    head_stability: clamp(smoothed.headStability),
    blink_rate_per_min: blinkRatePerMin,
    micro_expressions: micros.slice(0, 4),
    source: 'mediapipe_face_landmarker',
    timestamp_ms: nowMs,
  };
}

export function renderLiveAffectUI(sample) {
  if (!sample) return;
  const meta = EMOTION_META[sample.dominant_emotion] || EMOTION_META.neutral;

  if (dom.facialAffectOverlay) {
    dom.facialAffectOverlay.classList.remove('hidden');
    dom.facialAffectOverlay.classList.add('flex');
  }

  const toneClasses = {
    emerald: 'bg-emerald-950/85 border-emerald-500/45 text-emerald-200',
    cyan: 'bg-cyan-950/85 border-cyan-500/45 text-cyan-200',
    amber: 'bg-amber-950/85 border-amber-500/45 text-amber-200',
    rose: 'bg-rose-950/85 border-rose-500/45 text-rose-200',
    slate: 'bg-slate-950/85 border-slate-700/80 text-slate-200',
  };

  if (dom.facialEmotionBadge) {
    dom.facialEmotionBadge.textContent = sample.face_detected
      ? `${meta.icon} ${meta.label}`
      : '📷 Yüz aranıyor...';
    dom.facialEmotionBadge.className = `text-[10px] px-2 py-0.5 rounded-full border font-semibold backdrop-blur ${
      toneClasses[meta.tone] || toneClasses.slate
    }`;
  }

  if (dom.facialMetricsLine) {
    dom.facialMetricsLine.textContent = sample.face_detected
      ? `Göz %${sample.eye_contact_pct} • Güven ${sample.confidence_score} • Stres ${sample.stress_score}`
      : 'Kameraya bakıldığında canlı analiz başlar';
  }

  if (dom.drawerAffectEmotion) {
    dom.drawerAffectEmotion.textContent = sample.face_detected
      ? `${meta.icon} ${meta.label}`
      : 'Yüz algılanmadı';
  }
  if (dom.drawerAffectConfidenceVal) dom.drawerAffectConfidenceVal.textContent = `${sample.confidence_score}/100`;
  if (dom.drawerAffectConfidenceBar) dom.drawerAffectConfidenceBar.style.width = `${sample.confidence_score}%`;
  if (dom.drawerAffectStressVal) dom.drawerAffectStressVal.textContent = `${sample.stress_score}/100`;
  if (dom.drawerAffectStressBar) dom.drawerAffectStressBar.style.width = `${sample.stress_score}%`;
  if (dom.drawerAffectEyeVal) dom.drawerAffectEyeVal.textContent = `%${sample.eye_contact_pct}`;
  if (dom.drawerAffectEyeBar) dom.drawerAffectEyeBar.style.width = `${sample.eye_contact_pct}%`;
}

function runAnalysisTick() {
  if (!state.affect.active || !targetVideoEl || !state.isCameraEnabled) return;
  if (!faceLandmarker) return;
  if (targetVideoEl.readyState < 2 || targetVideoEl.videoWidth === 0) return;

  const videoTime = targetVideoEl.currentTime;
  if (videoTime === lastVideoTime) return;
  lastVideoTime = videoTime;

  try {
    const nowPerf = performance.now();
    const result = faceLandmarker.detectForVideo(targetVideoEl, nowPerf);
    const nowMs = Date.now();
    const sample = computeAffectFromLandmarks(result, nowMs);
    state.affect.latest = sample;
    renderLiveAffectUI(sample);

    // WebSocket'e ~1.6 saniyede bir özet paket ilet
    if (state.isConnected && nowMs - lastWsSentMs >= 1600) {
      lastWsSentMs = nowMs;
      sendWsJson({
        type: 'affect_telemetry',
        ...sample,
      });
    }
  } catch (_) {
    // Kare atlama hataları akışı durdurmaz
  }
}

export async function startFacialAffectAnalysis(videoEl) {
  targetVideoEl = videoEl || dom.candidateVideo;
  if (!targetVideoEl) return;

  state.affect.active = true;
  if (dom.facialAffectOverlay) {
    dom.facialAffectOverlay.classList.remove('hidden');
    dom.facialAffectOverlay.classList.add('flex');
  }
  if (dom.facialEmotionBadge) {
    dom.facialEmotionBadge.textContent = '👁️ Yüz analizi hazırlanıyor...';
  }

  const lm = await ensureFaceLandmarker();
  if (!state.affect.active) return;

  if (!lm) {
    if (dom.facialEmotionBadge) {
      dom.facialEmotionBadge.textContent = '🎙️ Ses/Metin Duygu Aktif';
    }
    if (dom.facialMetricsLine) {
      dom.facialMetricsLine.textContent = 'Kamera yüz modeli çevrimdışı — ses analizi devrede';
    }
    return;
  }

  if (analysisTimerId) {
    window.clearInterval(analysisTimerId);
  }
  lastVideoTime = -1;
  analysisTimerId = window.setInterval(runAnalysisTick, 200);
}

export function stopFacialAffectAnalysis() {
  state.affect.active = false;
  if (analysisTimerId) {
    window.clearInterval(analysisTimerId);
    analysisTimerId = null;
  }
  targetVideoEl = null;
  lastVideoTime = -1;
  prevHeadPose = null;
  blinkTimestamps = [];

  if (dom.facialAffectOverlay) {
    dom.facialAffectOverlay.classList.add('hidden');
    dom.facialAffectOverlay.classList.remove('flex');
  }
  updateAffectStatusText('Kamera kapalı');
}
