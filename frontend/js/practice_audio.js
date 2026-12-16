// Local practice only. No upload, local storage or shared interview stream.
export function setupPracticeAudio(form, beforeStart) {
  const start = form.querySelector('[data-record]');
  const erase = form.querySelector('[data-erase]');
  const audio = form.querySelector('audio');
  const status = form.querySelector('[data-status]');
  let epoch = 0, recorder, stream, timer, url;
  const stopTracks = input => input?.getTracks().forEach(track => track.stop());

  function clear() {
    epoch++;
    clearTimeout(timer);
    if (recorder?.state === 'recording') recorder.stop();
    stopTracks(stream);
    recorder = stream = null;
    if (url) URL.revokeObjectURL(url);
    url = null;
    audio.removeAttribute('src');
    audio.load();
    audio.hidden = true;
    start.textContent = 'Mikrofon izni ver ve kaydet';
    start.disabled = false;
    status.textContent = 'Geçici kayıt silindi.';
  }

  erase.onclick = clear;
  start.onclick = async () => {
    if (recorder?.state === 'recording') {
      start.disabled = true;
      recorder.stop();
      stopTracks(stream);
      return;
    }
    beforeStart();
    clear();
    const version = epoch;
    start.disabled = true;
    status.textContent = 'Mikrofon izni bekleniyor…';
    try {
      const input = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (version !== epoch) return stopTracks(input);
      stream = input;
      recorder = new MediaRecorder(input);
      recorder.ondataavailable = event => {
        if (version !== epoch || !event.data.size) return;
        if (url) URL.revokeObjectURL(url);
        url = URL.createObjectURL(event.data);
        audio.src = url;
        audio.hidden = false;
      };
      recorder.onstop = () => {
        if (version !== epoch) return;
        clearTimeout(timer);
        stopTracks(input);
        start.disabled = false;
        start.textContent = 'Yeniden kaydet';
        status.textContent = 'Kayıt durdu. Bu ekran kapandığında kayıt silinir.';
      };
      recorder.onerror = () => {
        if (version === epoch) clear();
      };
      recorder.start();
      start.disabled = false;
      start.textContent = 'Kaydı bitir';
      status.textContent = 'Ses kaydediliyor (en fazla 60 saniye).';
      timer = setTimeout(() => { if (version === epoch && recorder.state === 'recording') recorder.stop(); }, 60000);
    } catch {
      if (version !== epoch) return;
      clear();
      status.textContent = 'Mikrofon kullanılamadı. Yazarak devam edebilirsin.';
    }
  };
  return clear;
}
