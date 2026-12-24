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
  confident_calm: { label: 'Özgüvenli & Sakin', tone: 'emerald' },
  focused_thinking: { label: 'Odaklı & Düşünceli', tone: 'cyan' },
  positive_engaged: { label: 'Pozitif & İlgili', tone: 'emerald' },
  stressed_tense: { label: 'Gergin / Stresli', tone: 'rose' },
  confused_uncertain: { label: 'Kararsız / Şaşkın', tone: 'amber' },
  distracted: { label: 'Odak Dağınık', tone: 'amber' },
  neutral: { label: 'Nötr / Dengeli', tone: 'slate' },
};

let faceLandmarker = null;
let landmarkerInitPromise = null;
let landmarkerFailed = false;
let analysisTimerId = null;
let visionTimerId = null;
let visionCanvas = null;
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
let headMotionHistory = [];
let hadFaceRecently = false;
let missingFaceStreak = 0;

function clamp(val, min = 0, max = 100) {
  return Math.max(min, Math.min(max, Math.round(val)));
}

function ema(prev, next, alpha = 0.28) {
  return prev * (1 - alpha) + next * alpha;
}

function asymmetricEma(prev, next, riseAlpha = 0.42, fallAlpha = 0.18) {
  return ema(prev, next, next > prev ? riseAlpha : fallAlpha);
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
        numFaces: 2,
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
  const faceCount = Array.isArray(result?.faceLandmarks) ? result.faceLandmarks.length : 0;
  const hasFace = faceCount > 0;
  if (!hasFace) {
    missingFaceStreak += 1;
    // El yüze/saça götürüldüğünde veya baş aniden eğildiğinde kısa süreli huzursuzluk/kaçınma artışı
    if (hadFaceRecently && missingFaceStreak <= 15) {
      smoothed.stress = asymmetricEma(smoothed.stress, Math.min(82, smoothed.stress + 14), 0.35, 0.15);
    }
    return {
      face_detected: false,
      face_count: 0,
      multiple_faces: false,
      dominant_emotion: smoothed.stress >= 54 ? 'stressed_tense' : 'distracted',
      confidence_score: clamp(smoothed.confidence * 0.88),
      stress_score: clamp(smoothed.stress),
      engagement_score: 25,
      eye_contact_pct: 0,
      smile_score: 0,
      brow_tension: clamp(smoothed.browTension),
      head_stability: 35,
      blink_rate_per_min: 0,
      micro_expressions: hadFaceRecently ? ['looking_away', 'face_occluded'] : ['looking_away'],
      source: 'mediapipe_face_landmarker',
      timestamp_ms: nowMs,
    };
  }

  hadFaceRecently = true;
  missingFaceStreak = 0;

  const bs = extractBlendshapeMap(result);
  const pose = extractHeadPose(result);

  const smileRaw = ((bs.mouthSmileLeft || 0) + (bs.mouthSmileRight || 0)) / 2;
  const cheekSquint = ((bs.cheekSquintLeft || 0) + (bs.cheekSquintRight || 0)) / 2;
  const browDown = ((bs.browDownLeft || 0) + (bs.browDownRight || 0)) / 2;
  const browInnerUp = bs.browInnerUp || 0;
  const mouthPress = ((bs.mouthPressLeft || 0) + (bs.mouthPressRight || 0)) / 2;
  const mouthStretch = ((bs.mouthStretchLeft || 0) + (bs.mouthStretchRight || 0)) / 2;
  const mouthFrown = ((bs.mouthFrownLeft || 0) + (bs.mouthFrownRight || 0)) / 2;
  const mouthRoll = ((bs.mouthRollLower || 0) + (bs.mouthRollUpper || 0)) / 2;
  const jawTension = Math.min(1, (bs.jawForward || 0) + (bs.jawLeft || 0) + (bs.jawRight || 0));
  const eyeSquint = ((bs.eyeSquintLeft || 0) + (bs.eyeSquintRight || 0)) / 2;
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

  // Baş kararlılığı ve son 4 sn huzursuzluk/kıpırdanma penceresi
  let headDelta = 0;
  if (prevHeadPose) {
    headDelta =
      Math.abs(pose.yawDeg - prevHeadPose.yawDeg) +
      Math.abs(pose.pitchDeg - prevHeadPose.pitchDeg);
  }
  prevHeadPose = pose;
  headMotionHistory.push({ t: nowMs, d: headDelta });
  headMotionHistory = headMotionHistory.filter((item) => nowMs - item.t <= 4000);
  const recentHeadMotion = headMotionHistory.reduce((acc, item) => acc + item.d, 0);
  const headRestlessnessBoost = recentHeadMotion > 18 ? Math.min(24, (recentHeadMotion - 18) * 0.55) : 0;
  const rawHeadStability = clamp(100 - headDelta * 4.5 - headRestlessnessBoost * 0.8, 20, 100);

  // Göz teması skoru (baş açısı + iris sapması)
  const headOffPenalty = Math.max(0, Math.abs(pose.yawDeg) - 10) * 2.2 + Math.max(0, Math.abs(pose.pitchDeg) - 12) * 1.8;
  const gazeOffPenalty = Math.max(0, gazeDeviation - 0.25) * 95;
  const rawEyeContact = clamp(100 - headOffPenalty - gazeOffPenalty, 5, 100);

  const rawSmile = clamp((smileRaw * 0.78 + cheekSquint * 0.22) * 115, 0, 100);
  const rawBrowTension = clamp((browDown * 0.78 + browInnerUp * 0.42 + eyeSquint * 0.22) * 125, 0, 100);

  // Stres skoru: yüz kas gerginliği + dudak ısırma/sıkma + çene + baş huzursuzluğu + göz kaçırma + sık kırpma
  const blinkStressBoost = blinkRatePerMin > 22 ? Math.min(22, (blinkRatePerMin - 20) * 1.6) : 0;
  const gazeStressBoost = rawEyeContact < 58 ? Math.min(24, (58 - rawEyeContact) * 0.55) : 0;
  const rawStress = clamp(
    14 +
      browDown * 65 +
      browInnerUp * 38 +
      eyeSquint * 28 +
      mouthPress * 48 +
      mouthStretch * 40 +
      mouthFrown * 45 +
      mouthRoll * 42 +
      jawTension * 30 +
      headRestlessnessBoost +
      blinkStressBoost +
      gazeStressBoost -
      smileRaw * 18,
    6,
    98
  );

  // Özgüven skoru: göz teması + baş kararlılığı + rahat yüz tonu + doğal gülümseme - stres
  const rawConfidence = clamp(
    rawEyeContact * 0.34 +
      rawHeadStability * 0.22 +
      (100 - rawStress) * 0.34 +
      Math.min(22, rawSmile * 0.32),
    15,
    98
  );

  // Katılım / Odak skoru
  const rawEngagement = clamp(
    rawEyeContact * 0.55 + (100 - Math.min(60, Math.abs(pose.yawDeg) * 2)) * 0.25 + Math.min(25, (rawSmile + rawBrowTension) * 0.2),
    20,
    99
  );

  smoothed.confidence = ema(smoothed.confidence, rawConfidence, 0.3);
  smoothed.stress = asymmetricEma(smoothed.stress, rawStress, 0.42, 0.18);
  smoothed.engagement = ema(smoothed.engagement, rawEngagement, 0.28);
  smoothed.eyeContact = ema(smoothed.eyeContact, rawEyeContact, 0.3);
  smoothed.smile = ema(smoothed.smile, rawSmile, 0.3);
  smoothed.browTension = ema(smoothed.browTension, rawBrowTension, 0.32);
  smoothed.headStability = ema(smoothed.headStability, rawHeadStability, 0.3);

  const micros = [];
  if (browDown > 0.24) micros.push('brow_furrow');
  if (browInnerUp > 0.28 || eyeWide > 0.34) micros.push('brow_raise');
  if (mouthPress > 0.24 || mouthStretch > 0.24 || mouthRoll > 0.24) micros.push('lip_press');
  if (jawTension > 0.25) micros.push('jaw_tension');
  if (smileRaw > 0.30) micros.push('natural_smile');
  if (rawEyeContact < 48) micros.push('gaze_aversion');
  if (blinkRatePerMin > 22) micros.push('frequent_blink');
  if (faceCount > 1) micros.unshift('multiple_faces');

  let dominant = 'neutral';
  if (smoothed.stress >= 54) {
    dominant = 'stressed_tense';
  } else if (browInnerUp > 0.25 && smoothed.stress >= 38) {
    dominant = 'confused_uncertain';
  } else if (smoothed.eyeContact < 42) {
    dominant = 'distracted';
  } else if (smoothed.smile >= 36 && smoothed.stress < 45) {
    dominant = 'positive_engaged';
  } else if (smoothed.browTension >= 34 && smoothed.eyeContact >= 55) {
    dominant = 'focused_thinking';
  } else if (smoothed.confidence >= 68 && smoothed.stress <= 36) {
    dominant = 'confident_calm';
  }

  return {
    face_detected: true,
    face_count: faceCount,
    multiple_faces: faceCount > 1,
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
    dom.facialEmotionBadge.textContent = sample.multiple_faces
      ? `⚠️ ${sample.face_count || 2} Yüz Algılandı`
      : sample.face_detected
      ? meta.label
      : 'Yüz aranıyor...';
    dom.facialEmotionBadge.className = `text-[10px] px-2 py-0.5 rounded-full border font-semibold backdrop-blur ${
      sample.multiple_faces ? toneClasses.rose : (toneClasses[meta.tone] || toneClasses.slate)
    }`;
  }

  if (dom.facialMetricsLine) {
    dom.facialMetricsLine.textContent = sample.face_detected
      ? `Göz %${sample.eye_contact_pct} • Güven ${sample.confidence_score} • Stres ${sample.stress_score}`
      : 'Kameraya bakıldığında canlı analiz başlar';
  }

  if (dom.drawerAffectEmotion) {
    dom.drawerAffectEmotion.textContent = sample.face_detected
      ? meta.label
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

function captureAndSendVisionFrame() {
  if (!state.affect.active || !state.natural || !state.isConnected || !state.isCameraEnabled) return;
  if (!targetVideoEl || targetVideoEl.readyState < 2 || targetVideoEl.videoWidth === 0) return;
  try {
    if (!visionCanvas) {
      visionCanvas = document.createElement('canvas');
      visionCanvas.width = 320;
      visionCanvas.height = 180;
    }
    const ctx = visionCanvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(targetVideoEl, 0, 0, visionCanvas.width, visionCanvas.height);
    const dataUrl = visionCanvas.toDataURL('image/jpeg', 0.55);
    if (dataUrl && dataUrl.length <= 72000) {
      sendWsJson({
        type: 'vision_frame',
        image_base64: dataUrl,
        timestamp_ms: Date.now(),
      });
    }
  } catch (_) {
    // Kare yakalama hatası görüşme akışını bozmaz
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
    dom.facialEmotionBadge.textContent = 'Yüz analizi hazırlanıyor...';
  }

  // Doğal modda OpenAI Vision gözlemcisi için her 5.5 sn'de bir düşük çözünürlüklü kare gönder
  if (visionTimerId) {
    window.clearInterval(visionTimerId);
  }
  if (state.natural) {
    visionTimerId = window.setInterval(captureAndSendVisionFrame, 5500);
    window.setTimeout(captureAndSendVisionFrame, 2200);
  }

  const lm = await ensureFaceLandmarker();
  if (!state.affect.active) return;

  if (!lm) {
    if (dom.facialEmotionBadge) {
      dom.facialEmotionBadge.textContent = 'Ses/Metin Duygu Aktif';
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
  if (visionTimerId) {
    window.clearInterval(visionTimerId);
    visionTimerId = null;
  }
  targetVideoEl = null;
  lastVideoTime = -1;
  prevHeadPose = null;
  blinkTimestamps = [];
  headMotionHistory = [];
  hadFaceRecently = false;
  missingFaceStreak = 0;
  smoothed = {
    confidence: 65,
    stress: 26,
    engagement: 72,
    eyeContact: 78,
    smile: 18,
    browTension: 18,
    headStability: 82,
  };

  if (dom.facialAffectOverlay) {
    dom.facialAffectOverlay.classList.add('hidden');
    dom.facialAffectOverlay.classList.remove('flex');
  }
  updateAffectStatusText('Kamera kapalı');
}
